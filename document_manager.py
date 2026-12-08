"""
document_manager.py
Document lifecycle for the enterprise workspace: encrypted upload, version
history, soft delete, sensitivity labeling, and RBAC-filtered listing.
Ties together security.py (encryption), document_processor.py (parsing),
vector_store.py (retrieval index) and rbac.py (access control).
"""
import tempfile
from pathlib import Path
from typing import List, Optional

import audit
import config
import database as db
import doc_intelligence
import rbac
import security
import vector_store
from document_processor import DocumentProcessor, validate_file


class DocumentError(Exception):
    pass


def _storage_path(workspace_id: int, document_id: int, version: int, filename: str) -> Path:
    d = config.ENCRYPTED_DOCS_DIR / f"ws_{workspace_id}"
    d.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name
    return d / f"doc{document_id}_v{version}_{safe_name}.enc"


def upload_document(actor: dict, workspace_id: int, filename: str, raw_bytes: bytes,
                     sensitivity: str = "Internal", is_restricted: bool = False,
                     tags: str = "") -> dict:
    rbac.require_role(actor, workspace_id, config.ROLE_EDITOR)

    ext = Path(filename).suffix.lower()
    if ext not in config.SUPPORTED_FORMATS:
        raise DocumentError(f"Unsupported format '{ext}'. Supported: {', '.join(config.SUPPORTED_FORMATS)}")
    size_mb = len(raw_bytes) / (1024 * 1024)
    if size_mb > config.MAX_UPLOAD_MB:
        raise DocumentError(f"File is {size_mb:.1f} MB, which exceeds the {config.MAX_UPLOAD_MB} MB limit.")
    if sensitivity not in config.SENSITIVITY_LEVELS:
        sensitivity = "Internal"

    conn = db.get_connection()
    existing = conn.execute(
        "SELECT * FROM documents WHERE workspace_id = ? AND original_name = ? AND is_deleted = 0",
        (workspace_id, filename),
    ).fetchone()

    if existing:
        document_id = existing["id"]
        version_number = existing["current_version"] + 1
    else:
        with db.tx() as cur:
            cur.execute(
                """INSERT INTO documents (workspace_id, original_name, file_type, sensitivity,
                                           is_restricted, tags, current_version, uploaded_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                (workspace_id, filename, ext, sensitivity, int(is_restricted), tags, actor["id"], db.now()),
            )
            document_id = cur.lastrowid
        version_number = 1

    # Encrypt at rest.
    file_hash = security.sha256_hex(raw_bytes)
    encrypted = security.encrypt_bytes(raw_bytes)
    path = _storage_path(workspace_id, document_id, version_number, filename)
    path.write_bytes(encrypted)

    # Parse + chunk from a transient decrypted temp file (never written unencrypted permanently).
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        tmp.write(raw_bytes)
        tmp_path = tmp.name
    try:
        if not validate_file(tmp_path):
            raise DocumentError("File failed validation.")
        processor = DocumentProcessor()
        pages = processor.load_document(tmp_path, metadata={
            "source_file": filename,
            "workspace_id": workspace_id,
        })
        chunks = processor.split_documents(pages)
        full_text = "\n\n".join(p.page_content for p in pages)
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    # Replace any prior version's vectors so retrieval always reflects the latest content.
    vector_store.delete_document_chunks(workspace_id, document_id)
    chunk_count = vector_store.add_chunks(workspace_id, document_id, version_number, chunks)

    # Generate & cache AI insights (executive summary, takeaways, action items,
    # suggested questions) so they're instantly available in the Document Library
    # instead of being recomputed on every view.
    try:
        insights = doc_intelligence.generate_insights(full_text)
        doc_intelligence.save_insights(document_id, version_number, insights)
    except Exception:
        pass  # non-fatal — the doc is still uploaded/searchable even if the local LLM is offline right now

    with db.tx() as cur:
        cur.execute(
            """INSERT INTO document_versions
               (document_id, version_number, storage_path, file_hash, size_bytes,
                chunk_count, uploaded_by, uploaded_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (document_id, version_number, str(path), file_hash, len(raw_bytes),
             chunk_count, actor["id"], db.now()),
        )
        cur.execute(
            "UPDATE documents SET current_version = ?, sensitivity = ?, is_restricted = ?, tags = ? WHERE id = ?",
            (version_number, sensitivity, int(is_restricted), tags, document_id),
        )

    audit.log_event(
        "document.upload" if version_number == 1 else "document.new_version",
        user=actor, workspace_id=workspace_id, resource_type="document", resource_id=document_id,
        details={"filename": filename, "version": version_number, "chunks": chunk_count, "sha256": file_hash},
    )
    return get_document(document_id)


def get_document(document_id: int):
    conn = db.get_connection()
    return conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()


def list_versions(document_id: int):
    conn = db.get_connection()
    return conn.execute(
        "SELECT * FROM document_versions WHERE document_id = ? ORDER BY version_number DESC",
        (document_id,),
    ).fetchall()


def list_visible_documents(actor: dict, workspace_id: int):
    """Returns only the documents this user is permitted to see, per RBAC."""
    conn = db.get_connection()
    rows = conn.execute(
        "SELECT * FROM documents WHERE workspace_id = ? AND is_deleted = 0 ORDER BY created_at DESC",
        (workspace_id,),
    ).fetchall()
    return [r for r in rows if rbac.can_view_document(actor, r)]


def allowed_document_ids(actor: dict, workspace_id: int) -> Optional[List[int]]:
    """None => no extra restriction beyond the workspace-level Chroma collection
    (admins/owners see every doc). Otherwise, an explicit id whitelist."""
    role = rbac.get_role(actor, workspace_id)
    if actor["is_super_admin"] or (role and config.ROLE_RANK[role] >= config.ROLE_RANK[config.ROLE_ADMIN]):
        return None
    return [d["id"] for d in list_visible_documents(actor, workspace_id)]


def soft_delete_document(actor: dict, workspace_id: int, document_id: int):
    rbac.require_role(actor, workspace_id, config.ROLE_ADMIN)
    with db.tx() as cur:
        cur.execute(
            "UPDATE documents SET is_deleted = 1, deleted_at = ?, deleted_by = ? WHERE id = ? AND workspace_id = ?",
            (db.now(), actor["id"], document_id, workspace_id),
        )
    vector_store.delete_document_chunks(workspace_id, document_id)
    audit.log_event("document.delete", user=actor, workspace_id=workspace_id,
                     resource_type="document", resource_id=document_id)


def update_sensitivity(actor: dict, workspace_id: int, document_id: int,
                        sensitivity: str, is_restricted: bool, tags: str):
    rbac.require_role(actor, workspace_id, config.ROLE_ADMIN)
    with db.tx() as cur:
        cur.execute(
            "UPDATE documents SET sensitivity = ?, is_restricted = ?, tags = ? WHERE id = ?",
            (sensitivity, int(is_restricted), tags, document_id),
        )
    audit.log_event("document.metadata_update", user=actor, workspace_id=workspace_id,
                     resource_type="document", resource_id=document_id,
                     details={"sensitivity": sensitivity, "is_restricted": is_restricted})


def extract_full_text(document_id: int, version_number: Optional[int] = None) -> str:
    """Decrypts a version in memory and parses it back to plain text —
    used by compliance checks and insight regeneration, never persisted."""
    raw_bytes = read_decrypted(document_id, version_number)
    doc = get_document(document_id)
    ext = doc["file_type"]
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        tmp.write(raw_bytes)
        tmp_path = tmp.name
    try:
        processor = DocumentProcessor()
        pages = processor.load_document(tmp_path, metadata={"source_file": doc["original_name"]})
        return "\n\n".join(p.page_content for p in pages)
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def read_decrypted(document_id: int, version_number: Optional[int] = None) -> bytes:
    """Decrypts a stored version in memory only — used for download/preview."""
    conn = db.get_connection()
    if version_number is None:
        row = conn.execute(
            """SELECT dv.* FROM document_versions dv
               JOIN documents d ON d.id = dv.document_id
               WHERE dv.document_id = ? AND dv.version_number = d.current_version""",
            (document_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM document_versions WHERE document_id = ? AND version_number = ?",
            (document_id, version_number),
        ).fetchone()
    if not row:
        raise DocumentError("Version not found.")
    encrypted = Path(row["storage_path"]).read_bytes()
    return security.decrypt_bytes(encrypted)
