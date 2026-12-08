"""
auth.py
User registration and authentication: bcrypt password hashing, account
lockout after repeated failed attempts, password policy enforcement, and
audit logging of every login attempt.
"""
import re
import secrets
import string
from datetime import datetime, timedelta

import bcrypt

import audit
import config
import database as db


class AuthError(Exception):
    pass


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=config.BCRYPT_ROUNDS)).decode("utf-8")


def _verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def generate_temp_password(length: int = 12) -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.isupper() for c in pwd) and
            any(c.islower() for c in pwd) and
            any(c.isdigit() for c in pwd)):
            return pwd


def validate_password_policy(password: str):
    if len(password) < config.PASSWORD_MIN_LENGTH:
        raise AuthError(f"Password must be at least {config.PASSWORD_MIN_LENGTH} characters.")
    if not re.search(r"[A-Z]", password):
        raise AuthError("Password must include at least one uppercase letter.")
    if not re.search(r"[a-z]", password):
        raise AuthError("Password must include at least one lowercase letter.")
    if not re.search(r"[0-9]", password):
        raise AuthError("Password must include at least one digit.")


def validate_username(username: str):
    if not re.match(r"^[a-zA-Z0-9_.-]{3,32}$", username or ""):
        raise AuthError("Username must be 3-32 characters: letters, numbers, dot, dash, underscore.")


def register_user(username: str, email: str, full_name: str, password: str,
                   is_super_admin: bool = False) -> dict:
    validate_username(username)
    validate_password_policy(password)
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email or ""):
        raise AuthError("Enter a valid email address.")

    conn = db.get_connection()
    existing = conn.execute(
        "SELECT id FROM users WHERE username = ? OR email = ?", (username, email)
    ).fetchone()
    if existing:
        raise AuthError("A user with that username or email already exists.")

    password_hash = _hash_password(password)
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO users (username, email, full_name, password_hash,
                                   is_super_admin, is_active, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?)""",
            (username, email, full_name, password_hash, int(is_super_admin), db.now()),
        )
        user_id = cur.lastrowid

    user = get_user_by_id(user_id)
    audit.log_event("user.register", user=user)
    return dict(user)


def get_user_by_id(user_id: int):
    conn = db.get_connection()
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_user_by_username(username: str):
    conn = db.get_connection()
    return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def login(username: str, password: str) -> dict:
    """Returns the user row (as dict) on success, raises AuthError otherwise.
    Applies lockout after MAX_LOGIN_ATTEMPTS failures within LOGIN_LOCKOUT_MIN."""
    user = get_user_by_username(username)

    if user and user["locked_until"]:
        locked_until = datetime.fromisoformat(user["locked_until"].rstrip("Z"))
        if datetime.utcnow() < locked_until:
            audit.log_event("login", user=user, status="denied",
                             details={"reason": "account_locked"})
            raise AuthError(
                f"Account locked due to repeated failed attempts. "
                f"Try again after {locked_until.strftime('%H:%M UTC')}."
            )

    if not user or not user["is_active"]:
        audit.log_event("login", user=None, status="failure",
                         details={"username": username, "reason": "no_such_user_or_inactive"})
        raise AuthError("Invalid username or password.")

    if not _verify_password(password, user["password_hash"]):
        _register_failed_attempt(user)
        audit.log_event("login", user=user, status="failure",
                         details={"reason": "bad_password"})
        raise AuthError("Invalid username or password.")

    # success: reset failure counter, stamp last login
    with db.tx() as cur:
        cur.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login_at = ? WHERE id = ?",
            (db.now(), user["id"]),
        )
    user = get_user_by_id(user["id"])
    audit.log_event("login", user=user, status="success")
    return dict(user)


def _register_failed_attempt(user):
    attempts = user["failed_attempts"] + 1
    locked_until = None
    if attempts >= config.MAX_LOGIN_ATTEMPTS:
        locked_until = (datetime.utcnow() + timedelta(minutes=config.LOGIN_LOCKOUT_MIN)).isoformat() + "Z"
        attempts = 0  # reset counter once locked; lock window itself blocks further tries
    with db.tx() as cur:
        cur.execute(
            "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?",
            (attempts, locked_until, user["id"]),
        )


def change_password(user_id: int, old_password: str, new_password: str):
    user = get_user_by_id(user_id)
    if not user or not _verify_password(old_password, user["password_hash"]):
        raise AuthError("Current password is incorrect.")
    validate_password_policy(new_password)
    with db.tx() as cur:
        cur.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (_hash_password(new_password), user_id),
        )
    audit.log_event("user.password_change", user=user)


def delete_user_account(user_id: int, password: str = None, is_admin_action: bool = False):
    user = get_user_by_id(user_id)
    if not user:
        raise AuthError("User not found.")

    if not is_admin_action:
        if not password or not _verify_password(password, user["password_hash"]):
            raise AuthError("Current password is incorrect.")

    with db.tx() as cur:
        cur.execute("PRAGMA foreign_keys = OFF")
        cur.execute("DELETE FROM workspace_members WHERE user_id = ?", (user_id,))
        cur.execute("DELETE FROM document_access WHERE user_id = ?", (user_id,))
        cur.execute("DELETE FROM conversations WHERE user_id = ?", (user_id,))
        cur.execute("DELETE FROM search_queries WHERE user_id = ?", (user_id,))
        cur.execute("DELETE FROM feedback WHERE user_id = ?", (user_id,))
        cur.execute("DELETE FROM exports WHERE user_id = ?", (user_id,))
        cur.execute("DELETE FROM users WHERE id = ?", (user_id,))
        cur.execute("PRAGMA foreign_keys = ON")

    audit.log_event("user.delete", user=user, details={"deleted_user_id": user_id, "username": user["username"]})


def any_users_exist() -> bool:
    conn = db.get_connection()
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None
