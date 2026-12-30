"""Authenticated director-preview API: side-by-side review, Approve & Upload, Reject, Regenerate, status.

Mounted into the local dashboard (dashboard/app.py) and, alone, into dashboard/preview_server.py, the
minimal backend that is safe to expose through an HTTPS tunnel for the GitHub Pages UI.

Every route except /api/auth/status and /api/auth/login needs 'Authorization: Bearer <session>'.
Mutations also need the CSRF token (X-CSRF-Token) and an allowed Origin. Approve & Upload additionally
needs a one-time intent minted for that exact preview and video hash.
"""
import pathlib

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from pipeline import budget as budget_mod
from pipeline import preview_auth as auth
from pipeline import preview_publish as publish
from pipeline import previews

router = APIRouter()


def _json(payload, status=200):
    return JSONResponse(payload, status_code=status)


def _err(message, status):
    return _json({"ok": False, "error": message}, status)


async def _body(request):
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _session(request, mutating=False):
    origin = request.headers.get("origin")
    if mutating and not auth.origin_allowed(origin, request.headers.get("host")):
        raise auth.AuthError("Origin not allowed.", 403)
    return auth.authenticate(request.headers.get("authorization"), request.headers.get("x-csrf-token"), mutating)


def _view(job):
    out = previews.public(job)
    jid = job["job_id"]
    for director, r in out["renders"].items():
        r["upload"] = publish.public_upload(jid, director) if (job["renders"][director].get("upload")) else None
        r["can_upload"] = (r.get("status") in publish.ELIGIBLE_STATUS
                           and previews.upload_state(job["renders"][director]) not in previews.UPLOAD_ACTIVE)
        try:
            r["metadata"] = publish.describe(jid, director)
        except Exception:
            r["metadata"] = None
    return out


def _budget():
    s = budget_mod.status()
    return {"kill_switch": s["kill_switch"], "can_run": s["can_run"], "left_minutes": s["left_minutes"]}


@router.get("/api/auth/status")
def auth_status():
    return {"ok": True, "configured": auth.configured()}


@router.post("/api/auth/login")
async def login(request: Request):
    if not auth.origin_allowed(request.headers.get("origin"), request.headers.get("host")):
        return _err("Origin not allowed.", 403)
    body = await _body(request)
    res = auth.login(str(body.get("token") or ""), client="owner-login")
    return _json({"ok": True, **res})


@router.post("/api/auth/logout")
def logout(request: Request):
    _session(request, mutating=True)
    scheme, _, session = (request.headers.get("authorization") or "").partition(" ")
    auth.logout(session)
    return _json({"ok": True})


@router.get("/api/previews")
def list_previews(request: Request):
    _session(request)
    publish.reconcile()
    return _json({"ok": True, "budget": _budget(), "channel_visibility": publish.upload._privacy_from_config(),
                  "jobs": [_view(j) for j in previews.list_jobs()]})


@router.get("/api/previews/{job_id}")
def get_preview(job_id: str, request: Request):
    _session(request)
    try:
        return _json({"ok": True, "job": _view(previews.get_job(job_id))})
    except (KeyError, previews.PreviewError):
        return _err("Preview job not found.", 404)


@router.get("/api/previews/{job_id}/{director}/media-ticket")
def media_ticket(job_id: str, director: str, request: Request):
    sid = _session(request)
    try:
        r = previews._render(previews.get_job(job_id), director)
        previews.video_file(job_id, director)
    except (KeyError, previews.PreviewError):
        return _err("Preview not found.", 404)
    ticket = auth.mint_ticket(sid, job_id, director, r["sha256"])
    return _json({"ok": True, "ticket": ticket, "sha256": r["sha256"], "expires_in": auth.TICKET_TTL})


@router.get("/api/previews/{job_id}/{director}/media")
def media(job_id: str, director: str, ticket: str = ""):
    try:
        r = previews._render(previews.get_job(job_id), director)
        auth.check_ticket(ticket, job_id, director, r.get("sha256"))
        p = publish._video_path(job_id, r)
    except auth.AuthError as e:
        return _err(e.message, e.status)
    except (KeyError, previews.PreviewError):
        return _err("Preview not found.", 404)
    return FileResponse(str(p), media_type="video/mp4",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                                 "Content-Disposition": "inline"})


