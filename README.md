# Vellum — NDA Signing & Founder Idea Workspace
A small, server-authoritative web application built entirely in Python with
**[PyDataUI 2.24]** (FastAPI + HTMX + Tailwind +
shadcn/ui, zero Node build).

## What it does

1. **Email/password login** — server-verified sessions (JWT + signed cookies).
2. **Account creation** — `/register` lets new users sign up (registration enabled).
3. **NDA signing** — review a Mutual Non-Disclosure Agreement, draw a signature
   on a built-in 60–120 FPS HTML5 canvas (`CanvasBoard`), and execute the NDA.
   Signed NDAs (name, title, signature PNG, document hash, IP, timestamp) are
   stored in SQLite on the server.
4. **Startup idea board** — post a startup idea as text with an optional link;
   ideas are stored server-side and shown in a feed.
4. **Dashboard** — NDA status, signature preview, idea count, and the idea feed.

Only signed users can reach the dashboard or post ideas. Unsigned users are
routed to the agreement page first.

## Design

- **Theme:** PyDataUI curated `"claude_retro"` editorial theme — warm vellum paper (`#F5EFE4`), sienna terracotta (`#C85A32`), classical serif headings, humanist body. Light mode, no external fonts.
- **Architecture:** server owns the state (auth, DB, ML-style data). UI is
  event-driven (click/submit/filter), not per-frame. Navigation is instant
  (v2.24 `instant_nav`). Payloads stay small.
- **Storage:** SQLite WAL (via PyDataUI `Database` + persistent `AuthStore`),
  file `data/vellum.db`.
- **No client build step:** no npm/vite. HTMX + Alpine ship from the framework.

This follows the PyDataUI rule: *if the server owns the state, PyDataUI is fine;
if the browser owns the experience, use a JS framework.* This app is the former.

## Quick start

```bash
# 1. Create a virtual environment in this folder
uv venv .
source .venv/bin/activate
# 2. Install app dependencies
pip install -r requirements.txt

# 3. Run
python app.py
# Open http://127.0.0.1:8000
```

### Demo account (seeded automatically)

- Email: `founder@vellum.app`
- Password: `vellum-demo-2026!`

Registration is disabled in this deployment; contact the workspace admin for
additional accounts.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `VELLUM_DB` | `data/vellum.db` | SQLite database path |
| `PYDATAUI_AUTH_SECRET` | (dev fallback) | Session/auth signing secret (≥32 bytes; required in production) |
| `VELLUM_DEMO_EMAIL` | `founder@vellum.app` | Seeded demo user |
| `VELLUM_DEMO_PASSWORD` | `vellum-demo-2026!` | Seeded demo password |
| `VELLUM_ENV` | — | Set to `production` to require `PYDATAUI_AUTH_SECRET` |
| `VELLUM_DEBUG` | `0` | Enable debug tracebacks |
| `PORT` | `8000` | HTTP port |

## Tests

```bash
source .venv/bin/activate
pip install pytest
python -m pytest tests/test_vellum_app.py -v
```

9 tests pass, covering: anonymous redirect, login page, wrong password, login
→ home redirect, sign page with canvas, blank-signature rejection, signed NDA
→ dashboard, startup idea with link posted & stored, and NDA-gated idea posting.

Tests use the real PyDataUI request engine (`app._engine.dispatch_request`)
against a throwaway SQLite database — no live HTTP server required.

## Project structure

```
app.py              # Application: pages, state actions, storage, UI components
requirements.txt    # Dependencies
README.md           # This file
tests/
  test_vellum_app.py # End-to-end test suite
data/               # Created at runtime: vellum.db (SQLite)
```

## How it works (key files & patterns)

- `app.py` — single-file app. `App(theme="claude", storage=..., auto_api=False)`.
- Auth: `AuthManager` with a persistent `SQLiteAuthStore`; `app.setup_auth(auth)`.
- Pages: `@app.page("/login", public=True)`, `@app.page("/")`, `@app.page("/sign")`
  are protected by default; unauthenticated users are redirected to `/login`.
- State actions: `NDAState.sign` and `IdeaState.post` run on the server via
  HTMX (`/_pdu/event/{State}/{method}`) with CSRF protection.
- Canvas signature: `CanvasBoard(..., input_name="signature_data")` renders a
  pointer/touch canvas whose PNG data URL is submitted with the form and
  validated server-side (PNG header + non-blank check via Pillow when available).
- Links in ideas are validated to `http(s)` and HTML-escaped before rendering.

## Limits & escape hatches

PyDataUI is intentionally not a canvas/frame-rate framework and not an
offline-first product. If a feature crosses the line (heavy client
interactivity, offline-first, complex client routing), the framework provides
escape hatches: `@pdu.island` / Vite islands, npm packages, and the offline
queue — or move that feature to a JS framework such as Next.js/React.

## License

MIT (matches PyDataUI).
