"""
rbac.py
Role-based access control for workspaces (tenants/teams) plus per-document
overrides for restricted material.

Role model (weakest -> strongest): viewer < editor < admin < owner
- viewer: ask questions, take quizzes/flashcards, view study plans
- editor: + upload/version documents, create study plans
- admin:  + manage members & roles, manage all documents, view audit log
- owner:  + rename/archive workspace, transfer ownership

A global `is_super_admin` flag (on the user row) grants access across every
workspace, for platform administration.
"""
import config
import database as db
import audit


class PermissionError_(Exception):
    pass


# ---------------------------------------------------------------------------
# Workspace CRUD
# ---------------------------------------------------------------------------

def create_workspace(name: str, description: str, creator: dict) -> dict:
    conn = db.get_connection()
    if conn.execute("SELECT 1 FROM workspaces WHERE name = ?", (name,)).fetchone():
        raise ValueError("A workspace with that name already exists.")
    with db.tx() as cur:
        cur.execute(
            "INSERT INTO workspaces (name, description, created_by, created_at) VALUES (?, ?, ?, ?)",
            (name, description, creator["id"], db.now()),
        )
        ws_id = cur.lastrowid
        cur.execute(
            "INSERT INTO workspace_members (workspace_id, user_id, role, added_at) VALUES (?, ?, ?, ?)",
            (ws_id, creator["id"], config.ROLE_OWNER, db.now()),
        )
    audit.log_event("workspace.create", user=creator, workspace_id=ws_id,
                     resource_type="workspace", resource_id=ws_id, details={"name": name})
    return get_workspace(ws_id)


