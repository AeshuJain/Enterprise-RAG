# Enterprise RAG — Document Intelligence & Smart Search 🗂️

A workspace-scoped, access-controlled RAG system for searching and reasoning
over a company's unstructured documents — contracts, invoices, policies,
internal docs — built for employees at a tech company, not students.

**Business context:** solves high-value administrative bottlenecks by
allowing quick, reliable search across unstructured enterprise documents,
with the governance (RBAC, encryption, audit trail) a real company needs
before it will let employees point an LLM at contracts and invoices.

## ✨ Features

### Advanced retrieval & search
- **Multi-document comparative search** — "Compare the indemnification clauses in the 2025 and 2026 vendor contracts," retrieving context from each document separately so a short document doesn't get drowned out by a long one.
- **Conversational memory with reset** — follow-up questions resolve against prior turns in a thread; one click ("New search") starts a clean topic.
- **Auto-generated suggestion chips** — context-aware starter questions generated for each document at upload time, shown when you focus on that document.

### Document processing & export
- **On-the-fly summarization** — every upload gets an executive summary, key takeaways, and action items, generated automatically and cached.
- **One-click compliance check** — scan an invoice or contract against an admin-configurable checklist; each item comes back Present / Missing / Flagged with supporting evidence.
- **Exportable insights** — search answers and compliance runs export to PDF, CSV, or Markdown, each with their verified sources.

### Enterprise governance & analytics
- **Interactive citation viewer** — click a source pill and the exact PDF page opens with the matched text highlighted in place.
- **Search analytics & gap dashboard** — tracks queries that returned "information not found," surfacing recurring topics as candidates for new internal documentation.
- **Granular feedback loop** — thumbs up/down (+ reason) on every answer, exportable as a clean CSV dataset for a Ragas/TruLens-style evaluation pipeline.
- **RBAC, encryption at rest, versioning, and a full audit trail** — see below.

## 🏗️ Architecture

```
Browser (Streamlit UI, dark theme via .streamlit/config.toml)
        │
   app.py  ──── auth.py (login/register, bcrypt, lockout)
        │  ──── rbac.py (workspace roles + document ACLs)
        │  ──── audit.py (append-only audit_log table)
        │
        ├── document_manager.py ── security.py (Fernet encryption at rest)
        │                       ├─ document_processor.py (PDF/DOCX/TXT → chunks)
        │                       └─ doc_intelligence.py (summary/takeaways/action items on upload)
        │
        ├── vector_store.py ── ChromaDB, ONE COLLECTION PER WORKSPACE
        │                      (tenant isolation enforced at the storage layer)
        │
        ├── rag_service.py ── single-turn + comparative search
        │        ├─ conversation.py (threaded chat memory)
        │        └─ llm_service.py ── Ollama (local model server)
        │
        ├── compliance.py ── admin checklists + compliance_runs
        ├── citation_viewer.py ── PyMuPDF page render + snippet highlight
        ├── feedback.py ── thumbs up/down capture, eval-dataset export
        ├── analytics.py ── search logging + documentation-gap detection
        └── export_utils.py ── PDF/CSV/Markdown export (fpdf2)

database.py = SQLite schema (users, workspaces, workspace_members,
              documents, document_versions, document_access, audit_log,
              conversations, messages, feedback, search_queries,
              document_summaries, compliance_checklists, compliance_runs,
              exports)
```

Each control (auth, RBAC, encryption, audit, analytics) lives in its own
module so it can be reviewed, tested, or swapped independently — e.g.
moving from SQLite to Postgres only touches `database.py`.

## 🔐 Role model

| Role   | Can do |
|--------|--------|
| Viewer | Search, compare documents, view compliance results, view exports |
| Editor | + Upload & version documents, run compliance checks |
| Admin  | + Manage members & roles, manage checklists, view audit log & analytics, grant/revoke restricted-document access |
| Owner  | + Manage the workspace itself (auto-assigned to whoever creates it) |

A `is_super_admin` flag grants access to every workspace plus a
platform-wide **Admin Console** — intended for IT/platform administrators.

## 🖥️ UI/UX note — why the theme changed

