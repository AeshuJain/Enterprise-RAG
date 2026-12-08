"""
compliance.py
Admin-configurable compliance checklists per workspace, and the "One-Click
Compliance Check" that scans a document against a chosen checklist and
flags missing or anomalous clauses.
"""
import json

import audit
import config
import database as db
import doc_intelligence
import document_manager
import rbac


def seed_default_checklists(actor: dict, workspace_id: int):
    """Called once when a workspace is created, so there's something usable
    immediately; admins can edit or add their own afterwards."""
    for doc_type, items in config.DEFAULT_COMPLIANCE_TEMPLATES.items():
        create_checklist(actor, workspace_id, name=f"{doc_type} — standard checklist",
                          doc_type=doc_type, items=items, skip_role_check=True)


def create_checklist(actor: dict, workspace_id: int, name: str, doc_type: str, items: list,
                      skip_role_check: bool = False):
    if not skip_role_check:
        rbac.require_role(actor, workspace_id, config.ROLE_ADMIN)
    if not items:
        raise ValueError("A checklist needs at least one item.")
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO compliance_checklists (workspace_id, name, doc_type, items_json, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (workspace_id, name, doc_type, json.dumps(items), actor["id"], db.now()),
        )
        checklist_id = cur.lastrowid
    audit.log_event("compliance.checklist_create", user=actor, workspace_id=workspace_id,
                     resource_type="checklist", resource_id=checklist_id, details={"name": name})
    return get_checklist(checklist_id)


def get_checklist(checklist_id: int):
    conn = db.get_connection()
    row = conn.execute("SELECT * FROM compliance_checklists WHERE id = ?", (checklist_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["items"] = json.loads(d["items_json"])
    return d


def list_checklists(workspace_id: int):
    conn = db.get_connection()
    rows = conn.execute(
        "SELECT * FROM compliance_checklists WHERE workspace_id = ? AND is_active = 1 ORDER BY name",
        (workspace_id,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["items"] = json.loads(d["items_json"])
        out.append(d)
    return out


def update_checklist(actor: dict, workspace_id: int, checklist_id: int, name: str, doc_type: str, items: list):
    rbac.require_role(actor, workspace_id, config.ROLE_ADMIN)
    if not items:
        raise ValueError("A checklist needs at least one item.")
    with db.tx() as cur:
        cur.execute(
            "UPDATE compliance_checklists SET name = ?, doc_type = ?, items_json = ? WHERE id = ? AND workspace_id = ?",
            (name, doc_type, json.dumps(items), checklist_id, workspace_id),
        )
    audit.log_event("compliance.checklist_update", user=actor, workspace_id=workspace_id,
                     resource_type="checklist", resource_id=checklist_id)


def delete_checklist(actor: dict, workspace_id: int, checklist_id: int):
    rbac.require_role(actor, workspace_id, config.ROLE_ADMIN)
    with db.tx() as cur:
        cur.execute(
            "UPDATE compliance_checklists SET is_active = 0 WHERE id = ? AND workspace_id = ?",
            (checklist_id, workspace_id),
        )
    audit.log_event("compliance.checklist_delete", user=actor, workspace_id=workspace_id,
                     resource_type="checklist", resource_id=checklist_id)


def run_check(actor: dict, workspace_id: int, checklist_id: int, document_id: int) -> dict:
    rbac.require_role(actor, workspace_id, config.ROLE_EDITOR)
    checklist = get_checklist(checklist_id)
    if not checklist:
        raise ValueError("Checklist not found.")

    full_text = document_manager.extract_full_text(document_id)
    results = doc_intelligence.run_compliance_check(full_text, checklist["items"])
    flagged_count = sum(1 for r in results if r["status"] in ("missing", "flagged"))

    with db.tx() as cur:
        cur.execute(
            """INSERT INTO compliance_runs
               (checklist_id, document_id, workspace_id, run_by, run_at, results_json, flagged_count)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (checklist_id, document_id, workspace_id, actor["id"], db.now(),
             json.dumps(results), flagged_count),
        )
        run_id = cur.lastrowid

    audit.log_event("compliance.run", user=actor, workspace_id=workspace_id,
                     resource_type="document", resource_id=document_id,
                     details={"checklist": checklist["name"], "flagged_count": flagged_count})

    return get_run(run_id)


def get_run(run_id: int):
    conn = db.get_connection()
    row = conn.execute("SELECT * FROM compliance_runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["results"] = json.loads(d["results_json"])
    return d


def list_runs(workspace_id: int, document_id: int = None, limit: int = 50):
    conn = db.get_connection()
    q = "SELECT * FROM compliance_runs WHERE workspace_id = ?"
    params = [workspace_id]
    if document_id is not None:
        q += " AND document_id = ?"
        params.append(document_id)
    q += " ORDER BY run_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(q, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["results"] = json.loads(d["results_json"])
        out.append(d)
    return out
