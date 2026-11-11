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
  GET  /ask  POST /ask    ask about your week, from your own Canvas data
  POST /logout            sign out (deletes the session)
  GET  /demo              the briefing format on sample data — no token needed
  POST /run-daily         cron builds + stores every user's briefing
                          (AI curation runs inside the build)
  POST /users/{id}/revoke delete the stored token (user re-enters to resume)

Run locally:
  .venv/bin/uvicorn main:app --reload --port 8000
  then open http://127.0.0.1:8000

Deploy (free tier): Railway or Fly.io — set CANVAS_PULSE_KEY to a Fernet
key (generate with: .venv/bin/python -c "from cryptography.fernet import
Fernet; print(Fernet.generate_key().decode())"), add a daily cron hitting
POST /run-daily. SQLite is fine for the beta; move to Postgres at Gate 2.
"""
import html as html_lib
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

import crypto
import db
import engine
import auth
import ask
import curate
import sessions
from briefing import DEMO_ITEMS, DEMO_NOW  # noqa: E402 — demo data only

app = FastAPI(title="Canvas Pulse")
FERNET = crypto.get_fernet()
LOCAL_TZ = ZoneInfo("America/Los_Angeles")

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

PAGE_CSS = """
body{font-family:-apple-system,Helvetica,Arial,sans-serif;max-width:640px;
margin:40px auto;padding:0 16px;line-height:1.5;color:#111}
h1{font-size:26px} input,select{width:100%;padding:10px;margin:6px 0 14px;
font-size:16px;border:1px solid #ccc;border-radius:8px;box-sizing:border-box}
button{background:#111;color:#fff;border:0;padding:12px 20px;font-size:16px;
border-radius:8px;cursor:pointer} pre{background:#f4f4f4;padding:16px;
border-radius:8px;white-space:pre-wrap;font-size:15px}
.note{color:#555;font-size:14px} .flag{color:#8a5a00}
a{color:#111}
"""

SIGNUP_HTML = f"""<!doctype html><html><head><meta name="viewport"
content="width=device-width,initial-scale=1"><title>Canvas Pulse</title>
<style>{PAGE_CSS}</style></head><body>
<h1>Canvas Pulse</h1>
<p><b>Your Canvas, translated for you.</b> One morning report built from
<em>your</em> courses, <em>your</em> deadlines, <em>your</em> #1 task —
plus study guides from your slides and a look at the week ahead.</p>
<p><a href="/login"><button>Sign in with {auth.SCHOOL_NAME} Microsoft</button></a></p>
<p class="note">Easiest way in: you're sent to your school's Microsoft
sign-in — the same one you use for Canvas — then straight back here,
signed in for 30 days. No token to copy. (Needs SDSU to have issued
the app a developer key; if it's not set up yet, use the token option
below.)</p>
<p><a href="/demo">See a sample morning report first →</a></p>
<hr>
<h2>Or paste a Canvas token (beta)</h2>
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
<p class="note">Free this semester (beta). Then $15/semester. Bring 5
classmates and your next semester is free.</p>
</body></html>"""


def page(title, body):
    return (f"<!doctype html><html><head><meta name='viewport' "
            f"content='width=device-width,initial-scale=1'><title>{title}"
            f"</title><style>{PAGE_CSS}</style></head><body>{body}</body></html>")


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
    body = ("<h1>Sample morning report</h1><p class='note'>Built from sample "
            "Fall 2026 deadlines, classes, and slides — yours will be built "
            "from your Canvas.</p>"
            f"<pre>{html_lib.escape(text)}</pre>"
            f"<p class='note'>Push line: {html_lib.escape(push)}</p>"
            "<p><a href='/ask'>Try asking about this sample week →</a></p>"
            "<p><a href='/'>← Get your own report</a></p>")
    return page("Canvas Pulse — sample", body)


@app.get("/login")
def login():
    """SSO sign-in: Canvas -> SDSU Microsoft login -> back here.

    If the SDSU developer key isn't configured yet, say so plainly and
    point at the token path instead of failing silently.
    """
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
    user_id = db.create_or_update_user(
        email.strip().lower(),
        pending["access_enc"],
        briefing_time=briefing_time,
        refresh_token_enc=pending["refresh_enc"],
        token_expires_at=pending["expires_at"])
    resp = RedirectResponse("/briefing", status_code=303)
    sessions.set_session_cookie(resp, sessions.create_session(user_id))
    return resp


@app.post("/signup")
def signup(email: str = Form(...), token: str = Form(...),
           briefing_time: str = Form("08:30")):
    email = email.strip().lower()
    session = engine.make_session(token.strip())
    ok, who = engine.verify_token(session)
    if not ok:
        return HTMLResponse(
            page("Canvas Pulse — token problem",
                 f"<h1>That token didn't work</h1><p>{html_lib.escape(who)}</p>"
                 "<p>Check the token (Canvas &gt; Account &gt; Settings &gt; "
                 "Approved Integrations) and try again.</p>"
                 "<p><a href='/'>← Back</a></p>"),
            status_code=400)
    token_enc = crypto.encrypt_token(FERNET, token.strip())
    user_id = db.create_or_update_user(email, token_enc, briefing_time)
    resp = RedirectResponse("/briefing", status_code=303)
    sessions.set_session_cookie(resp, sessions.create_session(user_id))
    return resp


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
            text = _build_and_store(user_id, user, today)
        except ValueError as exc:
            return HTMLResponse(page("Token problem",
                f"<h1>{html_lib.escape(str(exc))}</h1>"
                "<p>Re-enter your token or sign in again to resume.</p>"
                "<p><a href='/'>← Sign up again</a></p>"), status_code=400)
        except requests.HTTPError as exc:
            return HTMLResponse(page("Canvas error",
                f"<h1>Canvas didn't answer</h1>"
                f"<p>{html_lib.escape(str(exc))}</p>"
                "<p>Try again in a bit — nothing was saved.</p>"),
                status_code=502)
        if text is None:
            return HTMLResponse(page("Canvas error",
                "<h1>Canvas didn't answer</h1>"
                "<p>Try again in a bit — nothing was saved.</p>"),
                status_code=502)
    curated = db.get_curated(user_id, today)
    body = f"<h1>Good morning, {html_lib.escape(user['email'])}</h1>"
    if curated:
        body += ("<h2>Your plan, in plain words</h2>"
                 f"<pre>{html_lib.escape(curated)}</pre>")
    body += (f"<pre>{html_lib.escape(text)}</pre>"
             "<p class='note'>Built fresh from your Canvas + your syllabus. "
             "Dates marked 'from your syllabus' still need a confirm — the app "
             "never guesses a date.</p>"
             "<p><a href='/ask'>Ask about your week →</a></p>"
             "<form method='post' action='/logout' "
             "style='display:inline'>"
             "<button type='submit'>Log out</button></form> "
             "<form method='post' action='/users/"
             f"{user_id}/revoke' style='display:inline;margin-left:8px'>"
             "<button type='submit'>Revoke my Canvas access</button></form>")
    return page("Canvas Pulse — your morning report", body)


@app.get("/briefing/{user_id}")
def briefing_legacy(user_id: int):
    """Old per-user links redirect to the signed-in page."""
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
    Returns the text, or None when Canvas doesn't answer."""
    try:
        result = _with_fresh_token(
            user_id, user,
            lambda token: engine.build_morning_report(
                token, window_days=user["window_days"]))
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
    return result["text"]


@app.post("/users/{user_id}/revoke")
def revoke(user_id: int, request: Request):
    sessions.destroy_user_sessions(user_id)
    db.delete_user_token(user_id)
    resp = RedirectResponse("/", status_code=303)
    sessions.clear_session_cookie(resp)
    return resp


@app.post("/logout")
def logout(request: Request):
    sessions.destroy_session(request)
    resp = RedirectResponse("/", status_code=303)
    sessions.clear_session_cookie(resp)
    return resp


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
    body = ("<h1>Ask about your week</h1>" + intro +
            "<form method='post' action='/ask'>"
            "<input name='question' required maxlength='500' "
            "placeholder='e.g. What should I do first today?'>"
            "<button type='submit'>Ask</button></form>"
            "<p><a href='/briefing'>← Back to your morning report</a></p>")
    return page("Canvas Pulse — ask", body)


@app.post("/ask", response_class=HTMLResponse)
def ask_post(request: Request, question: str = Form(...)):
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
    sources = "".join(f"<li>{html_lib.escape(s)}</li>"
                      for s in result.get("sources") or [])
    src_block = f"<ul>{sources}</ul>" if sources else ""
    body = ("<h1>Ask about your week</h1>"
            f"<p><b>Q:</b> {html_lib.escape(question)}</p>"
            f"<pre>{html_lib.escape(result['answer'])}</pre>"
            f"{src_block}"
            "<form method='post' action='/ask'>"
            "<input name='question' required maxlength='500' "
            "placeholder='Ask another…'>"
            "<button type='submit'>Ask</button></form>"
            "<p><a href='/briefing'>← Back to your morning report</a></p>")
    return page("Canvas Pulse — ask", body)


@app.post("/run-daily")
def run_daily(request: Request):
    """Cron entry point: build + store today's briefing for every user.

    Guard with a shared secret in production (e.g. header
    X-Cron-Secret: $CRON_SECRET). For the beta scaffold it runs open on
    localhost; set the secret before deploying.
    """
    today = datetime.now(LOCAL_TZ).date().isoformat()
    results = []
    for user in db.list_users():
        if db.get_briefing(user["id"], today):
            results.append({"user": user["email"], "status": "already-built"})
            continue
        try:
            text = _build_and_store(user["id"], user, today)
            if text is None:
                raise RuntimeError("Canvas did not answer")
            # Push line for v2 delivery lives in the stored briefing text;
            # the runner reports the #1 line back for the log.
            results.append({"user": user["email"], "status": "built"})
        except Exception as exc:  # noqa: BLE001 — per-user failure must not
            results.append({"user": user["email"], "status": "failed",
                            "error": str(exc)})
    return JSONResponse({"date": today, "results": results})