The previous version of this app broke on a Streamlit update: it injected
custom CSS that assumed a specific internal tab-bar DOM structure
(`.stTabs [data-baseweb="tab"] { color: white; }`). When Streamlit's markup
changed, that selector silently stopped matching the tab *label* — the
container CSS still applied, but the text itself rendered white-on-white
and became invisible on inactive tabs.

This version fixes that at the root: color comes from Streamlit's own
**supported theme** (`.streamlit/config.toml`, dark theme), which Streamlit
guarantees applies correctly to every native widget across versions.
Custom CSS in `ui_styles.py` is now only used for the handful of custom
components Streamlit has no equivalent for (cards, badges, chips, the
citation viewer) — and every rule there explicitly pairs a background
color with a text color in the same block, so a component can never end up
with only one of the two set and blend into its background again.

## 🚀 Getting started

### 1. Install Ollama (local LLM host)
```bash
# See https://ollama.com for your OS. Then:
ollama serve
ollama pull llama3        # or any model you prefer — update OLLAMA_MODEL below
```

### 2. Set up the Python environment
```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # defaults work out of the box
```

### 3. Run the app
```bash
streamlit run app.py
```
Open `http://localhost:8501`. The **first account you create becomes the
platform administrator**.

### 4. Day-to-day use
1. Sign in → create a workspace (e.g. "Legal & Contracts") from the sidebar. It's seeded with default compliance checklists for contracts and invoices.
2. Go to **Document Library** → upload PDFs/DOCX/TXT. Each upload is auto-summarized; mark sensitive ones "Restricted" and share with specific teammates.
3. Use **Smart Search** to ask questions, follow up conversationally, or switch to **Compare documents** to diff two contract versions.
4. Click a citation pill on any answer to open the exact PDF page with the match highlighted.
5. Run **Compliance** checks on contracts/invoices against a checklist; export the results.
6. Admins can review **Analytics & Gaps** (what people search for, and what came back empty), **Audit Log**, and **Team & Access**.

## 🛡️ Security notes for going to production

- **Key management**: the encryption key lives in `data/.master.key` (owner-only file permissions). In production, use a real KMS (AWS KMS, Vault, Azure Key Vault) — see the note in `security.py`.
- **Database**: SQLite is used for zero-dependency setup; the schema in `database.py` is plain, portable SQL.
- **SSO/SCIM**: authentication is local username/password today. To integrate an identity provider, swap `auth.login()`/`register_user()` for your OIDC/SAML flow.
- **Network**: Ollama and the embedding model both run locally by default — no document content or question leaves the host.
- **Eval pipeline**: the feedback loop captures clean (question, answer, sources, rating, reason) rows and exports them as CSV. No Ragas/TruLens library is bundled — wire the export into your evaluation pipeline of choice.

## 📁 Project structure

```
├── app.py                  # Streamlit UI + routing
├── config.py                # Paths, RBAC roles, model & security settings, compliance templates
├── database.py               # SQLite schema + connection helper
├── auth.py                  # Registration, login, lockout, password policy
├── rbac.py                  # Workspace roles + per-document access control
├── security.py               # Encryption at rest, hashing, log redaction
├── audit.py                  # Append-only audit trail
├── document_manager.py       # Upload/versioning/ACL-aware document lifecycle
├── document_processor.py     # PDF/DOCX/TXT parsing & chunking
├── doc_intelligence.py       # Summaries, takeaways, action items, compliance-check LLM logic
├── vector_store.py           # Per-workspace ChromaDB collections
├── llm_service.py            # Ollama wrapper
├── rag_service.py            # Access-controlled Q&A + comparative search
├── conversation.py           # Threaded chat memory
├── citation_viewer.py        # PDF page render + snippet highlight
├── compliance.py             # Checklists + compliance check runs
├── feedback.py               # Thumbs up/down capture, eval-dataset export
├── analytics.py               # Search logging + documentation-gap dashboard
├── export_utils.py           # PDF/CSV/Markdown export
├── ui_styles.py               # Supplementary CSS (cards, badges, chips)
├── .streamlit/config.toml     # Native dark theme (guarantees text/background contrast)
├── requirements.txt
├── .env.example
└── data/, chroma_db/, uploads_encrypted/, exports/   # created on first run
```
