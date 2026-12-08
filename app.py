"""
Enterprise RAG — Document Intelligence & Smart Search
Main Streamlit application: authentication, workspace-scoped RBAC,
encrypted document management, conversational RAG search with citations,
comparative search, compliance checks, exports, and analytics.
"""
import sys

# Override system sqlite3 on Linux (Streamlit Cloud) for ChromaDB compatibility
if sys.platform != "win32":
    __import__("pysqlite3")
    sys.modules["sqlite3"] = sys.modules.pop("pysqlite3")

import json
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import analytics
import audit
import auth
import citation_viewer
import compliance
import config
import conversation
import database as db
import doc_intelligence
import document_manager
import export_utils
import feedback
import llm_service
import rag_service
import rbac
import ui_styles

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------
db.init_db()

st.set_page_config(page_title=config.APP_TITLE, page_icon="🗂️", layout=config.APP_LAYOUT,
                    initial_sidebar_state="expanded")
st.markdown(ui_styles.CSS, unsafe_allow_html=True)

for key, default in [("user", None), ("workspace_id", None), ("last_activity", datetime.utcnow()),
                      ("conversation_id", None), ("search_mode", "search"), ("prefill_question", ""),
                      ("active_citation", None)]:
    if key not in st.session_state:
        st.session_state[key] = default


def _touch_session():
    st.session_state.last_activity = datetime.utcnow()


def _session_expired() -> bool:
    idle = datetime.utcnow() - st.session_state.last_activity
    return idle > timedelta(minutes=config.SESSION_IDLE_TIMEOUT_MIN)


def logout(reason: str = "logout"):
    if st.session_state.user:
        audit.log_event("logout", user=st.session_state.user, details={"reason": reason})
    st.session_state.user = None
    st.session_state.workspace_id = None
    st.session_state.conversation_id = None


# ---------------------------------------------------------------------------
# Auth screens
# ---------------------------------------------------------------------------

def render_auth_gate():
    # NOTE: a raw HTML div can't be opened in one st.markdown() call and
    # closed in another to wrap native Streamlit widgets (tabs/forms) in
    # between — each st.markdown() call renders as its own separate DOM
    # sibling, so the widgets never actually end up nested inside the div.
    # Using st.container(border=True) instead is a true Streamlit layout
    # primitive, so nesting is guaranteed to work correctly.
    tagline = (f"{config.APP_TAGLINE} — secure, workspace-scoped search across your team's "
               f"contracts, invoices, and internal documents.")
    st.markdown(ui_styles.login_hero("🗂️", config.APP_TITLE, tagline), unsafe_allow_html=True)

    with st.container(border=True, key="login_card"):
        first_run = not auth.any_users_exist()
        if first_run:
            st.info("No accounts exist yet. Create the first account — it will be the **platform administrator**.")
            tab_labels = ["Create Admin Account"]
        else:
            tab_labels = ["Sign In", "Create Account"]

        tabs = st.tabs(tab_labels)

        if first_run:
            with tabs[0]:
                _render_register_form(is_super_admin=True)
        else:
            with tabs[0]:
                _render_login_form()
            with tabs[1]:
                _render_register_form(is_super_admin=False)


def _render_login_form():
    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign In", use_container_width=True)
    if submitted:
        try:
            user = auth.login(username.strip(), password)
            st.session_state.user = user
            _touch_session()
            memberships = rbac.list_workspaces_for_user(user)
            if memberships:
                st.session_state.workspace_id = memberships[0]["id"]
            st.success(f"Welcome back, {user['full_name']}.")
            st.rerun()
        except auth.AuthError as e:
            st.error(str(e))


def _render_register_form(is_super_admin: bool):
    with st.form("register_form"):
        full_name = st.text_input("Full name")
        username = st.text_input("Username")
        email = st.text_input("Email")
        password = st.text_input("Password", type="password",
                                  help=f"At least {config.PASSWORD_MIN_LENGTH} characters, with upper/lower case and a digit.")
        confirm = st.text_input("Confirm password", type="password")
        submitted = st.form_submit_button(
            "Create Admin Account" if is_super_admin else "Create Account", use_container_width=True
        )
    if submitted:
        if password != confirm:
            st.error("Passwords do not match.")
            return
        try:
            user = auth.register_user(username.strip(), email.strip(), full_name.strip(),
                                       password, is_super_admin=is_super_admin)
            st.success("Account created. You can sign in now.")
            if is_super_admin:
                logged = auth.login(username.strip(), password)
                st.session_state.user = logged
                _touch_session()
                st.rerun()
        except auth.AuthError as e:
            st.error(str(e))


# ---------------------------------------------------------------------------
# Sidebar — identity, workspace switcher, workspace creation, account tools
# ---------------------------------------------------------------------------

