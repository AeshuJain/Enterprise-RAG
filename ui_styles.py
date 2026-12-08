"""
ui_styles.py
Styling for Enterprise RAG.

Design decision (important): the previous version of this app injected
custom CSS that assumed a specific internal DOM/class structure for
Streamlit's tab bar (`.stTabs [data-baseweb="tab"]`) and forced `color:
white` there. When Streamlit's internal markup changed between versions,
that selector silently stopped matching the tab *label* while the
container CSS still applied elsewhere — the result was invisible text
(white-on-white) on inactive tabs.

To avoid that failure mode entirely, this version sets the color scheme
through Streamlit's own supported theme (`.streamlit/config.toml`), which
Streamlit guarantees applies correctly to every native widget release over
release. The CSS below is now only used for a handful of custom
components (cards, badges, chips, citation viewer) that Streamlit has no
built-in equivalent for — and every rule here explicitly pairs a
background color WITH a text color in the same block, so a component can
never end up with only one of the two set and blend into its background.
"""

CSS = """
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
    html, body, [class*="css"] { font-family: 'Inter', sans-serif; }

    /* ---- Cards: explicit bg + text together, never one without the other ---- */
    .card {
        background: #1e293b;
        color: #e2e8f0;
        border: 1px solid #334155;
        border-radius: 12px;
        padding: 1rem 1.2rem;
        margin-bottom: 0.7rem;
    }
    .card * { color: #e2e8f0; }
    .card b, .card strong { color: #f8fafc; }
    .card-muted { color: #94a3b8 !important; font-size: 0.85rem; }

    .card-accent {
        background: linear-gradient(135deg, #312e81 0%, #4c1d95 100%);
        color: #f8fafc;
        border-radius: 12px;
        padding: 1rem 1.2rem;
        margin-bottom: 0.7rem;
    }
    .card-accent * { color: #f8fafc; }

    /* ---- Badges ---- */
    .badge {
        display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 0.72rem;
        font-weight: 700; letter-spacing: 0.02em; margin-right: 6px; white-space: nowrap;
    }
    .badge-owner   { background:#4c1d95; color:#f8fafc; }
    .badge-admin   { background:#7c3aed; color:#f8fafc; }
    .badge-editor  { background:#2563eb; color:#f8fafc; }
    .badge-viewer  { background:#475569; color:#f8fafc; }

    .sens-public       { background:#059669; color:#f0fdf4; }
    .sens-internal     { background:#2563eb; color:#eff6ff; }
    .sens-confidential { background:#d97706; color:#fffbeb; }
    .sens-restricted   { background:#dc2626; color:#fef2f2; }

    .status-success { background:#059669; color:#f0fdf4; }
    .status-failure { background:#dc2626; color:#fef2f2; }
    .status-denied  { background:#b45309; color:#fffbeb; }
    .status-present { background:#059669; color:#f0fdf4; }
    .status-missing { background:#dc2626; color:#fef2f2; }
    .status-flagged { background:#d97706; color:#fffbeb; }

    /* ---- Suggestion chips ---- */
    div[data-testid="stButton"] button.chip {
        background:#312e81; color:#e0e7ff; border-radius:999px; border:1px solid #4c1d95;
        padding: 0.3rem 0.9rem; font-size:0.85rem; font-weight:500;
    }

    /* ---- Chat bubbles (Smart Search conversation) ---- */
    .msg-user {
        background:#1d4ed8; color:#eff6ff; border-radius: 14px 14px 4px 14px;
        padding: 0.7rem 1rem; margin: 0.4rem 0; max-width: 85%; margin-left: auto;
    }
    .msg-user * { color:#eff6ff; }
    .msg-assistant {
        background:#1e293b; color:#e2e8f0; border-radius: 14px 14px 14px 4px;
        padding: 0.7rem 1rem; margin: 0.4rem 0; max-width: 92%; border: 1px solid #334155;
    }
    .msg-assistant * { color:#e2e8f0; }
    .msg-notfound {
        background:#451a03; color:#fed7aa; border: 1px solid #92400e; border-radius: 14px 14px 14px 4px;
        padding: 0.7rem 1rem; margin: 0.4rem 0;
    }
    .msg-notfound * { color:#fed7aa; }

    /* ---- Citation / source viewer ---- */
    .citation-pill {
        display:inline-block; background:#164e63; color:#cffafe; border-radius:8px;
        padding: 2px 9px; font-size:0.78rem; margin: 2px 4px 2px 0; border:1px solid #0e7490;
    }
    .snippet-highlight {
        background:#854d0e; color:#fef3c7; padding: 1px 3px; border-radius:3px;
    }

    /* ---- Login hero banner ---- */
    .login-hero {
        background: linear-gradient(to right, #4338ca 0%, #7e22ce 55%, #be185d 100%);
        color: #f8fafc;
        border-radius: 18px 18px 0 0;
        padding: 2rem 2.2rem 1.6rem 2.2rem;
        text-align: left;
        margin-bottom: 0;
        box-shadow: 0 14px 36px rgba(79,70,229,0.35);
    }
    .login-hero * { color: #f8fafc; }
    .login-hero-icon { font-size: 2.2rem; line-height: 1; margin-bottom: 0.4rem; }
    .login-hero-title { font-size: 2rem; font-weight: 800; margin: 0 0 0.5rem 0; letter-spacing: -0.01em; }
    .login-hero-subtitle {
        font-size: 0.95rem; color: #f3e8ff !important; max-width: 640px; line-height: 1.5;
    }

    /* ---- Login screen ----
       Card styling for the sign-in box uses Streamlit's own container `key=`
       hook (st.container(border=True, key="login_card")), which Streamlit
       adds a stable "st-key-login_card" class for — this is the officially
       supported way to style a specific container, unlike guessing at
       Streamlit's *internal* widget DOM (see the note in render_auth_gate()
       for why that approach broke previously). It picks up the same
       gradient as the hero banner above it and sits flush against it, so
       the two read as one continuous card. */
    div.st-key-login_card {
        background: linear-gradient(to right, #4338ca 0%, #7e22ce 55%, #be185d 100%) !important;
        border: none !important;
        border-radius: 0 0 18px 18px !important;
        padding: 1.4rem 1.6rem 1.6rem 1.6rem !important;
        margin-top: -1.1rem;
        box-shadow: 0 14px 36px rgba(79,70,229,0.25);
    }
    div.st-key-login_card [data-baseweb="tab-border"] { background: rgba(255,255,255,0.25) !important; }
    div.st-key-login_card [data-baseweb="tab-highlight"] { background: #f8fafc !important; }

    .audit-row { font-family: 'SFMono-Regular', Consolas, monospace; font-size: 0.82rem; }

    /* ---- Gap / analytics highlight ---- */
    .gap-row {
        background:#1e293b; color:#fca5a5; border-left: 4px solid #dc2626; border-radius: 6px;
        padding: 0.5rem 0.9rem; margin-bottom:0.4rem;
    }
    .gap-row * { color:#fca5a5; }
</style>
"""


def role_badge(role: str) -> str:
    role = (role or "viewer").lower()
    return f'<span class="badge badge-{role}">{role.upper()}</span>'


def sensitivity_badge(level: str) -> str:
    cls = (level or "Internal").lower()
    return f'<span class="badge sens-{cls}">{level}</span>'


def status_badge(status: str) -> str:
    cls = (status or "success").lower()
    return f'<span class="badge status-{cls}">{status.upper()}</span>'


def compliance_badge(status: str) -> str:
    cls = {"present": "present", "missing": "missing", "flagged": "flagged"}.get(status.lower(), "flagged")
    return f'<span class="badge status-{cls}">{status.upper()}</span>'


def login_hero(icon: str, title: str, tagline: str) -> str:
    """Markup for the gradient banner at the top of the sign-in screen.
    Self-contained (opens and closes every tag in this one string), so it's
    safe to render in a single st.markdown() call — see the note in
    app.py's render_auth_gate() for why that matters here."""
    return (
        f'<div class="login-hero">'
        f'<div class="login-hero-icon">{icon}</div>'
        f'<div class="login-hero-title">{title}</div>'
        f'<div class="login-hero-subtitle">{tagline}</div>'
        f'</div>'
    )