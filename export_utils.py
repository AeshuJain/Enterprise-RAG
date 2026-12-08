"""
export_utils.py
Turns a Smart Search answer (with its verified sources) or a compliance
run into a downloadable PDF, CSV, or Markdown file, and records the export
in the `exports` table so it shows up in the Reports tab.
"""
import csv
from datetime import datetime
from typing import List, Optional

from fpdf import FPDF, XPos, YPos

import audit
import config
import database as db

_UNSUPPORTED = ""  # fpdf2's core fonts (Helvetica) are latin-1 only


def _pdf_safe(text: str) -> str:
    """fpdf2's built-in fonts only support latin-1. Rather than crash on a
    smart-quote or emoji from a model response, degrade those characters
    gracefully so the export always succeeds."""
    return (text or "").encode("latin-1", "replace").decode("latin-1")


def _mc(pdf: FPDF, h: float, text: str):
    """multi_cell wrapper that always advances to the next line at the left
    margin. fpdf2's own default (new_x=RIGHT, new_y=TOP) leaves zero
    horizontal space for the following call, which raises FPDFException —
    this wrapper is what every PDF export below uses instead."""
    pdf.multi_cell(0, h, _pdf_safe(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def _record_export(user: dict, workspace_id: int, export_type: str, fmt: str, path, title: str):
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO exports (user_id, workspace_id, export_type, format, file_path, title, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (user["id"], workspace_id, export_type, fmt, str(path), title, db.now()),
        )
    audit.log_event("export.create", user=user, workspace_id=workspace_id,
                     details={"type": export_type, "format": fmt, "title": title})


# ---------------------------------------------------------------------------
# Search answer export
# ---------------------------------------------------------------------------

def export_answer(user: dict, workspace_id: int, question: str, answer: str,
                   sources: List[dict], fmt: str) -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base_name = f"answer_{timestamp}"
    fmt = fmt.lower()

    if fmt == "md":
        path = config.EXPORT_DIR / f"{base_name}.md"
        lines = [f"# Search result", "", f"**Question:** {question}", "", "## Answer", "", answer, "",
                 "## Sources"]
        for s in sources:
            page = f", page {s['page']}" if s.get("page") is not None else ""
            lines.append(f"- {s.get('source_file', 'unknown')}{page}")
        path.write_text("\n".join(lines), encoding="utf-8")

    elif fmt == "csv":
        path = config.EXPORT_DIR / f"{base_name}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["question", "answer", "source_file", "page"])
            if sources:
                for s in sources:
                    writer.writerow([question, answer, s.get("source_file", ""), s.get("page", "")])
            else:
                writer.writerow([question, answer, "", ""])

    elif fmt == "pdf":
        path = config.EXPORT_DIR / f"{base_name}.pdf"
        pdf = FPDF()
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 16)
        _mc(pdf, 10, "Search Result")
        pdf.set_font("Helvetica", "B", 11)
        _mc(pdf, 8, f"Question: {question}")
        pdf.ln(2)
        pdf.set_font("Helvetica", "", 11)
        _mc(pdf, 7, answer)
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 11)
        _mc(pdf, 8, "Sources")
        pdf.set_font("Helvetica", "", 10)
        for s in sources:
            page = f" (page {s['page']})" if s.get("page") is not None else ""
            _mc(pdf, 6, f"- {s.get('source_file', 'unknown')}{page}")
        pdf.output(str(path))

    else:
        raise ValueError(f"Unsupported export format: {fmt}")

    _record_export(user, workspace_id, "search_answer", fmt, path, question[:80])
    return str(path)


# ---------------------------------------------------------------------------
# Compliance run export
# ---------------------------------------------------------------------------

def export_compliance_run(user: dict, workspace_id: int, checklist_name: str, document_name: str,
                           results: List[dict], fmt: str) -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base_name = f"compliance_{timestamp}"
    fmt = fmt.lower()

    if fmt == "md":
        path = config.EXPORT_DIR / f"{base_name}.md"
        lines = [f"# Compliance check: {document_name}", "", f"**Checklist:** {checklist_name}", "",
                 "| Item | Status | Evidence |", "|---|---|---|"]
        for r in results:
            lines.append(f"| {r['label']} | {r['status'].upper()} | {r.get('evidence', '')} |")
        path.write_text("\n".join(lines), encoding="utf-8")

    elif fmt == "csv":
        path = config.EXPORT_DIR / f"{base_name}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["item", "status", "evidence"])
            for r in results:
                writer.writerow([r["label"], r["status"], r.get("evidence", "")])

    elif fmt == "pdf":
        path = config.EXPORT_DIR / f"{base_name}.pdf"
        pdf = FPDF()
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 16)
        _mc(pdf, 10, f"Compliance Check: {document_name}")
        pdf.set_font("Helvetica", "", 11)
        _mc(pdf, 8, f"Checklist: {checklist_name}")
        pdf.ln(3)
        for r in results:
            pdf.set_font("Helvetica", "B", 11)
            _mc(pdf, 7, f"{r['label']} - {r['status'].upper()}")
            pdf.set_font("Helvetica", "", 10)
            if r.get("evidence"):
                _mc(pdf, 6, f"Evidence: {r['evidence']}")
            pdf.ln(2)
        pdf.output(str(path))

    else:
        raise ValueError(f"Unsupported export format: {fmt}")

    _record_export(user, workspace_id, "compliance_run", fmt, path, f"{document_name} — {checklist_name}")
    return str(path)


def list_exports(user: dict, workspace_id: int, limit: int = 50):
    conn = db.get_connection()
    return conn.execute(
        """SELECT * FROM exports WHERE user_id = ? AND workspace_id = ?
           ORDER BY created_at DESC LIMIT ?""",
        (user["id"], workspace_id, limit),
    ).fetchall()


def delete_export(export_id: int, user: dict = None):
    conn = db.get_connection()
    exp = conn.execute("SELECT * FROM exports WHERE id = ?", (export_id,)).fetchone()
    if not exp:
        return
    import os
    from pathlib import Path
    file_path = Path(exp["file_path"])
    if file_path.exists():
        try:
            os.remove(file_path)
        except OSError:
            pass
    with db.tx() as cur:
        cur.execute("DELETE FROM exports WHERE id = ?", (export_id,))
    if user:
        audit.log_event("export.delete", user=user, workspace_id=exp["workspace_id"],
                         details={"export_id": export_id, "title": exp["title"]})


def clear_all_exports(user: dict, workspace_id: int):
    exports = list_exports(user, workspace_id, limit=1000)
    import os
    from pathlib import Path
    for e in exports:
        file_path = Path(e["file_path"])
        if file_path.exists():
            try:
                os.remove(file_path)
            except OSError:
                pass
    with db.tx() as cur:
        cur.execute("DELETE FROM exports WHERE user_id = ? AND workspace_id = ?", (user["id"], workspace_id))
    audit.log_event("export.clear_all", user=user, workspace_id=workspace_id)