def render_sidebar(user: dict):
    with st.sidebar:
        st.markdown(f"### 👤 {user['full_name']}")
        st.caption(f"@{user['username']} · {user['email']}")
        if user["is_super_admin"]:
            st.markdown('<span class="badge badge-owner">PLATFORM ADMIN</span>', unsafe_allow_html=True)

        st.divider()

        memberships = rbac.list_workspaces_for_user(user)
        if not memberships:
            st.warning("You're not a member of any workspace yet.")
        else:
            names = [w["name"] for w in memberships]
            ids = [w["id"] for w in memberships]
            current_idx = 0
            if st.session_state.workspace_id in ids:
                current_idx = ids.index(st.session_state.workspace_id)
            choice = st.selectbox("Workspace", names, index=current_idx, key="workspace_select")
            new_ws_id = ids[names.index(choice)]
            if new_ws_id != st.session_state.workspace_id:
                st.session_state.workspace_id = new_ws_id
                st.session_state.conversation_id = None  # don't carry chat context across workspaces
            role = rbac.get_role(user, st.session_state.workspace_id)
            st.markdown(f"Your role: {ui_styles.role_badge(role)}", unsafe_allow_html=True)

        with st.expander("➕ Create workspace"):
            with st.form("create_ws_form"):
                ws_name = st.text_input("Workspace name", placeholder="e.g. Legal & Contracts")
                ws_desc = st.text_area("Description", height=68)
                if st.form_submit_button("Create"):
                    try:
                        ws = rbac.create_workspace(ws_name.strip(), ws_desc.strip(), user)
                        compliance.seed_default_checklists(user, ws["id"])
                        st.session_state.workspace_id = ws["id"]
                        st.success(f"Workspace '{ws['name']}' created with default compliance checklists.")
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))

        st.divider()

        if llm_service.is_ollama_running():
            st.success(f"🟢 Local model online ({config.OLLAMA_MODEL})")
        else:
            st.error("🔴 Ollama not reachable")
            st.caption(f"Start it with `ollama serve`, and ensure `{config.OLLAMA_MODEL}` is pulled.")

        with st.expander("🔑 Change password"):
            with st.form("change_pw_form"):
                old_pw = st.text_input("Current password", type="password")
                new_pw = st.text_input("New password", type="password")
                confirm_pw = st.text_input("Confirm new password", type="password")
                if st.form_submit_button("Update password"):
                    if new_pw != confirm_pw:
                        st.error("New passwords do not match.")
                    else:
                        try:
                            auth.change_password(user["id"], old_pw, new_pw)
                            st.success("Password updated.")
                        except auth.AuthError as e:
                            st.error(str(e))

        with st.expander("🗑️ Delete account"):
            st.warning("⚠️ **Warning**: Deleting your account is permanent. All your data and workspace access will be removed.")
            with st.form("delete_account_form"):
                confirm_username = st.text_input("Type your username to confirm", placeholder=user["username"])
                del_password = st.text_input("Enter your password", type="password")
                if st.form_submit_button("Permanently Delete Account"):
                    if confirm_username.strip() != user["username"]:
                        st.error("Username confirmation does not match.")
                    else:
                        try:
                            auth.delete_user_account(user["id"], password=del_password, is_admin_action=False)
                            logout(reason="account_deleted")
                            st.success("Your account has been deleted.")
                            st.rerun()
                        except auth.AuthError as e:
                            st.error(str(e))

        st.divider()
        if st.button("Log out", use_container_width=True):
            logout()
            st.rerun()

    return st.session_state.workspace_id


# ---------------------------------------------------------------------------
# Tab: Smart Search (conversational RAG, comparative search, citations, feedback)
# ---------------------------------------------------------------------------

def _render_sources(result_key: str, sources: list):
    if not sources:
        return
    st.markdown("**Sources**")
    cols = st.columns(min(len(sources), 4) or 1)
    for i, s in enumerate(sources):
        with cols[i % len(cols)]:
            page_label = f" · p.{s['page'] + 1}" if s.get("page") is not None else ""
            label = f"📄 {s.get('source_file', 'unknown')}{page_label}"
            if st.button(label, key=f"cite_{result_key}_{i}", use_container_width=True):
                st.session_state.active_citation = s
                st.rerun()


def _render_citation_panel():
    cite = st.session_state.get("active_citation")
    if not cite:
        return
    with st.container(border=True):
        top = st.columns([6, 1])
        top[0].markdown(f"#### 🔎 Source: {cite.get('source_file', 'unknown')}")
        if top[1].button("✕ Close", key="close_citation"):
            st.session_state.active_citation = None
            st.rerun()

        view = citation_viewer.get_citation_view(cite["document_id"], cite.get("page"), cite.get("snippet", ""))
        c1, c2 = st.columns([3, 2])
        with c1:
            if view.page_image_png:
                st.image(view.page_image_png, caption=f"Page {view.page_number}", use_container_width=True)
            else:
                st.info("This file type doesn't have a page view — showing the matched text instead.")
        with c2:
            if view.page_number:
                st.caption(f"Page {view.page_number}")
            st.markdown(f'<div class="card">…{view.snippet}…</div>', unsafe_allow_html=True)


def _render_feedback_row(message_id: int, user, workspace_id: int):
    existing = feedback.get_feedback_for_message(message_id)
    if existing:
        st.caption(f"You rated this: {'👍' if existing[0]['rating'] == 'up' else '👎'}")
        return
    c1, c2, c3 = st.columns([1, 1, 6])
    if c1.button("👍", key=f"fb_up_{message_id}"):
        feedback.record_feedback(message_id, user, workspace_id, "up")
        st.rerun()
    if c2.button("👎", key=f"fb_down_{message_id}"):
        st.session_state[f"show_reason_{message_id}"] = True
    if st.session_state.get(f"show_reason_{message_id}"):
        reason = c3.selectbox("What went wrong?", feedback.REASON_TAGS, key=f"reason_{message_id}",
                               label_visibility="collapsed")
        if c3.button("Submit feedback", key=f"submit_fb_{message_id}"):
            feedback.record_feedback(message_id, user, workspace_id, "down", reason)
            st.session_state[f"show_reason_{message_id}"] = False
            st.rerun()


def _handle_search(user, workspace_id, question: str):
    if not st.session_state.conversation_id:
        conv = conversation.start_conversation(user, workspace_id)
        st.session_state.conversation_id = conv["id"]
        conversation.set_title_from_first_message(conv["id"], question)
    conv_id = st.session_state.conversation_id
    conversation.add_message(conv_id, "user", question)
    with st.spinner("Searching your documents and generating an answer..."):
        try:
            result = rag_service.answer_question(user, workspace_id, question, conversation_id=conv_id)
            conversation.add_message(conv_id, "assistant", result["answer"], sources=result["sources"])
        except llm_service.OllamaUnavailable as e:
            st.error(str(e))


