"""End-to-end tests for the Vellum NDA Sign App.

Exercises the real PyDataUI request engine (no live HTTP server): login,
NDA signing with a canvas signature, startup idea posting, and SQLite
persistence. Run with:

    .venv/bin/python -m pytest tests/test_vellum_app.py -v
"""
from __future__ import annotations

import base64
import io
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from PIL import Image, ImageDraw

# Point the app at a throwaway database before importing the application.
os.environ.setdefault("VELLUM_DB", tempfile.mkdtemp(prefix="vellum-test-") + "/vellum.db")
os.environ.setdefault("PYDATAUI_AUTH_SECRET", "test-secret-key-for-vellum-tests-32bytes!!")
os.environ.setdefault("VELLUM_DEMO_EMAIL", "founder@vellum.app")
os.environ.setdefault("VELLUM_DEMO_PASSWORD", "vellum-demo-2026!")

import anyio  # noqa: E402

import app as nda_app  # noqa: E402

APP = nda_app.app
DB_PATH = nda_app.DB_PATH
DEMO_EMAIL = nda_app.DEMO_EMAIL
DEMO_PASSWORD = nda_app.DEMO_PASSWORD

csrf_re = re.compile(r'name="pdu-csrf-token" content="([^"]+)"')
cookie_re = re.compile(r"(pdu-session=[^;]*)")


def call(method, path, body="", headers=None, query=""):
    return anyio.run(
        APP._engine.dispatch_request, method, path, query, headers or {}, body
    )


def html(path, cookie=None):
    extra = {"Accept": "text/html"}
    if cookie:
        extra["Cookie"] = cookie
    status, body, headers = call("GET", path, headers=extra)
    return status, body, headers


def csrf_token(body):
    m = re.findall(r'<meta name="pdu-csrf-token" content="([^"]+)"', body)
    assert m, "CSRF token missing from page"
    return m[0]


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_tables():
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute("DELETE FROM ndas")
        con.execute("DELETE FROM ideas")
        con.commit()
    finally:
        con.close()
    yield


def session_cookie(headers):
    m = cookie_re.search(headers.get("set-cookie") or "")
    assert m, "Set-Cookie missing"
    return m.group(1)


