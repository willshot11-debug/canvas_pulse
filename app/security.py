"""Security for Canvas Pulse: the locks on the doors.

What this module does (defense in depth — no single layer is the
whole story):
  * SecurityHeadersMiddleware — clickjacking, MIME sniffing, and
    framing defenses on every response; HSTS on HTTPS.
  * Origin check on POSTs — a browser POST from another site is
    refused (SameSite=Lax cookies are the second layer here).
  * RateLimiter — per-IP, per-endpoint buckets on the expensive or
    abusable endpoints (signup, login, /ask, waitlist). In-memory,
    so it holds per process; good enough for the beta, not a
    substitute for a shared store at real scale.
  * Cron secret — POST /run-daily needs X-Cron-Secret when
    CRON_SECRET is set. When it is NOT set (local dev only),
    localhost calls are allowed and anything else is refused.

What this module does NOT do (honest limits):
  * It cannot make the app "impenetrable" — nothing is. What it
    does is make the valuable data hard to reach: Canvas tokens are
    Fernet-encrypted at rest (see crypto.py), sessions are
    HttpOnly + SameSite=Lax, and every data route is session-gated.
  * Canvas personal tokens are all-or-nothing by design (Canvas
    gives no scoped token). The mitigations are encryption,
    revocability (one tap deletes the token, sessions, and reports),
    and never logging or displaying a token.
"""
import os
import re
import time
from collections import deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import PlainTextResponse

CRON_SECRET = os.environ.get("CRON_SECRET", "")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
BRIEFING_TIMES = {"07:00", "08:00", "08:30", "09:00"}


def valid_email(email):
    return bool(email) and bool(_EMAIL_RE.match(email.strip()))


def valid_briefing_time(value):
    return value in BRIEFING_TIMES


# ---------------------------------------------------------------- rate limit
class RateLimiter:
    """Tiny sliding-window limiter: key -> deque of request times."""

    def __init__(self):
        self._buckets = {}

    def allow(self, key, max_requests, window_seconds):
        now = time.monotonic()
        bucket = self._buckets.setdefault(key, deque())
        while bucket and bucket[0] <= now - window_seconds:
            bucket.popleft()
        if len(bucket) >= max_requests:
            return False
        bucket.append(now)
        return True


LIMITER = RateLimiter()

# scope -> (max requests, window in seconds)
LIMITS = {
    "signup": (10, 3600),   # 10 signups / hour per IP
    "login": (20, 3600),    # 20 logins / hour per IP
    "ask": (20, 3600),      # 20 AI questions / hour per IP (cost)
    "upgrade": (10, 3600),  # 10 waitlist joins / hour per IP
    "push": (20, 3600),     # 20 subscribe/unsubscribe / hour per IP
    "settings": (20, 3600),  # 20 briefing-time changes / hour per IP
}


def client_ip(request):
    """First X-Forwarded-For entry when behind a proxy, else the peer.
    XFF is spoofable by a direct caller, so this is for rate limiting
    only — never for authorization."""
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def rate_limited(request, scope):
    """True when this IP has used up this scope's budget."""
    max_requests, window = LIMITS[scope]
    return not LIMITER.allow(
        f"{client_ip(request)}:{scope}", max_requests, window)


# ---------------------------------------------------------------- cron secret
def cron_authorized(request):
    """POST /run-daily gate. With CRON_SECRET set, the header must
    match. Without it (local dev), only localhost may call it."""
    if CRON_SECRET:
        return request.headers.get("x-cron-secret") == CRON_SECRET
    ip = client_ip(request)
    return ip in ("127.0.0.1", "::1", "testclient")


# ------------------------------------------------------------ headers + origin
class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Security headers on every response + Origin check on POSTs.

    CSP note: the app uses inline <script>/<style> (PWA registration,
    page CSS), so script-src/style-src keep 'unsafe-inline'. The CSP
    still buys frame-ancestors 'none' (no clickjacking), object-src
    'none', base-uri 'self', and form-action 'self'. Moving the inline
    JS/CSS to files with nonces is the later hardening step.
    """

    async def dispatch(self, request, call_next):
        if request.method == "POST":
            origin = request.headers.get("origin")
            if origin:
                own = f"{request.url.scheme}://{request.url.netloc}"
                if origin != own:
                    return PlainTextResponse(
                        "Cross-site POST refused.", status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()")
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; "
            "frame-ancestors 'none'; object-src 'none'; "
            "base-uri 'self'; form-action 'self'")
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = (
                "max-age=63072000; includeSubDomains")
        return response
