"""Vellum — NDA signing & founder idea workspace (PyDataUI 2.24, pure PyDataUI).

Server-authoritative: email/password auth (+ registration), signed NDAs and
startup ideas live in SQLite on the server. Built strictly with PyDataUI
components and the built-in "claude_retro" theme (zero custom HTML/CSS/JS).
"""
from __future__ import annotations

import base64
import hashlib
import io
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

try:  # Pillow optional: signature blank-image check degrades gracefully
    from PIL import Image as PILImage, ImageStat  # type: ignore
except Exception:  # pragma: no cover
    PILImage = None  # type: ignore
    ImageStat = None  # type: ignore

import pydataui.dx as pdu
from pydataui import (
    App,
    AuthManager,
    Avatar,
    Badge,
    Box,
    Button,
    CanvasBoard,
    Checkbox,
    Database,
    Divider,
    Empty,
    Flex,
    Form,
    Grid,
    Heading,
    HStack,
    Image,
    Input,
    Label,
    Link,
    MetricCard,
    Modal,
    Navbar,
    Paragraph,
    Select,
    ShadAlert,
    ShadCard,
    State,
    Text,
    TextArea,
    VStack,
    current_user,
    redirect,
)
from pydataui.auth import LoginState
from pydataui.request import current_request
from pydataui.storage import create_auth_store

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.environ.get("VELLUM_DB", DATA_DIR / "vellum.db"))
DB_URL = f"sqlite:///{DB_PATH}"

IS_PROD = os.environ.get("VELLUM_ENV", "").lower() in ("production", "prod")
AUTH_SECRET = os.environ.get("PYDATAUI_AUTH_SECRET")
if not AUTH_SECRET:
    if IS_PROD:
        raise RuntimeError("PYDATAUI_AUTH_SECRET is required in production")
    AUTH_SECRET = "vellum-dev-only-secret-change-me-in-production-64chars!"
if len(AUTH_SECRET.encode()) < 32:
    raise ValueError("PYDATAUI_AUTH_SECRET must be at least 32 bytes")

APP_NAME = "Vellum"
NDA_VERSION = "v1.0"
DEMO_EMAIL = os.environ.get("VELLUM_DEMO_EMAIL", "founder@vellum.app")
DEMO_PASSWORD = os.environ.get("VELLUM_DEMO_PASSWORD", "vellum-demo-2026!")
if len(DEMO_PASSWORD) < 8:
    raise ValueError("VELLUM_DEMO_PASSWORD must be at least 8 characters")

AGREEMENT_TEXT = """Mutual Non-Disclosure Agreement (NDA v1.0)

Between Vellum Labs, Inc. ("Vellum") and the undersigned ("Recipient").

1. Purpose. The Parties are exploring a potential collaboration and may disclose
Confidential Information to evaluate that opportunity.

2. Confidential Information. Non-public information disclosed by either Party,
including product plans, financial data, customer lists, software, know-how and
startup ideas, in any form.

3. Obligations. Recipient will (a) use Confidential Information solely to
evaluate the potential collaboration, (b) protect it with at least reasonable
care, and (c) not disclose it to any third party without prior written consent.

4. Exclusions. Information that is or becomes public through no breach, already
known to Recipient, independently developed, or received from an unrestricted
third party.

5. Term. Obligations continue for three (3) years from the Effective Date;
trade secrets remain protected for as long as they qualify.

6. No license. No IP right is granted; nothing obligates either Party to
proceed with any transaction.

7. Return. Upon request, Recipient will return or destroy Confidential
Information.

8. Electronic signature. Signatures captured in Vellum are valid and
enforceable to the fullest extent permitted by law.

9. Governing law. State of Delaware.

By signing below, each Party acknowledges and agrees to the terms above.
"""

MAX_SIG_BYTES = 2_000_000
DATA_URL_RE = re.compile(r"^data:image/png;base64,([A-Za-z0-9+/=]+)$")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def fmt_date(iso: str) -> str:
    dt = _parse_iso(iso)
    return dt.strftime("%b %d, %Y") if dt else iso


def fmt_time(iso: str) -> str:
    dt = _parse_iso(iso)
    return dt.strftime("%b %d, %Y · %H:%M UTC") if dt else iso


