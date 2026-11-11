# Canvas Pulse — the app

A synced, separate application that does what the assistant does by hand
each morning — for every user, automatically.

## Sign-in: the easy way (SSO via Microsoft)

Students tap **"Sign in with Canvas"** and get redirected to Canvas, which
sends them to SDSU's Microsoft Online sign-in — the same login + Duo they
already use for Canvas. No token to copy, nothing to paste. The app gets an
OAuth access token (+ refresh token) and uses it for the same API calls.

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
  refresh. Needs the SDSU developer key (see above).
- `main.py` — FastAPI app: signup (SSO + token), `/login`,
  `/oauth/callback`, morning-report page, daily runner, token revoke.
- `crypto.py` — Fernet token vault (encrypted at rest, never logged).
- `db.py` — SQLite: users (+ OAuth refresh tokens) + daily briefings.
- `requirements.txt`, `.venv/` — the app's virtualenv (already installed).

## Run it locally

```bash
cd ~/workspace/founder/canvas-pulse/app
.venv/bin/uvicorn main:app --reload --port 8000
# open http://127.0.0.1:8000
```

- `/` — signup: "Sign in with Canvas" (SSO) or paste a token (beta)
- `/demo` — a sample morning report, no token needed
- `/briefing/{id}` — your morning report for today
- `POST /run-daily` — builds + stores every user's report (cron hits this)

Verified Nov 11: signup page 200, demo renders all five sections (Today,
Your Plan, Looking Ahead, Study Guides, Flags), bad token rejected (400),
`/login` without a developer key shows the honest "not ready yet" page,
bad OAuth state rejected (400). Morning-report planner verified on demo
data: Nov 17 crunch (5 items) nudges "Start ECON381 Problem Set #2
today", Nov 23 nudges the 100-pt ECON330 project 12 days early.

## Deploy (free tier)

Railway or Fly.io. Set `CANVAS_PULSE_KEY` to a Fernet key:
`.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Add a daily cron hitting `POST /run-daily` at each user's briefing time
(start with one run at 8:30 AM PT; per-user times come after Gate 1).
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
2. Push delivery (web push, VAPID keys) — the push line is already built
   by the engine; v2 wires it to real delivery.
3. Per-user briefing times in the runner (currently one daily run).
4. v2 slide summaries with a real LLM + shared course cache (only if Gate 1
   retention passes).
5. PWA / native app only after retention proves out — the web app IS the
   validation vehicle.
