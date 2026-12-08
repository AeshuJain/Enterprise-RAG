"""
Configuration for Enterprise RAG — Document Intelligence & Smart Search
Centralizes paths, security, RBAC and model settings so behavior can be
tuned without touching application logic.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


def get_secret(key: str, default: str = "") -> str:
    val = os.getenv(key)
    if val not in (None, ""):
        return val
    try:
        import streamlit as st
        if key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass
    return default


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "enterprise.db"                 # SQLite metadata store
VECTOR_DB_DIR = BASE_DIR / "chroma_db"                # Chroma persistent store (per-workspace collections)
ENCRYPTED_DOCS_DIR = BASE_DIR / "uploads_encrypted"   # Documents at rest, encrypted
EXPORT_DIR = BASE_DIR / "exports"                     # Generated PDF/CSV/Markdown exports
SECRET_KEY_FILE = DATA_DIR / ".master.key"            # Local key-encryption-key (see security.py)

for d in (DATA_DIR, VECTOR_DB_DIR, ENCRYPTED_DOCS_DIR, EXPORT_DIR):
    d.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# LLM / Embeddings
# ---------------------------------------------------------------------------
LLM_PROVIDER = get_secret("LLM_PROVIDER", "gemini")   # gemini | openai | ollama
OLLAMA_MODEL = get_secret("OLLAMA_MODEL", "llama3")
OLLAMA_BASE_URL = get_secret("OLLAMA_BASE_URL", "http://localhost:11434")
LLM_TEMPERATURE = float(get_secret("LLM_TEMPERATURE", "0.3"))
LLM_REQUEST_TIMEOUT = int(get_secret("LLM_REQUEST_TIMEOUT", "120"))

EMBEDDING_MODEL = get_secret("EMBEDDING_MODEL", "all-MiniLM-L6-v2")  # runs locally via HuggingFace

# ---------------------------------------------------------------------------
# RAG configuration
# ---------------------------------------------------------------------------
CHUNK_SIZE = 800
CHUNK_OVERLAP = 100
TOP_K_RESULTS = 6
TOP_K_PER_DOCUMENT = 4          # used in comparative search — chunks pulled per document
MAX_UPLOAD_MB = 50
SUPPORTED_FORMATS = [".txt", ".pdf", ".docx"]
CONVERSATION_HISTORY_TURNS = 6   # how many prior turns are fed back as context
SUGGESTED_QUESTIONS_COUNT = 5

# ---------------------------------------------------------------------------
# Auth / session security
# ---------------------------------------------------------------------------
SESSION_IDLE_TIMEOUT_MIN = int(get_secret("SESSION_IDLE_TIMEOUT_MIN", "30"))
MAX_LOGIN_ATTEMPTS = 5
LOGIN_LOCKOUT_MIN = 15
PASSWORD_MIN_LENGTH = 10
BCRYPT_ROUNDS = 12

# ---------------------------------------------------------------------------
# RBAC — workspace-scoped roles (ordered weakest -> strongest)
# ---------------------------------------------------------------------------
ROLE_VIEWER = "viewer"
ROLE_EDITOR = "editor"
ROLE_ADMIN = "admin"
ROLE_OWNER = "owner"

WORKSPACE_ROLES = [ROLE_VIEWER, ROLE_EDITOR, ROLE_ADMIN, ROLE_OWNER]
ROLE_RANK = {ROLE_VIEWER: 0, ROLE_EDITOR: 1, ROLE_ADMIN: 2, ROLE_OWNER: 3}

# Document sensitivity labels — informs UI badges + optional restricted ACL
SENSITIVITY_LEVELS = ["Public", "Internal", "Confidential", "Restricted"]

# ---------------------------------------------------------------------------
# Default compliance checklist templates — seeded into a new workspace so
# there's something usable immediately; admins can edit/add their own from
# the Compliance tab (compliance_checklists table).
# ---------------------------------------------------------------------------
DEFAULT_COMPLIANCE_TEMPLATES = {
    "Vendor Contract": [
        {"label": "Indemnification clause", "description": "Defines who bears liability for third-party claims."},
        {"label": "Termination clause", "description": "Conditions and notice period for ending the agreement."},
        {"label": "Confidentiality / NDA terms", "description": "Protection of confidential information exchanged."},
        {"label": "Payment terms", "description": "Amounts, currency, due dates, late-payment penalties."},
        {"label": "Liability cap", "description": "A defined ceiling on financial liability."},
        {"label": "Governing law / jurisdiction", "description": "Which laws and courts apply to disputes."},
        {"label": "Renewal / auto-renewal terms", "description": "How and when the contract renews or expires."},
    ],
    "Invoice": [
        {"label": "Invoice / PO number", "description": "A unique reference number is present."},
        {"label": "Vendor tax ID / registration", "description": "Vendor's tax identification is present."},
        {"label": "Line-item itemization", "description": "Charges are itemized rather than a single lump sum."},
        {"label": "Totals reconcile", "description": "Subtotal, tax, and total amounts are consistent."},
        {"label": "Due date", "description": "A clear payment due date is stated."},
        {"label": "Payment / bank details", "description": "Instructions for how payment should be made."},
    ],
}

# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
APP_TITLE = "Enterprise RAG"
APP_TAGLINE = "Document Intelligence & Smart Search"
APP_LAYOUT = "wide"
THEME_PRIMARY_COLOR = "#6366f1"

# ---------------------------------------------------------------------------
# Audit log — actions we always record (see audit.py)
# ---------------------------------------------------------------------------
AUDIT_RETENTION_DAYS = int(get_secret("AUDIT_RETENTION_DAYS", "365"))