def document_hash(signer_name: str, signer_title: str, signed_at: str) -> str:
    payload = "\n".join(
        [NDA_VERSION, AGREEMENT_TEXT, signer_name or "", signer_title or "", signed_at]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def signature_has_ink(data_url) -> bool:
    if not isinstance(data_url, str):
        return False
    m = DATA_URL_RE.match(data_url.strip())
    if not m:
        return False
    try:
        raw = base64.b64decode(m.group(1), validate=True)
    except Exception:
        return False
    if not raw.startswith(b"\x89PNG\r\n\x1a\n") or len(raw) < 400:
        return False
    if PILImage is None or ImageStat is None:
        return True
    try:
        im = PILImage.open(io.BytesIO(raw)).convert("L")
        return float(ImageStat.Stat(im).stddev[0]) > 1.0
    except Exception:
        return True


def valid_idea_link(link) -> bool:
    try:
        parts = urlsplit(link)
    except ValueError:
        return False
    return (
        parts.scheme in ("http", "https")
        and bool(parts.netloc)
        and len(link) <= 500
    )


def link_domain(link) -> str:
    try:
        parts = urlsplit(link)
    except ValueError:
        return link
    host = (parts.netloc or "").lstrip("www.")
    return host or link


# ---------------------------------------------------------------------------
# Application & persistence
# ---------------------------------------------------------------------------

app = App(
    title=f"{APP_NAME} — Confidential NDA Workspace",
    description="Sign NDAs and share startup ideas privately with your team.",
    version="1.0.0",
    theme="claude_retro",
    palette="claude_retro",
    storage=DB_URL,
    instant_nav=True,
    loading_bar=True,
    debug=os.environ.get("VELLUM_DEBUG", "0") == "1",
)

store = create_auth_store(DB_URL)
auth = AuthManager(secret_key=AUTH_SECRET, store=store)
if not store.get_user_by_username(DEMO_EMAIL):
    auth.add_user(DEMO_EMAIL, DEMO_PASSWORD, email=DEMO_EMAIL, roles=["founder"])
app.setup_auth(auth, allow_registration=True)

db = Database(DB_URL)
db.create_tables(
    """
    CREATE TABLE IF NOT EXISTS ndas (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL UNIQUE,
        signer_name TEXT NOT NULL,
        signer_title TEXT,
        signature_data TEXT NOT NULL,
        document_hash TEXT NOT NULL,
        ip TEXT,
        user_agent TEXT,
        signed_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS ideas (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        author TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        market TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL,
        link TEXT,
        created_at TEXT NOT NULL
    );
    """
)
_idea_cols = {r["name"] for r in db.query("PRAGMA table_info(ideas)")}
if "title" not in _idea_cols:
    db.execute("ALTER TABLE ideas ADD COLUMN title TEXT NOT NULL DEFAULT ''")
if "market" not in _idea_cols:
    db.execute("ALTER TABLE ideas ADD COLUMN market TEXT NOT NULL DEFAULT ''")
db.create_tables(
    [
        "CREATE INDEX IF NOT EXISTS idx_ndas_user ON ndas(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_ideas_created ON ideas(created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_ideas_user ON ideas(user_id, created_at DESC)",
    ]
)


def client_ip():
    req = current_request()
    if not req:
        return None
    headers = getattr(req, "headers", {}) or {}
    xff = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
    if xff:
        return str(xff).split(",")[0].strip()
    client = getattr(req, "client", None)
    if client and hasattr(client, "host"):
        return str(client.host)
    return str(getattr(req, "remote_addr", None) or "")


def user_agent():
    req = current_request()
    if not req:
        return ""
    headers = getattr(req, "headers", {}) or {}
    return str(headers.get("user-agent") or headers.get("User-Agent") or "")


def nda_for_user(user_id):
    row = db.query_one("SELECT * FROM ndas WHERE user_id = ?", (user_id,))
    return dict(row) if row else None


def count_ndas():
    row = db.query_one("SELECT COUNT(*) AS c FROM ndas")
    return int(row["c"]) if row else 0


def count_ideas(user_id=None):
    if user_id is None:
        row = db.query_one("SELECT COUNT(*) AS c FROM ideas")
    else:
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM ideas WHERE user_id = ?", (user_id,)
        )
    return int(row["c"]) if row else 0


ALL_MARKETS = "__all__"


def list_ideas(limit=100):
    rows = db.query("SELECT * FROM ideas ORDER BY created_at DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]


def list_markets():
    rows = db.query(
        "SELECT DISTINCT TRIM(market) AS m FROM ideas "
        "WHERE market IS NOT NULL AND TRIM(market) != '' "
        "ORDER BY LOWER(TRIM(market)) ASC"
    )
    return [r["m"] for r in rows]


def filter_ideas(ideas, user_id: str, q: str = "", market: str = ALL_MARKETS, scope: str = "all"):
    needle = (q or "").strip().lower()
    mkt = (market or ALL_MARKETS).strip().lower()
    out = []
    for idea in ideas:
        if scope == "mine" and idea["user_id"] != user_id:
            continue
        if mkt and mkt != ALL_MARKETS.lower():
            if (idea.get("market") or "").strip().lower() != mkt:
                continue
        if needle:
            hay = " ".join(
                [
                    idea.get("title") or "",
                    idea.get("market") or "",
                    idea.get("body") or "",
                    idea.get("author") or "",
                ]
            ).lower()
            if needle not in hay:
                continue
        out.append(idea)
    return out


def _display_title(idea) -> str:
    explicit = (idea.get("title") or "").strip()
    if explicit:
        return explicit
    first_line = (idea.get("body") or "").strip().splitlines()[0] if (idea.get("body") or "").strip() else ""
    if len(first_line) <= 64:
        return first_line or "Untitled idea"
    return first_line[:61].rstrip() + "..."


def save_nda(user_id, email, signer_name, signer_title, signature_data, ip, ua):
    now = now_iso()
    nda_id = "nda_" + hashlib.sha256(
        f"{user_id}{now}{email}".encode("utf-8")
    ).hexdigest()[:24]
    db.execute(
        "INSERT INTO ndas (id, user_id, signer_name, signer_title, signature_data, "
        "document_hash, ip, user_agent, signed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            nda_id,
            user_id,
            signer_name,
            signer_title or "",
            signature_data,
            document_hash(signer_name, signer_title, now),
            ip,
            ua,
            now,
        ),
    )
    return nda_id


def get_idea(idea_id: str):
    if not idea_id:
        return None
    row = db.query_one("SELECT * FROM ideas WHERE id = ?", (idea_id,))
    return dict(row) if row else None


def create_idea(user_id, author, body, link=None, title="", market=""):
    idea_id = "idea_" + hashlib.sha256(
        f"{user_id}{now_iso()}{title}{body}".encode("utf-8")
    ).hexdigest()[:24]
    db.execute(
        "INSERT INTO ideas (id, user_id, author, title, market, body, link, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (idea_id, user_id, author, title or "", market or "", body, link or None, now_iso()),
    )
    return idea_id


def update_idea(idea_id: str, user_id: str, body: str, link=None, title="", market="") -> bool:
    existing = get_idea(idea_id)
    if not existing or existing["user_id"] != user_id:
        return False
    db.execute(
        "UPDATE ideas SET title = ?, market = ?, body = ?, link = ? "
        "WHERE id = ? AND user_id = ?",
        (title or "", market or "", body, link or None, idea_id, user_id),
    )
    return True


def delete_idea(idea_id: str, user_id: str) -> bool:
    existing = get_idea(idea_id)
    if not existing or existing["user_id"] != user_id:
        return False
    db.execute("DELETE FROM ideas WHERE id = ? AND user_id = ?", (idea_id, user_id))
    return True


# ---------------------------------------------------------------------------
# Pure PyDataUI navigation, layout & reusable helpers
# ---------------------------------------------------------------------------


