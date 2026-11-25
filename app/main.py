"""Canvas Pulse web app (v1 scaffold).

What this is: a synced, separate application that does what the assistant
does by hand each morning — per user, every day:
  Canvas API (assignments) -> syllabus fallback (Files folder) ->
  one personal briefing -> stored + shown on the user's page.

Routes:
  GET  /                  signup page, or your briefing if signed in
  POST /signup            verify the token, encrypt + store it, sign you in
  GET  /login             school Microsoft sign-in via Canvas OAuth2
  GET  /briefing          today's briefing for the signed-in user
  POST /done              toggle a check-off on one briefing item
  GET  /ask  POST /ask    ask about your week, from your own Canvas data
  POST /logout            sign out (deletes the session)
  GET  /demo              the briefing format on sample data — no token needed
  POST /run-daily         cron builds + stores each user's briefing
                          at THEIR chosen briefing time (?at=HH:MM
                          overrides the run time; a missed slot is
                          caught up on the next run)
  GET  /settings  POST /settings
                          signed-in user changes their briefing time
                          and appearance (theme, accent, density,
                          font size, layout — v16, per-user)
  GET  /vapid-public-key  the VAPID public key (503 when push is off)
  POST /push/subscribe    store this browser's push subscription
  POST /push/unsubscribe  forget this browser's push subscription
  POST /users/{id}/revoke delete the stored token (user re-enters to resume)
  GET  /static/*          PWA files (manifest, icons, service worker)

Run locally:
  .venv/bin/uvicorn main:app --reload --port 8000
  then open http://127.0.0.1:8000

Deploy (free tier): Railway or Fly.io — set CANVAS_PULSE_KEY to a Fernet
key (generate with: .venv/bin/python -c "from cryptography.fernet import
Fernet; print(Fernet.generate_key().decode())"), add a daily cron hitting
POST /run-daily. SQLite is fine for the beta; move to Postgres at Gate 2.
"""
import hashlib
import html as html_lib
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

import crypto
import db
import engine
import auth
import ask
import curate
import sessions
import features
import premium
import push
import security
from briefing import DEMO_ITEMS, DEMO_NOW  # noqa: E402 — demo data only

app = FastAPI(title="Canvas Pulse")
FERNET = crypto.get_fernet()
LOCAL_TZ = ZoneInfo("America/Los_Angeles")

STATIC_DIR = Path(__file__).parent / "static"
app.add_middleware(security.SecurityHeadersMiddleware)

# App icons generate on first run (static/icons.py) — the repo upload
# path only accepts text, so PNGs can't be committed. A failed icon
# never stops the app from starting.
try:
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("cp_icons", STATIC_DIR / "icons.py")
    _mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    _mod.ensure_icons(STATIC_DIR)
except Exception as _exc:  # noqa: BLE001 — icons are cosmetic
    print(f"canvas-pulse: icon setup skipped ({_exc})")


@app.get("/static/sw.js")
def service_worker():
    """Serve the service worker with the header that lets a worker at
    /static/sw.js control scope '/' — without it, the worker could only
    control /static/* and could never cache '/' or '/briefing'. Defined
    before the /static mount below so it takes precedence for this path.
    """
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# PWA tags + install handling, included on EVERY page via page() and
# SIGNUP_HTML. Plain string (not an f-string) because the JS braces
# would need doubling. The script is fully guarded: if service workers
# or the install prompt are unavailable, the page just works without them.
PWA_HEAD = """
<link rel="manifest" href="/static/manifest.webmanifest">
<meta name="theme-color" content="#0b0f1a">
<link rel="apple-touch-icon" href="/static/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Canvas Pulse">
<script>
(function(){
  try {
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/static/sw.js', {scope: '/'}).catch(function(){});
    }
    var deferred = null;
    window.addEventListener('beforeinstallprompt', function(e){
      e.preventDefault();
      deferred = e;
      var b = document.getElementById('install-btn');
      if (b) b.hidden = false;
    });
    document.addEventListener('DOMContentLoaded', function(){
      var installBtn = document.getElementById('install-btn');
      if (installBtn) installBtn.addEventListener('click', function(){
        if (!deferred) return;
        deferred.prompt();
        if (deferred.userChoice) {
          deferred.userChoice.then(function(){ deferred = null; installBtn.hidden = true; }).catch(function(){});
        }
      });
      var isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent || '');
      var isStandalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || window.navigator.standalone;
      var iosHint = document.getElementById('ios-hint');
      if (isIOS && !isStandalone && iosHint) iosHint.hidden = false;
    });
    // Check-off toggle: play the Lottie check when animations.js is
    // loaded, otherwise submit immediately. Defined here (inline, so
    // it always exists) — animations.js only provides __cpCheckAnim.
    window.cpDoneToggle = function(box){
      if (window.__cpCheckAnim) { window.__cpCheckAnim(box); }
      else { box.form.submit(); }
    };
    // Submit feedback: spin the submit button, and for the signup
    // form (which builds the briefing server-side) show the loading
    // overlay with the Lottie spinner while the server works.
    document.addEventListener('submit', function(e){
      var f = e.target;
      var b = f.querySelector('button[type="submit"], button:not([type])');
      if (b && !b.classList.contains('is-loading')) {
        b.classList.add('is-loading');
        b.disabled = true;
      }
      if (f.getAttribute('action') === '/signup') {
        var o = document.getElementById('loading-overlay');
        if (o) {
          o.hidden = false;
          if (window.__cpShowLoading) window.__cpShowLoading();
        }
      }
    }, true);
  } catch (e) {}
})();
</script>
"""

# Demo look-ahead for the sample report: your real Thu Nov 12 classes
# (Wed Nov 11 is Veterans Day — campus closed, so TODAY is empty on purpose)
# and a study sheet drawn from your real ECON441 Week 11 deck.
DEMO_EVENTS = [
    {"title": "ECON360 — International Economic Problems",
     "start_at": "2026-11-12T11:00:00-08:00", "end_at": "2026-11-12T12:15:00-08:00",
     "location": "LH 345"},
    {"title": "ECON441 — Introduction to Econometrics",
     "start_at": "2026-11-12T12:30:00-08:00", "end_at": "2026-11-12T13:45:00-08:00",
     "location": "LSS 246"},
    {"title": "ECON381 — Economics of Immigration",
     "start_at": "2026-11-12T14:00:00-08:00", "end_at": "2026-11-12T15:15:00-08:00",
     "location": "HT 183"},
]
DEMO_GUIDES = [{
    "course": "ECON441",
    "file": "Week11.pdf (Lecture 22 — measurement error + missing data)",
    "points": [
        "Classical measurement error in an explanatory variable biases the OLS coefficient toward zero (attenuation bias).",
        "Measurement error in the dependent variable leaves OLS unbiased but inflates the error variance.",
        "Non-random sample selection based on the dependent variable biases results; selection on an independent variable does not.",
        "Missing data is only harmless when it is missing at random.",
    ],
    "url": "",
}]

# Design system lives in app/static/app.css (v8: Gemini-style, light,
# academic, phone-first). Every page links it — see page() and
# SIGNUP_HTML below.
APP_CSS_LINK = '<link rel="stylesheet" href="/static/app.css">'

# Slim app bar on every page: the Gemini-style sparkle mark + name.
APP_BAR = ('<header class="app-bar"><span class="sparkle">✦</span>'
           '<span class="app-bar-name">Canvas Pulse</span></header>')

