"""
analytics.py
Structured logging of every search/compare query with a hit count, so
admins can see (a) what people search for most, and (b) which queries
came back empty — a proxy for documentation blind spots worth writing up.
"""
from collections import Counter
from typing import List

import database as db


def log_query(user: dict, workspace_id: int, query_text: str, hit_count: int, mode: str = "search"):
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO search_queries (user_id, workspace_id, query_text, hit_count, found, mode, ts)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (user["id"], workspace_id, query_text, hit_count, int(hit_count > 0), mode, db.now()),
        )


def get_summary(workspace_id: int) -> dict:
    conn = db.get_connection()
    total = conn.execute("SELECT COUNT(*) c FROM search_queries WHERE workspace_id = ?",
                          (workspace_id,)).fetchone()["c"]
    gaps = conn.execute("SELECT COUNT(*) c FROM search_queries WHERE workspace_id = ? AND found = 0",
                         (workspace_id,)).fetchone()["c"]
    unique_users = conn.execute("SELECT COUNT(DISTINCT user_id) c FROM search_queries WHERE workspace_id = ?",
                                 (workspace_id,)).fetchone()["c"]
    return {
        "total_queries": total,
        "gap_queries": gaps,
        "gap_rate_pct": round(gaps / total * 100, 1) if total else 0,
        "unique_searchers": unique_users,
    }


def get_gap_queries(workspace_id: int, limit: int = 50) -> List[dict]:
    """Queries that returned no results, most recent first — each one is a
    candidate for 'we should write documentation about this'."""
    conn = db.get_connection()
    rows = conn.execute(
        """SELECT sq.*, u.username FROM search_queries sq JOIN users u ON u.id = sq.user_id
           WHERE sq.workspace_id = ? AND sq.found = 0 ORDER BY sq.ts DESC LIMIT ?""",
        (workspace_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def get_top_gap_topics(workspace_id: int, limit: int = 10) -> List[tuple]:
    """Groups near-duplicate gap queries by normalized text to surface
    recurring blind spots rather than one-off phrasing."""
    rows = get_gap_queries(workspace_id, limit=500)
    counter = Counter(r["query_text"].strip().lower() for r in rows)
    return counter.most_common(limit)


def get_top_queries(workspace_id: int, limit: int = 10) -> List[tuple]:
    conn = db.get_connection()
    rows = conn.execute(
        "SELECT query_text FROM search_queries WHERE workspace_id = ?", (workspace_id,)
    ).fetchall()
    counter = Counter(r["query_text"].strip().lower() for r in rows)
    return counter.most_common(limit)


def get_recent_queries(workspace_id: int, limit: int = 100) -> List[dict]:
    conn = db.get_connection()
    rows = conn.execute(
        """SELECT sq.*, u.username FROM search_queries sq JOIN users u ON u.id = sq.user_id
           WHERE sq.workspace_id = ? ORDER BY sq.ts DESC LIMIT ?""",
        (workspace_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]
