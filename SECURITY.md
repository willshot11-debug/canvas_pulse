# Security Policy

## What Canvas Pulse protects

Canvas Pulse holds one valuable thing per user: access to their
Canvas account. Everything in this policy is built around that.

- **Canvas access is encrypted at rest.** Tokens are encrypted with
  Fernet (AES-128-CBC + HMAC) the moment they arrive, using a key
  kept in an environment variable, separate from the database. The
  key is never committed to the repo, never logged, never shown.
- **Passwords are never ours.** Sign-in happens on Microsoft's page
  (SSO) or via a Canvas token the student pastes. The app never sees,
  stores, or asks for a password.
- **Sessions are signed in, HttpOnly, SameSite=Lax, 30-day.**
  Revoking access destroys every session for that user.
- **Every data route is session-gated.** Briefing, ask, and revoke
  all check the signed-in user first. The old per-user briefing
  links redirect to the session page — there are no public links to
  anyone's report.
- **The daily report job needs a secret.** POST /run-daily requires
  the `X-Cron-Secret` header when `CRON_SECRET` is set; without it,
  only localhost may call it.
- **Abuse is rate-limited.** Signups, logins, AI questions, and
  waitlist joins are capped per IP per hour.
- **Cross-site posts are refused** (Origin check) and every response
  carries clickjacking, MIME-sniffing, and content-type protections.
- **The AI sees as little as possible.** Only assignment titles,
  dates, points, and slide text go to Gemini. No grades, names, or
  student IDs. Questions are not stored.

## What we do NOT claim

No app is impenetrable. The protections above make the valuable
data (Canvas access) hard to reach, encrypted if reached, and
revocable in one tap. The remaining risks are the usual ones:
a leaked server key, a Canvas-side breach, or a compromised
deployment host. The mitigations are key hygiene (rotate
`CANVAS_PULSE_KEY` if it ever leaks — old tokens become unreadable
and users re-sign-in), HTTPS-only production, and keeping the
repo private.

## Reporting a vulnerability

Do **not** open a public issue with exploit details. Message the
founder directly with what you found and how to reproduce it. We
will confirm receipt, fix it, and tell affected users what happened
— including whether any data was exposed.