def render_smart_search_tab(user, workspace_id):
    st.subheader("🔍 Smart Search")
    docs = document_manager.list_visible_documents(user, workspace_id)
    if not docs:
        st.info("No documents available to you yet in this workspace. Upload some in **Document Library**.")
        return

    mode = st.radio("Mode", ["💬 Ask a question", "🔀 Compare documents"], horizontal=True,
                     label_visibility="collapsed")

    if mode == "🔀 Compare documents":
        render_compare_mode(user, workspace_id, docs)
        return

    top = st.columns([3, 1])
    with top[1]:
        if st.button("🧹 New search (clear memory)", use_container_width=True):
            st.session_state.conversation_id = None
            st.session_state.active_citation = None
            st.rerun()
    with top[0]:
        focus_names = ["— none —"] + [d["original_name"] for d in docs]
        focus_choice = st.selectbox("Suggested questions from:", focus_names, label_visibility="collapsed")

    if focus_choice != "— none —":
        focus_doc = next(d for d in docs if d["original_name"] == focus_choice)
        insights = doc_intelligence.get_insights(focus_doc["id"])
        if insights and insights["suggested_questions"]:
            st.caption("Suggested questions:")
            chip_cols = st.columns(min(len(insights["suggested_questions"]), 3) or 1)
            for i, q in enumerate(insights["suggested_questions"][:6]):
                if chip_cols[i % len(chip_cols)].button(q, key=f"chip_{focus_doc['id']}_{i}"):
                    _handle_search(user, workspace_id, q)
                    st.rerun()

    # --- conversation history ---
    if st.session_state.conversation_id:
        messages = conversation.get_messages(st.session_state.conversation_id)
        for m in messages:
            with st.chat_message("user" if m["role"] == "user" else "assistant"):
                if m["role"] == "assistant" and m["content"].startswith("I couldn't find"):
                    st.warning(m["content"])
                else:
                    st.write(m["content"])
                if m["role"] == "assistant":
                    _render_sources(str(m["id"]), m["sources"])
                    _render_feedback_row(m["id"], user, workspace_id)
                    exp_cols = st.columns([1, 1, 4])
                    if exp_cols[0].button("⬇️ PDF", key=f"exp_pdf_{m['id']}"):
                        prev_user_msg = next((x["content"] for x in reversed(messages)
                                               if x["role"] == "user" and x["id"] < m["id"]), "")
                        path = export_utils.export_answer(user, workspace_id, prev_user_msg, m["content"],
                                                            m["sources"], "pdf")
                        with open(path, "rb") as f:
                            st.download_button("Save PDF", f, file_name=Path(path).name, key=f"dl_pdf_{m['id']}")
                    if exp_cols[1].button("⬇️ MD", key=f"exp_md_{m['id']}"):
                        prev_user_msg = next((x["content"] for x in reversed(messages)
                                               if x["role"] == "user" and x["id"] < m["id"]), "")
                        path = export_utils.export_answer(user, workspace_id, prev_user_msg, m["content"],
                                                            m["sources"], "md")
                        with open(path, "rb") as f:
                            st.download_button("Save Markdown", f, file_name=Path(path).name, key=f"dl_md_{m['id']}")

    _render_citation_panel()

    question = st.chat_input("Ask about your documents… e.g. 'What's the notice period in the vendor contract?'")
    if question:
        _handle_search(user, workspace_id, question)
        st.rerun()


def render_compare_mode(user, workspace_id, docs):
    st.caption("Query differences or agreements across two or more documents you have access to.")
    names = [d["original_name"] for d in docs]
    picked = st.multiselect("Documents to compare (pick 2-4)", names, max_selections=4)
    question = st.text_area("Question", placeholder="e.g. Compare the indemnification clauses in these documents.")
    if st.button("Compare", type="primary"):
        if len(picked) < 2:
            st.warning("Pick at least two documents.")
        elif not question.strip():
            st.warning("Enter a question to compare on.")
        else:
            doc_ids = [d["id"] for d in docs if d["original_name"] in picked]
            with st.spinner("Comparing documents..."):
                try:
                    result = rag_service.compare_documents(user, workspace_id, doc_ids, question.strip())
                    st.session_state["_last_compare"] = {"question": question.strip(), **result}
                except llm_service.OllamaUnavailable as e:
                    st.error(str(e))

    last = st.session_state.get("_last_compare")
    if last:
        st.markdown(f'<div class="card">{last["answer"]}</div>', unsafe_allow_html=True)
        _render_sources("compare", last["sources"])
        _render_citation_panel()
        exp_cols = st.columns([1, 1, 4])
        if exp_cols[0].button("⬇️ Export PDF", key="exp_compare_pdf"):
            path = export_utils.export_answer(user, workspace_id, last["question"], last["answer"],
                                               last["sources"], "pdf")
            with open(path, "rb") as f:
                st.download_button("Save PDF", f, file_name=Path(path).name, key="dl_compare_pdf")
        if exp_cols[1].button("⬇️ Export CSV", key="exp_compare_csv"):
            path = export_utils.export_answer(user, workspace_id, last["question"], last["answer"],
                                               last["sources"], "csv")
            with open(path, "rb") as f:
                st.download_button("Save CSV", f, file_name=Path(path).name, key="dl_compare_csv")


# ---------------------------------------------------------------------------
# Tab: Document Library (upload, auto insights, versions, ACL, delete)
# ---------------------------------------------------------------------------

