"""
doc_intelligence.py
LLM-backed document intelligence: on-upload summarization (executive
summary / key takeaways / action items), suggested follow-up questions
for the suggestion chips, and the compliance-check engine that scans a
document's text against a checklist.

All of this runs through the same local Ollama model as everything else —
no document content leaves the host.
"""
import json
import re
from typing import Dict, List

import database as db
import llm_service

MAX_SUMMARY_INPUT_CHARS = 12000  # keep prompts within a reasonable local-model context window


def _truncate(text: str, limit: int = MAX_SUMMARY_INPUT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + "\n\n[...truncated for length...]"


def _extract_json(raw: str):
    """Ollama models don't reliably emit pure JSON even when asked to.
    Pull the first {...} or [...] block out of the response and parse it,
    falling back to None so callers can degrade gracefully."""
    match = re.search(r"(\{.*\}|\[.*\])", raw, re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------------------
# On-upload summarization
# ---------------------------------------------------------------------------

def generate_insights(full_text: str) -> Dict:
    text = _truncate(full_text)
    prompt = f"""You are an enterprise document analyst. Read the document below and respond with ONLY a
JSON object (no preamble, no markdown fences) with these exact keys:

- "executive_summary": a 2-4 sentence executive summary
- "key_takeaways": a list of 4-6 short bullet-point strings
- "action_items": a list of concrete action items or obligations implied by the document (empty list if none)
- "suggested_questions": a list of 5 short questions a busy employee might ask about this document

Document:
{text}

JSON:"""
    raw = llm_service.generate(prompt)
    parsed = _extract_json(raw)
    if not parsed:
        return {
            "executive_summary": raw.strip()[:600],
            "key_takeaways": [],
            "action_items": [],
            "suggested_questions": [],
        }
    return {
        "executive_summary": parsed.get("executive_summary", ""),
        "key_takeaways": parsed.get("key_takeaways", []) or [],
        "action_items": parsed.get("action_items", []) or [],
        "suggested_questions": parsed.get("suggested_questions", []) or [],
    }


def save_insights(document_id: int, version_number: int, insights: Dict):
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO document_summaries
               (document_id, version_number, executive_summary, key_takeaways_json,
                action_items_json, suggested_questions_json, generated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(document_id, version_number) DO UPDATE SET
                 executive_summary = excluded.executive_summary,
                 key_takeaways_json = excluded.key_takeaways_json,
                 action_items_json = excluded.action_items_json,
                 suggested_questions_json = excluded.suggested_questions_json,
                 generated_at = excluded.generated_at""",
            (document_id, version_number, insights["executive_summary"],
             json.dumps(insights["key_takeaways"]), json.dumps(insights["action_items"]),
             json.dumps(insights["suggested_questions"]), db.now()),
        )


def get_insights(document_id: int, version_number: int = None) -> Dict:
    conn = db.get_connection()
    if version_number is None:
        row = conn.execute(
            """SELECT ds.* FROM document_summaries ds JOIN documents d ON d.id = ds.document_id
               WHERE ds.document_id = ? AND ds.version_number = d.current_version""",
            (document_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM document_summaries WHERE document_id = ? AND version_number = ?",
            (document_id, version_number),
        ).fetchone()
    if not row:
        return None
    return {
        "executive_summary": row["executive_summary"],
        "key_takeaways": json.loads(row["key_takeaways_json"] or "[]"),
        "action_items": json.loads(row["action_items_json"] or "[]"),
        "suggested_questions": json.loads(row["suggested_questions_json"] or "[]"),
        "generated_at": row["generated_at"],
    }


# ---------------------------------------------------------------------------
# Compliance check
# ---------------------------------------------------------------------------

def run_compliance_check(document_text: str, checklist_items: List[dict]) -> List[dict]:
    """Returns one result per checklist item: {label, status, evidence}
    where status is 'present' | 'missing' | 'flagged' (present but looks
    unusual/worth a human look, e.g. an oddly short liability cap)."""
    text = _truncate(document_text)
    items_desc = "\n".join(f"- {i['label']}: {i.get('description', '')}" for i in checklist_items)

    prompt = f"""You are a compliance reviewer. Check whether the document below addresses each checklist
item. Respond with ONLY a JSON array (no preamble, no markdown fences), one object per checklist item, in
the same order, with exact keys:
- "label": the checklist item label (copy exactly)
- "status": one of "present", "missing", "flagged"  ("flagged" = present but looks incomplete, unusual, or worth human review)
- "evidence": a short quote or paraphrase (max 30 words) from the document supporting your status, or "" if missing

Checklist:
{items_desc}

Document:
{text}

JSON array:"""
    raw = llm_service.generate(prompt)
    parsed = _extract_json(raw)
    if not isinstance(parsed, list):
        # Degrade gracefully: mark everything as needing manual review rather than failing silently.
        return [{"label": i["label"], "status": "flagged",
                  "evidence": "Automatic check could not parse a structured result — review manually."}
                for i in checklist_items]

    # Normalize / defend against the model skipping or reordering items.
    by_label = {str(r.get("label", "")).strip().lower(): r for r in parsed if isinstance(r, dict)}
    results = []
    for item in checklist_items:
        match = by_label.get(item["label"].strip().lower())
        if match:
            status = match.get("status", "flagged")
            if status not in ("present", "missing", "flagged"):
                status = "flagged"
            results.append({"label": item["label"], "status": status, "evidence": match.get("evidence", "")})
        else:
            results.append({"label": item["label"], "status": "flagged",
                             "evidence": "Not returned by the model — review manually."})
    return results
