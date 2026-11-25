# Canvas Pulse — codebase index

Living map of the app (Cursor-style codebase indexing). Update this
file in the same version as any structural change — a new module,
route, table, or data flow lands here first, code second. Facts only;
nothing here invents a route or a behavior that isn't in the code.

## What it is
FastAPI web app (Python 3.12, no template engine — pages are HTML
strings in `app/main.py`). One student's Canvas, translated every
morning into a briefing: what's due, in what order, one #1 task.
SQLite storage, PWA (installable, web push). $0: free tiers only, no
deploy without the founder's call. Private repo
`willshot11-debug/canvas_pulse`, branch `main`.

## Entry points
- `app/main.py` — the whole web app: all routes, all page HTML,
  the briefing engagement layer (streak, stat chips, week strip,
  check-off cards), the settings page, the `page()` shell (app bar +
  sidebar on wide screens + bottom nav on phones), and the
  `POST /run-daily` cron entry point.
- `briefing.py` (repo root) — the original CLI: fetches live Canvas
  items and builds a morning report on stdout (`--demo` mode). The
  web app's engine grew out of this; `app/engine.py` is the live one.
- `app/static/` — CSS/JS/PWA assets. `app.css` is the design system
  (v16: CSS variables, `data-*` theming). `push.js` (subscribe
  toggle), `sw.js` (service worker), `manifest.webmanifest`, `icons.py`
  (generates PNG icons on first run — the snapshot push can't carry
  binaries), `animations.js` + `lottie.min.js` + `animations/*.json`
  (Lottie sunrise/check/loading).

## Modules (`app/`)
| Module | Job | Never touch? |
|---|---|---|
| `engine.py` | The briefing engine: Canvas API pull, syllabus fallback (Files folder), rule-based plan (#1 = earliest due / most points), morning-report formatting, crunch warnings, flags. Implements `agent-rules.md`. | YES — engine rules |
| `briefing.py` (root) | Original CLI demo of the same pipeline. | engine |
| `curate.py` | Words-only morning-plan curation via Gemini: facts block → prompt → one cached plan per (user, day). No identity in the prompt (rule 6). | YES — engine |
| `ask.py` | Q&A over the student's own Canvas + syllabus. Declines graded work with a slide pointer (rule 5). Demo mode answers from sample data. | YES — engine |
| `summarize.py` | Gemini slide summaries: per-file cache, daily cap, fail-soft (None, never raises into the briefing). | YES — engine |
| `study.py` | Study guides from slide decks: key-point extraction (headings, exam-signal sentences, length caps, max 6), PDF/PPTX text extraction. | YES — engine |
| `db.py` | SQLite: users, briefings, done_items, sessions, summaries, curated, push_subscriptions, waitlist. Migrations list (`_MIGRATIONS`, ALTER TABLE, no-op once applied). Preferences: `users.preferences` JSON + `PREFERENCE_DEFAULTS` / `PREFERENCE_CHOICES` + `get/set_preferences()` (v16). | schema changes need a migration + test |
| `crypto.py` | Fernet token vault: key in `app/.secret_key`, `encrypt/decrypt_token`. Never logged, never shown. | YES — vault |
| `auth.py` | Canvas OAuth2 / Microsoft SSO: config, state, code exchange, token refresh. Needs the SDSU developer key (admin step, not done). | YES — credentials |
| `sessions.py` | Signed session cookies (`cp_session`, 30 days, HttpOnly, SameSite=Lax). | YES — credentials |
| `security.py` | SecurityHeadersMiddleware (CSP, frame-ancestors, HSTS), Origin check on POSTs, per-IP rate limiter + scopes, `CRON_SECRET` gate. `BRIEFING_TIMES` allowlist. | YES — security |
| `features.py` | Freemium plans: `PREMIUM_ENABLED` env gate, `PAID_FEATURES` (`slide_ai`, `ask_slides`, `practice`, `whats_new`), `plan_of` / `is_paid` / `has_feature`, `PRICE = "$15/semester"`. Dormant until Gate 2. | YES — gates |
| `premium.py` | Paid-tier features (slide ingestion, slide-grounded Q&A, practice questions) + waitlist card HTML. Gated by `features.py`. | YES — gates |
| `push.py` | VAPID web push: keypair from env, `send_morning_push` (one line per user, best effort — a push failure never fails a build). | push delivery only |
| `main.py` | Routes + page HTML + engagement layer + settings. UI/CSS/settings plumbing is the safe place to change. | routes/copy only |

## Routes (`app/main.py`)
| Route | Purpose |
|---|---|
| `GET /` | Signup hero, or redirect to `/briefing` when signed in |
| `GET /demo` | Sample morning report (no token) |
| `GET /privacy` | Plain-English privacy promise |
| `GET /login`, `GET /oauth/callback`, `GET/POST /sso/finish` | Canvas/Microsoft SSO (needs developer key; token path is the beta fallback) |
| `POST /signup` | Token path: verify token → encrypt → store → sign in (30-day session) |
| `GET /briefing` | Today's briefing (builds on demand if none saved) |
| `GET /briefing/{user_id}` | Legacy redirect → `/briefing` |
| `POST /done` | Toggle a check-off (session owner only; never rebuilds) |
| `POST /users/{id}/revoke` | Delete token + sessions + reports (one tap) |
| `GET/POST /settings` | Briefing time (v12) + appearance prefs (v16). Signed-in only, rate-limited |
| `POST /logout` | End session |
| `GET/POST /upgrade` | Paid-tier page + waitlist (no billing until Gate 2) |
| `GET/POST /ask` | Q&A about the student's week |
| `GET /vapid-public-key`, `POST /push/subscribe`, `POST /push/unsubscribe` | Morning notifications (v10) |
| `POST /run-daily` | Cron: build + push at each user's briefing time (`?at=HH:MM` override). `X-Cron-Secret` when set |
| `GET /static/sw.js`, `/static/*` | PWA assets |

## Data flow (morning)
1. Cron `POST /run-daily?at=HH:MM` (hourly 7:00–9:30 AM PT) → for
   each user whose `briefing_time` has arrived and who has no briefing
   today: `_build_and_store` → `engine.build_morning_report(token)` →
   Canvas assignments (+ syllabus fallback) → rule-based plan → save
   to `db.briefings` → `curate.curate_morning_report` (cached, Gemini,
   fail-soft) → `push.send_morning_push` (best effort).
2. The student opens `/briefing`: saved report + engagement layer
   (streak from `briefing_dates`, stat chips + week strip from
   `items_json`, check-offs from `done_items`, curated plan, locked
   premium card when `slide_ai` is gated).
3. `/ask` answers only from that student's Canvas + syllabus; graded
   work is declined with a slide pointer.

## Theming (v16)
- `page()` in `main.py` emits `data-theme`, `data-accent`,
  `data-density`, `data-font-size`, `data-layout` on `<html>` from the
  signed-in user's `db.get_preferences()` (signed-out pages use the
  defaults: dark / violet / comfortable / standard / standard).
