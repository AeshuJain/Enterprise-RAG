"""
security.py
Encryption-at-rest for uploaded study materials.

Every document is encrypted with Fernet (AES-128-CBC + HMAC) before it
touches disk, and decrypted only in memory when needed for chunking or
retrieval. The Fernet key itself ("master key") is stored outside the
metadata database, with file permissions locked down to the owner.

IMPORTANT — production note (documented here, not hidden):
This local-file key store is a stand-in for a real Key Management Service
(AWS KMS, GCP KMS, HashiCorp Vault, Azure Key Vault, etc.). Before this
project goes to production with real data, replace `_load_or_create_key()`
with a call to your KMS so the key never lives on the same disk as the
ciphertext, and enable key rotation.
"""
import hashlib
import os
import stat

from cryptography.fernet import Fernet

import config


def _load_or_create_key() -> bytes:
    key_path = config.SECRET_KEY_FILE
    if key_path.exists():
        return key_path.read_bytes()

    key = Fernet.generate_key()
    key_path.write_bytes(key)
    try:
        os.chmod(key_path, stat.S_IRUSR | stat.S_IWUSR)  # owner read/write only
    except (OSError, NotImplementedError):
        pass  # best-effort on platforms without POSIX perms (e.g. Windows)
    return key


_fernet = Fernet(_load_or_create_key())


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet.encrypt(data)


def decrypt_bytes(token: bytes) -> bytes:
    return _fernet.decrypt(token)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def redact_for_log(text: str, max_len: int = 120) -> str:
    """Truncate free-text (e.g. a user's question) before it's written to the
    audit log, so the log stores enough for investigation without becoming a
    second, less-protected copy of sensitive content."""
    text = (text or "").strip().replace("\n", " ")
    if len(text) <= max_len:
        return text
    return text[:max_len] + "…"