def nav(user=None, active: str = "/"):
    """Modern common application navbar built cleanly with PyDataUI Navbar."""
    if user:
        links = [
            {"label": "Workspace", "href": "/", "active": active == "/"},
            {"label": "Agreement", "href": "/sign", "active": active == "/sign"},
        ]
        mobile_target = "/sign" if active == "/" else "/"
        mobile_label = "Agreement" if active == "/" else "Workspace"
        right_items = [
            Link(
                mobile_label,
                href=mobile_target,
                class_name="md:hidden text-xs font-medium text-primary hover:underline no-underline whitespace-nowrap",
            ),
            Badge(
                user.username,
                variant="outline",
                class_name="hidden sm:inline-flex font-medium text-xs max-w-[200px] truncate border-border bg-background/80 text-foreground",
            ),
            Button(
                "Sign out",
                variant="outline",
                size="sm",
                on_click=LoginState.logout,
                class_name="shrink-0 whitespace-nowrap",
            ),
        ]
    else:
        links = None
        login_cls = (
            "inline-flex items-center justify-center rounded-md px-3 py-1.5 text-sm font-semibold "
            "bg-primary/10 text-primary no-underline whitespace-nowrap transition-colors"
            if active == "/login"
            else "inline-flex items-center justify-center rounded-md px-3 py-1.5 text-sm font-medium "
            "text-muted-foreground hover:text-foreground no-underline whitespace-nowrap transition-colors"
        )
        reg_cls = (
            "inline-flex items-center justify-center rounded-md px-3.5 py-1.5 text-sm font-semibold "
            "bg-primary text-primary-foreground shadow-sm no-underline whitespace-nowrap transition-colors"
            if active == "/register"
            else "inline-flex items-center justify-center rounded-md border border-border bg-background "
            "px-3.5 py-1.5 text-sm font-medium text-foreground hover:bg-secondary/60 no-underline whitespace-nowrap transition-colors"
        )
        right_items = [
            Link("Sign in", href="/login", class_name=login_cls),
            Link("Register", href="/register", class_name=reg_cls),
        ]

    return Navbar(
        *right_items,
        brand=APP_NAME,
        logo="✦",
        brand_href="/",
        links=links,
        sticky=True,
        variant="light",
        class_name="bg-card/95 border-b border-border px-4 sm:px-8 py-3",
    )


def _redirect(url: str):
    return redirect(url, status_code=303)


def _page_shell(active: str, user, *content, narrow: bool = False):
    main_cls = (
        "mx-auto w-full max-w-md px-4 sm:px-6 py-8 sm:py-12"
        if narrow
        else "mx-auto w-full max-w-6xl px-4 sm:px-6 lg:px-8 py-6 sm:py-8 space-y-6"
    )
    return Box(
        nav(user=user, active=active),
        Box(*content, class_name=main_cls),
        class_name="min-h-screen bg-background text-foreground flex flex-col",
    )


def _error_alert(message: str):
    clean = str(message or "").strip()
    if not clean:
        return None
    return ShadAlert(
        Text(clean, class_name="text-sm font-medium text-destructive"),
        variant="destructive",
        class_name="border-destructive/40 bg-destructive/10 text-destructive p-3.5",
    )


def _link_button(label: str, href: str, primary: bool = False):
    cls = (
        "inline-flex items-center justify-center rounded-md bg-primary px-4 py-2 text-sm font-semibold "
        "text-primary-foreground shadow-sm hover:bg-primary/90 no-underline transition-colors whitespace-nowrap"
        if primary
        else "inline-flex items-center justify-center rounded-md border border-border bg-card px-3.5 py-2 "
        "text-sm font-medium text-foreground hover:bg-secondary/60 no-underline transition-colors whitespace-nowrap"
    )
    return Link(label, href=href, class_name=cls)


def _kv_block(label: str, value: str, *, mono: bool = False):
    val_cls = (
        "text-xs font-mono text-foreground break-all"
        if mono
        else "text-sm font-semibold text-foreground break-words"
    )
    return Box(
        VStack(
            Text(label, class_name="text-xs font-medium uppercase tracking-wider text-muted-foreground"),
            Text(value, class_name=val_cls),
            gap="xs",
        ),
        class_name="rounded-lg border border-border/70 bg-background/60 p-3.5",
    )


def _signature_box(sig: str, signer_name: str = ""):
    if sig and sig.startswith("data:image/"):
        return Box(
            Image(
                src=sig,
                alt=f"Signature of {signer_name}" if signer_name else "Executed signature",
                lazy=False,
                class_name="max-h-40 w-auto mx-auto object-contain",
            ),
            class_name="rounded-lg border border-border bg-white p-4 flex items-center justify-center",
        )
    return Box(
        Text("No handwritten signature recorded.", class_name="text-sm text-muted-foreground italic"),
        class_name="rounded-lg border border-border bg-background/60 p-4 flex items-center justify-center",
    )


def _agreement_paragraphs():
    blocks = [b.strip() for b in AGREEMENT_TEXT.strip().split("\n\n") if b.strip()]
    children = []
    for idx, block in enumerate(blocks):
        if idx == 0:
            continue  # Rendered in card header
        prose = " ".join(line.strip() for line in block.splitlines() if line.strip())
        cls = (
            "text-sm leading-relaxed text-foreground font-medium"
            if prose.startswith("By signing")
            else "text-sm leading-relaxed text-foreground/90"
        )
        children.append(Paragraph(prose, class_name=cls))
    return children


# ---------------------------------------------------------------------------
# Registration handler (works unauthenticated via ActionState)
# ---------------------------------------------------------------------------


def register_user(username: str = "", password: str = ""):
    email = str(username or "").strip()
    pwd = str(password or "")
    pdu.session_state["register_username"] = email
    if not email or "@" not in email or len(email) > 128:
        pdu.session_state["register_error"] = "Please enter a valid work email address."
        return None
    if len(pwd) < 8:
        pdu.session_state["register_error"] = "Password must be at least 8 characters."
        return None
    try:
        auth.add_user(email, pwd, email=email, roles=["founder"])
    except ValueError as exc:
        pdu.session_state["register_error"] = str(exc)
        return None
    pdu.session_state["register_error"] = ""
    pdu.session_state["register_username"] = ""
    return _redirect("/login")