# ---- personalized greeting + bottom nav (v9: "a complete app") ----
_NAV_TABS = [("today", "Today", "/briefing"),
             ("ask", "Ask", "/ask"),
             ("sample", "Sample", "/demo")]


def _bottom_nav(active=None):
    """Fixed bottom tab bar on every page — Today / Ask / Sample.
    Only links to pages that exist; no invented routes."""
    links = []
    for key, label, href in _NAV_TABS:
        cls = "bottom-nav-link active" if key == active else "bottom-nav-link"
        links.append(f"<a class='{cls}' href='{href}'>{label}</a>")
    return ("<nav class='bottom-nav' aria-label='Main'>"
            + "".join(links) + "</nav>")


def _first_name(user):
    """First name from the stored Canvas display name, or None."""
    name = (user or {}).get("name") or ""
    return name.strip().split()[0] if name.strip() else None


def _greeting_parts(now):
    """Time-aware greeting from the student's local time."""
    h = now.hour
    if h < 12:
        return "Good morning", "Let's get started"
    if h < 17:
        return "Good afternoon", "Here's your day"
    return "Good evening", "Let's wrap up the day"


def _greeting_html(first_name, now):
    """'Good morning, Will — let's get started', with the name in the
    Gemini gradient. No name on file -> a neutral 'Hi there'; never a
    blank, 'null', or a raw email/username."""
    sal, sub = _greeting_parts(now)
    if first_name:
        head = (f"{sal}, <span class='grad'>"
                f"{html_lib.escape(first_name)}</span>")
    else:
        head = "Hi there"
    return (f"<div class='greeting'><h1>{head}</h1>"
            f"<p class='greeting-sub'>{sub}</p></div>")

SIGNUP_HTML = f"""<!doctype html><html data-theme="dark" data-accent="violet" data-density="comfortable" data-font-size="standard" data-layout="standard"><head><meta name="viewport"
content="width=device-width,initial-scale=1"><title>Canvas Pulse</title>
{PWA_HEAD}{APP_CSS_LINK}</head><body>
<div class="app-main">
{APP_BAR}
<div class="hero">
<div id="hero-anim" class="hero-anim" aria-label="Sunrise animation"></div>
<h1 class="hero-title">Your Canvas,<br><span class="grad">translated for you.</span></h1>
<p class="hero-sub">One morning report built from <em>your</em> courses,
<em>your</em> deadlines, <em>your</em> #1 task — plus study guides from
your slides and a look at the week ahead.</p>
<p><a href="/login"><button class="big">Sign in with {auth.SCHOOL_NAME} Microsoft</button></a></p>
<button id="install-btn" hidden>Add to Home Screen</button>
<p id="ios-hint" class="note" hidden>On iPhone: tap Share, then Add to Home Screen.</p>
<p class="note">You're sent to your school's Microsoft sign-in — the same
one you use for Canvas — then straight back here, signed in for 30 days.
No token to copy.</p>
<p><a href="/demo">See a sample morning report →</a></p>
<div class="trust-row">
<span><a href="/privacy">Your info is protected</a></span>
<span>Made by an SDSU student</span>
<span>Free this semester (beta)</span>
</div>
<p class="note">Then $15/semester. Bring 5 classmates and your next
semester is free.</p>
<details>
<summary>Having trouble signing in? Use a Canvas token instead</summary>
<form method="post" action="/signup">
<label>School email</label>
<input name="email" type="email" required placeholder="you@sdsu.edu">
<label>Canvas API token</label>
<input name="token" type="password" required autocomplete="off"
placeholder="Paste your token — never shown to anyone">
<p class="note">60-second setup: Canvas &gt; Account &gt; Settings &gt;
Approved Integrations &gt; New Access Token &gt; copy it once.
Your token is encrypted on our server, never logged, and you can revoke
it anytime.</p>
<label>Briefing time</label>
<select name="briefing_time">
<option value="07:00">7:00 AM</option>
<option value="08:00">8:00 AM</option>
<option value="08:30" selected>8:30 AM</option>
<option value="09:00">9:00 AM</option>
</select>
<button type="submit">Start my briefing</button>
</form>
</details>
</div>
<div id="loading-overlay" hidden><div id="loading-anim"></div><p>Building your morning report…</p></div>
<script src="/static/lottie.min.js"></script>
<script src="/static/animations.js"></script>
</div>
{_bottom_nav()}
</body></html>"""


# ---- appearance preferences (v16) ---------------------------------------
# The whole app re-themes from one per-user preference set, applied as
# data-* attributes on <html> (see static/app.css). Signed-out pages
# render the defaults (futuristic dark). Preferences live in the DB
# (db.get_preferences / db.set_preferences) and are edited only on
# /settings — never in a cookie or localStorage.
_SIDEBAR_TABS = [("today", "Today", "/briefing"),
                 ("ask", "Ask", "/ask"),
                 ("sample", "Sample", "/demo"),
                 ("settings", "Settings", "/settings")]


def _sidebar(active=None):
    """Left sidebar navigation on wide screens (Linear-style shell).
    The same links as the mobile bottom nav, plus Settings. Hidden
    below 960px by CSS — phones keep the bottom nav."""
    links = []
    for key, label, href in _SIDEBAR_TABS:
        cls = "side-link active" if key == active else "side-link"
        links.append(f"<a class='{cls}' href='{href}'>{label}</a>")
    return ("<aside class='sidebar' aria-label='Main'>"
            "<div class='side-logo'><span class='sparkle'>✦</span> "
            "Canvas Pulse</div>"
            "<nav class='side-nav'>" + "".join(links) + "</nav>"
            "<div class='side-foot'>Your Canvas, translated.</div>"
            "</aside>")


def _page_prefs(request):
    """The signed-in user's appearance prefs, else the defaults."""
    user_id = sessions.get_user_id(request)
    if not user_id:
        return dict(db.PREFERENCE_DEFAULTS)
    return db.get_preferences(user_id)


def page(title, body, active=None, prefs=None):
    prefs = db.normalize_preferences(prefs)
    attrs = ("data-theme='{theme}' data-accent='{accent}' "
             "data-density='{density}' data-font-size='{font_size}' "
             "data-layout='{layout}'").format(**prefs)
    return (f"<!doctype html><html {attrs}><head><meta name='viewport' "
            f"content='width=device-width,initial-scale=1'><title>{title}"
            f"</title>{PWA_HEAD}{APP_CSS_LINK}</head><body>"
            f"<div class='app-shell'>{_sidebar(active)}"
            f"<div class='app-main'>{APP_BAR}{body}</div></div>"
            f"{_bottom_nav(active)}</body></html>")


@app.get("/")
def home(request: Request):
    if sessions.get_user_id(request):
        return RedirectResponse("/briefing", status_code=303)
    return HTMLResponse(SIGNUP_HTML)


@app.get("/demo", response_class=HTMLResponse)
def demo():
    items = [{**it, "kind": "assignment", "source": "canvas"}
             for it in DEMO_ITEMS]
    plan = engine.plan_day(items, DEMO_NOW)
    text, push = engine.format_morning_report(
        items, [], [], DEMO_EVENTS, DEMO_GUIDES, plan, DEMO_NOW, 10)
    body = (_greeting_html("Will", DEMO_NOW)
            + "<p class='note'>Built from sample "
            "Fall 2026 deadlines, classes, and slides — yours will be built "
            "from your Canvas.</p>"
            f"<pre>{html_lib.escape(text)}</pre>"
            f"<p class='note'>Push line: {html_lib.escape(push)}</p>"
            "<p><a href='/ask'>Try asking about this sample week →</a></p>"
            "<p><a href='/'>← Get your own report</a></p>")
    return page("Canvas Pulse — sample", body, active="sample")


