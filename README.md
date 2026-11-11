# Canvas Pulse

**Your Canvas, translated for you.** One morning report built from *your* courses, *your* deadlines, *your* #1 task — plus study guides from your slides and a look at the week ahead.

## What it does

Every morning, per student:
- **Today** — classes from the Canvas calendar + anything due today
- **Your plan** — the #1 task, suggested order, crunch-day warnings (3+ items or 100+ pts on one day → "start the big one today")
- **Looking ahead** — the next 10 days, grouped by day
- **Study guides** — key points lifted from your newest slides, plus AI summaries (one free Gemini key, cached per course file)
- **Syllabus fallback** — dates Canvas doesn't list, pulled from your course syllabus (syllabus body, then the syllabus PDF in the course Files folder), labeled "from your syllabus — confirm", never guessed. Exams with no sitting time get flagged openly.

Sign-in is either Canvas OAuth (Microsoft SSO redirect — needs SDSU to issue a developer key) or a personal Canvas API token for the beta.

## Layout

- `app/` — the FastAPI web app (see [app/README.md](app/README.md))
- `briefing.py` — standalone v1 briefing engine (CLI demo)
- `build-plan.md` — build plan, validation gates, scale path
- `marketing-plan.md` — personalization marketing plan

## Run it locally

```bash
cd app
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn main:app --reload --port 8000
# open http://127.0.0.1:8000
```

## Pricing

Free this semester (beta). Then $15/semester. Bring 5 classmates, next semester free.

## Status

v1 + SSO + morning report + Gemini summaries built Nov 11, 2026. Validation gates: 5 classmates try signup → 2 of 3 still opening after a week → 20-user beta → first paying users.
