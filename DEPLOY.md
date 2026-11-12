# Deploying Canvas Pulse as a real website (Railway, free tier)

> **Going with Oracle Cloud free tier instead?** See
> **`ORACLE_DEPLOY.md`** — $0 forever, one setup script, same app.
> This page is the Railway path.

SDSU doesn't host student apps, so the website runs on Railway's
free tier, deployed straight from this GitHub repo. Your student
status still matters: the free domain comes from the GitHub Student
Pack (Namecheap `.me` domain, one year free).

## What hosting costs (honest version)

You need *some* host — without one, the app only runs on your
laptop while you start it, and nobody else can open it. Railway is
one option, not the only one, and the code is portable: switching
hosts later just means pointing the same repo somewhere else.

- **Railway Free: $0/month, but only $1 of usage credit a month.**
  A small app like this (one Python process, ~256MB RAM) costs
  roughly $4.50/month to run 24/7, so the $1 credit runs out
  partway through the month and the free plan has no custom domain.
  New accounts also get a **30-day trial with a $5 credit, no card
  required** — that's the free way to launch. After that, **Hobby
  is $5/month and includes $5 of credit**, which covers the app at
  beta scale (20–50 classmates barely moves the cost — the price is
  the server being on 24/7, not the number of users).
- **Render free: genuinely $0** (750 hours/month covers one service
  running around the clock), but the service **sleeps after 15
  minutes idle and takes about a minute to wake** — your 8:30 AM
  briefing would load slowly for the first person — and free
  services have **no persistent disk**, so the SQLite database (user
  accounts, tokens) resets when Render restarts the service.
  Fine for testing, bad for real classmates.
- **Oracle Cloud free tier: $0 forever** (a real small server), but
  you set it up yourself over SSH — the most work, the only
  truly-free-forever answer.

**Bottom line:** launch on Railway's free trial (fastest, no card),
and when the credit runs out, it's ~$5/month on Hobby — or move to
Oracle if $0 is a hard line. The Student Pack also includes hosting
credits (DigitalOcean, Azure) that cover months of a tiny server.

> Note (Nov 2026): Railway disclosed an environment-variable breach
> in October 2026 and paused new signups while investigating. Check
> railway.com before creating an account, and rotate any secret if
> you're ever unsure it stayed private.

## 1. Deploy from GitHub (about 10 minutes)

1. Go to [railway.app](https://railway.app) and sign in with GitHub
   (the **willshot11-debug** account).
2. **New Project → Deploy from GitHub repo** → pick
   `willshot11-debug/canvas_pulse`.
3. In the service settings, set **Root Directory** to `app`
   (the Python code lives in `app/`, not the repo root).
4. Railway auto-detects Python, installs `requirements.txt`, and
   starts the app with the `Procfile` (`uvicorn main:app`).
5. Railway gives you a public URL like
   `canvas-pulse-production.up.railway.app`. Open it — the landing
   page should load.

## 2. Environment variables (service → Variables)

Generate the secrets first (on your computer):

```bash
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

| Variable | Value | Required? |
|---|---|---|
| `CANVAS_PULSE_KEY` | the Fernet key from above | **Yes** — encrypts every Canvas token. Lose it and every user must re-sign-in. |
| `CRON_SECRET` | the random string from above | **Yes before sharing the link** — locks POST /run-daily. |
| `SESSION_COOKIE_SECURE` | `1` | Yes — the site is HTTPS, so cookies must be Secure. |
| `CANVAS_HOST` | `https://sdsu.instructure.com` | No (this is the default). |
| `SCHOOL_NAME` | `San Diego State University` | No (this is the default). |
| `GEMINI_API_KEY` | free key from aistudio.google.com | No — turns on AI plan/summaries. Works without it. |
| `CANVAS_PULSE_DB` | `/data/canvas_pulse.db` | Only with the volume below. |

## 3. Keep the database alive (important)

Railway's filesystem is **ephemeral**: without a volume, every
redeploy wipes the database and every user has to sign in again.
Fix it with a volume:

1. In the Railway project: **New → Volume**, mount path `/data`.
2. Set `CANVAS_PULSE_DB=/data/canvas_pulse.db` in Variables.
3. Redeploy. User accounts, tokens, and briefings now survive
   redeploys.

## 4. Morning reports without the cron (optional)

The app builds a briefing the first time a user opens it each day,
so it works with no cron at all. To pre-build everyone's report
before 8:30 AM, use [cron-job.org](https://cron-job.org) (free):
create a job that POSTs to `https://<your-domain>/run-daily` every
day at 8:00 AM PT, with header `X-Cron-Secret: <your CRON_SECRET>`.

## 5. Your own domain (after the Student Pack is approved)

1. Claim the free `.me` domain in the Student Pack (Namecheap).
2. In Railway: service → **Settings → Domains → Custom Domain**,
   enter `canvaspulse.me` (or whatever you claimed).
3. Railway shows the DNS record to add — add it in Namecheap
   (a CNAME to the Railway domain). It takes a few minutes to work.

## 6. Before you share the link with classmates

- [ ] `CANVAS_PULSE_KEY` set (tokens are useless without it).
- [ ] `CRON_SECRET` set.
- [ ] `SESSION_COOKIE_SECURE=1` set.
- [ ] Volume mounted + `CANVAS_PULSE_DB` set.
- [ ] Open the public URL in a private window: landing page loads,
      sample report works, sign-up works.
- [ ] The SSO "Sign in with SDSU Microsoft" button needs the SDSU
      developer key first — until then, classmates use the token
      option behind "Having trouble signing in?"