def render_document_library_tab(user, workspace_id):
    st.subheader("📁 Document library")
    can_upload = rbac.has_role(user, workspace_id, config.ROLE_EDITOR)
    can_manage = rbac.has_role(user, workspace_id, config.ROLE_ADMIN)

    if can_upload:
        with st.expander("⬆️ Upload a document", expanded=False):
            with st.form("upload_form", clear_on_submit=True):
                uploaded = st.file_uploader("File (.pdf, .docx, .txt)", type=["pdf", "docx", "txt"])
                col1, col2 = st.columns(2)
                with col1:
                    sensitivity = st.selectbox("Sensitivity", config.SENSITIVITY_LEVELS, index=1)
                with col2:
                    restricted = st.checkbox("Restrict to specific people (in addition to admins)")
                tags = st.text_input("Tags (comma-separated)", placeholder="contract, vendor, 2026")
                submit = st.form_submit_button("Upload, index & summarize")
            if submit:
                if not uploaded:
                    st.warning("Choose a file first.")
                else:
                    try:
                        raw = uploaded.getvalue()
                        with st.spinner("Encrypting, parsing, indexing, and generating an executive summary…"):
                            doc = document_manager.upload_document(
                                user, workspace_id, uploaded.name, raw,
                                sensitivity=sensitivity, is_restricted=restricted, tags=tags.strip(),
                            )
                        st.success(f"'{doc['original_name']}' uploaded as version {doc['current_version']}.")
                        st.rerun()
                    except document_manager.DocumentError as e:
                        st.error(str(e))
    else:
        st.caption("You have view-only access. Ask a workspace admin/editor to upload material.")

    docs = document_manager.list_visible_documents(user, workspace_id)
    if not docs:
        st.info("No documents yet.")
        return

    st.markdown(f"##### {len(docs)} document(s)")
    for d in docs:
        with st.container():
            st.markdown(
                f'<div class="card"><b>{d["original_name"]}</b> &nbsp;'
                f'{ui_styles.sensitivity_badge(d["sensitivity"])}'
                f'{" 🔒 restricted" if d["is_restricted"] else ""}<br>'
                f'Type: {d["file_type"]} · Current version: v{d["current_version"]} · '
                f'Uploaded {d["created_at"][:10]}'
                + (f"<br>Tags: {d['tags']}" if d["tags"] else "")
                + "</div>",
                unsafe_allow_html=True,
            )

            insights = doc_intelligence.get_insights(d["id"])
            if insights and insights["executive_summary"]:
                with st.expander("🧠 AI insights (executive summary, takeaways, action items)"):
                    st.markdown(f"**Executive summary**  \n{insights['executive_summary']}")
                    if insights["key_takeaways"]:
                        st.markdown("**Key takeaways**")
                        for t in insights["key_takeaways"]:
                            st.markdown(f"- {t}")
                    if insights["action_items"]:
                        st.markdown("**Action items**")
                        for a in insights["action_items"]:
                            st.markdown(f"- ⚠️ {a}")
                    st.caption(f"Generated {insights['generated_at'][:16].replace('T', ' ')}")

            cols = st.columns([1, 1, 1, 1])
            with cols[0]:
                with st.popover("Versions"):
                    for v in document_manager.list_versions(d["id"]):
                        st.write(f"v{v['version_number']} · {v['size_bytes']//1024} KB · "
                                 f"{v['chunk_count']} chunks · {v['uploaded_at'][:16].replace('T',' ')}")
                        st.caption(f"SHA-256: {v['file_hash'][:16]}…")
            with cols[1]:
                if st.button("⬇️ Download current", key=f"dl_{d['id']}"):
                    data = document_manager.read_decrypted(d["id"])
                    st.download_button("Save file", data, file_name=d["original_name"], key=f"dlbtn_{d['id']}")
                    audit.log_event("document.download", user=user, workspace_id=workspace_id,
                                     resource_type="document", resource_id=d["id"])
            with cols[2]:
                if can_manage:
                    with st.popover("Access & sensitivity"):
                        new_sens = st.selectbox("Sensitivity", config.SENSITIVITY_LEVELS,
                                                 index=config.SENSITIVITY_LEVELS.index(d["sensitivity"]),
                                                 key=f"sens_{d['id']}")
                        new_restricted = st.checkbox("Restricted", value=bool(d["is_restricted"]), key=f"restr_{d['id']}")
                        new_tags = st.text_input("Tags", value=d["tags"] or "", key=f"tags_{d['id']}")
                        if st.button("Save", key=f"savemeta_{d['id']}"):
                            document_manager.update_sensitivity(user, workspace_id, d["id"],
                                                                  new_sens, new_restricted, new_tags)
                            st.success("Updated.")
                            st.rerun()

                        if new_restricted or d["is_restricted"]:
                            st.markdown("**Shared with:**")
                            grants = rbac.list_document_access(d["id"])
                            for g in grants:
                                gc1, gc2 = st.columns([3, 1])
                                gc1.write(f"{g['full_name']} (@{g['username']})")
                                if gc2.button("Revoke", key=f"revoke_{d['id']}_{g['id']}"):
                                    rbac.revoke_document_access(user, d["id"], g["id"])
                                    st.rerun()
                            members = rbac.list_members(workspace_id)
                            member_names = [f"{m['full_name']} (@{m['username']})" for m in members]
                            pick = st.selectbox("Grant access to", ["—"] + member_names, key=f"grantpick_{d['id']}")
                            if st.button("Grant view access", key=f"grant_{d['id']}") and pick != "—":
                                target = members[member_names.index(pick)]
                                rbac.grant_document_access(user, d["id"], target["id"])
                                st.rerun()
            with cols[3]:
                if can_manage:
                    if st.button("🗑️ Delete", key=f"del_{d['id']}"):
                        document_manager.soft_delete_document(user, workspace_id, d["id"])
                        st.success("Document deleted (removed from search index).")
                        st.rerun()


# ---------------------------------------------------------------------------
# Tab: Compliance Check
# ---------------------------------------------------------------------------

