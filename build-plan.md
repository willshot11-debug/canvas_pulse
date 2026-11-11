# Canvas Pulse — Build Plan (critique-adjusted)

Name: **Canvas Pulse**. One-line pitch: *"Your Canvas, translated for you — one morning briefing built from your courses, your deadlines, your exams. No two students get the same one."*

This plan replaces the "ambient AI academic operating system" scope with the
critique's conclusion: **the morning briefing IS the product.** Everything else
is a feature inside it, gated on retention.

## What changed vs. the original pitch (critique fixes)

| Critique | Fix in this plan |
|---|---|
| Token setup is the #1 killer | 60-second token guide inside signup; token-setup friction is a measured metric (see Gates). If <50% of signups finish setup, fix onboarding before building anything else. |
| "Figures out what matters for exams" can't be backed up | v1 shows ONLY real Canvas due dates. No exam guessing, no "what matters" claims. Slide summaries (v2) are labeled "from your slides" with source links, never presented as exam predictions. |
| "SI engine" oversells | Dropped. The product is a briefing + study notes. No SI language anywhere. |
| Caching margin only works at density | Caching is a v2 cost optimization, not a launch claim. Unit economics are modeled per-course-density (see below). |
| Token = full account permissions (security) | Tokens encrypted at rest (Fernet/AES), never logged, never in URLs, revocable from settings, minimal retention. Security is a feature to message, not a footnote. |
| "60-second briefing on the lock screen" overclaim | The push is one line + the #1 task. The briefing lives in-app. Marketing says exactly that. |
| Monthly billing churns students | **$15/semester**, free first beta semester. Students think in semesters. |
| Scope creep ("operating system") | v1 = briefing only. v2 = slide summaries + memory refresh. v3 = self-test questions. Each gated on the previous gate passing. |

## v1 — The Briefing (build now)

Working code: `briefing.py` in this folder. It already runs:
- `python3 briefing.py --demo` — briefing from sample data (your real Fall 2026 deadlines)
- `export CANVAS_TOKEN='<token>' && python3 briefing.py` — live briefing from Canvas

What v1 does: pulls active courses → assignments due in the next 10 days →
drops submitted items → groups by day → names one #1 task (earliest due,
ties by most points) → prints the briefing + a one-line push version.

What's still to build for a real v1 product (not in this script):
1. **Signup + token capture** — one page: school email → 60-sec token guide
   (Canvas > Account > Settings > Approved Integrations > New Access Token)
   → paste token → pick briefing time (default 8:30 AM).
2. **Daily runner** — cron/scheduler runs the briefing per user each morning,
   stores the result, sends the push line (web push; native app later).
3. **Token vault** — encrypt tokens at rest, never log them, one-click revoke.
4. **"Submitted" drop-off** — already in the script via submission state;
   keep it: a submitted item disappears from the next briefing.

## v2 — Slide Summaries + Shared Cache (only if v1 gate passes)

- Background file ingestion: download new course files via Canvas API,
  extract text (PPTX/PDF), summarize into plain-English notes.
- **Shared course-graph cache:** one summary per (course_id, file version),
  served to every student in that course. Cache key includes the file's
  updated_at so a re-uploaded deck invalidates the summary.
- Notes link back to the source file. Never claim exam relevance.
- Cost math that matters: caching only pays when a course has density.
  At 1–2 users per course, v2 costs ~full price. Density is a distribution
  goal, not a launch assumption.

## v3 — Memory Refresh + Self-Test (only if v2 gate passes)

- Spaced refresh: 1-sentence recap + one self-test question from slides
  uploaded 1–2 weeks ago, injected when an exam is N days out.
- Questions are generated from the summary, with the source slide cited.
  Bad questions teach wrong things, so v3 needs a quality check (even a
  simple "was this question useful?" thumbs-up/down per question).

## Validation gates (kill criteria — do not skip)

- **Gate 0 — setup:** 5 classmates try signup. If fewer than 3 finish the
  token step unassisted, onboarding is broken. Fix it or stop.
- **Gate 1 — retention:** 2 of 3 still opening the briefing after 1 week
  with no reminders from you. Fail = kill or pivot.
- **Gate 2 — beta:** 20 SDSU users, free first semester. 10+ opening daily
  after 2 weeks = go. Fewer = kill.
- **Gate 3 — pay:** first $15/semester conversions. 3+ paying users from
  the beta = real. Zero = the product is a nice free tool, not a business.

## Scale path (after Gate 2 passes)

1. **Density first, campuses second.** One campus, course by course: get
   10+ users in the same large courses (ECON 360-style). Density is what
   makes caching real and what makes word-of-mouth work ("everyone in 360
   uses it").
2. **Campus ambassadors:** one student per big course posts their briefing
   screenshot; they get a free semester per 5 signups.
3. **Next campuses:** same playbook, SDSU → UCSD/USD → CSU system. Same
   Canvas API everywhere, so the tech ports; the grind is distribution.
4. **ZIP Launchpad (SDSU):** applications reopen Jan 1, 2027 — free
   incubator, up to $5,000 non-equity. Apply with Gate 1/2 evidence, not
   with a pitch deck.
5. **What scale does NOT mean:** no Bloomberg-style terminal, no
   institution-wide deals until students pull it in. Bottom-up or nothing.

## Unit economics (honest version)

- Price: $15/semester. 1,000 paying users = $15,000/semester.
- COGS at density: summaries cached per course → marginal cost per user
  is push + storage, cents. At low density, v2 summaries cost real LLM
  spend per user — budget for that, don't assume the cache.
- Real cost center: acquisition. Students are expensive to reach and
  churn every semester. Referral (free semester per 5 signups) is the
  cheapest channel; paid ads to students rarely pay back at $15.
- Gross margin is not profit. The business works only if retention +
  referral keep CAC near zero.

## Risks that stay open (do not hand-wave)

- SDSU/Instructure restricts personal API tokens → product dies. Mitigation:
  keep the token flow honest, watch Canvas API changelogs, never scrape.
- Wrong data → lost trust. Mitigation: show only verified due dates, cite
  sources on every summary, one wrong briefing = one lost user forever.
- Instructure builds this natively. Mitigation: speed + personalization
  depth; an LMS vendor ships generic features, not a personal briefing.
- FERPA/privacy questions from the university. Mitigation: tokens encrypted,
  data minimization (store briefings, not full file contents longer than
  needed), clear privacy page before launch.

## Next actions for Will

1. Generate your Canvas API token (60-sec guide is in briefing.py's header).
2. Run the live briefing: `export CANVAS_TOKEN='...' && python3 briefing.py`.
3. Ask 5 classmates the $3/mo question — now reframed as $15/semester:
   "Would you pay $15 a semester for a morning text that tells you exactly
   what's due and what to do first, built from your Canvas?"
4. Report back who said yes + what they'd change. That decides Gate 0/1.