def signed_in_cookie(username=DEMO_EMAIL, password=DEMO_PASSWORD):
    """Log in as the given user (demo founder by default) and return (cookie, csrf)."""
    status, body, headers = html("/login")
    assert status == 200, body
    cookie = session_cookie(headers)
    token = csrf_token(body)
    form = urlencode({"username": username, "password": password})
    s, b, h = call(
        "POST",
        "/_pdu/event/LoginState/login",
        body=form,
        headers={
            "Cookie": cookie,
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200, b
    assert h.get("hx-redirect") == "/", h
    return session_cookie(h), None


def drawn_signature_data_url():
    im = Image.new("RGBA", (640, 230), (253, 252, 248, 255))
    d = ImageDraw.Draw(im)
    d.line([(30, 115), (290, 115)], fill=(193, 95, 60, 255), width=5)
    d.line([(30, 115), (60, 150)], fill=(193, 95, 60, 255), width=5)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def blank_signature_data_url():
    im = Image.new("RGBA", (640, 230), (253, 252, 248, 255))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def nda_count():
    con = sqlite3.connect(DB_PATH)
    try:
        return con.execute("SELECT COUNT(*) FROM ndas").fetchone()[0]
    finally:
        con.close()


def idea_count():
    con = sqlite3.connect(DB_PATH)
    try:
        return con.execute("SELECT COUNT(*) FROM ideas").fetchone()[0]
    finally:
        con.close()


def post_sign(cookie, token, *, agree=True, title="Founder", name="Ada Lovelace"):
    form = urlencode(
        {
            "signer_name": name,
            "signer_title": title,
            "signature_data": drawn_signature_data_url(),
            "agree": "1" if agree else "0",
        }
    )
    return call(
        "POST",
        "/_pdu/event/NDAState/sign",
        body=form,
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )


def test_anonymous_root_redirects_to_login():
    status, _, headers = html("/")
    assert status == 303
    assert "/login" in headers["location"]


def test_login_page_renders():
    status, body, _ = html("/login")
    assert status == 200
    assert "Email address" in body
    assert "Password" in body
    assert DEMO_EMAIL in body


def test_register_page_renders():
    status, body, _ = html("/register")
    assert status == 200
    assert "Create your Vellum account" in body
    assert "Email address" in body
    assert "Password" in body


def test_register_and_login_new_user():
    import json as _json

    status, body, headers = html("/register")
    assert status == 200
    cookie = session_cookie(headers)
    token = csrf_token(body)
    new_email = "newfounder@vellum.app"
    s, b, h = call(
        "POST",
        "/api/auth/register",
        body=_json.dumps({"username": new_email, "password": "NewUser-2026!"}),
        headers={
            "Cookie": cookie,
            "X-CSRF-Token": token,
            "Content-Type": "application/json",
        },
    )
    assert s == 200, b

    # Now log in with the new account.
    _, body, headers = html("/login")
    cookie = session_cookie(headers)
    token = csrf_token(body)
    form = urlencode({"username": new_email, "password": "NewUser-2026!"})
    s, b, h = call(
        "POST",
        "/_pdu/event/LoginState/login",
        body=form,
        headers={
            "Cookie": cookie,
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200 and h.get("hx-redirect") == "/", (s, h)


def test_wrong_password_shows_error():
    _, body, headers = html("/login")
    cookie = session_cookie(headers)
    token = csrf_token(body)
    form = urlencode({"username": DEMO_EMAIL, "password": "wrong-password"})
    s, b, _ = call(
        "POST",
        "/_pdu/event/LoginState/login",
        body=form,
        headers={
            "Cookie": cookie,
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert "Invalid" in b or "error" in b.lower()


def test_login_success_redirects_home():
    cookie, _ = signed_in_cookie()
    status, _, headers = html("/", cookie=cookie)
    assert status == 303
    assert "/sign" in headers["location"]


def test_sign_page_renders_with_canvas():
    cookie, _ = signed_in_cookie()
    status, body, _ = html("/sign", cookie=cookie)
    assert status == 200
    assert "sign the NDA" in body
    assert "Draw with mouse or finger" in body
    assert "I accept the agreement terms" in body
    assert "data-pdu-island" in body


def test_blank_signature_is_rejected():
    cookie, _ = signed_in_cookie()
    _, body, _ = html("/sign", cookie=cookie)
    token = csrf_token(body)
    sig = blank_signature_data_url()
    form = urlencode(
        {
            "signer_name": "Ada Lovelace",
            "signer_title": "Founder",
            "signature_data": sig,
            "agree": "1",
        }
    )
    s, b, h = call(
        "POST",
        "/_pdu/event/NDAState/sign",
        body=form,
        headers={
            "Cookie": cookie,
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert h.get("hx-redirect") is None, "blank signature must not redirect"
    assert "Please draw your signature before signing." in b
    assert re.search(r'role=["\']alert["\']', b)


def test_signed_nda_redirects_to_dashboard():
    cookie, _ = signed_in_cookie()
    _, body, _ = html("/sign", cookie=cookie)
    token = csrf_token(body)
    s, b, h = post_sign(cookie, token)
    assert s == 200, b
    assert h.get("hx-redirect") == "/", h
    assert nda_count() == 1

    status, dbody, _ = html("/", cookie=cookie)
    assert status == 200
    assert "Ada Lovelace" in dbody
    assert "Executed" in dbody


def test_post_startup_idea_with_link():
    cookie, _ = signed_in_cookie()
    _, body, _ = html("/sign", cookie=cookie)
    token = csrf_token(body)
    s, b, h = post_sign(cookie, token)
    assert h.get("hx-redirect") == "/"

    _, body, _ = html("/", cookie=cookie)
    token = csrf_token(body)
    form = urlencode(
        {
            "idea_body": "A privacy-first video notes app for founders.",
            "idea_link": "https://example.com/deck",
        }
    )
    s, b, h = call(
        "POST",
        "/_pdu/event/IdeaState/post",
        body=form,
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200, b
    assert h.get("hx-redirect") == "/", h
    assert idea_count() >= 1

    status, dbody, _ = html("/", cookie=cookie)
    assert status == 200
    assert "privacy-first video notes app" in dbody
    assert "example.com" in dbody


def test_idea_without_nda_is_gated():
    nda_app.auth.add_user(
        "nosign@vellum.app", "n0sign-2026!", email="nosign@vellum.app", roles=["founder"]
    )
    # Obtain a session + CSRF token for the new user first.
    s, b, h = html("/login")
    assert s == 200, b
    cookie = session_cookie(h)
    token = csrf_token(b)
    form = urlencode({"username": "nosign@vellum.app", "password": "n0sign-2026!"})
    s, b, h = call(
        "POST",
        "/_pdu/event/LoginState/login",
        body=form,
        headers={
            "Cookie": cookie,
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200, b
    cookie = session_cookie(h)
    _, body, _ = html("/sign", cookie=cookie)
    token = csrf_token(body)
    form = urlencode({"idea_body": "x", "idea_link": "https://example.com"})
    s, b, h = call(
        "POST",
        "/_pdu/event/IdeaState/post",
        body=form,
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert h.get("hx-redirect") == "/sign", h


def test_ideas_render_as_html_cards_without_double_escaping():
    cookie, _ = signed_in_cookie()
    _, body, _ = html("/sign", cookie=cookie)
    token = csrf_token(body)
    s, _, h = post_sign(cookie, token, name="O'Connor & Co", title="Founder & CEO")
    assert s == 200 and h.get("hx-redirect") == "/"

    _, body, _ = html("/", cookie=cookie)
    token = csrf_token(body)
    form = urlencode(
        {
            "idea_body": 'Notes & roadmap for "Vellum"',
            "idea_link": "https://example.com/roadmap",
        }
    )
    s, _, h = call(
        "POST",
        "/_pdu/event/IdeaState/post",
        body=form,
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200 and h.get("hx-redirect") == "/"

    status, dbody, _ = html("/", cookie=cookie)
    assert status == 200
    assert "Notes &amp; roadmap" in dbody
    assert "&lt;div" not in dbody
    assert 'white-space="' not in dbody
    assert "O&#x27;Connor &amp; Co" in dbody
    assert "&amp;amp;" not in dbody
    assert re.search(r'href=["\']https://example\.com/roadmap["\']', dbody)


def test_register_form_submission():
    status, body, headers = html("/register")
    assert status == 200
    cookie = session_cookie(headers)
    token = csrf_token(body)
    m = re.search(r'hx-post=["\'](/_pdu/event/ActionState/[^"\']+)["\']', body)
    assert m, "Register form must target ActionState endpoint"
    ep = m.group(1)

    # Short password rejected with preserved email
    bad = urlencode({"username": "formuser@vellum.app", "password": "short"})
    s, b, h = call(
        "POST",
        ep,
        body=bad,
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert h.get("hx-redirect") is None
    assert "at least 8 characters" in b
    assert re.search(r'value=["\']formuser@vellum\.app["\']', b)

    # Valid registration redirects cleanly to /login
    good = urlencode({"username": "formuser@vellum.app", "password": "ValidUser-2026!"})
    s, b, h = call(
        "POST",
        ep,
        body=good,
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200 and h.get("hx-redirect") == "/login", (s, b, h)


def test_pure_pydataui_without_custom_assets():
    src = Path(nda_app.__file__).read_text(encoding="utf-8")
    assert "RawHtml" not in src
    assert "custom_css" not in src
    assert "<script" not in src.lower()
    assert "<style" not in src.lower()
    assert 'theme="claude_retro"' in src


def test_layout_and_navigation_semantics():
    _, login_body, _ = html("/login")
    assert "pdu-navbar" in login_body
    assert re.search(r'href=["\']/register["\']', login_body)
    assert "#C85A32" in login_body or "#c85a32" in login_body.lower()

    _, reg_body, _ = html("/register")
    assert "pdu-navbar" in reg_body
    assert "Create your Vellum account" in reg_body
    assert re.search(r'href=["\']/login["\']', reg_body)

    cookie, _ = signed_in_cookie()
    _, sign_body, _ = html("/sign", cookie=cookie)
    assert "repeat({" not in sign_body
    assert "pdu-navbar" in sign_body
    assert "pdu-grid" in sign_body

    token = csrf_token(sign_body)
    post_sign(cookie, token)

    _, cert_body, _ = html("/sign", cookie=cookie)
    assert re.search(
        r"<a\b[^>]*href=[\"']/[\"'][^>]*>Back to workspace</a>", cert_body
    )
    assert not re.search(r"<button\b[^>]*\bhref=", cert_body)

    _, dash_body, _ = html("/", cookie=cookie)
    assert "repeat({" not in dash_body
    assert "pdu-navbar" in dash_body
    assert "Your NDA" in dash_body
    assert "Ideas shared" in dash_body
    assert "Agreements signed" in dash_body
    assert "minmax(min(100%, 220px), 1fr)" in dash_body
    assert "data-pdu-tabs" in dash_body
    assert "Idea board" in dash_body
    assert "Your agreement" in dash_body
    assert re.search(
        r"<a\b[^>]*href=[\"']/sign[\"'][^>]*>View agreement</a>", dash_body
    )
    assert not re.search(r"<button\b[^>]*\bhref=", dash_body)


def test_invalid_idea_link_preserves_body():
    cookie, _ = signed_in_cookie()
    _, body, _ = html("/sign", cookie=cookie)
    post_sign(cookie, csrf_token(body))

    _, body, _ = html("/", cookie=cookie)
    form = urlencode({"idea_body": "Keep this draft text", "idea_link": "not-a-url"})
    s, b, h = call(
        "POST",
        "/_pdu/event/IdeaState/post",
        body=form,
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": csrf_token(body),
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert h.get("hx-redirect") is None
    assert "valid http/https URL" in b
    assert "Keep this draft text" in b
    assert re.search(r'value=["\']not-a-url["\']', b)


def test_unaccepted_agreement_terms_rejected():
    cookie, _ = signed_in_cookie()
    _, body, _ = html("/sign", cookie=cookie)
    token = csrf_token(body)
    s, b, h = post_sign(cookie, token, agree=False, name="Grace Hopper")
    assert s == 200
    assert h.get("hx-redirect") is None
    assert nda_count() == 0
    assert "Please accept the agreement terms before signing." in b
    assert re.search(r'role=["\']alert["\']', b)
    assert re.search(r'value=["\']Grace Hopper["\']', b)


def test_idea_modal_title_market_and_filters():
    cookie, _ = signed_in_cookie()
    _, body, _ = html("/sign", cookie=cookie)
    post_sign(cookie, csrf_token(body))

    status, dash, _ = html("/", cookie=cookie)
    assert status == 200
    assert "+ Add idea" in dash
    assert 'data-pdu-modal="vellum-add-idea-modal"' in dash
    assert 'id="vellum-add-idea-modal"' in dash
    assert 'data-pdu-modal-panel="true"' in dash  # closed initially in client mode
    assert 'name="idea_title"' in dash
    assert 'name="idea_market"' in dash
    assert 'name="idea_body"' in dash

    # Post two projects in distinct markets
    for title, market, body_txt in [
        ("Hardware NDA Vault", "Security", "Hardware-backed keys for datarooms."),
        ("Treasury Copilot", "FinTech", "Automated B2B cash sweep."),
    ]:
        _, page_html, _ = html("/", cookie=cookie)
        form = urlencode(
            {
                "idea_title": title,
                "idea_market": market,
                "idea_body": body_txt,
                "idea_link": "",
            }
        )
        s, _, h = call(
            "POST",
            "/_pdu/event/IdeaState/post",
            body=form,
            headers={
                "Cookie": cookie,
                "HX-Request": "true",
                "X-CSRF-Token": csrf_token(page_html),
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        assert s == 200 and h.get("hx-redirect") == "/"

    _, dash, _ = html("/", cookie=cookie)
    assert "Hardware NDA Vault" in dash
    assert "Security" in dash
    assert "Treasury Copilot" in dash
    assert "FinTech" in dash
    assert "minmax(min(100%, 300px), 1fr)" in dash

    # Filter by Market
    form = urlencode({"filter_q": "", "filter_market": "FinTech", "filter_scope": "all"})
    s, filtered_html, _ = call(
        "POST",
        "/_pdu/event/IdeaState/apply_filters",
        body=form,
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": csrf_token(dash),
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert "Treasury Copilot" in filtered_html
    assert "Hardware NDA Vault" not in filtered_html

    # Filter by search query across market/body
    form = urlencode({"filter_q": "datarooms", "filter_market": "__all__", "filter_scope": "all"})
    s, search_html, _ = call(
        "POST",
        "/_pdu/event/IdeaState/apply_filters",
        body=form,
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": csrf_token(dash),
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert "Hardware NDA Vault" in search_html
    assert "Treasury Copilot" not in search_html

    # Clear filters restores both
    s, cleared_html, _ = call(
        "POST",
        "/_pdu/event/IdeaState/clear_filters",
        headers={
            "Cookie": cookie,
            "HX-Request": "true",
            "X-CSRF-Token": csrf_token(dash),
        },
    )
    assert s == 200
    assert "Hardware NDA Vault" in cleared_html
    assert "Treasury Copilot" in cleared_html


def test_idea_crud_edit_delete_and_ownership():
    cookie_a, _ = signed_in_cookie()
    _, sign_body, _ = html("/sign", cookie=cookie_a)
    post_sign(cookie_a, csrf_token(sign_body), name="Founder Alpha")

    # Create
    _, dash, _ = html("/", cookie=cookie_a)
    form = urlencode(
        {
            "idea_title": "Draft Idea",
            "idea_market": "HealthTech",
            "idea_body": "Initial clinical triage pitch.",
            "idea_link": "https://example.com/v1",
        }
    )
    s, _, h = call(
        "POST",
        "/_pdu/event/IdeaState/post",
        body=form,
        headers={
            "Cookie": cookie_a,
            "HX-Request": "true",
            "X-CSRF-Token": csrf_token(dash),
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200 and h.get("hx-redirect") == "/"

    ideas = nda_app.list_ideas()
    assert len(ideas) == 1
    idea_id = ideas[0]["id"]

    _, dash, _ = html("/", cookie=cookie_a)
    assert "Draft Idea" in dash
    assert "Edit" in dash and "Delete" in dash
    assert idea_id in dash

    # Open Edit modal
    s, edit_html, _ = call(
        "POST",
        "/_pdu/event/IdeaState/start_edit",
        body=urlencode({"idea_id": idea_id}),
        headers={
            "Cookie": cookie_a,
            "HX-Request": "true",
            "X-CSRF-Token": csrf_token(dash),
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert 'id="vellum-edit-idea-modal"' in edit_html
    assert re.search(r'value=["\']Draft Idea["\']', edit_html)
    assert re.search(r'value=["\']HealthTech["\']', edit_html)
    assert "Initial clinical triage pitch." in edit_html

    # Invalid edit preserves values and leaves DB unchanged
    bad_edit = urlencode(
        {
            "edit_title": "Draft Idea",
            "edit_market": "HealthTech",
            "edit_body": "Initial clinical triage pitch.",
            "edit_link": "ftp://invalid-link",
        }
    )
    s, bad_html, _ = call(
        "POST",
        "/_pdu/event/IdeaState/save_edit",
        body=bad_edit,
        headers={
            "Cookie": cookie_a,
            "HX-Request": "true",
            "X-CSRF-Token": csrf_token(dash),
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert 'id="vellum-edit-idea-modal"' in bad_html
    assert "valid http/https URL" in bad_html
    assert nda_app.get_idea(idea_id)["link"] == "https://example.com/v1"

    # Valid edit updates record and closes edit modal
    good_edit = urlencode(
        {
            "edit_title": "Revised Platform",
            "edit_market": "BioTech",
            "edit_body": "Updated clinical workflow.",
            "edit_link": "https://example.com/v2",
        }
    )
    s, saved_html, _ = call(
        "POST",
        "/_pdu/event/IdeaState/save_edit",
        body=good_edit,
        headers={
            "Cookie": cookie_a,
            "HX-Request": "true",
            "X-CSRF-Token": csrf_token(dash),
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert 'id="vellum-edit-idea-modal"' not in saved_html
    assert "Revised Platform" in saved_html
    assert "BioTech" in saved_html
    assert "Updated clinical workflow." in saved_html
    assert nda_app.get_idea(idea_id)["title"] == "Revised Platform"

    # Second user cannot see edit/delete controls or mutate Founder Alpha's idea
    other_email = "peerfounder@vellum.app"
    if not nda_app.store.get_user_by_username(other_email):
        nda_app.auth.add_user(
            other_email, "PeerPass-2026!", email=other_email, roles=["founder"]
        )
    cookie_b, _ = signed_in_cookie(other_email, "PeerPass-2026!")
    _, b_sign, _ = html("/sign", cookie=cookie_b)
    post_sign(cookie_b, csrf_token(b_sign), name="Peer Founder")

    _, b_dash, _ = html("/", cookie=cookie_b)
    assert "Revised Platform" in b_dash
    assert "IdeaState/start_edit" not in b_dash
    assert "IdeaState/ask_delete" not in b_dash

    b_tok = csrf_token(b_dash)
    call(
        "POST",
        "/_pdu/event/IdeaState/start_edit",
        body=urlencode({"idea_id": idea_id}),
        headers={
            "Cookie": cookie_b,
            "HX-Request": "true",
            "X-CSRF-Token": b_tok,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    call(
        "POST",
        "/_pdu/event/IdeaState/delete",
        body=urlencode({"idea_id": idea_id}),
        headers={
            "Cookie": cookie_b,
            "HX-Request": "true",
            "X-CSRF-Token": b_tok,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert nda_app.get_idea(idea_id)["title"] == "Revised Platform"

    # Owner opens Delete modal, cancels, then deletes
    _, dash, _ = html("/", cookie=cookie_a)
    tok_a = csrf_token(dash)
    s, del_prompt, _ = call(
        "POST",
        "/_pdu/event/IdeaState/ask_delete",
        body=urlencode({"idea_id": idea_id}),
        headers={
            "Cookie": cookie_a,
            "HX-Request": "true",
            "X-CSRF-Token": tok_a,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert 'id="vellum-delete-idea-modal"' in del_prompt
    assert "Revised Platform" in del_prompt

    s, canceled_html, _ = call(
        "POST",
        "/_pdu/event/IdeaState/cancel_delete",
        headers={"Cookie": cookie_a, "HX-Request": "true", "X-CSRF-Token": tok_a},
    )
    assert s == 200 and 'id="vellum-delete-idea-modal"' not in canceled_html
    assert nda_app.get_idea(idea_id) is not None

    s, deleted_html, _ = call(
        "POST",
        "/_pdu/event/IdeaState/delete",
        body=urlencode({"idea_id": idea_id}),
        headers={
            "Cookie": cookie_a,
            "HX-Request": "true",
            "X-CSRF-Token": tok_a,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert s == 200
    assert idea_count() == 0
    assert "No ideas shared yet" in deleted_html