# ---------------------------------------------------------------------------
# Routes & Pages
# ---------------------------------------------------------------------------


@app.page("/login", title=f"Sign in — {APP_NAME}", public=True)
def login_page(request=None):
    if current_user.get() is not None:
        return _redirect("/")

    err_banner = _error_alert(str(LoginState.error or ""))

    card = ShadCard(
        VStack(
            Heading("Sign in to Vellum", level=1, class_name="text-2xl font-bold tracking-tight"),
            Text(
                "Enter your credentials to review agreements and access the founder workspace.",
                class_name="text-sm text-muted-foreground",
            ),
            gap="xs",
        ),
        err_banner,
        Form(
            VStack(
                Input(
                    label="Email address",
                    type="email",
                    name="username",
                    value=LoginState.username,
                    placeholder="you@company.com",
                    required=True,
                ),
                Input(
                    label="Password",
                    type="password",
                    name="password",
                    placeholder="Your password",
                    required=True,
                ),
                Button(
                    "Sign in",
                    type="submit",
                    variant="primary",
                    full_width=True,
                    class_name="mt-1",
                ),
                gap="md",
            ),
            on_submit=LoginState.login,
        ),
        Divider(),
        Flex(
            Text("New to Vellum?", class_name="text-sm text-muted-foreground"),
            Link(
                "Create an account",
                href="/register",
                class_name="text-sm font-semibold text-primary hover:underline no-underline",
            ),
            justify="center",
            align="center",
            gap="xs",
            wrap=True,
        ),
        ShadAlert(
            Text(
                f"Demo founder account: {DEMO_EMAIL} / {DEMO_PASSWORD}",
                class_name="text-xs text-muted-foreground",
            ),
            variant="default",
            class_name="bg-secondary/50 border-border/70 p-3 text-center",
        ),
        class_name="p-6 sm:p-8 bg-card border-border shadow-md space-y-5",
    )
    return _page_shell("/login", None, card, narrow=True)


@app.page("/register", title=f"Create account — {APP_NAME}", public=True)
def register_page(request=None):
    if current_user.get() is not None:
        return _redirect("/")

    err_msg = str(pdu.session_state.pop("register_error", "") or "")
    prev_email = str(pdu.session_state.get("register_username", "") or "")

    card = ShadCard(
        VStack(
            Heading("Create your Vellum account", level=1, class_name="text-2xl font-bold tracking-tight"),
            Text(
                "Register to review and execute the mutual NDA before joining the workspace.",
                class_name="text-sm text-muted-foreground",
            ),
            gap="xs",
        ),
        _error_alert(err_msg),
        Form(
            VStack(
                Input(
                    label="Email address",
                    type="email",
                    name="username",
                    value=prev_email,
                    placeholder="you@company.com",
                    required=True,
                ),
                Input(
                    label="Password (8+ characters)",
                    type="password",
                    name="password",
                    placeholder="At least 8 characters",
                    required=True,
                ),
                Button(
                    "Create account",
                    type="submit",
                    variant="primary",
                    full_width=True,
                    class_name="mt-1",
                ),
                gap="md",
            ),
            on_submit=register_user,
        ),
        Divider(),
        Flex(
            Text("Already have an account?", class_name="text-sm text-muted-foreground"),
            Link(
                "Sign in",
                href="/login",
                class_name="text-sm font-semibold text-primary hover:underline no-underline",
            ),
            justify="center",
            align="center",
            gap="xs",
            wrap=True,
        ),
        class_name="p-6 sm:p-8 bg-card border-border shadow-md space-y-5",
    )
    return _page_shell("/register", None, card, narrow=True)


@app.page("/")
def dashboard(request=None):
    user = current_user.get()
    if not user:
        return _redirect("/login")
    nda = nda_for_user(user.id)
    if nda is None:
        return _redirect("/sign")

    ideas = list_ideas()
    signed_count = count_ndas()
    mine = sum(1 for i in ideas if i["user_id"] == user.id)

    hero = Flex(
        VStack(
            Heading("Founder workspace", level=1, class_name="text-2xl sm:text-3xl font-bold tracking-tight"),
            Text(
                "Protected collaboration hub for signed founders and shared startup concepts.",
                class_name="text-sm text-muted-foreground",
            ),
            gap="xs",
        ),
        Flex(
            Badge(f"NDA {NDA_VERSION} Signed", variant="success"),
            _link_button("View agreement", "/sign"),
            align="center",
            gap="sm",
            wrap=True,
        ),
        justify="between",
        align="center",
        wrap=True,
        gap="md",
    )

    kpis = Grid(
        MetricCard(
            title="Your NDA",
            value="Signed",
            description=f"{fmt_date(nda['signed_at'])} · {nda['signer_name']}",
            icon="✓",
            color="#4E6E58",
        ),
        MetricCard(
            title="Ideas shared",
            value=str(len(ideas)),
            description=f"{mine} by you · {len(ideas)} in workspace",
            icon="✦",
        ),
        MetricCard(
            title="Agreements signed",
            value=str(signed_count),
            description=f"NDA {NDA_VERSION} · Active founders",
            icon="§",
            color="#8C4B2D",
        ),
        template_columns="repeat(auto-fit, minmax(min(100%, 220px), 1fr))",
        gap="md",
    )

    with Box(class_name="w-full") as workspace_tabs:
        tab_ideas, tab_nda = pdu.tabs(
            ["Idea board", "Your agreement"],
            variant="pill",
            key="vellum_workspace_tab",
        )
        tab_ideas.children.append(_ideas_panel(user, ideas))
        tab_nda.children.append(_nda_panel(user, nda))

    return _page_shell(
        "/",
        user,
        hero,
        kpis,
        workspace_tabs,
        _add_idea_modal(),
        _edit_idea_modal(user),
        _delete_idea_modal(user),
    )


