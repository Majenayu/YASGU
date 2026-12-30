"""Owner authentication for director previews: login, sessions, CSRF, one-time upload intents, media tickets.

The owner secret (YASGU_OWNER_TOKEN, at least 24 characters) lives only in the backend environment.
The browser trades it once for a random session token plus a CSRF token. Nothing here is persisted,
so a backend restart ends every session, intent and ticket (fail closed).

Approve & Upload needs a one-time *intent*: minted for one session, one preview and one video sha256,
valid for INTENT_TTL seconds, consumed on first use. A double click, a replay or an intent for another
preview is refused.
"""
import hashlib
import hmac
import secrets
import threading
import time
import urllib.parse

from pipeline import config

MIN_TOKEN_LENGTH = 24
SESSION_TTL = 8 * 3600
INTENT_TTL = 120
TICKET_TTL = 300
MAX_FAILURES = 5
LOCKOUT_SECONDS = 60
MAX_SESSIONS = 20


class AuthError(Exception):
    def __init__(self, message, status=401):
        super().__init__(message)
        self.message = message
        self.status = status


_lock = threading.Lock()
_sessions = {}   # sha256(session token) -> {"csrf", "exp"}
_intents = {}    # sha256(intent) -> {"sid", "job", "director", "sha", "exp"}
_tickets = {}    # sha256(ticket) -> {"sid", "job", "director", "sha", "exp"}
_failures = {}   # client key -> {"count", "until"}
_clock = time.time  # tests replace this


def _h(value):
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def reset():
    """Forget every session, intent, ticket and lockout (used by tests)."""
    with _lock:
        _sessions.clear(); _intents.clear(); _tickets.clear(); _failures.clear()


def owner_token():
    return (config.env("YASGU_OWNER_TOKEN") or "").strip()


def configured():
    return len(owner_token()) >= MIN_TOKEN_LENGTH


def allowed_origins():
    raw = config.env("YASGU_ALLOWED_ORIGINS") or ""
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]


def origin_allowed(origin, host):
    """Same-origin (Origin host equals Host header) or an explicitly allowed origin. No Origin header: not a browser."""
    if not origin:
        return True
    origin = origin.rstrip("/")
    if origin in allowed_origins():
        return True
    return bool(host) and urllib.parse.urlparse(origin).netloc.lower() == host.lower()


def cors_origin(origin):
    """Origin to echo in Access-Control-Allow-Origin, or None. Only explicitly allowed origins get CORS."""
    origin = (origin or "").rstrip("/")
    return origin if origin and origin in allowed_origins() else None


def _prune(now):
    for store in (_sessions, _intents, _tickets):
        for k in [k for k, v in store.items() if v["exp"] <= now]:
            del store[k]


def login(token, client="local"):
    """Exchange the owner token for a session. Returns {"session", "csrf", "expires_in"}."""
    now = _clock()
    if not configured():
        raise AuthError("Owner login is not configured on this backend (YASGU_OWNER_TOKEN).", 503)
    with _lock:
        fail = _failures.get(client)
        if fail and fail["until"] > now:
            raise AuthError("Too many failed logins. Wait and try again.", 429)
        if not hmac.compare_digest(_h(token or ""), _h(owner_token())):
            fail = _failures.setdefault(client, {"count": 0, "until": 0})
            fail["count"] += 1
            if fail["count"] >= MAX_FAILURES:
                fail["until"] = now + LOCKOUT_SECONDS * min(2 ** (fail["count"] - MAX_FAILURES), 15)
            raise AuthError("Invalid owner token.", 401)
        _failures.pop(client, None)
        _prune(now)
        while len(_sessions) >= MAX_SESSIONS:
            del _sessions[min(_sessions, key=lambda k: _sessions[k]["exp"])]
        session, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        _sessions[_h(session)] = {"csrf": _h(csrf), "exp": now + SESSION_TTL}
    return {"session": session, "csrf": csrf, "expires_in": SESSION_TTL}


def logout(session):
    with _lock:
        sid = _h(session or "")
        _sessions.pop(sid, None)
        for store in (_intents, _tickets):
            for k in [k for k, v in store.items() if v["sid"] == sid]:
                del store[k]


def authenticate(authorization, csrf=None, mutating=False):
    """Validate 'Bearer <session>' (and the CSRF token for mutations). Returns the session id (a hash)."""
    now = _clock()
    scheme, _, session = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not session:
        raise AuthError("Sign in as owner first.", 401)
    sid = _h(session)
    with _lock:
        _prune(now)
        s = _sessions.get(sid)
        if not s:
            raise AuthError("Session expired or invalid. Sign in again.", 401)
        if mutating and not (csrf and hmac.compare_digest(_h(csrf), s["csrf"])):
            raise AuthError("Missing or invalid CSRF token.", 403)
    return sid


def _mint(store, ttl, sid, job, director, sha):
    now = _clock()
    value = secrets.token_urlsafe(32)
    with _lock:
        _prune(now)
        if len(store) > 500:
            store.clear()
        store[_h(value)] = {"sid": sid, "job": job, "director": director, "sha": sha, "exp": now + ttl}
    return value


def mint_intent(sid, job, director, sha):
    return _mint(_intents, INTENT_TTL, sid, job, director, sha)


def consume_intent(intent, sid, job, director, sha):
    """One-time: the intent is deleted whether or not it matches, so a wrong guess cannot be retried."""
    now = _clock()
    with _lock:
        rec = _intents.pop(_h(intent or ""), None)
    if not rec or rec["exp"] <= now:
        raise AuthError("No fresh approval for this preview. Open Approve & Upload again and confirm.", 409)
    if (rec["sid"], rec["job"], rec["director"], rec["sha"]) != (sid, job, director, (sha or "").lower()):
        raise AuthError("That approval was issued for a different preview or video.", 409)


def mint_ticket(sid, job, director, sha):
    return _mint(_tickets, TICKET_TTL, sid, job, director, sha)


def check_ticket(ticket, job, director, sha):
    """Short-lived media access (a <video> tag cannot send headers). Bound to one preview and its current hash."""
    now = _clock()
    with _lock:
        rec = _tickets.get(_h(ticket or ""))
        ok = (rec and rec["exp"] > now and rec["sid"] in _sessions
              and (rec["job"], rec["director"], rec["sha"]) == (job, director, sha))
    if not ok:
        raise AuthError("Media link expired. Reload the preview.", 401)