@router.post("/api/previews/{job_id}/{director}/intent")
async def intent(job_id: str, director: str, request: Request):
    """Start Approve & Upload: checks the preview now and returns a one-time intent plus the metadata to confirm."""
    sid = _session(request, mutating=True)
    body = await _body(request)
    sha = str(body.get("sha256") or "").lower()
    try:
        publish.check_eligible(job_id, director, sha)
        meta = publish.describe(job_id, director)
    except (budget_mod.KillSwitchOn, budget_mod.BudgetExceeded) as e:
        return _err(str(e), 423)
    except KeyError:
        return _err("Preview not found.", 404)
    except previews.PreviewError as e:
        return _err(str(e), 409)
    value = auth.mint_intent(sid, job_id, director, sha)
    return _json({"ok": True, "intent": value, "expires_in": auth.INTENT_TTL, "sha256": sha, "metadata": meta})


@router.post("/api/previews/{job_id}/{director}/approve-upload")
async def approve_upload(job_id: str, director: str, request: Request):
    sid = _session(request, mutating=True)
    body = await _body(request)
    sha = str(body.get("sha256") or "").lower()
    auth.consume_intent(str(body.get("intent") or ""), sid, job_id, director, sha)  # first, so a double click loses
    rights = body.get("rights") if isinstance(body.get("rights"), dict) else {}
    try:
        res = publish.approve_and_upload(job_id, director, sha, rights)
    except (budget_mod.KillSwitchOn, budget_mod.BudgetExceeded) as e:
        return _err(str(e), 423)
    except KeyError:
        return _err("Preview not found.", 404)
    except previews.PreviewError as e:
        return _err(str(e), 409)
    if res["state"] == "uploaded":
        return _json({"ok": True, "upload": res})
    if res["state"] == "uncertain":
        return _json({"ok": False, "uncertain": True, "upload": res,
                      "error": "The upload reply was lost. The video may already be on YouTube. Do NOT upload again: "
                               "find it in YouTube Studio and link its id in the local dashboard."}, 202)
    return _json({"ok": False, "upload": res, "error": res.get("error") or "Upload failed. Nothing was sent to YouTube."}, 502)


@router.post("/api/previews/{job_id}/{director}/reject")
def reject(job_id: str, director: str, request: Request):
    _session(request, mutating=True)
    try:
        job = previews.reject(job_id, director)
    except KeyError:
        return _err("Preview not found.", 404)
    except previews.PreviewError as e:
        return _err(str(e), 409)
    return _json({"ok": True, "job": _view(job)})


@router.post("/api/previews/{job_id}/{director}/regenerate")
def regenerate(job_id: str, director: str, request: Request):
    _session(request, mutating=True)
    try:
        job = previews.regenerate(job_id, director)
    except (budget_mod.KillSwitchOn, budget_mod.BudgetExceeded) as e:
        return _err(str(e), 423)
    except KeyError:
        return _err("Preview not found.", 404)
    except previews.PreviewError as e:
        return _err(str(e), 409)
    return _json({"ok": True, "job": _view(job)})


def install(app):
    """Add the router, the auth error handler and dynamic CORS (only for YASGU_ALLOWED_ORIGINS) to a FastAPI app."""

    @app.exception_handler(auth.AuthError)
    async def _auth_error(request: Request, exc: auth.AuthError):
        return _err(exc.message, exc.status)

    @app.middleware("http")
    async def _cors(request: Request, call_next):
        path = request.url.path
        guarded = path.startswith("/api/auth") or path.startswith("/api/previews")
        allow = auth.cors_origin(request.headers.get("origin")) if guarded else None
        if guarded and request.method == "OPTIONS":
            resp = Response(status_code=204 if allow else 403)
        else:
            resp = await call_next(request)
        if allow:
            resp.headers["Access-Control-Allow-Origin"] = allow
            resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, X-CSRF-Token"
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            resp.headers["Access-Control-Max-Age"] = "600"
            resp.headers["Vary"] = "Origin"
        if guarded:
            resp.headers["Cache-Control"] = resp.headers.get("Cache-Control") or "no-store"
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    app.include_router(router)
    return app