@app.get("/privacy", response_class=HTMLResponse)
def privacy():
    """Plain-English privacy promise. No legalese, no hidden tracking.

    The point of this page is trust: a student hands over Canvas
    access, so the app says exactly what it stores, what it never
    stores, and how to take it all back.
    """
    body = (
        "<h1>How your information is protected</h1>"
        "<p>Canvas Pulse reads your Canvas so it can tell you what's "
        "due and what to do first. Here's exactly what happens with "
        "your information.</p>"
        "<h2>What we store</h2>"
        "<ul>"
        "<li>Your school email and your briefing time.</li>"
        "<li>Your Canvas access, <b>encrypted</b> — locked with a key "
        "kept separate from the data, so even if someone got the "
        "database file, they couldn't read your access.</li>"
        "<li>Your morning reports, so you can re-open today's.</li>"
        "<li>If you turn on morning notifications, your browser's "
        "push subscription (its delivery address + encryption keys) "
        "— no deadline data. The notification itself is encrypted "
        "between our server and your browser, so the delivery service "
        "can't read it.</li>"
        "</ul>"
        "<h2>What we never store</h2>"
        "<ul>"
        "<li>Your Canvas or Microsoft password. You type it into "
        "Microsoft's sign-in page, never into this app.</li>"
        "<li>Your Canvas token in readable form. It is encrypted the "
        "moment it arrives and is never shown, logged, or emailed.</li>"
        "<li>Your questions. Ask-and-answer is not saved.</li>"
        "<li>Your grades, name, or student ID are never sent to the AI "
        "— only assignment titles, dates, points, and slide text.</li>"
        "</ul>"
        "<h2>What the AI sees</h2>"
        "<p>Slide summaries go to Google's Gemini to be turned into "
        "plain words. Google's free tier may use that text for "
        "training. Your slides are course material, not personal data "
        "— but if that ever bothers you, revoke access below and it's "
        "over.</p>"
        "<h2>Who can see your information</h2>"
        "<p>Only you. Every report page checks your signed-in session "
        "first. There is no shared feed, no admin view of your "
        "deadlines, and the code itself lives in a private repository "
        "only the founder can open.</p>"
        "<h2>Take it all back, anytime</h2>"
        "<p>One tap on your briefing page — <b>Revoke my Canvas "
        "access</b> — deletes your token, ends all your sessions, "
        "removes your reports, and deletes your push subscriptions. "
        "Your Canvas account is untouched; "
        "revoking here only cuts this app's access.</p>"
        "<h2>How the app defends itself</h2>"
        "<p>Sign-ins and AI questions are rate-limited, the daily "
        "report job needs a secret key, cross-site form posts are "
        "refused, and every page carries clickjacking and content-type "
        "protections. No app is unbreakable — but the valuable thing, "
        "your Canvas access, is encrypted, gated, and revocable, "
        "which is what actually protects you if something goes "
        "wrong.</p>"
        "<p><a href='/'>← Back</a></p>")
    return page("Canvas Pulse — your privacy", body)


@app.get("/login")
def login(request: Request):
    """SSO sign-in: Canvas -> SDSU Microsoft login -> back here.

    If the SDSU developer key isn't configured yet, say so plainly and
    point at the token path instead of failing silently.
    """
    if security.rate_limited(request, "login"):
        return HTMLResponse(page("Slow down",
            "<h1>Too many sign-ins from this connection</h1>"
            "<p>Try again in a bit.</p>"), status_code=429)
    if not auth.get_oauth_config():
        return HTMLResponse(page(
            "Canvas Pulse — sign-in not ready yet",
            "<h1>School sign-in isn't switched on yet</h1>"
            f"<p>One tap will send you to {auth.SCHOOL_NAME}'s Microsoft "
            "sign-in — the same one you use for Canvas — and back here, "
            "signed in for 30 days. That needs SDSU to issue Canvas Pulse "
            "a Canvas developer key (the one admin step — the app can't "
            "create it itself). Until then, the token option works today:</p>"
            "<p><a href='/'>← Sign up with a Canvas token (beta)</a></p>"))
    state = auth.new_state()
    return RedirectResponse(auth.authorization_url(state), status_code=302)


@app.get("/oauth/callback")
def oauth_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return HTMLResponse(page("Sign-in failed",
            f"<h1>Canvas sign-in failed</h1><p>{html_lib.escape(error)}</p>"
            "<p><a href='/'>← Try again</a></p>"), status_code=400)
    if not auth.consume_state(state):
        return HTMLResponse(page("Sign-in failed",
            "<h1>That sign-in link expired</h1><p>Please sign in again.</p>"
            "<p><a href='/login'>← Sign in with Canvas</a></p>"),
            status_code=400)
    try:
        tokens = auth.exchange_code(code)
    except requests.HTTPError as exc:
        return HTMLResponse(page("Sign-in failed",
            f"<h1>Canvas wouldn't exchange the code</h1>"
            f"<p>{html_lib.escape(str(exc))}</p>"
            "<p><a href='/login'>← Try again</a></p>"), status_code=502)
    access = tokens.get("access_token", "")
    session = engine.make_session(access)
    ok, who = engine.verify_token(session)
    if not ok:
        return HTMLResponse(page("Sign-in failed",
            f"<h1>{html_lib.escape(who)}</h1>"
            "<p><a href='/login'>← Try again</a></p>"), status_code=400)
    # Canvas doesn't hand back the school email with the token, so ask once.
    import secrets as _secrets
    key = _secrets.token_urlsafe(18)
    refresh = tokens.get("refresh_token")
    expires_at = None
    if tokens.get("expires_in"):
        from datetime import timedelta as _td
        expires_at = (datetime.now(LOCAL_TZ) + _td(
            seconds=int(tokens["expires_in"]))).isoformat()
    _pending_sso[key] = {
        "name": who,
        "access_enc": crypto.encrypt_token(FERNET, access),
        "refresh_enc": (crypto.encrypt_token(FERNET, refresh)
                        if refresh else None),
        "expires_at": expires_at,
    }
    return RedirectResponse(f"/sso/finish?key={key}", status_code=303)


# Pending SSO sign-ins waiting for the one-time email step.
_pending_sso = {}


@app.get("/sso/finish", response_class=HTMLResponse)
def sso_finish(key: str = ""):
    pending = _pending_sso.get(key)
    if not pending:
        return HTMLResponse(page("Sign-in expired",
            "<h1>That sign-in expired</h1><p>Please sign in again.</p>"
            "<p><a href='/login'>← Sign in with Canvas</a></p>"),
            status_code=400)
    body = (f"<h1>Hi, {html_lib.escape(pending['name'])}</h1>"
            "<p>Canvas signed you in. One last thing — your school email, "
            "so we know where your morning report belongs:</p>"
            "<form method='post' action='/sso/finish'>"
            f"<input type='hidden' name='key' value='{html_lib.escape(key)}'>"
            "<label>School email</label>"
            "<input name='email' type='email' required "
            "placeholder='you@sdsu.edu'>"
            "<label>Briefing time</label>"
            "<select name='briefing_time'>"
            "<option value='07:00'>7:00 AM</option>"
            "<option value='08:00'>8:00 AM</option>"
            "<option value='08:30' selected>8:30 AM</option>"
            "<option value='09:00'>9:00 AM</option>"
            "</select><button type='submit'>Start my morning report</button>"
            "</form>")
    return page("Canvas Pulse — almost there", body)