def render_compliance_tab(user, workspace_id):
    st.subheader("✅ Compliance check")
    can_manage_checklists = rbac.has_role(user, workspace_id, config.ROLE_ADMIN)
    can_run = rbac.has_role(user, workspace_id, config.ROLE_EDITOR)

    sub = st.tabs(["▶️ Run a check", "🧾 Checklists" + (" (admin)" if can_manage_checklists else "")])

    with sub[0]:
        if not can_run:
            st.caption("You have view-only access. Ask an editor/admin to run a compliance check.")
        docs = document_manager.list_visible_documents(user, workspace_id)
        checklists = compliance.list_checklists(workspace_id)
        if not docs:
            st.info("Upload a document first.")
        elif not checklists:
            st.info("No checklists yet — an admin can create one in the Checklists tab.")
        else:
            doc_names = [d["original_name"] for d in docs]
            checklist_names = [f"{c['name']}" for c in checklists]
            col1, col2 = st.columns(2)
            with col1:
                doc_pick = st.selectbox("Document", doc_names)
            with col2:
                checklist_pick = st.selectbox("Checklist", checklist_names)
            if can_run and st.button("Run compliance check", type="primary"):
                doc_row = docs[doc_names.index(doc_pick)]
                checklist_row = checklists[checklist_names.index(checklist_pick)]
                with st.spinner("Scanning document against checklist…"):
                    try:
                        run = compliance.run_check(user, workspace_id, checklist_row["id"], doc_row["id"])
                        st.session_state["_last_compliance_run"] = {
                            "run": run, "doc_name": doc_row["original_name"], "checklist_name": checklist_row["name"]
                        }
                    except llm_service.OllamaUnavailable as e:
                        st.error(str(e))

        last = st.session_state.get("_last_compliance_run")
        if last:
            run = last["run"]
            flagged = run["flagged_count"]
            if flagged == 0:
                st.success(f"All {len(run['results'])} checklist items look present. ✅")
            else:
                st.warning(f"{flagged} of {len(run['results'])} checklist item(s) need attention.")
            for r in run["results"]:
                st.markdown(
                    f'<div class="card">{ui_styles.compliance_badge(r["status"])} <b>{r["label"]}</b><br>'
                    f'<span class="card-muted">{r.get("evidence") or "No evidence found."}</span></div>',
                    unsafe_allow_html=True,
                )
            exp_cols = st.columns([1, 1, 1, 3])
            for fmt, col in zip(["pdf", "csv", "md"], exp_cols):
                if col.button(f"⬇️ {fmt.upper()}", key=f"exp_comp_{fmt}"):
                    path = export_utils.export_compliance_run(
                        user, workspace_id, last["checklist_name"], last["doc_name"], run["results"], fmt
                    )
                    with open(path, "rb") as f:
                        st.download_button(f"Save {fmt.upper()}", f, file_name=Path(path).name,
                                            key=f"dlcomp_{fmt}")

        st.markdown("##### Recent runs")
        for r in compliance.list_runs(workspace_id, limit=10):
            doc_row = document_manager.get_document(r["document_id"])
            doc_name = doc_row["original_name"] if doc_row else "deleted document"
            st.markdown(
                f'<div class="card">📋 <b>{doc_name}</b> · {r["flagged_count"]} flagged · '
                f'{r["run_at"][:16].replace("T"," ")}</div>',
                unsafe_allow_html=True,
            )

    with sub[1]:
        if not can_manage_checklists:
            st.info("Only workspace admins/owners can manage checklists.")
        else:
            with st.expander("➕ New checklist"):
                with st.form("new_checklist_form"):
                    name = st.text_input("Checklist name", placeholder="e.g. NDA review checklist")
                    doc_type = st.text_input("Applies to (doc type, free text)", placeholder="Contract")
                    items_raw = st.text_area(
                        "Checklist items — one per line, optionally 'Label: description'",
                        placeholder="Indemnification clause: Defines who bears liability\nTermination clause",
                        height=140,
                    )
                    if st.form_submit_button("Create checklist"):
                        items = []
                        for line in items_raw.splitlines():
                            line = line.strip()
                            if not line:
                                continue
                            if ":" in line:
                                label, desc = line.split(":", 1)
                                items.append({"label": label.strip(), "description": desc.strip()})
                            else:
                                items.append({"label": line, "description": ""})
                        try:
                            compliance.create_checklist(user, workspace_id, name.strip(), doc_type.strip(), items)
                            st.success("Checklist created.")
                            st.rerun()
                        except ValueError as e:
                            st.error(str(e))

            for c in compliance.list_checklists(workspace_id):
                with st.expander(f"🧾 {c['name']} ({len(c['items'])} items)"):
                    for it in c["items"]:
                        st.markdown(f"- **{it['label']}** — {it.get('description', '')}")
                    if st.button("Delete checklist", key=f"delchecklist_{c['id']}"):
                        compliance.delete_checklist(user, workspace_id, c["id"])
                        st.rerun()


# ---------------------------------------------------------------------------
# Tab: Reports (export history)
# ---------------------------------------------------------------------------

