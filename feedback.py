"""
feedback.py
Captures thumbs up/down feedback (plus an optional reason/tag such as
"hallucination" or "poor_formatting") on assistant answers. Stored as
plain structured rows so it can be exported and fed into an evaluation
pipeline like Ragas or TruLens later — no eval library is bundled here,
this module only owns clean data capture + export.
"""
import csv
import json
from datetime import datetime
from typing import Optional

import audit
import config
import conversation
import database as db

REASON_TAGS = ["Hallucination", "Missing source", "Poor formatting", "Incomplete answer", "Off-topic", "Other"]


def record_feedback(message_id: int, user: dict, workspace_id: int, rating: str, reason: Optional[str] = None):
    if rating not in ("up", "down"):
        raise ValueError("rating must be 'up' or 'down'")
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO feedback (message_id, user_id, workspace_id, rating, reason, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (message_id, user["id"], workspace_id, rating, reason, db.now()),
        )
    audit.log_event("feedback.submit", user=user, workspace_id=workspace_id,
                     resource_type="message", resource_id=message_id,
                     details={"rating": rating, "reason": reason})


def get_feedback_for_message(message_id: int):
    conn = db.get_connection()
    return conn.execute(
        "SELECT * FROM feedback WHERE message_id = ? ORDER BY created_at DESC", (message_id,)
    ).fetchall()


def list_feedback(workspace_id: int, rating: Optional[str] = None, limit: int = 500):
    conn = db.get_connection()
    q = "SELECT * FROM feedback WHERE workspace_id = ?"
    params = [workspace_id]
    if rating:
        q += " AND rating = ?"
        params.append(rating)
    q += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    return conn.execute(q, params).fetchall()


def get_stats(workspace_id: int) -> dict:
    conn = db.get_connection()
    up = conn.execute("SELECT COUNT(*) c FROM feedback WHERE workspace_id = ? AND rating='up'",
                       (workspace_id,)).fetchone()["c"]
    down = conn.execute("SELECT COUNT(*) c FROM feedback WHERE workspace_id = ? AND rating='down'",
                         (workspace_id,)).fetchone()["c"]
    total = up + down
    return {"up": up, "down": down, "total": total,
            "satisfaction_pct": round(up / total * 100, 1) if total else None}


def export_eval_dataset_csv(workspace_id: int) -> str:
    """Exports (question, answer, sources, rating, reason) rows — the shape
    Ragas/TruLens-style evaluation pipelines expect as an input dataset."""
    conn = db.get_connection()
    rows = conn.execute(
        """SELECT f.id AS feedback_id, f.message_id, f.rating, f.reason, f.created_at,
                   m.content AS answer, m.sources_json, m.conversation_id
           FROM feedback f JOIN messages m ON m.id = f.message_id
           WHERE f.workspace_id = ? ORDER BY f.created_at DESC""",
        (workspace_id,),
    ).fetchall()

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = config.EXPORT_DIR / f"eval_dataset_ws{workspace_id}_{timestamp}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["conversation_id", "question", "answer", "sources", "rating", "reason", "created_at"])
        for r in rows:
            # Find the user turn that immediately precedes THIS specific assistant
            # message by id/position — matching on answer text would break if two
            # different turns happened to produce identical wording.
            messages = conversation.get_messages(r["conversation_id"])
            question = ""
            for m in messages:
                if m["id"] == r["message_id"]:
                    break
                if m["role"] == "user":
                    question = m["content"]
            raw_sources = json.loads(r["sources_json"] or "[]")
            source_names = [s.get("source_file", str(s)) if isinstance(s, dict) else str(s) for s in raw_sources]
            sources = ", ".join(sorted(set(source_names)))
            writer.writerow([r["conversation_id"], question, r["answer"], sources,
                              r["rating"], r["reason"] or "", r["created_at"]])
    return str(path)