- `app/static/app.css` switches on those attributes — dark (default),
  light, high-contrast; accents violet/cyan/emerald/amber/rose;
  compact density; large font; focused layout (hides stat chips +
  week strip). Sidebar (`<aside class="sidebar">`, ≥960px) + bottom
  nav (phones). All pre-v16 class names kept.

## Tables (SQLite, `app/db.py`)
`users` (email UNIQUE, token_enc, briefing_time, window_days,
refresh_token_enc, token_expires_at, plan, name, preferences JSON),
`briefings`, `done_items`, `sessions`, `summaries`, `curated`,
`push_subscriptions`, `waitlist`.

## Tests (`app/tests/`, pytest, offline, throwaway DBs)
`conftest.py` (fixtures: fresh DB per test, `user`, `client`,
`authed_client`, `stubbed_engine`), `test_engine.py`,
`test_db.py`, `test_push.py`, `test_ask.py`, `test_routes.py`,
`test_run_daily.py` (v12), `test_study.py` (v13),
`test_summarize.py` (v14), `test_curate.py` (v15),
`test_preferences.py` (v16), `test_sessions.py` + `test_auth.py`
(v17). Suite: 158 tests, all passing.
Run: `cd app && .venv/bin/python -m pytest tests/ -q`.

## Docs & ops
- `app/README.md` — product, setup, tests, version history (v1–v16),
  deploy notes. `build-plan.md` — backlog + gates. `DEPLOY.md` —
  Render/Railway/Oracle deploy notes ($0). `SECURITY.md`.
- `.cursorrules` — agent instructions for every run (stack, commands,
  never-touch list, $0/no-deploy, push procedure).
- `app/agent-rules.md` — the constitution (briefing rules 1–8).
- Pushes: ONLY `/opt/hatch/bin/github push-files` (never `gh`),
  one version at a time, sync record at
  `~/workspace/founder/canvas-pulse.muse-github-snapshot-sync.json`.
  A timed-out approval card means retry later — never force it.