def render_reports_tab(user, workspace_id):
    st.subheader("📤 Reports & exports")
    st.caption("Every search answer or compliance run you've exported shows up here for quick re-download.")

    exports = export_utils.list_exports(user, workspace_id)

    if exports:
        c_head1, c_head2 = st.columns([4, 1])
        with c_head2:
            if st.button("🗑️ Clear Export History", key="clear_all_exports_btn", use_container_width=True):
                export_utils.clear_all_exports(user, workspace_id)
                st.success("All export records cleared.")
                st.rerun()

    if not exports:
        st.info("No exports yet. Export an answer from Smart Search or a compliance run from the Compliance tab.")
        return

    type_labels = {"search_answer": "🔍 Search answer", "compliance_run": "✅ Compliance run"}
    for e in exports:
        path = Path(e["file_path"])
        cols = st.columns([5, 1.5, 1.5])
        cols[0].markdown(
            f'<div class="card">{type_labels.get(e["export_type"], e["export_type"])} · '
            f'<b>{e["title"] or "untitled"}</b><br>'
            f'<span class="card-muted">{e["format"].upper()} · {e["created_at"][:16].replace("T"," ")}</span></div>',
            unsafe_allow_html=True,
        )
        if path.exists():
            with open(path, "rb") as f:
                cols[1].download_button("⬇️ Download", f, file_name=path.name, key=f"redownload_{e['id']}", use_container_width=True)
        else:
            cols[1].caption("File removed")

        if cols[2].button("🗑️ Delete", key=f"delexport_{e['id']}", help="Delete this report record", use_container_width=True):
            export_utils.delete_export(e["id"], user=user)
            st.success("Report deleted.")
            st.rerun()


# ---------------------------------------------------------------------------
# Tab: Team & Access (admin+)
# ---------------------------------------------------------------------------

def render_team_tab(user, workspace_id):
    st.subheader("👥 Team & access")
    rbac.require_role(user, workspace_id, config.ROLE_ADMIN)

    members = rbac.list_members(workspace_id)
    st.markdown(f"##### {len(members)} member(s)")
    for m in members:
        cols = st.columns([3, 2, 2, 1, 1])
        cols[0].write(f"**{m['full_name']}**  \n@{m['username']} · {m['email']}")
        cols[1].markdown(ui_styles.role_badge(m["role"]), unsafe_allow_html=True)
        if m["role"] != config.ROLE_OWNER:
            new_role = cols[2].selectbox("Change role", config.WORKSPACE_ROLES,
                                          index=config.WORKSPACE_ROLES.index(m["role"]),
                                          key=f"role_{m['id']}", label_visibility="collapsed")
            if new_role != m["role"] and cols[2].button("Apply", key=f"apply_role_{m['id']}"):
                rbac.add_member(user, workspace_id, m["id"], new_role)
                st.rerun()
            if cols[3].button("Remove", key=f"remove_{m['id']}", help="Remove from this workspace"):
                try:
                    rbac.remove_member(user, workspace_id, m["id"])
                    st.rerun()
                except rbac.PermissionError_ as e:
                    st.error(str(e))
            if cols[4].button("Delete", key=f"del_user_{m['id']}", help="Permanently delete user account"):
                try:
                    auth.delete_user_account(m["id"], is_admin_action=True)
                    st.success(f"Account for @{m['username']} deleted.")
                    st.rerun()
                except auth.AuthError as e:
                    st.error(str(e))
        else:
            cols[2].caption("Workspace owner")

    st.divider()
    st.markdown("##### ➕ Add an existing user to this workspace")
    conn = db.get_connection()
    all_users = conn.execute("SELECT id, username, full_name, email FROM users ORDER BY username").fetchall()
    member_ids = {m["id"] for m in members}
    candidates = [u for u in all_users if u["id"] not in member_ids]
    if candidates:
        labels = [f"{u['full_name']} (@{u['username']} · {u['email']})" for u in candidates]
        c1, c2 = st.columns([3, 2])
        pick = c1.selectbox("Select User", labels, key="add_member_pick")
        role_pick = c2.selectbox("Workspace Role", [r for r in config.WORKSPACE_ROLES if r != config.ROLE_OWNER],
                                  index=0, key="add_member_role")
        if st.button("➕ Add Selected User to Workspace", use_container_width=True):
            target = candidates[labels.index(pick)]
            rbac.add_member(user, workspace_id, target["id"], role_pick)
            st.success(f"✓ {target['full_name']} (@{target['username']}) successfully added as {role_pick}.")
            st.rerun()
    else:
        st.info("ℹ️ Every registered user in the system is already a member of this workspace. Use the section below to invite or provision a brand-new employee.")

    st.divider()
    st.markdown("##### 📩 Invite or Provision a Brand-New Employee")
    
    invite_tab1, invite_tab2 = st.tabs(["⚡ Direct Account Provisioning", "🔗 Shareable Invite Link"])
    
    with invite_tab1:
        st.caption("Create a user account directly and assign them to this workspace immediately.")
        with st.form("provision_user_form"):
            col_a, col_b = st.columns(2)
            prov_fullname = col_a.text_input("Full Name", placeholder="e.g. Jane Doe")
            prov_username = col_b.text_input("Username", placeholder="e.g. jane_doe")
            prov_email = col_a.text_input("Email Address", placeholder="jane@company.com")
            prov_role = col_b.selectbox("Workspace Role", [r for r in config.WORKSPACE_ROLES if r != config.ROLE_OWNER], index=0)
            
            auto_pass = st.checkbox("Auto-generate temporary password", value=True)
            custom_pass = ""
            if not auto_pass:
                custom_pass = st.text_input("Password", type="password", help=f"At least {config.PASSWORD_MIN_LENGTH} chars, with uppercase, lowercase, digit.")
            
            submitted_prov = st.form_submit_button("🚀 Create Employee Account & Add to Workspace", use_container_width=True)
            
        if submitted_prov:
            final_pass = auth.generate_temp_password() if auto_pass else custom_pass
            try:
                new_user = auth.register_user(
                    username=prov_username.strip(),
                    email=prov_email.strip(),
                    full_name=prov_fullname.strip(),
                    password=final_pass,
                    is_super_admin=False
                )
                rbac.add_member(user, workspace_id, new_user["id"], prov_role)
                st.success(f"🎉 Account created successfully for **{new_user['full_name']}** (@{new_user['username']}) as **{prov_role}**!")
                st.info(f"🔑 **Temporary Password**: `{final_pass}`  \n*Share these credentials securely with the employee.*")
                st.rerun()
            except (auth.AuthError, ValueError) as e:
                st.error(f"Failed to create account: {e}")
                
    with invite_tab2:
        st.caption("Share self-service registration link with your team members.")
        st.markdown(
            """
            **Self-Service Onboarding Steps:**
            1. Share the portal registration URL with the employee.
            2. Have them create an account on the sign-in screen.
            3. Once registered, add them to this workspace in the **Add an existing user** section above.
            """
        )
        st.text_input("Self-Service Registration URL", value="http://localhost:8501", disabled=True, help="Copy and share this URL with new hires")
        
        ws_info = rbac.get_workspace(workspace_id)
        ws_name = ws_info["name"] if ws_info else "Enterprise RAG"
        invite_msg = (
            f"Hi! You've been invited to join the '{ws_name}' workspace on Enterprise RAG.\n"
            f"Please register your account here: http://localhost:8501\n"
            f"Once registered, notify your workspace admin ({user['full_name']}) to finalize your access."
        )
        st.text_area("Onboarding Invitation Template", value=invite_msg, height=120, help="Copy and send via Email or Slack")

    if rbac.has_role(user, workspace_id, config.ROLE_OWNER):
        st.divider()
        st.markdown("##### ⚠️ Danger Zone")
        with st.expander("🗑️ Delete Workspace"):
            ws_cur = rbac.get_workspace(workspace_id)
            st.warning(f"Deleting **{ws_cur['name']}** will permanently erase all documents, conversations, access records, and member permissions in this workspace.")
            confirm_ws_name = st.text_input("Type workspace name to confirm deletion", placeholder=ws_cur['name'], key="del_ws_confirm_name")
            if st.button("Permanently Delete Workspace", key="confirm_del_ws_btn"):
                if confirm_ws_name.strip() != ws_cur['name']:
                    st.error("Workspace name does not match.")
                else:
                    try:
                        rbac.delete_workspace(user, workspace_id)
                        st.session_state.workspace_id = None
                        st.success(f"Workspace '{ws_cur['name']}' deleted successfully.")
                        st.rerun()
                    except Exception as e:
                        st.error(str(e))