@app.post("/sso/finish")
def sso_finish_post(key: str = Form(...), email: str = Form(...),
                    briefing_time: str = Form("08:30")):
    pending = _pending_sso.pop(key, None)
    if not pending:
        return HTMLResponse(page("Sign-in expired",
            "<h1>That sign-in expired</h1><p>Please sign in again.</p>"
            "<p><a href='/login'>← Sign in with Canvas</a></p>"),
            status_code=400)
    if not security.valid_email(email) or not security.valid_briefing_time(
            briefing_time):
        return HTMLResponse(
            page("Canvas Pulse — check your details",
                 "<h1>That email or briefing time doesn't look right</h1>"
                 "<p><a href='/login'>← Sign in again</a></p>"),
            status_code=400)
    user_id = db.create_or_update_user(
        email.strip().lower(),
        pending["access_enc"],
        briefing_time=briefing_time,
        refresh_token_enc=pending["refresh_enc"],
        token_expires_at=pending["expires_at"])
    db.set_name(user_id, pending["name"])
    resp = RedirectResponse("/briefing", status_code=303)
    sessions.set_session_cookie(resp, sessions.create_session(user_id))
    return resp


@app.post("/signup")
def signup(request: Request, email: str = Form(...), token: str = Form(...),
           briefing_time: str = Form("08:30")):
    if security.rate_limited(request, "signup"):
        return HTMLResponse(page("Slow down",
            "<h1>Too many signups from this connection</h1>"
            "<p>Try again in a bit.</p>"), status_code=429)
    email = email.strip().lower()
    if not security.valid_email(email):
        return HTMLResponse(
            page("Canvas Pulse — check your email",
                 "<h1>That email doesn't look right</h1>"
                 "<p>Use your school email, like you@sdsu.edu.</p>"
                 "<p><a href='/'>← Back</a></p>"),
            status_code=400)
    if not security.valid_briefing_time(briefing_time):
        return HTMLResponse(
            page("Canvas Pulse — check your briefing time",
                 "<h1>That briefing time isn't one of the options</h1>"
                 "<p><a href='/'>← Back</a></p>"),
            status_code=400)
    session = engine.make_session(token.strip())
    ok, who = engine.verify_token(session)
    if not ok:
        return HTMLResponse(
            page("Canvas Pulse — token problem",
                 f"<div class='state-card'><h1>That token didn't work</h1>"
                 f"<p>{html_lib.escape(who)}</p>"
                 "<p>Check the token (Canvas &gt; Account &gt; Settings &gt; "
                 "Approved Integrations) and try again.</p>"
                 "<p><a href='/'>← Back</a></p></div>"),
            status_code=400)
    token_enc = crypto.encrypt_token(FERNET, token.strip())
    user_id = db.create_or_update_user(email, token_enc, briefing_time)
    db.set_name(user_id, who)
    resp = RedirectResponse("/briefing", status_code=303)
    sessions.set_session_cookie(resp, sessions.create_session(user_id))
    return resp


# ------------------------------------------- briefing engagement layer ----
# Everything here is computed from REAL saved data only: the day's
# briefing items (db.briefings.items_json) and the run dates in
# db.briefings. No AI calls, no guesses, no exam predictions.

_COURSE_PALETTE = ["#d3e3fd", "#eaddff", "#f8d7e3",
                   "#ceead6", "#feefc3", "#cbf0f8"]


def _course_color(course):
    """Deterministic chip color per course name (hash -> fixed palette)."""
    h = int(hashlib.md5((course or "Canvas").encode()).hexdigest(), 16)
    return _COURSE_PALETTE[h % len(_COURSE_PALETTE)]


def _fmt_points(value):
    """0.5 -> '0.5', 16.0 -> '16', None -> ''."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return "%g" % value


def _item_key(it):
    """Stable key for a check-off. Canvas items carry no id, so the
    fallback is kind + title + due time — stable across rebuilds of
    the same briefing."""
    kind = it.get("kind") or "assignment"
    if it.get("id") is not None:
        return f"{kind}:{it.get('source') or 'canvas'}:{it['id']}"
    return (f"{kind}:{it.get('name') or it.get('label') or ''}:"
            f"{it.get('due_at') or it.get('date') or ''}")


def _countdown(due, now):
    """'in 26h 14m' style countdown from now. Never negative: an item
    past due (stale demo data) reads 'due now'."""
    secs = int((due - now).total_seconds())
    if secs <= 0:
        return "due now"
    if secs < 3600:
        return f"in {secs // 60}m"
    if secs < 48 * 3600:
        return f"in {secs // 3600}h {(secs % 3600) // 60:02d}m"
    return f"in {secs // 86400}d {(secs % 86400) // 3600}h"


def _streak(user_id, today):
    """Consecutive days ending today with a saved briefing."""
    have = set(db.briefing_dates(user_id))
    day = date.fromisoformat(today)
    n = 0
    while day.isoformat() in have:
        n += 1
        day -= timedelta(days=1)
    return n


def _streak_html(user_id, today):
    n = _streak(user_id, today)
    if n >= 2:
        return (f"<div class='streak-chip'><span class='flame'>🔥</span> "
                f"{n}-day streak</div>")
    return ("<div class='streak-chip'>Start your streak — "
            "open tomorrow</div>")


def _parse_items(saved):
    """Parsed items from a saved briefing row (Canvas items only)."""
    if not saved:
        return []
    try:
        items = json.loads(saved.get("items_json") or "[]")
    except (ValueError, TypeError):
        return []
    return [it for it in items if isinstance(it, dict)]


def _remaining(items, done_keys):
    """(item, due) pairs for items not checked off, due parsed."""
    out = []
    for it in items:
        if _item_key(it) in done_keys:
            continue
        due = engine.parse_dt(it.get("due_at"))
        if due:
            out.append((it, due))
    return out


def _stat_chips_html(items, done_keys, now):
    """Deadlines this week, points on the line, next deadline countdown.
    All counts are REMAINING items only — checked-off work is out."""
    remaining = _remaining(items, done_keys)
    week = [it for it, due in remaining
            if due <= now + timedelta(days=7)]
    pts = sum(it["points"] for it, _ in remaining
              if isinstance(it.get("points"), (int, float)))
    if remaining:
        nxt, due = min(remaining, key=lambda pair: pair[1])
        next_html = (f"<div class='num' style='font-size:18px'>"
                     f"{html_lib.escape(nxt.get('course') or '')} — "
                     f"{html_lib.escape(nxt.get('name') or '')}</div>"
                     f"<div class='sub'>{_countdown(due, now)}</div>")
    else:
        next_html = ("<div class='num' style='font-size:18px'>All done</div>"
                     "<div class='sub'>Nothing left this week.</div>")
    return (
        "<div class='chips'>"
        f"<div class='chip-stat'><div class='num'>{len(week)}</div>"
        "<div class='lbl'>due this week</div></div>"
        f"<div class='chip-stat'><div class='num'>{_fmt_points(pts)}</div>"
        "<div class='lbl'>points on the line</div></div>"
        f"<div class='chip-stat'>{next_html}</div>"
        "</div>")


def _week_strip_html(items, done_keys, today, now):
    """Mon–Sun strip for the current week. A dot marks any day with a
    remaining deadline; the day's remaining point total sits under it."""
    today_d = date.fromisoformat(today)
    monday = today_d - timedelta(days=today_d.weekday())
    by_day = {}
    for it, due in _remaining(items, done_keys):
        by_day.setdefault(due.date(), []).append(it)
    cells = []
    for i in range(7):
        d = monday + timedelta(days=i)
        day_items = by_day.get(d, [])
        pts = sum(it["points"] for it in day_items
                  if isinstance(it.get("points"), (int, float)))
        pts_txt = f"{_fmt_points(pts)} pts" if pts else ""
        dot = "●" if day_items else ""
        cls = "week-day today" if d == today_d else "week-day"
        cells.append(
            f"<div class='{cls}'><div class='dow'>{d.strftime('%a')}</div>"
            f"<div class='date'>{d.day}</div>"
            f"<div class='dot'>{dot}</div>"
            f"<div class='pts'>{pts_txt}</div></div>")
    return "<div class='week-strip'>" + "".join(cells) + "</div>"


