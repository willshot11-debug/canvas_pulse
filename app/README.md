# Canvas Pulse — the app

A synced, separate application that does what the assistant does by hand
each morning — for every user, automatically.

## Sign-in: saved like a normal app

Students sign in once and stay signed in for 30 days — no re-login
every morning. Sign-in sets a signed, HttpOnly cookie (`cp_session`);
the server keeps the session row in SQLite (token hash only). `/`
sends a signed-in student straight to their briefing; `/logout`
deletes the session; revoking Canvas access logs them out everywhere.

## Sign-in: the easy way (SSO via Microsoft, by school)

Students tap **"Sign in with [School] Microsoft"** and get redirected to
Canvas, which sends them to the school's Microsoft Online sign-in — the
same login + Duo they already use for Canvas. No token to copy, nothing
to paste. The app gets an OAuth access token (+ refresh token) and uses
it for the same API calls.

The school is configurable: `CANVAS_HOST` (default
`https://sdsu.instructure.com`) and `SCHOOL_NAME` (default "San Diego
State University"). One deployment serves one school; a second school is
a second deployment with different env vars.

**The one admin dependency:** this needs SDSU to issue Canvas Pulse a Canvas
Developer Key (client_id, client_secret, registered redirect URI). Developer
keys are created by the Canvas account admin, not by a student. Until the
key exists, `/login` says so plainly and points at the beta path below.
Set `CANVAS_CLIENT_ID`, `CANVAS_CLIENT_SECRET`, `CANVAS_REDIRECT_URI`
(=`https://<your domain>/oauth/callback`) and SSO comes alive.
Ask SDSU IT / the Canvas admin for a developer key for "Canvas Pulse".

**Beta path (works today):** paste a personal Canvas API token on signup.
Same API access, same reports — just more friction. This is how the first
5 classmates get in while the key request is pending.

## How it's curated for every user

There is no generic briefing. Each user is one record: an encrypted Canvas
token (OAuth or personal) + preferences (briefing time, look-ahead window).
Every morning the runner builds a fresh **morning report** per user:

```
user's token → THEIR Canvas courses
  → THEIR assignments due in 10 days (submitted items dropped)
  → THEIR calendar events (today's classes)
  → THEIR day plan: #1 task, suggested order, crunch-day warnings
    (3+ items or 100+ pts on one day → "start the big one today")
  → Study guides from THEIR newest slides (key points lifted out)
  → Syllabus fallback: dates Canvas doesn't list, pulled from THEIR
    course syllabus (syllabus_body, then the syllabus PDF in the course
    Files folder) — labeled "from your syllabus — confirm", never guessed
  → Flags: exams whose sitting time is nowhere get flagged openly
```

Two students never get the same report. The only thing ever shared across
users (v2) is a cached summary of a course file, keyed by (course_id, file
version) — and the report assembled around it is still per-user.

## The app on your phone (PWA)

No App Store needed: Canvas Pulse is installable as a web app.
`static/manifest.webmanifest` + `static/sw.js` make it a PWA — "Add
to Home Screen" gives an icon, fullscreen standalone mode, and the
morning push notification. Push delivery is wired end to end (v10):
`push.py` holds the VAPID keys and sends the engine's one-line push
after the daily run, `POST /push/subscribe` stores the browser's
subscription, and the briefing page has a quiet opt-in card
(`static/push.js`) that only appears when the browser supports push
and the server has keys. No keys configured → push is simply off and
the briefing is unaffected. The service worker caches `/demo` and
`/static/*` and is network-first for `/`, `/briefing`, and `/ask` — `/`
must always ask the server first,
because it redirects signed-in users to `/briefing` and the worker
can't see the session cookie. Icons are Pillow-generated PNGs
(`static/icon-192.png`, `icon-512.png`, `apple-touch-icon.png`).

## Paid tier — shipped dormant

Free tells you what's due; paid teaches you what's in the slides.
The gate lives in `features.py` (global `PREMIUM_ENABLED` kill switch
+ per-user `plan`), the paid code in `premium.py`, the plan column on
`users` (`db.set_plan` flips it — the Stripe webhook's job at launch).
`engine.build_morning_report` takes a `plan` argument as the hook
where full slide ingestion plugs in at Gate 2. Until then, free users
see a locked preview card on their briefing and `/upgrade` collects
waitlist emails (`db.waitlist`) — demand is measured before billing
is built. `premium.py`'s pipeline functions refuse to run while the
tier is off.

## Security (see also SECURITY.md in the repo root)

The valuable thing is the Canvas token, so the layers protect it:
Fernet-encrypted at rest (`crypto.py`, key from `CANVAS_PULSE_KEY`
env — never committed), sessions HttpOnly + SameSite=Lax, every
data route session-gated, revoke is owner-only, POST /run-daily
needs `CRON_SECRET` (`X-Cron-Secret` header; localhost-only when
unset), per-IP rate limits on signup/login/ask/waitlist
(`security.py`), Origin check on POSTs, and security headers on
every response (CSP, X-Frame-Options DENY, nosniff, HSTS on HTTPS).
`/privacy` is the plain-English version users see. Honest limit:
Canvas tokens are all-or-nothing by design, so the mitigations are
encryption + revocability, not scoping. Rotate `CANVAS_PULSE_KEY`
if it ever leaks — old tokens become unreadable and users re-sign-in.
Production must run HTTPS and set `SESSION_COOKIE_SECURE=1`.

`agent-rules.md` is the agent's constitution (from the Nov 11 critique).
`curate.py` and `ask.py` load it and obey it:

- **Facts only from Canvas/syllabus — never invented.** Syllabus dates
  stay labeled "from your syllabus — confirm". Exam sitting times are
  stated exactly as Canvas shows them, never guessed.
- **No exam predictions, no "what matters for the exam".** Work is
  ranked by due date and points only, and the plan says that's the basis.
- **No graded work.** Planning questions only; a problem-set/quiz/exam
  question is declined with a pointer to the relevant slide summary.
- **One student, one dataset.** No names, emails, grades, or IDs ever go
  to the AI provider — only assignment titles, dates, points, slide text.

The split: the **rules engine is the curation** (it picks #1, the order,
the crunch warnings from verified facts). **Gemini only writes the words**
around those facts — the "Your plan, in plain words" section on the
briefing page, one call per user per day, cached in `db.curated`. No key
or a failed call → the rule-based plan stands; the report never breaks.

## Ask about your week (`/ask`)

A per-user Q&A on their own Canvas data. Date/list questions ("what's
due tomorrow", "when is X due", "what should I do first") are answered
by deterministic rule lookups — a date answer never depends on a model's
mood. Open planning questions go to Gemini with the same verified facts
and the same rules; no key → a true next-10-days list instead. Signed
out, `/ask` answers from the sample Fall 2026 data so visitors can try
it before signing in.

## What's in this folder

- `engine.py` — the per-user pipeline: Canvas API pull, calendar events,
  day planner, syllabus fallback, morning-report render.
- `study.py` — study guides from course files (PDF/PPTX text extraction,
  key-point lifting). Extractive, not an AI summary — the LLM plugs in
  at v2 and this becomes the citation layer.
- `summarize.py` — Gemini slide summaries on ONE server-side free key
  (Gemini 2.5 Flash, ~1,000-1,500 req/day free, no card). Cache-first:
  one summary per (course_id, file_id, file version), served to every
  student in the course; daily cap guard; any failure falls back to the
  extractive guide. Per-user Gemini accounts are NOT used (quota
  circumvention — gets keys banned). Needs `GEMINI_API_KEY` from
  aistudio.google.com (free, 2 min); without it the app just shows key
  points. Free-tier data may be used by Google for training — say so on
  the privacy page.
- `auth.py` — Canvas OAuth2 (SSO): authorization URL, code exchange,
  refresh. Needs the SDSU developer key (see above). School is
  configurable via `CANVAS_HOST` / `SCHOOL_NAME`.
- `sessions.py` — persistent login: signed HttpOnly cookie + server-side
  session rows (30 days). Signing key derived from the Fernet vault key.
- `agent-rules.md` — the agent constitution (critic's rules, Nov 11).
- `curate.py` — Gemini writes the morning plan in plain words around
  the engine's verified facts. One call per user per day, cached.
- `ask.py` — Q&A on the student's own Canvas data: rule lookups first,
  Gemini for open planning questions, true-list fallback.
- `main.py` — FastAPI app: signup (SSO + token), `/login`,
  `/oauth/callback`, morning-report page, `/ask`, daily runner,
  logout, token revoke, push subscribe/unsubscribe.
- `push.py` — web push (VAPID): key loading, per-user subscription
  sending after the daily run, dead-subscription pruning (404/410),
  `python -m push` generates a keypair. Fail-soft: push never
  breaks a briefing.
- `crypto.py` — Fernet token vault (encrypted at rest, never logged).
- `db.py` — SQLite: users (+ OAuth refresh tokens) + daily briefings
  + sessions + curated plans + cached summaries.
- `requirements.txt`, `.venv/` — the app's virtualenv (already installed).
- `tests/` — pytest suite (v11): engine rules, db, push, ask, routes.
  Test-only deps in `requirements-dev.txt` (pytest + httpx); the suite
  runs offline against throwaway SQLite files — no Canvas calls, no
  real tokens, no network. Run: `.venv/bin/python -m pytest tests/ -v`

## Tests

```bash
cd ~/workspace/founder/canvas-pulse/app
.venv/bin/pip install -r requirements-dev.txt   # once
.venv/bin/python -m pytest tests/ -v
```

60 tests (v11) + 9 (v12) + 12 (v13) + 17 (v14) + 17 (v15) + 11 (v16) + 14 (v17 sessions) + 18 (v17 auth) + 38 (v18 security) + 31 (v19 premium gating) + 16 (v20 eval suite) + 8 (v21 deploy) + 11 (v21 SEC agent) + 15 (v21 RAG) + 13 (v21 sync pipeline) + 4 (v22 run-daily failures) + 9 (v23 db edges) = 303 tests, all passing: the briefing rules from `agent-rules.md` (#1 = earliest
due / most points, syllabus dates labeled "from your syllabus —
confirm", exam sitting times never guessed, graded work always
declined), db round-trips and revoke, push pruning (410) vs keep
(other errors), and the route gates (sign-in required, cron secret,
security headers). The suite found and fixed one real bug: briefing
flags were silently dropped on a clear day (no items due) — they now
render under "Flags:" even then. v13 adds coverage for the study-guide
pipeline (`study.py`): real PDF/PPTX bytes built in-memory, key-point
heading/signal/length rules, unknown-type and download-failure
fail-soft, and the guide assembly (skip non-PDF/PPTX, max-files cap,
no-key-points excluded). v14 adds coverage for the slide-summary
pipeline (`summarize.py`): config (key, daily cap incl. bad env
value), the Gemini call (multi-part join, non-200 / empty / timeout
→ None, no prompt logging), and the cache-first flow (cache hit
skips the API, no key / cap reached skips the API, success saves to
the cache, re-upload invalidates by version, 12,000-char truncation).
   v15 adds coverage for the morning-plan curation (`curate.py`): the
   facts block (order/crunch/events/syllabus-labels/flags/extras cap/
   guide summaries truncated to 400 chars), and the cache-first flow
   (cache hit / no key / cap reached skip the API, success saves the
   stripped plan, API failure saves nothing, one Gemini call per
   user per day, and the prompt carries the facts + agent rules with
   no name, email, or token). The suite also caught and fixed a real
   bug: `CURATE_PROMPT` had `{ facts }` (with spaces), so
   `.format()` raised `KeyError` and curation crashed on every
   cache-miss call with a key set — now `{facts}`.
   v16 adds coverage for appearance preferences (`test_preferences.py`):
   defaults are futuristic dark + violet; prefs persist per user and
   merge on partial updates; invalid values raise ValueError and store
   nothing; the settings page shows the current choices selected; a
   valid save persists everything; a bad save is 400 with nothing
   changed; a briefing-time-only POST keeps the appearance choices;
   the briefing page renders with the user's theme/accent/layout and
   the sidebar shell; signed-out pages render the dark default.
   v17 adds coverage for the sign-in layer (`test_sessions.py` +
   `test_auth.py`): the session round-trip (create → resolve), tampered
   cookies rejected, a valid signature with no DB row rejected, expired
   rows rejected and pruned, resolving touches last_seen, logout and
   log-out-everywhere (per-user only), and the cookie flags (HttpOnly,
   SameSite=Lax, 30-day Max-Age, Secure only when the env says so);
   OAuth config (None unless all three vars are set), state consumed
   exactly once, the authorization URL params, the code exchange and
   refresh-token grants (payloads + HTTP errors, Canvas call stubbed),
   and the routes — `/login` without a key says plainly it isn't
   switched on yet, with a key it 302s to Canvas, `/oauth/callback`
   with an error or unknown state is 400, a failed exchange is 502,
   and `/sso/finish` with an unknown key is 400. NOTE: v15 and v16
   have since landed on GitHub (Nov 25); v17's push was attempted
   Nov 25 evening and its approval card TIMED OUT Nov 26, 06:40 UTC
   (never approved) — nothing landed, and the push must not be
   re-fired without Will's word. Push order is now
   v17 → v18 → v19 → v20 → v21 → v22.
   v18 adds coverage for the security layer (`test_security.py`):
   the email and briefing-time validators, the sliding-window rate
   limiter (budget, per-key independence, window expiry, pruning),
   per-IP scoping of `rate_limited`, the cron-secret gate (secret
   set vs. unset, localhost-only fallback), and the headers
   middleware through the real app — the full header set on GET and
   POST responses, HSTS on HTTPS only, and the Origin check
   (cross-site POST refused with 403, same-origin and no-Origin
   POSTs pass). No app code changed. NOTE: v18 is staged locally
   behind v17 (push order v17 → v18 → v19).
   v22 adds coverage for the daily runner's failure paths
   (`test_run_daily_failures.py`): a Canvas outage is reported
   "failed" with the reason and stores nothing, a non-HTTP engine
   error is "failed" the same way, one failing user never blocks
   the others in the same run (built / failed / not-yet side by
   side), and a transient failure is rebuilt on the next tick the
   same day. No app code changed. Staged locally behind v17–v21
   (push order v17 → v18 → v19 → v20 → v21 → v22).
   v23 adds coverage for the db-layer edges (`test_db_edges.py`):
   a pre-migration database migrates on first connect (plan
   'free', default preferences, old row intact, idempotent),
   re-signup with a rotated token keeps the paid plan and the
   theme, waitlist joins dedupe on normalized (lowercase,
   stripped) email, revoke deletes the briefing, curated plan,
   check-offs, sessions, and push subscriptions — not just the
   user row — placeholder/blank display names are dropped and
   real ones trimmed, the summary cache round-trips a NULL file
   version, unknown-user reads return safe defaults, and
   check-offs are per-user. No app code changed. Staged locally
   behind v17–v22 (push order v17 → v18 → v19 → v20 → v21 → v22
   → v23).

## Run it locally

```bash
cd ~/workspace/founder/canvas-pulse/app
.venv/bin/uvicorn main:app --reload --port 8000
# open http://127.0.0.1:8000
```

- `/` — signup: "Sign in with [School] Microsoft" (SSO) or paste a token
  (beta); signed-in users go straight to their briefing
- `/demo` — a sample morning report, no token needed
- `/briefing` — your morning report for today (signed-in only)
- `/ask` — ask about your week, from your own Canvas data (sample data
  when signed out)
- `POST /run-daily` — builds + stores every user's report whose
  briefing time has arrived (cron hits this hourly through the
  morning; `?at=HH:MM` overrides the run time). A user whose time
  hasn't come yet is reported "not-yet" — no early build, no early
  push — and a missed slot is caught up on the next run.

Verified Nov 11: signup page 200, demo renders all five sections (Today,
Your Plan, Looking Ahead, Study Guides, Flags), bad token rejected (400),
`/login` without a developer key shows the honest "not ready yet" page,
bad OAuth state rejected (400). Morning-report planner verified on demo
data: Nov 17 crunch (5 items) nudges "Start ECON381 Problem Set #2
today", Nov 23 nudges the 100-pt ECON330 project 12 days early.

## Deploy (free tier)

Railway or Fly.io. Set `CANVAS_PULSE_KEY` to a Fernet key:
`.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Add an hourly cron hitting `POST /run-daily` through the morning
(7:00–9:30 AM PT) so each user's report is built at their chosen
briefing time (v12); a missed tick is caught up on the next run.
**Before deploying, put a shared secret on /run-daily** (see the note in
main.py) — right now it runs open on localhost only.
SQLite is fine for the beta; move to Postgres at Gate 2.

## The $0 stack (free yet functional)

- Hosting: Railway/Fly.io free tier. DB: SQLite. Canvas API: free.
- Briefing, planning, crunch nudges, syllabus fallback: pure code — $0
  forever, no AI needed. This is most of the product.
- AI (slide summaries only): ONE server-side Gemini free key (2.5 Flash,
  ~1,000-1,500 req/day, no card). Cache-first per course file means LLM
  calls scale with new files, not users (~200/week at 100 courses).
  Daily cap guard + extractive fallback, so the report never breaks.
- What stays free: never call the LLM per user per day. Personalized
  generation per student would burn the free tier in days.
- Muse (the assistant) is NOT the backend: no API for other students,
  their data would flow through one user's assistant, and it doesn't
  scale. Muse stays as the builder/QA for the founder's own briefing.

1. You generate your token + run the live report; 5 classmates try signup.
   In parallel: email SDSU IT for the developer key (the SSO unlock).
2. Push delivery (web push, VAPID keys) — DONE in v10. Deploy-time
   setup only: generate a keypair with `.venv/bin/python -m push` and
   set `VAPID_PRIVATE_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_SUBJECT` (your
   contact email) as environment variables. Without them push stays
   off; the button stays hidden and nothing breaks.
3. Per-user briefing times in the runner — DONE in v12. The runner
   honors each user's chosen time (07:00 / 08:00 / 08:30 / 09:00):
   `POST /run-daily` builds + pushes only for users whose time has
   arrived, skips the rest as "not-yet", and catches up a missed
   slot on the next run. Users can change their time on `/settings`
   (linked from the briefing page footer). Deploy-time: hit the
   endpoint hourly 7:00–9:30 AM PT so every slot gets its pre-build
   and push on time (see DEPLOY.md §4); opening the app still builds
   on demand, so a missed cron never loses a briefing.
3b. Test coverage for the study-guide pipeline (`study.py`) — DONE in v13
   (12 tests, suite now 81). The Study Guides section had zero coverage
   and fails soft, so a regression would have gone unnoticed.
3c. Test coverage for the slide-summary pipeline (`summarize.py`) — DONE
   in v14 (17 tests, suite now 98). The Gemini path had zero coverage:
   cache key, daily cap, and fail-soft fallback are the $0 guardrails,
   so a regression there would have silently cost LLM calls or dropped
   the section.
3d. Test coverage for the morning-plan curation (`curate.py`) — DONE in
   v15 (17 tests, suite now 115). The words-only layer had zero
   coverage: the facts block, the per-(user, day) cache, and the
   prompt's no-identity rule. The suite caught a real bug on the
   first run: `{ facts }` in the prompt template crashed every
   cache-miss curation call (fixed to `{facts}`). v15 landed on
   GitHub Nov 25 (commit `1c775689`).
3e. Futuristic redesign + per-user customization — DONE in v16
   (11 tests, suite now 126). Dark glassy default theme, 5 accents,
   light + high-contrast themes, density, font size, focused layout —
   all per-user in `users.preferences`, edited on `/settings`, applied
   through CSS variables. Sidebar shell on wide screens, bottom nav
   on phones. `.cursorrules` + `CODEBASE.md` added at the repo root
   (Cursor-style agent instructions and codebase index).
3f. Test coverage for the sign-in layer (`sessions.py` + `auth.py` +
   the SSO routes) — DONE in v17 (32 tests, suite now 158). The
   session cookie and the OAuth exchange were the last untested paths
   a beta user actually touches; both now have coverage without any
   app-code change. NOTE: v15 and v16 landed on GitHub Nov 25; v17's
   push was attempted Nov 25 evening and its approval card TIMED OUT
   Nov 26, 06:40 UTC (never approved) — nothing landed, do not
   re-fire without Will's word.
3g. Test coverage for the security layer (`security.py` + the
   headers middleware) — DONE in v18 (38 tests, suite now 196).
   Validators, rate limiter, per-IP scoping, cron-secret gate,
   full header set, HSTS on HTTPS only, Origin check — all covered
   without any app-code change. Staged locally behind v17
   (push order v17 → v18).
3h. Test coverage for the premium gating layer (`features.py` +
   `premium.py` + the `/upgrade` waitlist and the locked card on
   `/briefing`) — DONE in v19 (31 tests, suite now 227). Kill-switch
   truth table (switch × plan × feature name), dormant pipelines
   refuse to run, waitlist join + dedupe, paid-user confirmation
   page, locked card shown/hidden exactly when the gate says so —
   all without any app-code change. Staged locally behind v17/v18
   (push order v17 → v18 → v19).
3i. FDE dial-in (v21, Nov 27 — 47 tests, suite now 290): four
   production projects, all offline-tested, none deployed. (1)
   Deployment: Dockerfile + docker-compose + GitHub Actions CI +
   `/health` + JSON logging + `render.yaml` healthcheck on
   `/health` (docker build itself unverified — no docker binary in
   the build environment). (2) SEC one-pager as an agent API
   (`sec_agent.py` + `GET /research/{ticker}`): golden tickers LMT /
   PLTR / RTX with verified filed numbers; the port caught a 0.1pp
   rounding error in the MVP's PLTR one-pager (56.2% printed, 56.1%
   correct). (3) Slide-grounded Q&A (`rag.py` + `POST /ask-slides`):
   keyword retrieval over the student's own decks with citations,
   graded work declined; still gated behind the paid tier, unchanged.
   (4) Data-integration pipeline (`sync.py`): Canvas + EDGAR →
   SQLite with retries, Retry-After, schema validation, idempotent
   upserts, run log. Staged locally behind v17–v20 (push order
   v17 → v18 → v19 → v20 → v21).
3j. Test coverage for the daily runner's failure paths
   (`/run-daily`) — DONE in v22 (4 tests, suite now 294). Canvas
   down → "failed" with the reason, nothing stored; one user's
   failure never blocks the others; a transient failure rebuilds
   on the next tick the same day — all without any app-code change.
   Staged locally behind v17–v21
   (push order v17 → v18 → v19 → v20 → v21 → v22).
3k. Test coverage for the db-layer edges (`db.py`) — DONE in v23
   (9 tests, suite now 303). Legacy-database migration (columns
   added, defaults applied, old row intact, idempotent), re-signup
   keeps plan + preferences, waitlist dedupe on normalized email,
   revoke deletes everything (briefing, curated, check-offs,
   sessions, subscriptions), display-name placeholder guard,
   summary cache with a NULL file version, safe defaults for
   unknown users, per-user check-offs — all without any app-code
   change. Staged locally behind v17–v22
   (push order v17 → v18 → v19 → v20 → v21 → v22 → v23).
4. v2 slide summaries with a real LLM + shared course cache (only if Gate 1
   retention passes).
5. PWA / native app only after retention proves out — the web app IS the
   validation vehicle.

## The look (v9 — personalization + complete-app polish, on v8's Gemini-style light academic base)

Design system in `app/static/app.css`: light airy background (#F8F9FA),
white cards, 20–24px radii, Gemini's blue → violet → pink gradient
used sparingly as accents (sparkle mark, #1-task highlight, ask
button), clean stat numbers, system font stack. The landing page is a
hero (big headline, gradient accent, one Microsoft sign-in button,
trust row). The briefing adds engagement computed from real data only: a daily
streak (consecutive days with a saved briefing), stat chips (due this
week, points on the line, next-deadline countdown), a Mon–Sun week
strip with deadline dots and point totals, per-course pastel color
chips, and check-off cards (`POST /done` toggles `db.done_items` — never rebuilds
the briefing or calls Canvas) — the soonest undone card gets a
gradient ring and a "✦ #1 — do this first" badge. `/ask` is chat-style bubbles.

v9 makes it feel like a finished, personal app. The student's Canvas
display name is stored at sign-in (`users.name`, added by migration —
existing rows get NULL, never a placeholder) and the briefing greets
them by first name with a time-aware line: "Good morning, Will —
let's get started" / "Good afternoon, Will — here's your day" /
"Good evening, Will — let's wrap up the day"; no name on file falls
back to a neutral "Hi there". The demo page greets the sample
student the same way. Every page shares the slim app bar plus a
fixed bottom tab bar (Today / Ask / Sample, 44px touch targets,
safe-area padding) so the app feels like one place, not loose pages.
Real empty states: no deadlines in the window → "You're all clear";
everything checked off → "All done — nice work". `/ask` has tap-to-fill
suggestion chips, and the token/Canvas error pages are styled state
cards instead of bare text. Nothing about the engine, token vault,
security, or freemium gates changed in v9.
Animations are all self-hosted in `app/static/`: Lottie player
(`lottie.min.js`, lottie-web 5.12.2) + three free LottieFiles JSONs
(`animations/sunrise.json` on the hero, `animations/check.json` when
an item is marked done, `animations/loading.json` in the overlay while
the briefing builds), plus CSS micro-interactions (button press,
card hover lifts, animated gradient, pulsing countdown and streak
flame) and a pure CSS/JS confetti burst (Gemini-gradient palette)
when the last item due today is checked off. No CDN, no CSP change —
everything is same-origin. The service worker cache is
`canvas-pulse-v2` (bumped from v1 so installed PWAs drop the old
dark stylesheet).

## The look (v10 — morning push, on v9's base)

The briefing page has a "Morning notifications" card with one
toggle (`static/push.js`). It stays hidden unless the browser
supports push *and* the server has VAPID keys, so nothing changes
for anyone who never opts in. Turning it on subscribes the browser
(`POST /push/subscribe`); the daily runner then sends the engine's
one-line push after each user's briefing is built, and tapping the
notification opens `/briefing`. Each morning's notification
replaces the last (`tag: canvas-pulse-morning`). Turning it off
unsubscribes in the browser and deletes the server-side row; a
404/410 from the push service prunes dead subscriptions
automatically. Revoking Canvas access deletes push subscriptions
too. Nothing about the engine, token vault, security, or freemium
gates changed in v10.

## The look (v16 — futuristic redesign + per-user customization)

The v8 light-academic look is replaced by a futuristic, modern
system (Linear / Raycast style): futuristic dark by default — deep
navy glassy cards, ambient accent glow, gradient accents, crisp
typography — with a left sidebar shell on wide screens (Today / Ask
/ Sample / Settings) and the bottom tab bar kept for phones. The
whole app re-themes from one per-user preference set, stored in
`users.preferences` (JSON, added by migration) and edited on
`/settings`: theme (futuristic dark / light / high-contrast),
accent (violet / cyan / emerald / amber / rose), density
(comfortable / compact), font size (standard / large), and dashboard
layout (standard / focused — focused hides the stat chips and week
strip so the plan and the #1 task lead). Theming is pure CSS
variables: `main.py`'s `page()` emits `data-theme`, `data-accent`,
`data-density`, `data-font-size`, `data-layout` on `<html>`, and
`app/static/app.css` switches on them — no theme color is hard-coded
in a template. Signed-out pages render the dark default. Every
pre-v16 class name is kept, so no route, copy, or behavior changed;
only the shell, the settings form, and the stylesheet did. Agent
workflow files live at the repo root: `.cursorrules` (project
instructions — stack, commands, never-touch list, $0/no-deploy
rules) and `CODEBASE.md` (living map of modules, routes, and data
flow).