# ---------------------------------------------------------------------------
# Tab: Analytics & Gaps (admin+)
# ---------------------------------------------------------------------------

def render_analytics_tab(user, workspace_id):
    st.subheader("📊 Search analytics & documentation gaps")
    rbac.require_role(user, workspace_id, config.ROLE_ADMIN)

    summary = analytics.get_summary(workspace_id)
    fb_stats = feedback.get_stats(workspace_id)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total searches", summary["total_queries"])
    c2.metric("No-result rate", f"{summary['gap_rate_pct']}%")
    c3.metric("Unique searchers", summary["unique_searchers"])
    c4.metric("Answer satisfaction",
              f"{fb_stats['satisfaction_pct']}%" if fb_stats["satisfaction_pct"] is not None else "—")

    top_queries = analytics.get_top_queries(workspace_id)
    if top_queries:
        st.markdown("##### Most searched topics")
        df = pd.DataFrame(top_queries, columns=["Query", "Count"])
        fig = px.bar(df, x="Count", y="Query", orientation="h", color="Count", color_continuous_scale="Purples")
        fig.update_layout(height=max(220, 36 * len(df)), margin=dict(t=10, b=10))
        st.plotly_chart(fig, use_container_width=True)

    st.markdown("##### 🕳️ Documentation gaps — queries that returned nothing")
    st.caption("Recurring gap queries are strong candidates for new or improved internal documentation.")
    gap_topics = analytics.get_top_gap_topics(workspace_id)
    if not gap_topics:
        st.success("No unanswered queries recorded yet — nice.")
    else:
        for text, count in gap_topics:
            st.markdown(f'<div class="gap-row">🔎 "{text}" — asked {count} time(s)</div>', unsafe_allow_html=True)

    with st.expander("Recent gap queries (raw log)"):
        gaps = analytics.get_gap_queries(workspace_id, limit=50)
        if gaps:
            df = pd.DataFrame(gaps)[["ts", "username", "query_text", "mode"]]
            st.dataframe(df, use_container_width=True, height=300)
        else:
            st.caption("Nothing to show.")

    st.divider()
    st.markdown("##### 🧪 Feedback / evaluation dataset")
    st.caption(f"{fb_stats['up']} 👍 · {fb_stats['down']} 👎 out of {fb_stats['total']} rated answers.")
    if st.button("⬇️ Export feedback as eval dataset (CSV)"):
        path = feedback.export_eval_dataset_csv(workspace_id)
        with open(path, "rb") as f:
            st.download_button("Download CSV", f, file_name=Path(path).name, key="dl_eval_csv")
    st.caption("Columns: question, answer, sources, rating, reason — ready to load into a Ragas or "
               "TruLens evaluation pipeline.")


# ---------------------------------------------------------------------------
# Tab: Audit Log (admin+)
# ---------------------------------------------------------------------------

