"""
audit.py
Append-only audit trail. Every security-relevant action in the app should
call log_event() so admins/owners can answer "who did what, when" — a
baseline requirement for enterprise document handling (SOC2 / ISO 27001
style access logging).
"""
import json

import database as db


def log_event(action: str, user=None, workspace_id=None, resource_type=None,
              resource_id=None, details=None, status="success"):
    """
    action:        short machine-readable verb, e.g. 'login', 'document.upload'
    user:          dict-like user row (must have 'id' and 'username') or None for anonymous/system
    workspace_id:  workspace the action happened in, if applicable
    resource_type: 'document' | 'user' | 'workspace' | 'quiz' | 'query' | ...
    resource_id:   id of the affected resource
    details:       small dict of extra context (will be JSON-encoded)
    status:        'success' | 'failure' | 'denied'
    """
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO audit_log
               (ts, user_id, username, workspace_id, action, resource_type,
                resource_id, details, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                db.now(),
                user["id"] if user else None,
                user["username"] if user else "system",
                workspace_id,
                action,
                resource_type,
                resource_id,
                json.dumps(details) if details else None,
                status,
            ),
        )


def get_log(workspace_id=None, limit=200, action_prefix=None):
    conn = db.get_connection()
    q = "SELECT * FROM audit_log WHERE 1=1"
    params = []
    if workspace_id is not None:
        q += " AND (workspace_id = ? OR workspace_id IS NULL)"
        params.append(workspace_id)
    if action_prefix:
        q += " AND action LIKE ?"
        params.append(f"{action_prefix}%")
    q += " ORDER BY ts DESC LIMIT ?"
    params.append(limit)
    return conn.execute(q, params).fetchall()


def clear_audit_log(workspace_id=None):
    with db.tx() as cur:
        if workspace_id is not None:
            cur.execute("DELETE FROM audit_log WHERE workspace_id = ?", (workspace_id,))
        else:
            cur.execute("DELETE FROM audit_log")


def delete_log_entry(entry_id: int):
    with db.tx() as cur:
        cur.execute("DELETE FROM audit_log WHERE id = ?", (entry_id,))