@app.page("/sign")
def sign_page(request=None):
    user = current_user.get()
    if not user:
        return _redirect("/login")
    nda = nda_for_user(user.id)
    if nda is not None:
        return _page_shell("/sign", user, _certificate_panel(user, nda))

    header = Flex(
        VStack(
            Heading("Review & sign the NDA", level=1, class_name="text-2xl sm:text-3xl font-bold tracking-tight"),
            Text(
                "Read the Mutual Non-Disclosure Agreement carefully and execute your handwritten signature to unlock the workspace.",
                class_name="text-sm text-muted-foreground",
            ),
            gap="xs",
        ),
        Badge(f"Version {NDA_VERSION} · Required", variant="warning"),
        justify="between",
        align="center",
        wrap=True,
        gap="md",
    )

    agreement_card = ShadCard(
        Flex(
            Heading("Mutual Non-Disclosure Agreement", level=2, class_name="text-lg font-semibold"),
            Badge(NDA_VERSION, variant="outline"),
            justify="between",
            align="center",
            wrap=True,
            gap="sm",
        ),
        Divider(),
        VStack(*_agreement_paragraphs(), gap="sm"),
        class_name="p-6 sm:p-7 bg-card border-border shadow-sm space-y-4",
    )

    form_card = ShadCard(
        VStack(
            Heading("Execute agreement", level=2, class_name="text-lg font-semibold"),
            Text(
                "Your legal name, signature image, timestamp, and document hash are stored in the audit record.",
                class_name="text-xs text-muted-foreground",
            ),
            gap="xs",
        ),
        _error_alert(str(NDAState.error or "")),
        Form(
            VStack(
                Input(
                    label="Full legal name",
                    name="signer_name",
                    value=NDAState.signer_name,
                    placeholder="Ada Lovelace",
                    required=True,
                ),
                Input(
                    label="Title & company",
                    name="signer_title",
                    value=NDAState.signer_title,
                    placeholder="Founder & CEO, Analytical Engines",
                ),
                VStack(
                    Label("Handwritten signature"),
                    Text(
                        "Draw with mouse or finger inside the signature box.",
                        class_name="text-xs text-muted-foreground",
                    ),
                    CanvasBoard(
                        width=540,
                        height=180,
                        stroke_color="#231B15",
                        line_width=2,
                        background="#FFFFFF",
                        clear_button=True,
                        clear_label="Clear signature",
                        input_name="signature_data",
                    ),
                    gap="xs",
                ),
                Checkbox(
                    label="I accept the agreement terms",
                    name="agree",
                    value="1",
                    checked=bool(NDAState.agree),
                    class_name="inline-flex items-center gap-2.5 cursor-pointer select-none",
                ),
                Button(
                    "Sign and enter workspace",
                    type="submit",
                    variant="primary",
                    full_width=True,
                ),
                gap="md",
            ),
            on_submit=NDAState.sign,
        ),
        class_name="p-6 sm:p-7 bg-card border-border shadow-sm space-y-4",
    )

    layout = Grid(
        agreement_card,
        form_card,
        template_columns="repeat(auto-fit, minmax(min(100%, 400px), 1fr))",
        gap="lg",
        class_name="items-start",
    )

    return _page_shell("/sign", user, header, layout)


# ---------------------------------------------------------------------------
# Workspace tab panels & certificate view
# ---------------------------------------------------------------------------


ADD_IDEA_MODAL_ID = "vellum-add-idea-modal"


def _validate_idea_fields(title: str, market: str, body: str, link: str):
    """Validate and normalize idea form inputs across create and edit flows."""
    t = str(title or "").strip()
    m = str(market or "").strip()
    b = str(body or "").strip()
    l = str(link or "").strip()

    if len(t) > 120:
        return t, m, b, l, "Title is too long (maximum 120 characters)."
    if len(m) > 80:
        return t, m, b, l, "Market is too long (maximum 80 characters)."
    if not b:
        return t, m, b, l, "Your idea can't be empty."
    if len(b) > 800:
        return t, m, b, l, "Idea is too long (maximum 800 characters)."
    if l and not valid_idea_link(l):
        return t, m, b, l, "Link must be a valid http/https URL."
    return t, m, b, l, ""


def _idea_form_body(
    *,
    subtitle: str,
    err_msg: str,
    title_name: str,
    title_val: str,
    market_name: str,
    market_val: str,
    body_name: str,
    body_val: str,
    link_name: str,
    link_val: str,
    submit_label: str,
    cancel_btn,
    on_submit,
):
    return VStack(
        Text(subtitle, class_name="text-xs text-muted-foreground"),
        _error_alert(err_msg),
        Form(
            VStack(
                Input(
                    label="Idea title",
                    name=title_name,
                    value=title_val,
                    placeholder="e.g. Hardware-backed NDA data room",
                    required=True,
                ),
                Input(
                    label="Market",
                    name=market_name,
                    value=market_val,
                    placeholder="e.g. FinTech, AI Infrastructure, ClimateTech",
                    required=True,
                ),
                TextArea(
                    label="Startup concept or update",
                    name=body_name,
                    value=body_val,
                    rows=4,
                    placeholder="What are you building, validating, or looking to explore under NDA?",
                    required=True,
                ),
                Input(
                    label="Reference link (optional)",
                    name=link_name,
                    value=link_val,
                    placeholder="https://deck.vellum.app/seed-memo",
                ),
                Flex(
                    cancel_btn,
                    Button(submit_label, type="submit", variant="primary"),
                    justify="end",
                    align="center",
                    gap="sm",
                    class_name="pt-2",
                ),
                gap="md",
            ),
            on_submit=on_submit,
        ),
        gap="md",
    )