def _item_cards_html(items, done_keys, user_id, now):
    """One checkable card per assignment, soonest first. Toggling
    posts to /done and reloads — it never rebuilds the briefing or
    calls Canvas."""
    parsed = []
    for it in items:
        due = engine.parse_dt(it.get("due_at"))
        if due:
            parsed.append((it, due))
    parsed.sort(key=lambda pair: pair[1])
    cards = []
    first_pending = True  # the soonest undone item is the #1 task:
    # it gets the gradient ring + "do this first" badge (CSS only).
    for it, due in parsed:
        key = _item_key(it)
        done = key in done_keys
        top_task = (not done) and first_pending
        if top_task:
            first_pending = False
        pts = it.get("points")
        pts_txt = (f" · {_fmt_points(pts)} pts"
                   if isinstance(pts, (int, float)) else "")
        when = "✓ Done" if done else _countdown(due, now)
        cards.append(
            f"<div class='item-card{' done' if done else ''}"
            f"{' top-task' if top_task else ''}'>"
            "<form method='post' action='/done'>"
            "<input type='hidden' name='item_key' "
            f"value='{html_lib.escape(key, quote=True)}'>"
            f"<input type='hidden' name='user_id' value='{user_id}'>"
            "<input type='checkbox' class='done-check' "
            "onchange='window.cpDoneToggle(this)'"
            f"{' checked' if done else ''} aria-label='Mark done'>"
            "<span class='check-anim' hidden></span></form>"
            "<div class='item-main'>"
            f"<span class='course-chip' style='background:"
            f"{_course_color(it.get('course'))}'>"
            f"{html_lib.escape(it.get('course') or 'Canvas')}</span>"
            f"<span class='item-name'>{html_lib.escape(it.get('name') or 'Untitled')}</span>"
            f"<span class='item-meta'>{due.strftime('%a %b %d · %-I:%M %p')}{pts_txt}</span>"
            "</div>"
            f"<span class='item-when{' done-mark' if done else ''}'>{when}</span>"
            "</div>")
    return "".join(cards)


@app.get("/briefing", response_class=HTMLResponse)
def briefing(request: Request):
    user_id = sessions.get_user_id(request)
    if not user_id:
        return RedirectResponse("/", status_code=303)
    user = db.get_user(user_id)
    if not user:
        resp = RedirectResponse("/", status_code=303)
        sessions.clear_session_cookie(resp)
        return resp
    today = datetime.now(LOCAL_TZ).date().isoformat()
    saved = db.get_briefing(user_id, today)
    if saved:
        text = saved["text"]
    else:
        try:
            result = _build_and_store(user_id, user, today)
            text = result["text"] if result else None
        except ValueError as exc:
            return HTMLResponse(page("Token problem",
                f"<div class='state-card'><h1>{html_lib.escape(str(exc))}</h1>"
                "<p>Re-enter your token or sign in again to resume.</p>"
                "<p><a href='/'>← Sign up again</a></p></div>"), status_code=400)
        except requests.HTTPError as exc:
            return HTMLResponse(page("Canvas error",
                "<div class='state-card'><h1>Canvas didn't answer</h1>"
                f"<p>{html_lib.escape(str(exc))}</p>"
                "<p>Try again in a bit — nothing was saved.</p></div>"),
                status_code=502)
        if text is None:
            return HTMLResponse(page("Canvas error",
                "<div class='state-card'><h1>Canvas didn't answer</h1>"
                "<p>Try again in a bit — nothing was saved.</p></div>"),
                status_code=502)
        saved = db.get_briefing(user_id, today)
    items = _parse_items(saved)
    now = datetime.now(LOCAL_TZ)
    done_keys = db.list_done_keys(user_id)
    curated = db.get_curated(user_id, today)
    body = _greeting_html(_first_name(user), now)
    body += f"<p class='note'>{html_lib.escape(user['email'])}</p>"
    body += _streak_html(user_id, today)
    body += _stat_chips_html(items, done_keys, now)
    body += "<div class='section-label'>This week</div>"
    body += _week_strip_html(items, done_keys, today, now)
    # Morning notifications (v10): hidden until push.js confirms this
    # browser supports push and the server has VAPID keys. The card
    # is one quiet opt-in — the briefing works fine without it.
    body += ("<div class='card' id='push-card' hidden>"
             "<h2>Morning notifications</h2>"
             "<p class='note' id='push-status'>Checking…</p>"
             "<button type='button' id='push-toggle' class='ghost'>"
             "Turn on morning notifications</button></div>")
    if not items:
        body += ("<div class='empty-state'>"
                 "<div class='empty-icon'><span class='grad'>✦</span></div>"
                 "<h2>You're all clear</h2>"
                 "<p>Nothing due in the next 10 days. Enjoy the breather — "
                 "your next briefing lands tomorrow morning.</p></div>")
    elif not _remaining(items, done_keys):
        body += ("<div class='empty-state'>"
                 "<div class='empty-icon'>✓</div>"
                 "<h2>All done — nice work</h2>"
                 "<p>Everything due is checked off. Tomorrow's briefing "
                 "will pick up anything new.</p></div>")
    if items:
        body += ("<div class='section-label'>Up next — tap the box "
                 "when it's done</div>")
        body += _item_cards_html(items, done_keys, user_id, now)
    if curated:
        body += ("<h2>Your plan, in plain words</h2>"
                 f"<pre>{html_lib.escape(curated)}</pre>")
    if not features.has_feature(user, "slide_ai"):
        body += f"<div class='card'>{premium.locked_card_html()}</div>"
    body += (f"<h2>Your full report</h2>"
             f"<pre>{html_lib.escape(text)}</pre>"
             "<p class='note'>Built fresh from your Canvas + your syllabus. "
             "Dates marked 'from your syllabus' still need a confirm — the app "
             "never guesses a date.</p>"
             "<p><a href='/ask'>Ask about your week →</a></p>"
             "<div class='footer-actions'>"
             "<a href='/settings'>Settings</a> "
             "<form method='post' action='/logout'>"
             "<button type='submit' class='ghost'>Log out</button></form>"
             "<form method='post' action='/users/"
             f"{user_id}/revoke'>"
             "<button type='submit' class='ghost'>Revoke my Canvas access</button></form>"
             " <a href='/privacy'>How your information is protected</a>"
             "</div>"
             "<script src='/static/lottie.min.js'></script>"
             "<script src='/static/animations.js'></script>"
             "<script src='/static/push.js'></script>")
    if request.query_params.get("celebrate") == "1":
        body += ("<script>(function(){var colors=['#4796e3','#9177c7',"
                 "'#d96570','#8ab4f8','#c9a7eb','#f4a7b9'];"
                 "for(var i=0;i<48;i++){var p=document.createElement('div');"
                 "p.className='confetti-piece';"
                 "p.style.left=(Math.random()*100)+'vw';"
                 "p.style.background=colors[i%colors.length];"
                 "p.style.animationDelay=(Math.random()*0.6)+'s';"
                 "p.style.animationDuration=(2+Math.random()*1.5)+'s';"
                 "p.style.transform='rotate('+(Math.random()*360)+'deg)';"
                 "document.body.appendChild(p);"
                 "(function(el){setTimeout(function(){el.remove();},4200);})(p);"
                 "}})();</script>")
    return page("Canvas Pulse — your morning report", body, active="today",
                prefs=db.get_preferences(user_id))