def render_audit_tab(user, workspace_id):
    st.subheader("🛡️ Audit log")
    rbac.require_role(user, workspace_id, config.ROLE_ADMIN)

    col1, col2 = st.columns([2, 1])
    with col1:
        action_filter = st.text_input("Filter by action prefix", placeholder="e.g. document., login, compliance.")
    with col2:
        limit = st.number_input("Rows", min_value=20, max_value=1000, value=150, step=20)

    rows = audit.get_log(workspace_id=workspace_id, limit=int(limit), action_prefix=action_filter.strip() or None)

    # Management tools (Clear All & Delete Specific Entry)
    with st.expander("🛠️ Audit Log Actions (Clear / Delete Entries)"):
        mc1, mc2 = st.columns(2)
        with mc1:
            st.markdown("##### 🗑️ Clear Audit Log")
            st.caption("Remove all audit entries for this workspace.")
            if st.button("Clear Workspace Audit Logs", key="clear_ws_audit_btn"):
                audit.clear_audit_log(workspace_id=workspace_id)
                st.success("Audit logs cleared for this workspace.")
                st.rerun()
            if user["is_super_admin"]:
                if st.button("⚠️ Clear ALL Platform Audit Logs", key="clear_all_audit_btn"):
                    audit.clear_audit_log(workspace_id=None)
                    st.success("All platform audit logs cleared.")
                    st.rerun()

        with mc2:
            st.markdown("##### ❌ Delete Specific Entry")
            if rows:
                entry_ids = [r["id"] for r in rows]
                labels = [f"ID #{r['id']} | {r['ts']} | @{r['username']} | {r['action']}" for r in rows]
                selected_entry_idx = st.selectbox("Select log entry to delete", range(len(labels)), format_func=lambda i: labels[i], key="del_entry_select")
                if st.button("Delete Selected Entry", key="del_specific_entry_btn"):
                    target_id = entry_ids[selected_entry_idx]
                    audit.delete_log_entry(target_id)
                    st.success(f"Audit log entry #{target_id} deleted.")
                    st.rerun()
            else:
                st.caption("No log entries available to delete.")

    if not rows:
        st.info("No audit events recorded yet.")
        return

    df = pd.DataFrame([dict(r) for r in rows])
    cols_to_show = [c for c in ["id", "ts", "username", "action", "resource_type", "resource_id", "status", "details"] if c in df.columns]
    st.dataframe(df[cols_to_show], use_container_width=True, height=460)
    st.caption(
        "Every login, document upload/download/delete, access grant, permission denial, search, "
        "compliance run, and export in this workspace is recorded here for compliance and incident review."
    )


# ---------------------------------------------------------------------------
# Tab: Admin Console (platform super-admin only)
# ---------------------------------------------------------------------------

def render_admin_console_tab(user):
    st.subheader("⚙️ Platform admin console")
    conn = db.get_connection()

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("##### All workspaces")
        wss = conn.execute("SELECT * FROM workspaces ORDER BY created_at DESC").fetchall()
        for w in wss:
            member_count = conn.execute(
                "SELECT COUNT(*) c FROM workspace_members WHERE workspace_id = ?", (w["id"],)
            ).fetchone()["c"]
            doc_count = conn.execute(
                "SELECT COUNT(*) c FROM documents WHERE workspace_id = ? AND is_deleted = 0", (w["id"],)
            ).fetchone()["c"]
            st.markdown(
                f'<div class="card"><b>{w["name"]}</b> (ID: {w["id"]})<br>{w["description"] or ""}<br>'
                f'{member_count} member(s) · {doc_count} document(s)</div>',
                unsafe_allow_html=True,
            )
            if st.button(f"🗑️ Delete Workspace '{w['name']}'", key=f"del_ws_console_{w['id']}"):
                try:
                    rbac.delete_workspace(user, w["id"])
                    if st.session_state.workspace_id == w["id"]:
                        st.session_state.workspace_id = None
                    st.success(f"Workspace '{w['name']}' deleted.")
                    st.rerun()
                except Exception as e:
                    st.error(str(e))
    with c2:
        st.markdown("##### All users")
        users = conn.execute("SELECT * FROM users ORDER BY created_at DESC").fetchall()
        for u in users:
            flag = "🛡️ super admin" if u["is_super_admin"] else ""
            active = "active" if u["is_active"] else "disabled"
            st.markdown(
                f'<div class="card"><b>{u["full_name"]}</b> (@{u["username"]}) {flag}<br>'
                f'{u["email"]} · {active}<br>Last login: {u["last_login_at"] or "never"}</div>',
                unsafe_allow_html=True,
            )

    st.divider()
    st.markdown("##### Platform-wide audit log (all workspaces)")
    rows = audit.get_log(workspace_id=None, limit=200)
    if rows:
        df = pd.DataFrame([dict(r) for r in rows])
        st.dataframe(df[["ts", "username", "workspace_id", "action", "status"]],
                     use_container_width=True, height=380)


# ---------------------------------------------------------------------------
# Main router
# ---------------------------------------------------------------------------

def main():
    if st.session_state.user and _session_expired():
        st.warning(f"Session timed out after {config.SESSION_IDLE_TIMEOUT_MIN} minutes of inactivity. Please sign in again.")
        logout(reason="idle_timeout")

    if not st.session_state.user:
        render_auth_gate()
        return

    _touch_session()
    user = st.session_state.user

    st.title(f"🗂️ {config.APP_TITLE}")
    st.caption(config.APP_TAGLINE)

    workspace_id = render_sidebar(user)
    if not workspace_id:
        st.info("Create or join a workspace from the sidebar to get started.")
        return

    ws = rbac.get_workspace(workspace_id)
    st.caption(f"Workspace: **{ws['name']}** — {ws['description'] or 'no description'}")

    labels = ["🔍 Smart Search", "📁 Document Library", "✅ Compliance", "📤 Reports"]
    renderers = [render_smart_search_tab, render_document_library_tab, render_compliance_tab, render_reports_tab]

    if rbac.has_role(user, workspace_id, config.ROLE_ADMIN):
        labels += ["👥 Team & Access", "📊 Analytics & Gaps", "🛡️ Audit Log"]
        renderers += [render_team_tab, render_analytics_tab, render_audit_tab]

    if user["is_super_admin"]:
        labels += ["⚙️ Admin Console"]
        renderers += [render_admin_console_tab]

    tabs = st.tabs(labels)
    for tab, renderer in zip(tabs, renderers):
        with tab:
            if renderer is render_admin_console_tab:
                renderer(user)
            else:
                renderer(user, workspace_id)


if __name__ == "__main__":
    main()