def _add_idea_modal():
    err_msg = str(IdeaState.error or "").strip()
    has_err = bool(err_msg)
    cancel_btn = (
        Button("Cancel", type="button", variant="outline", on_click=IdeaState.clear_error)
        if has_err
        else Button("Cancel", type="button", variant="outline", data_pdu_modal_close=ADD_IDEA_MODAL_ID)
    )
    return Modal(
        _idea_form_body(
            subtitle="Shared privately with signed founders inside this NDA workspace.",
            err_msg=err_msg,
            title_name="idea_title",
            title_val=IdeaState.idea_title,
            market_name="idea_market",
            market_val=IdeaState.idea_market,
            body_name="idea_body",
            body_val=IdeaState.idea_body,
            link_name="idea_link",
            link_val=IdeaState.idea_link,
            submit_label="Post idea",
            cancel_btn=cancel_btn,
            on_submit=IdeaState.post,
        ),
        id=ADD_IDEA_MODAL_ID,
        title="Add a new idea",
        client=not has_err,
        is_open=has_err,
        on_close=IdeaState.clear_error if has_err else None,
        size="md",
    )


def _edit_idea_modal(user):
    editing_id = str(IdeaState.editing_id or "").strip()
    if not editing_id:
        return None
    target = get_idea(editing_id)
    if not target or target["user_id"] != user.id:
        return None
    err_msg = str(IdeaState.edit_error or "").strip()
    return Modal(
        _idea_form_body(
            subtitle="Update the title, market, pitch, or reference link for this idea.",
            err_msg=err_msg,
            title_name="edit_title",
            title_val=IdeaState.edit_title,
            market_name="edit_market",
            market_val=IdeaState.edit_market,
            body_name="edit_body",
            body_val=IdeaState.edit_body,
            link_name="edit_link",
            link_val=IdeaState.edit_link,
            submit_label="Save changes",
            cancel_btn=Button(
                "Cancel",
                type="button",
                variant="outline",
                on_click=IdeaState.cancel_edit,
            ),
            on_submit=IdeaState.save_edit,
        ),
        id="vellum-edit-idea-modal",
        title="Edit idea",
        is_open=True,
        on_close=IdeaState.cancel_edit,
        size="md",
    )


def _delete_idea_modal(user):
    del_id = str(IdeaState.confirm_delete_id or "").strip()
    if not del_id:
        return None
    target = get_idea(del_id)
    if not target or target["user_id"] != user.id:
        return None
    return Modal(
        VStack(
            Text(
                f'Permanently remove "{_display_title(target)}" from the NDA workspace? This cannot be undone.',
                class_name="text-sm leading-relaxed text-foreground",
            ),
            Flex(
                Button(
                    "Cancel",
                    type="button",
                    variant="outline",
                    on_click=IdeaState.cancel_delete,
                ),
                Button(
                    "Delete idea",
                    type="button",
                    variant="danger",
                    on_click=IdeaState.delete,
                    vals={"idea_id": del_id},
                ),
                justify="end",
                align="center",
                gap="sm",
                class_name="pt-2",
            ),
            gap="md",
        ),
        id="vellum-delete-idea-modal",
        title="Delete idea",
        is_open=True,
        on_close=IdeaState.cancel_delete,
        size="sm",
    )


def _ideas_panel(user, ideas):
    filter_q = str(IdeaState.filter_q or "")
    filter_market = str(IdeaState.filter_market or ALL_MARKETS)
    filter_scope = str(IdeaState.filter_scope or "all")

    markets = list_markets()
    filtered = filter_ideas(ideas, user.id, q=filter_q, market=filter_market, scope=filter_scope)
    has_active_filters = bool(filter_q.strip()) or filter_market != ALL_MARKETS or filter_scope != "all"

    count_text = (
        f"{len(filtered)} of {len(ideas)} shown"
        if has_active_filters
        else f"{len(ideas)} total"
    )

    toolbar = Flex(
        Flex(
            Heading("Shared ideas", level=2, class_name="text-lg font-semibold"),
            Badge(count_text, variant="secondary"),
            align="center",
            gap="sm",
            wrap=True,
        ),
        Button(
            "+ Add idea",
            type="button",
            variant="primary",
            data_pdu_modal=ADD_IDEA_MODAL_ID,
            class_name="shrink-0 whitespace-nowrap",
        ),
        justify="between",
        align="center",
        wrap=True,
        gap="sm",
    )

    clear_btn = (
        Button(
            "Clear",
            type="button",
            variant="outline",
            on_click=IdeaState.clear_filters,
            class_name="shrink-0 whitespace-nowrap",
        )
        if has_active_filters
        else None
    )

    filter_bar = ShadCard(
        Form(
            Flex(
                Box(
                    Input(
                        name="filter_q",
                        value=filter_q,
                        placeholder="Search title, market, or pitch...",
                        aria_label="Search ideas",
                    ),
                    class_name="flex-1 min-w-[200px]",
                ),
                Box(
                    Select(
                        options=[
                            {"value": ALL_MARKETS, "label": "All markets"},
                            *[{"value": m, "label": m} for m in markets],
                        ],
                        value=filter_market,
                        placeholder=None,
                        name="filter_market",
                        aria_label="Filter by market",
                        on_change=IdeaState.apply_filters,
                        include="closest form",
                    ),
                    class_name="w-full sm:w-44",
                ),
                Box(
                    Select(
                        options=[
                            {"value": "all", "label": "All founders"},
                            {"value": "mine", "label": "My ideas"},
                        ],
                        value=filter_scope,
                        placeholder=None,
                        name="filter_scope",
                        aria_label="Filter by founder",
                        on_change=IdeaState.apply_filters,
                        include="closest form",
                    ),
                    class_name="w-full sm:w-40",
                ),
                Button(
                    "Filter",
                    type="submit",
                    variant="secondary",
                    class_name="shrink-0 whitespace-nowrap",
                ),
                clear_btn,
                align="center",
                wrap=True,
                gap="sm",
            ),
            on_submit=IdeaState.apply_filters,
        ),
        class_name="p-3.5 bg-background/60 border-border shadow-xs",
    )

    if filtered:
        feed = Grid(
            *[_idea_row(idea, user) for idea in filtered],
            template_columns="repeat(auto-fill, minmax(min(100%, 300px), 1fr))",
            gap="md",
        )
    elif ideas:
        feed = Empty(
            "No ideas match your filters",
            "Try clearing your search or selecting another market.",
            None,
            Button(
                "Clear filters",
                type="button",
                variant="outline",
                on_click=IdeaState.clear_filters,
            ),
        )
    else:
        feed = Empty(
            "No ideas shared yet",
            "Click Add idea to share the first startup concept under NDA.",
            None,
            Button(
                "+ Add idea",
                type="button",
                variant="primary",
                data_pdu_modal=ADD_IDEA_MODAL_ID,
            ),
        )

    return VStack(toolbar, filter_bar, feed, gap="md")