def get_workspace(workspace_id: int):
    conn = db.get_connection()
    return conn.execute("SELECT * FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()


def delete_workspace(actor: dict, workspace_id: int):
    require_role(actor, workspace_id, config.ROLE_OWNER)
    ws = get_workspace(workspace_id)
    if not ws:
        raise ValueError("Workspace not found.")

    with db.tx() as cur:
        cur.execute("PRAGMA foreign_keys = OFF")
        cur.execute("DELETE FROM workspace_members WHERE workspace_id = ?", (workspace_id,))
        cur.execute("DELETE FROM document_versions WHERE document_id IN (SELECT id FROM documents WHERE workspace_id = ?)", (workspace_id,))
        cur.execute("DELETE FROM document_summaries WHERE document_id IN (SELECT id FROM documents WHERE workspace_id = ?)", (workspace_id,))
        cur.execute("DELETE FROM document_access WHERE document_id IN (SELECT id FROM documents WHERE workspace_id = ?)", (workspace_id,))
        cur.execute("DELETE FROM documents WHERE workspace_id = ?", (workspace_id,))
        cur.execute("DELETE FROM messages WHERE conversation_id IN (SELECT id FROM conversations WHERE workspace_id = ?)", (workspace_id,))
        cur.execute("DELETE FROM conversations WHERE workspace_id = ?", (workspace_id,))
        cur.execute("DELETE FROM feedback WHERE workspace_id = ?", (workspace_id,))
        cur.execute("DELETE FROM search_queries WHERE workspace_id = ?", (workspace_id,))
        cur.execute("DELETE FROM compliance_runs WHERE workspace_id = ?", (workspace_id,))
        cur.execute("DELETE FROM compliance_checklists WHERE workspace_id = ?", (workspace_id,))
        cur.execute("DELETE FROM exports WHERE workspace_id = ?", (workspace_id,))
        cur.execute("DELETE FROM audit_log WHERE workspace_id = ?", (workspace_id,))
        cur.execute("DELETE FROM workspaces WHERE id = ?", (workspace_id,))
        cur.execute("PRAGMA foreign_keys = ON")

    audit.log_event("workspace.delete", user=actor, details={"workspace_id": workspace_id, "name": ws["name"]})


def list_workspaces_for_user(user: dict):
    conn = db.get_connection()
    if user["is_super_admin"]:
        return conn.execute("SELECT * FROM workspaces WHERE is_active = 1 ORDER BY name").fetchall()
    return conn.execute(
        """SELECT w.* FROM workspaces w
           JOIN workspace_members m ON m.workspace_id = w.id
           WHERE m.user_id = ? AND w.is_active = 1
           ORDER BY w.name""",
        (user["id"],),
    ).fetchall()


def get_role(user: dict, workspace_id: int):
    if user["is_super_admin"]:
        return config.ROLE_OWNER
    conn = db.get_connection()
    row = conn.execute(
        "SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
        (workspace_id, user["id"]),
    ).fetchone()
    return row["role"] if row else None


def require_role(user: dict, workspace_id: int, min_role: str):
    role = get_role(user, workspace_id)
    if role is None or config.ROLE_RANK[role] < config.ROLE_RANK[min_role]:
        audit.log_event("permission.denied", user=user, workspace_id=workspace_id,
                         status="denied", details={"required": min_role, "actual": role})
        raise PermissionError_(f"This action requires the '{min_role}' role or higher.")
    return role


def has_role(user: dict, workspace_id: int, min_role: str) -> bool:
    role = get_role(user, workspace_id)
    return role is not None and config.ROLE_RANK[role] >= config.ROLE_RANK[min_role]


# ---------------------------------------------------------------------------
# Membership management
# ---------------------------------------------------------------------------

def list_members(workspace_id: int):
    conn = db.get_connection()
    return conn.execute(
        """SELECT u.id, u.username, u.full_name, u.email, m.role, m.added_at
           FROM workspace_members m JOIN users u ON u.id = m.user_id
           WHERE m.workspace_id = ? ORDER BY m.role DESC, u.username""",
        (workspace_id,),
    ).fetchall()


def add_member(actor: dict, workspace_id: int, target_user_id: int, role: str):
    require_role(actor, workspace_id, config.ROLE_ADMIN)
    if role not in config.WORKSPACE_ROLES:
        raise ValueError("Invalid role.")
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO workspace_members (workspace_id, user_id, role, added_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(workspace_id, user_id) DO UPDATE SET role = excluded.role""",
            (workspace_id, target_user_id, role, db.now()),
        )
    audit.log_event("workspace.member_add", user=actor, workspace_id=workspace_id,
                     resource_type="user", resource_id=target_user_id, details={"role": role})


def remove_member(actor: dict, workspace_id: int, target_user_id: int):
    require_role(actor, workspace_id, config.ROLE_ADMIN)
    target_role = get_role({"id": target_user_id, "is_super_admin": 0}, workspace_id)
    if target_role == config.ROLE_OWNER:
        raise PermissionError_("Cannot remove the workspace owner. Transfer ownership first.")
    with db.tx() as cur:
        cur.execute(
            "DELETE FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, target_user_id),
        )
    audit.log_event("workspace.member_remove", user=actor, workspace_id=workspace_id,
                     resource_type="user", resource_id=target_user_id)


# ---------------------------------------------------------------------------
# Document-level access overrides (for documents marked "restricted")
# ---------------------------------------------------------------------------

def grant_document_access(actor: dict, document_id: int, target_user_id: int, permission: str = "view"):
    with db.tx() as cur:
        cur.execute(
            """INSERT INTO document_access (document_id, user_id, permission, granted_by, granted_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(document_id, user_id) DO UPDATE SET permission = excluded.permission""",
            (document_id, target_user_id, permission, actor["id"], db.now()),
        )
    audit.log_event("document.access_grant", user=actor, resource_type="document",
                     resource_id=document_id, details={"target_user_id": target_user_id, "permission": permission})


def revoke_document_access(actor: dict, document_id: int, target_user_id: int):
    with db.tx() as cur:
        cur.execute(
            "DELETE FROM document_access WHERE document_id = ? AND user_id = ?",
            (document_id, target_user_id),
        )
    audit.log_event("document.access_revoke", user=actor, resource_type="document",
                     resource_id=document_id, details={"target_user_id": target_user_id})


def list_document_access(document_id: int):
    conn = db.get_connection()
    return conn.execute(
        """SELECT u.id, u.username, u.full_name, da.permission, da.granted_at
           FROM document_access da JOIN users u ON u.id = da.user_id
           WHERE da.document_id = ?""",
        (document_id,),
    ).fetchall()


def can_view_document(user: dict, document_row) -> bool:
    """Workspace admins/owners and super admins can always see everything.
    Editors/viewers can see non-restricted docs; restricted docs require an
    explicit grant in document_access."""
    if user["is_super_admin"]:
        return True
    role = get_role(user, document_row["workspace_id"])
    if role is None:
        return False
    if config.ROLE_RANK[role] >= config.ROLE_RANK[config.ROLE_ADMIN]:
        return True
    if not document_row["is_restricted"]:
        return True
    conn = db.get_connection()
    grant = conn.execute(
        "SELECT 1 FROM document_access WHERE document_id = ? AND user_id = ?",
        (document_row["id"], user["id"]),
    ).fetchone()
    return grant is not None