@app.get("/briefing/{user_id}")
def briefing_legacy(user_id: int):
    """Old per-user links redirect to the signed-in page."""
    return RedirectResponse("/briefing", status_code=303)


@app.post("/done")
def mark_done(request: Request, item_key: str = Form(...),
              user_id: str = Form("")):
    """Toggle a check-off on one briefing item. Session owner only:
    no session -> 403, and a user_id that isn't the signed-in user
    -> 403. Toggling never rebuilds the briefing or calls Canvas —
    it just flips the row in db.done_items and reloads the page."""
    uid = sessions.get_user_id(request)
    if not uid:
        return HTMLResponse(page("Not signed in",
            "<h1>Sign in to check things off</h1>"
            "<p><a href='/'>← Sign in</a></p>"), status_code=403)
    if user_id:
        try:
            if int(user_id) != uid:
                raise ValueError
        except ValueError:
            return HTMLResponse(page("Not allowed",
                "<h1>That's not your account</h1>"
                "<p><a href='/briefing'>← Back to your report</a></p>"),
                status_code=403)
    now_done = db.toggle_done(uid, item_key)
    # Confetti when the last item due TODAY is checked off: the
    # toggled item was due today, is now done, and nothing due today
    # remains. Pure celebration — the query param only triggers the
    # animation on the briefing page.
    if now_done:
        today = datetime.now(LOCAL_TZ).date()
        items = _parse_items(db.get_briefing(uid, today.isoformat()))
        done_keys = db.list_done_keys(uid)
        toggled_today = False
        remaining_today = 0
        for it in items:
            due = engine.parse_dt(it.get("due_at"))
            if not due or due.date() != today:
                continue
            if _item_key(it) == item_key:
                toggled_today = True
            elif _item_key(it) not in done_keys:
                remaining_today += 1
        if toggled_today and remaining_today == 0:
            return RedirectResponse("/briefing?celebrate=1",
                                    status_code=303)
    return RedirectResponse("/briefing", status_code=303)


def _refresh_token(user_id, user):
    """Trade the stored refresh token for a new access token. Returns
    the new access token, or None if there is no usable refresh token."""
    if not (user.get("refresh_token_enc") and auth.get_oauth_config()):
        return None
    refresh = crypto.decrypt_token(FERNET, user["refresh_token_enc"])
    tokens = auth.refresh_access_token(refresh)
    new_access = tokens.get("access_token", "")
    new_refresh = tokens.get("refresh_token")
    expires_at = None
    if tokens.get("expires_in"):
        from datetime import timedelta as _td
        expires_at = (datetime.now(LOCAL_TZ) + _td(
            seconds=int(tokens["expires_in"]))).isoformat()
    db.update_tokens(
        user_id, crypto.encrypt_token(FERNET, new_access),
        crypto.encrypt_token(FERNET, new_refresh) if new_refresh else None,
        expires_at)
    return new_access


def _with_fresh_token(user_id, user, fn):
    """Run fn(access_token), refreshing an expired SSO token once on
    401 and retrying. ValueError (bad stored token) propagates."""
    token = crypto.decrypt_token(FERNET, user["token_enc"])
    try:
        return fn(token)
    except requests.HTTPError as exc:
        if getattr(exc.response, "status_code", None) != 401:
            raise
        new_access = _refresh_token(user_id, user)
        if not new_access:
            raise
        return fn(new_access)


def _build_and_store(user_id, user, today):
    """Build the morning report for one user, then curate the plan.
    Returns the engine result dict (text, push line, items), or None
    when Canvas doesn't answer."""
    try:
        result = _with_fresh_token(
            user_id, user,
            lambda token: engine.build_morning_report(
                token, window_days=user["window_days"],
                plan=features.plan_of(user)))
    except requests.HTTPError:
        return None
    db.save_briefing(user_id, today, result["text"], result["items"])
    # AI curation: words around the verified facts, cached per day.
    # No key / cap / error -> None; the rule-based plan in the report
    # stands, so the report never breaks.
    try:
        curate.curate_morning_report(user_id, result, today)
    except Exception:
        pass
    return result


@app.post("/users/{user_id}/revoke")
def revoke(user_id: int, request: Request):
    # Only the signed-in owner may revoke their own access — before
    # this check, anyone could revoke anyone's token by guessing an ID.
    if sessions.get_user_id(request) != user_id:
        return HTMLResponse(page("Not allowed",
            "<h1>That's not your account</h1>"
            "<p>Sign in as that account to revoke its access.</p>"),
            status_code=403)
    sessions.destroy_user_sessions(user_id)
    db.delete_user_token(user_id)
    resp = RedirectResponse("/", status_code=303)
    sessions.clear_session_cookie(resp)
    return resp


def _briefing_time_options(current):
    """The four signup briefing times, with the user's current one
    selected. Same options as signup so a time is always one the
    runner understands."""
    options = []
    for value, label in (("07:00", "7:00 AM"), ("08:00", "8:00 AM"),
                         ("08:30", "8:30 AM"), ("09:00", "9:00 AM")):
        sel = " selected" if value == current else ""
        options.append(f"<option value='{value}'{sel}>{label}</option>")
    return "".join(options)


_PREF_LABELS = {
    "theme": {"dark": "Futuristic dark", "light": "Light",
              "high-contrast": "High contrast"},
    "accent": {"violet": "Violet", "cyan": "Cyan", "emerald": "Emerald",
               "amber": "Amber", "rose": "Rose"},
    "density": {"comfortable": "Comfortable", "compact": "Compact"},
    "font_size": {"standard": "Standard", "large": "Large"},
    "layout": {"standard": "Standard",
               "focused": "Focused — briefing first"},
}


