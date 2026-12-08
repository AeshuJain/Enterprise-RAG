"""
conversation.py
Conversational memory for Smart Search: each thread is a sequence of
user/assistant messages so follow-up questions ("what about the 2026
version?") resolve correctly, while a one-click "New search" starts a
fresh thread so unrelated topics don't bleed into each other's context.
"""
import json
from typing import List, Optional

import config
import database as db


def start_conversation(user: dict, workspace_id: int, title: str = "New search") -> dict:
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO conversations (user_id, workspace_id, title, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)""",
            (user["id"], workspace_id, title, db.now(), db.now()),
        )
        conv_id = cur.lastrowid
    return get_conversation(conv_id)


def get_conversation(conversation_id: int):
    conn = db.get_connection()
    return conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()


def list_conversations(user: dict, workspace_id: int, limit: int = 20):
    conn = db.get_connection()
    return conn.execute(
        """SELECT * FROM conversations WHERE user_id = ? AND workspace_id = ? AND is_archived = 0
           ORDER BY updated_at DESC LIMIT ?""",
        (user["id"], workspace_id, limit),
    ).fetchall()


def add_message(conversation_id: int, role: str, content: str, sources: Optional[list] = None) -> int:
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO messages (conversation_id, role, content, sources_json, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (conversation_id, role, content, json.dumps(sources or []), db.now()),
        )
        msg_id = cur.lastrowid
        cur.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (db.now(), conversation_id))
    return msg_id


def get_messages(conversation_id: int) -> List[dict]:
    conn = db.get_connection()
    rows = conn.execute(
        "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id ASC", (conversation_id,)
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["sources"] = json.loads(d.get("sources_json") or "[]")
        out.append(d)
    return out


def get_message(message_id: int):
    conn = db.get_connection()
    return conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()


def build_history_context(conversation_id: int, max_turns: int = config.CONVERSATION_HISTORY_TURNS) -> str:
    """Renders the last N turns as plain text to prepend to the RAG prompt,
    so a follow-up question can be resolved using prior turns."""
    messages = get_messages(conversation_id)[-(max_turns * 2):]
    if not messages:
        return ""
    lines = []
    for m in messages:
        speaker = "User" if m["role"] == "user" else "Assistant"
        lines.append(f"{speaker}: {m['content']}")
    return "\n".join(lines)


def set_title_from_first_message(conversation_id: int, text: str):
    title = (text or "").strip().splitlines()[0][:60]
    if not title:
        return
    with db.tx() as cur:
        cur.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id))


def archive_conversation(conversation_id: int):
    with db.tx() as cur:
        cur.execute("UPDATE conversations SET is_archived = 1 WHERE id = ?", (conversation_id,))