def _idea_row(idea, user):
    is_mine = idea["user_id"] == user.id
    author = idea["author"] or "Founder"
    market = (idea.get("market") or "").strip()
    title = _display_title(idea)
    stamp = fmt_date(idea["created_at"])

    badges_left = HStack(
        Badge(market, variant="outline") if market else None,
        Badge("You", variant="secondary") if is_mine else None,
        align="center",
        gap="xs",
        wrap=True,
    )
    top_row = Flex(
        badges_left,
        Text(stamp, class_name="text-xs text-muted-foreground shrink-0"),
        justify="between",
        align="center",
        gap="xs",
    )

    link = (idea.get("link") or "").strip()
    link_node = (
        Link(
            f"Open {link_domain(link)} →",
            href=link,
            target="_blank",
            rel="noopener noreferrer",
            class_name="inline-flex items-center text-xs font-medium text-primary hover:underline no-underline shrink-0",
        )
        if link and valid_idea_link(link)
        else None
    )

    author_row = HStack(
        Avatar(name=author, size="sm"),
        Text(author, class_name="text-xs font-medium text-foreground truncate max-w-[140px]"),
        align="center",
        gap="xs",
    )

    owner_actions = (
        Flex(
            Button(
                "Edit",
                type="button",
                variant="outline",
                size="sm",
                on_click=IdeaState.start_edit,
                vals={"idea_id": idea["id"]},
            ),
            Button(
                "Delete",
                type="button",
                variant="outline",
                size="sm",
                on_click=IdeaState.ask_delete,
                vals={"idea_id": idea["id"]},
                class_name="text-destructive border-destructive/30 hover:bg-destructive/10",
            ),
            align="center",
            gap="xs",
        )
        if is_mine
        else None
    )

    footer = VStack(
        Flex(
            author_row,
            link_node,
            justify="between",
            align="center",
            wrap=True,
            gap="xs",
        ),
        Flex(owner_actions, justify="end", align="center") if owner_actions else None,
        gap="sm",
        class_name="pt-3 border-t border-border/60",
    )

    return ShadCard(
        VStack(
            top_row,
            Heading(title, level=3, class_name="text-base font-semibold tracking-tight leading-snug"),
            Paragraph(
                idea["body"],
                class_name="text-sm leading-relaxed text-muted-foreground whitespace-pre-wrap break-words",
            ),
            gap="sm",
        ),
        footer,
        class_name="p-5 bg-background/70 border-border h-full flex flex-col justify-between gap-4",
    )


def _nda_panel(user, nda):
    sig = nda.get("signature_data") or ""
    signer = nda.get("signer_name") or user.username
    title = nda.get("signer_title") or "Verified founder"

    summary = ShadCard(
        Flex(
            VStack(
                Heading("Signed NDA record", level=2, class_name="text-lg font-semibold"),
                Text(
                    f"Version {NDA_VERSION} · Executed {fmt_time(nda['signed_at'])}",
                    class_name="text-xs text-muted-foreground",
                ),
                gap="xs",
            ),
            Badge("Verified", variant="success"),
            justify="between",
            align="center",
            wrap=True,
            gap="sm",
        ),
        Grid(
            _kv_block("Signer", signer),
            _kv_block("Role & company", title),
            _kv_block("Signed on", fmt_time(nda["signed_at"])),
            _kv_block("SHA-256 Digest", nda["document_hash"], mono=True),
            template_columns="repeat(auto-fit, minmax(min(100%, 220px), 1fr))",
            gap="sm",
        ),
        VStack(
            Text(
                "Captured signature",
                class_name="text-xs font-medium uppercase tracking-wider text-muted-foreground",
            ),
            _signature_box(sig, signer),
            gap="xs",
        ),
        Flex(
            _link_button("Open full certificate", "/sign", primary=True),
            justify="end",
            align="center",
        ),
        class_name="p-5 sm:p-6 bg-background/50 border-border space-y-5",
    )

    terms_box = ShadCard(
        Heading(
            f"Agreement text ({NDA_VERSION})",
            level=3,
            class_name="text-base font-semibold",
        ),
        Box(
            VStack(*_agreement_paragraphs(), gap="sm"),
            class_name="max-h-72 overflow-y-auto rounded-lg border border-border/70 bg-background/60 p-4",
        ),
        class_name="p-5 sm:p-6 bg-background/50 border-border space-y-3",
    )

    return VStack(summary, terms_box, gap="md")


def _certificate_panel(user, nda):
    sig = nda.get("signature_data") or ""
    signer = nda.get("signer_name") or user.username
    title = nda.get("signer_title") or "Verified founder"

    return ShadCard(
        Flex(
            VStack(
                Heading("Executed Non-Disclosure Agreement", level=1, class_name="text-2xl font-bold tracking-tight"),
                Text(
                    f"Signed by {signer} on {fmt_time(nda['signed_at'])}",
                    class_name="text-sm text-muted-foreground",
                ),
                gap="xs",
            ),
            Badge(f"Verified · {NDA_VERSION}", variant="success"),
            justify="between",
            align="center",
            wrap=True,
            gap="md",
        ),
        Divider(),
        Grid(
            _kv_block("Legal name", signer),
            _kv_block("Title & company", title),
            _kv_block("Executed timestamp", fmt_time(nda["signed_at"])),
            _kv_block("SHA-256 Digest", nda["document_hash"], mono=True),
            template_columns="repeat(auto-fit, minmax(min(100%, 320px), 1fr))",
            gap="md",
        ),
        VStack(
            Text(
                "Handwritten signature on file",
                class_name="text-xs font-medium uppercase tracking-wider text-muted-foreground",
            ),
            _signature_box(sig, signer),
            gap="xs",
        ),
        Flex(
            _link_button("Back to workspace", "/", primary=True),
            justify="end",
            align="center",
        ),
        class_name="p-6 sm:p-8 bg-card border-border shadow-sm space-y-6 max-w-4xl mx-auto",
    )