def _pref_options(field, current):
    """<option> tags for one appearance field, current value selected."""
    options = []
    for value in db.PREFERENCE_CHOICES[field]:
        sel = " selected" if value == current else ""
        label = _PREF_LABELS[field][value]
        options.append(f"<option value='{value}'{sel}>{label}</option>")
    return "".join(options)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    """Change your morning briefing time (v12) and appearance (v16).
    Signed-in only; the runner builds + pushes at the time shown here,
    and every page re-themes from the appearance choices immediately."""
    user_id = sessions.get_user_id(request)
    if not user_id:
        return RedirectResponse("/", status_code=303)
    user = db.get_user(user_id)
    if not user:
        resp = RedirectResponse("/", status_code=303)
        sessions.clear_session_cookie(resp)
        return resp
    prefs = db.get_preferences(user_id)
    body = ("<h1>Settings</h1>"
            "<p>Your morning report is built and sent at your briefing "
            "time. Change it here — tomorrow's report uses the new time."
            "</p>"
            "<form method='post' action='/settings'>"
            "<label>Briefing time</label>"
            "<select name='briefing_time'>"
            f"{_briefing_time_options(user['briefing_time'])}"
            "</select>"
            "<h2>Appearance</h2>"
            "<p class='note'>Your look, saved to your account — every "
            "page re-themes the moment you save.</p>"
            "<label>Theme</label>"
            "<select name='theme'>"
            f"{_pref_options('theme', prefs['theme'])}"
            "</select>"
            "<label>Accent color</label>"
            "<select name='accent'>"
            f"{_pref_options('accent', prefs['accent'])}"
            "</select>"
            "<label>Density</label>"
            "<select name='density'>"
            f"{_pref_options('density', prefs['density'])}"
            "</select>"
            "<label>Font size</label>"
            "<select name='font_size'>"
            f"{_pref_options('font_size', prefs['font_size'])}"
            "</select>"
            "<label>Dashboard layout</label>"
            "<select name='layout'>"
            f"{_pref_options('layout', prefs['layout'])}"
            "</select>"
            "<button type='submit'>Save settings</button>"
            "</form>"
            "<p><a href='/briefing'>← Back to your report</a></p>")
    return page("Canvas Pulse — settings", body, active="settings",
                prefs=prefs)


@app.post("/settings")
async def settings_save(request: Request):
    """Save briefing time + appearance. Reads the raw form so a POST
    that only carries briefing_time (older clients, tests) leaves the
    appearance choices untouched. Any invalid value -> 400, nothing
    saved."""
    user_id = sessions.get_user_id(request)
    if not user_id:
        return RedirectResponse("/", status_code=303)
    if security.rate_limited(request, "settings"):
        return HTMLResponse(page("Slow down",
            "<h1>Too many changes from this connection</h1>"
            "<p>Try again in a bit.</p>"), status_code=429)
    user = db.get_user(user_id)
    if not user:
        resp = RedirectResponse("/", status_code=303)
        sessions.clear_session_cookie(resp)
        return resp
    form = await request.form()
    briefing_time = form.get("briefing_time") or user["briefing_time"]
    if not security.valid_briefing_time(briefing_time):
        return HTMLResponse(
            page("Canvas Pulse — check your briefing time",
                 "<h1>That briefing time isn't one of the options</h1>"
                 "<p><a href='/settings'>← Back to settings</a></p>"),
            status_code=400)
    prefs = {field: form.get(field) for field in db.PREFERENCE_CHOICES
             if form.get(field)}
    try:
        if prefs:
            db.set_preferences(user_id, prefs)
    except ValueError:
        return HTMLResponse(
            page("Canvas Pulse — check your appearance choices",
                 "<h1>One of those appearance choices isn't an option</h1>"
                 "<p><a href='/settings'>← Back to settings</a></p>"),
            status_code=400)
    db.set_briefing_time(user_id, briefing_time)
    return RedirectResponse("/briefing", status_code=303)


@app.post("/logout")
def logout(request: Request):
    sessions.destroy_session(request)
    resp = RedirectResponse("/", status_code=303)
    sessions.clear_session_cookie(resp)
    return resp


@app.get("/upgrade", response_class=HTMLResponse)
def upgrade_page(request: Request):
    """Paid tier: what it is, what it costs, and the waitlist.

    The tier is off until Gate 2, so this page only collects demand
    today — no billing, no charges, no promises about exam content.
    """
    user_id = sessions.get_user_id(request)
    email = ""
    if user_id:
        user = db.get_user(user_id)
        if user:
            email = user["email"]
            if features.is_paid(user):
                return page("Canvas Pulse — paid",
                    "<h1>You're on the paid tier</h1>"
                    "<p>Full slide AI is on for your account.</p>"
                    "<p><a href='/briefing'>← Back to your morning report</a></p>")
    items = "".join(
        f"<li><b>{f['title']}</b> — {f['blurb']}</li>"
        for f in premium.FEATURES.values())
    body = (f"<h1>Canvas Pulse — paid tier</h1>"
            "<p>Free tells you what's due. Paid teaches you what's in "
            "the slides.</p>"
            f"<ul>{items}</ul>"
            f"<p><b>{features.PRICE}</b> when it launches — free while "
            "the beta grows.</p>"
            "<form method='post' action='/upgrade'>"
            "<label>School email</label>"
            f"<input name='email' type='email' required value='"
            f"{html_lib.escape(email)}' placeholder='you@sdsu.edu'>"
            "<button type='submit'>Join the waitlist</button></form>"
            "<p class='note'>No charge today. We'll email you when the "
            "paid tier opens.</p>"
            "<p><a href='/briefing'>← Back to your morning report</a></p>")
    return page("Canvas Pulse — go deeper", body)


@app.post("/upgrade", response_class=HTMLResponse)
def upgrade_join(request: Request, email: str = Form(...)):
    if security.rate_limited(request, "upgrade"):
        return HTMLResponse(page("Slow down",
            "<h1>Too many joins from this connection</h1>"
            "<p>Try again in a bit.</p>"), status_code=429)
    email = email.strip().lower()
    if not security.valid_email(email):
        return HTMLResponse(
            page("Canvas Pulse — check your email",
                 "<h1>That email doesn't look right</h1>"
                 "<p>Use your school email, like you@sdsu.edu.</p>"
                 "<p><a href='/upgrade'>← Back</a></p>"),
            status_code=400)
    db.add_waitlist(email)
    return page("Canvas Pulse — you're on the list",
        "<h1>You're on the waitlist</h1>"
        "<p>We'll email you when the paid tier opens. Nothing to pay "
        "until then.</p>"
        "<p><a href='/briefing'>← Back to your morning report</a></p>")


@app.get("/ask", response_class=HTMLResponse)
def ask_page(request: Request):
    if sessions.get_user_id(request):
        intro = ("<p>Ask about your week — what's due, what to do first, "
                 "when something is due. Answers come only from your "
                 "Canvas and syllabus.</p>")
    else:
        intro = ("<p class='note'>You're not signed in, so this answers "
                 "from sample Fall 2026 data. <a href='/'>Sign in</a> to "
                 "ask about your own week.</p>")
    chips = "".join(
        "<button type='button' class='suggest-chip' "
        "onclick=\"var q=document.querySelector('.composer input');"
        "q.value=this.textContent;q.focus();\">"
        f"{html_lib.escape(s)}</button>"
        for s in ("What should I do first today?",
                  "What's due this week?",
                  "When is my next deadline?"))
    body = ("<h1>Ask about your week</h1>" + intro +
            "<div class='chat'>"
            "<div class='bubble ai'>Ask me anything about your week — "
            "what's due, what to do first, when something is due. "
            "I only answer from your Canvas and syllabus.</div>"
            "</div>"
            f"<div class='suggest-chips'>{chips}</div>"
            "<form method='post' action='/ask' class='composer'>"
            "<input name='question' required maxlength='500' "
            "placeholder='e.g. What should I do first today?'>"
            "<button type='submit'>Ask</button></form>"
            "<p><a href='/briefing'>← Back to your morning report</a></p>")
    return page("Canvas Pulse — ask", body, active="ask",
                prefs=_page_prefs(request))


@app.post("/ask", response_class=HTMLResponse)
def ask_post(request: Request, question: str = Form(...)):
    if security.rate_limited(request, "ask"):
        return HTMLResponse(page("Slow down",
            "<h1>Too many questions from this connection</h1>"
            "<p>Try again in a bit — each AI answer costs real money.</p>"),
            status_code=429)
    user_id = sessions.get_user_id(request)
    if user_id:
        user = db.get_user(user_id)
        if not user:
            return RedirectResponse("/", status_code=303)
        try:
            result = _with_fresh_token(
                user_id, user,
                lambda token: ask.answer_question(token, question))
        except ValueError as exc:
            return HTMLResponse(page("Token problem",
                f"<h1>{html_lib.escape(str(exc))}</h1>"
                "<p><a href='/'>← Sign up again</a></p>"), status_code=400)
        except requests.HTTPError as exc:
            return HTMLResponse(page("Canvas error",
                "<h1>Canvas didn't answer</h1>"
                f"<p>{html_lib.escape(str(exc))}</p>"
                "<p>Try again in a bit.</p>"), status_code=502)
    else:
        result = ask.answer_demo_question(question)
    sources = "".join(f"<div>{html_lib.escape(s)}</div>"
                      for s in result.get("sources") or [])
    src_block = (f"<div class='sources'>Sources:<br>{sources}</div>"
                 if sources else "")
    body = ("<h1>Ask about your week</h1>"
            "<div class='chat'>"
            f"<div class='bubble user'>{html_lib.escape(question)}</div>"
            f"<div class='bubble ai'>{html_lib.escape(result['answer'])}"
            f"{src_block}</div>"
            "</div>"
            "<form method='post' action='/ask' class='composer'>"
            "<input name='question' required maxlength='500' "
            "placeholder='Ask another…'>"
            "<button type='submit'>Ask</button></form>"
            "<p><a href='/briefing'>← Back to your morning report</a></p>")
    return page("Canvas Pulse — ask", body, active="ask",
                prefs=_page_prefs(request))


@app.get("/vapid-public-key")
def vapid_public_key():
    """The VAPID public key the browser needs to subscribe. 503 when
    push is not configured — the subscribe button stays hidden and
    nothing about the briefing changes."""
    if not push.vapid_configured():
        return JSONResponse({"error": "push-not-configured"},
                            status_code=503)
    return JSONResponse({"public_key": push.public_key()})


@app.post("/push/subscribe")
async def push_subscribe(request: Request):
    """Store this browser's push subscription for the signed-in user.
    Session owner only; rate-limited. The subscription is the
    browser's endpoint + encryption keys — no deadline data."""
    uid = sessions.get_user_id(request)
    if not uid:
        return JSONResponse({"error": "not-signed-in"}, status_code=401)
    if security.rate_limited(request, "push"):
        return JSONResponse({"error": "rate-limited"}, status_code=429)
    try:
        data = await request.json()
        endpoint = data.get("endpoint", "")
        keys = data.get("keys", {}) or {}
        p256dh = keys.get("p256dh", "")
        auth = keys.get("auth", "")
    except Exception:  # noqa: BLE001 — malformed JSON is a 400
        return JSONResponse({"error": "bad-subscription"}, status_code=400)
    if (not isinstance(endpoint, str) or
            not endpoint.startswith("https://") or
            not isinstance(p256dh, str) or not p256dh or
            not isinstance(auth, str) or not auth):
        return JSONResponse({"error": "bad-subscription"}, status_code=400)
    db.save_subscription(uid, endpoint, p256dh, auth)
    return JSONResponse({"ok": True})


@app.post("/push/unsubscribe")
async def push_unsubscribe(request: Request):
    """Forget this browser's push subscription. Session owner only;
    rate-limited. The browser also unsubscribes itself (see
    push.js) — either side alone stops the notifications."""
    uid = sessions.get_user_id(request)
    if not uid:
        return JSONResponse({"error": "not-signed-in"}, status_code=401)
    if security.rate_limited(request, "push"):
        return JSONResponse({"error": "rate-limited"}, status_code=429)
    try:
        data = await request.json()
        endpoint = data.get("endpoint", "")
    except Exception:  # noqa: BLE001 — malformed JSON is a 400
        return JSONResponse({"error": "bad-request"}, status_code=400)
    if isinstance(endpoint, str) and endpoint:
        db.delete_subscription(uid, endpoint)
    return JSONResponse({"ok": True})


def _due_for_run(user, run_time):
    """True when this user's briefing is due at the run time (v12).

    A user is due once their chosen briefing_time has arrived —
    "HH:MM" strings compare correctly zero-padded. A user whose
    time hasn't come yet is skipped ("not-yet"); a user whose time
    passed without a build is still due, so a missed hourly cron
    tick is caught up on the next one instead of losing the day.
    """
    return user.get("briefing_time", "08:30") <= run_time


def _parse_run_time(value):
    """Parse an ?at=HH:MM run time, or None when it's not one."""
    if not value:
        return None
    try:
        parsed = datetime.strptime(value, "%H:%M")
    except ValueError:
        return None
    return parsed.strftime("%H:%M")


@app.post("/run-daily")
def run_daily(request: Request, at: str = ""):
    """Cron entry point: build + store today's briefing for every user
    whose briefing time has arrived (v12 — per-user times).

    The cron should fire hourly through the morning (7:00–9:30 AM PT
    covers all four signup times). `?at=HH:MM` overrides the run
    time for testing or a manual run; without it, now is used.
    Users whose time hasn't come yet are reported "not-yet" and get
    nothing — no early build, no early push. A user whose time
    passed without a build is caught up on the next run.

    Guarded by CRON_SECRET (header X-Cron-Secret). Without a secret
    set (local dev only), localhost calls are allowed and anything
    else is refused. Set the secret before deploying.
    """
    if not security.cron_authorized(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    run_time = _parse_run_time(at)
    if at and run_time is None:
        return JSONResponse({"error": "bad-run-time",
                             "hint": "?at=HH:MM, e.g. ?at=08:30"},
                            status_code=400)
    if run_time is None:
        run_time = datetime.now(LOCAL_TZ).strftime("%H:%M")
    today = datetime.now(LOCAL_TZ).date().isoformat()
    results = []
    for user in db.list_users():
        if not _due_for_run(user, run_time):
            results.append({"user": user["email"], "status": "not-yet",
                            "briefing_time": user["briefing_time"]})
            continue
        if db.get_briefing(user["id"], today):
            results.append({"user": user["email"], "status": "already-built"})
            continue
        try:
            result = _build_and_store(user["id"], user, today)
            if result is None:
                raise RuntimeError("Canvas did not answer")
            # Morning push (v10): one line per user, best effort. A
            # push failure never fails the build — the briefing is
            # already stored, and the report says what happened.
            pushed = push.send_morning_push(user["id"], result["push"])
            results.append({"user": user["email"], "status": "built",
                            "push": pushed})
        except Exception as exc:  # noqa: BLE001 — per-user failure must not
            results.append({"user": user["email"], "status": "failed",
                            "error": str(exc)})
    return JSONResponse({"date": today, "at": run_time, "results": results})