# ---------------------------------------------------------------------------
# Reactive Server State
# ---------------------------------------------------------------------------


class NDAState(State):
    __api__ = False
    __actions__ = ("sign",)
    __input_fields__ = ("signer_name", "signer_title", "signature_data", "agree")
    __private_fields__ = ("signature_data",)

    signer_name: str = ""
    signer_title: str = ""
    signature_data: str = ""
    agree: bool = False
    error: str = ""

    def sign(self):
        user = current_user.get()
        if not user:
            return _redirect("/login")
        name = str(self.signer_name or "").strip()
        title = str(self.signer_title or "").strip()
        sig = str(self.signature_data or "")
        agree = bool(self.agree)

        if not name:
            self.error = "Full legal name is required."
            self.agree = False
            self.signature_data = ""
            return
        if not agree:
            self.error = "Please accept the agreement terms before signing."
            self.agree = False
            self.signature_data = ""
            return
        if nda_for_user(user.id):
            self.error = "You already have a signed NDA on file."
            self.agree = False
            self.signature_data = ""
            return
        if not signature_has_ink(sig):
            self.error = "Please draw your signature before signing."
            self.agree = False
            self.signature_data = ""
            return
        if len(sig) > MAX_SIG_BYTES:
            self.error = "Signature image is too large."
            self.agree = False
            self.signature_data = ""
            return

        save_nda(user.id, user.email, name, title, sig, client_ip(), user_agent())

        self.signer_name = ""
        self.signer_title = ""
        self.signature_data = ""
        self.agree = False
        self.error = ""

        return _redirect("/")


class IdeaState(State):
    __api__ = False
    __actions__ = (
        "post",
        "clear_error",
        "start_edit",
        "cancel_edit",
        "save_edit",
        "ask_delete",
        "cancel_delete",
        "delete",
        "apply_filters",
        "clear_filters",
    )
    __input_fields__ = (
        "idea_title",
        "idea_market",
        "idea_body",
        "idea_link",
        "edit_title",
        "edit_market",
        "edit_body",
        "edit_link",
        "filter_q",
        "filter_market",
        "filter_scope",
    )
    __private_fields__ = ()

    idea_title: str = ""
    idea_market: str = ""
    idea_body: str = ""
    idea_link: str = ""
    editing_id: str = ""
    edit_title: str = ""
    edit_market: str = ""
    edit_body: str = ""
    edit_link: str = ""
    edit_error: str = ""
    confirm_delete_id: str = ""
    filter_q: str = ""
    filter_market: str = ALL_MARKETS
    filter_scope: str = "all"
    error: str = ""

    def clear_error(self):
        self.error = ""

    def start_edit(self, idea_id: str = ""):
        user = current_user.get()
        if not user:
            return _redirect("/login")
        row = get_idea(str(idea_id or "").strip())
        if not row or row["user_id"] != user.id:
            return
        self.editing_id = row["id"]
        self.edit_title = row.get("title") or ""
        self.edit_market = row.get("market") or ""
        self.edit_body = row.get("body") or ""
        self.edit_link = row.get("link") or ""
        self.edit_error = ""

    def cancel_edit(self):
        self.editing_id = ""
        self.edit_title = ""
        self.edit_market = ""
        self.edit_body = ""
        self.edit_link = ""
        self.edit_error = ""

    def save_edit(self):
        user = current_user.get()
        if not user:
            return _redirect("/login")
        if not nda_for_user(user.id):
            return _redirect("/sign")
        idea_id = str(self.editing_id or "").strip()
        row = get_idea(idea_id)
        if not row or row["user_id"] != user.id:
            self.cancel_edit()
            return

        title, market, body, link, err = _validate_idea_fields(
            self.edit_title, self.edit_market, self.edit_body, self.edit_link
        )
        if err:
            self.edit_error = err
            return

        update_idea(idea_id, user.id, body, link or None, title=title, market=market)
        if self.filter_market != ALL_MARKETS and self.filter_market not in list_markets():
            self.filter_market = ALL_MARKETS
        self.cancel_edit()

    def ask_delete(self, idea_id: str = ""):
        user = current_user.get()
        if not user:
            return _redirect("/login")
        row = get_idea(str(idea_id or "").strip())
        if not row or row["user_id"] != user.id:
            return
        self.confirm_delete_id = row["id"]

    def cancel_delete(self):
        self.confirm_delete_id = ""

    def delete(self, idea_id: str = ""):
        user = current_user.get()
        if not user:
            return _redirect("/login")
        if not nda_for_user(user.id):
            return _redirect("/sign")
        target_id = str(idea_id or self.confirm_delete_id or "").strip()
        if target_id:
            delete_idea(target_id, user.id)
            if self.editing_id == target_id:
                self.cancel_edit()
        self.confirm_delete_id = ""
        if self.filter_market != ALL_MARKETS and self.filter_market not in list_markets():
            self.filter_market = ALL_MARKETS

    def apply_filters(self):
        return

    def clear_filters(self):
        self.filter_q = ""
        self.filter_market = ALL_MARKETS
        self.filter_scope = "all"

    def post(self):
        user = current_user.get()
        if not user:
            return _redirect("/login")
        if not nda_for_user(user.id):
            self.error = "Sign your NDA before posting ideas."
            return _redirect("/sign")

        title, market, body, link, err = _validate_idea_fields(
            self.idea_title, self.idea_market, self.idea_body, self.idea_link
        )
        if err:
            self.error = err
            return

        create_idea(user.id, user.email, body, link or None, title=title, market=market)
        self.idea_title = ""
        self.idea_market = ""
        self.idea_body = ""
        self.idea_link = ""
        self.error = ""
        return _redirect("/")


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", "8000")))
