"""Local YASGU app: serves the PWA from docs/ and connects it to the real pipeline.

Run:  python dashboard/app.py     (or: python run.py)
Open: http://127.0.0.1:8765/?v=2

The frontend in docs/ works in two modes:
- local (this server): live API /api/state, preview, approve, reject, regenerate, upload public,
  link existing YouTube id, sync views, budget, kill switch.
- cloud (GitHub Pages): reads the static files in docs/data/. Actions open GitHub Actions
  (upload-approved.yml) because Pages has no secret and no server.

Nothing uploads without Majen approval. Item 3dac7a57 needs link check and can never upload again.
"""
import datetime
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from dashboard import preview_api
from pipeline import budget as budget_mod
from pipeline import config as config_mod
from pipeline import queue as queue_mod
from pipeline import upload as upload_mod
from scripts import export_dashboard_data as export_mod

DOCS_DIR = ROOT / "docs"
APP_VERSION = "4"

app = FastAPI(title="YASGU", version=APP_VERSION)


@app.middleware("http")
async def no_cache(request: Request, call_next):
    """Stop browser caching of HTML, JS, CSS and JSON so Majen always sees the new frontend."""
    resp = await call_next(request)
    path = request.url.path
    if (
        path.startswith("/api")
        or path in ("/", "/index.html")
        or path.endswith((".html", ".js", ".css", ".json", ".webmanifest"))
    ):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    return resp


PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "cf-connecting-ip", "x-real-ip")


@app.middleware("http")
async def local_only_guard(request: Request, call_next):
    """This full dashboard (queue, kill switch, uploads) is for this computer only. A request that came through a
    proxy or tunnel may reach only the authenticated preview API. Use dashboard/preview_server.py to expose previews."""
    path = request.url.path
    if (any(h in request.headers for h in PROXY_HEADERS)
            and not (path.startswith("/api/previews") or path.startswith("/api/auth"))):
        return JSONResponse({"ok": False, "error": "This dashboard is local only."}, status_code=403)
    return await call_next(request)


# ---------- data helpers ----------

def _public(item):
    out = export_mod.public_item(item)
    raw = item.get("video_path") or ""
    vp = pathlib.Path(raw)
    if raw and not vp.is_absolute():
        vp = ROOT / vp
    out["preview_url"] = f"/preview/{item['id']}" if (raw and vp.exists()) else None
    thumb = item.get("thumbnail_path") or ""
    tp = pathlib.Path(thumb)
    if thumb and not tp.is_absolute():
        tp = ROOT / tp
    out["thumb_local_url"] = f"/thumbnail/{item['id']}" if (thumb and tp.exists()) else None
    return out


def _upload_progress():
    """Last upload_progress line of the current upload (from today's log), or None."""
    import json
    log = config_mod.LOGS_DIR / (datetime.date.today().isoformat() + ".log")
    if not log.exists():
        return None
    last = None
    try:
        for line in log.read_text(encoding="utf-8").splitlines()[-400:]:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("step") == "upload_start":
                last = {"percent": 0, "sent_bytes": 0, "total_bytes": e.get("bytes"), "time": e.get("time")}
            elif e.get("step") == "upload_progress":
                last = {k: e.get(k) for k in ("percent", "sent_bytes", "total_bytes", "time")}
            elif e.get("step") in ("upload_done", "upload_needs_link_check"):
                last = None
    except OSError:
        return None
    return last
def build_state():
    cfg = config_mod.load()
    return {
        "upload_progress": _upload_progress(),
        "channel": cfg.get("channel_name"),
        "mode": "local",
        "app_version": APP_VERSION,
        "updated": datetime.datetime.now().isoformat(timespec="seconds"),
        "config": export_mod.public_config(cfg),
        "budget": export_mod.public_budget(budget_mod.status()),
        "niches": queue_mod.niche_stats(),
        "items": [_public(i) for i in queue_mod.list_items()],
    }


def _ok(**kw):
    return JSONResponse({"ok": True, **kw})


def _fail(exc, code=400):
    return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}" if not isinstance(exc, str) else exc}, status_code=code)


def _find(item_id):
    try:
        return queue_mod.get(item_id)
    except KeyError as e:
        return _fail(e, 404)


# ---------- pages + static files ----------

@app.get("/", response_class=HTMLResponse)
def home():
    index = DOCS_DIR / "studio.html"  # the full local studio; the public Pages home is the director-only screen
    if not index.exists():
        return HTMLResponse("<h1>YASGU</h1><p>docs/studio.html not found.</p>", status_code=404)
    return HTMLResponse(index.read_text(encoding="utf-8"))


@app.get("/manifest.json")
def manifest():
    return FileResponse(str(DOCS_DIR / "manifest.json"), media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    p = DOCS_DIR / "sw.js"
    if not p.exists():
        return HTMLResponse("// no service worker", media_type="application/javascript")
    return FileResponse(str(p), media_type="application/javascript")


# ---------- API: read ----------

@app.get("/api/state")
def api_state():
    return build_state()


@app.get("/api/health")
def api_health():
    return {"ok": True, "app_version": APP_VERSION, "time": datetime.datetime.now().isoformat(timespec="seconds")}
@app.get("/api/queue")
def api_queue():
    return [_public(i) for i in queue_mod.list_items()]


@app.get("/api/budget")
def api_budget():
    return export_mod.public_budget(budget_mod.status())


@app.get("/api/niches")
def api_niches():
    return queue_mod.niche_stats()


# ---------- media ----------

@app.get("/preview/{item_id}")
def preview(item_id: str):
    try:
        item = queue_mod.get(item_id)
    except KeyError:
        return HTMLResponse("<h3>Item not found</h3>", status_code=404)
    p = pathlib.Path(item.get("video_path") or "")
    if not p.is_absolute():
        p = ROOT / p
    if not p.exists():
        return HTMLResponse("<h3>Video file not found</h3>", status_code=404)
    return FileResponse(str(p), media_type="video/mp4")


@app.get("/thumbnail/{item_id}")
def thumbnail(item_id: str):
    try:
        item = queue_mod.get(item_id)
    except KeyError:
        return HTMLResponse("<h3>Item not found</h3>", status_code=404)
    p = pathlib.Path(item.get("thumbnail_path") or "")
    if not p.is_absolute():
        p = ROOT / p
    if not p.exists():
        return HTMLResponse("<h3>Thumbnail not found</h3>", status_code=404)
    return FileResponse(str(p), media_type="image/jpeg")


# ---------- director previews: authenticated side-by-side review and Approve & Upload ----------
# Routes, auth, CSRF and the upload gate live in dashboard/preview_api.py. Nothing here uploads without a fresh,
# explicit owner Approve & Upload of one exact preview.
preview_api.install(app)


# ---------- API: actions ----------

@app.post("/api/items/{item_id}/approve")
def approve(item_id: str):
    try:
        queue_mod.set_status(item_id, "approved")
    except (KeyError, ValueError) as e:
        return _fail(e)
    return _ok(state=build_state())


@app.post("/api/items/{item_id}/reject")
def reject(item_id: str):
    try:
        queue_mod.set_status(item_id, "rejected")
    except (KeyError, ValueError) as e:
        return _fail(e)
    return _ok(state=build_state())


@app.post("/api/items/{item_id}/regenerate")
def regenerate(item_id: str):
    try:
        queue_mod.set_status(item_id, "needs_regenerate")
    except (KeyError, ValueError) as e:
        return _fail(e)
    return _ok(state=build_state())


@app.post("/api/items/{item_id}/upload")
def upload(item_id: str):
    """Upload an APPROVED item public. The pipeline refuses unapproved, uploaded or needs_link_check items."""
    try:
        res = upload_mod.upload_approved(item_id)
    except Exception as e:
        return _fail(e)
    return _ok(result=res, state=build_state())


@app.post("/api/items/{item_id}/link")
async def link_existing(item_id: str, request: Request):
    """Link an existing YouTube video id/URL. Never uploads."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    yt = str((body or {}).get("youtube_id") or "").strip()
    if not yt:
        return _fail("YouTube video id or URL is empty.", 400)
    try:
        item = queue_mod.link_existing(item_id, yt, note="Linked from local dashboard")
    except (KeyError, ValueError) as e:
        return _fail(e)
    return _ok(item=_public(item), state=build_state())


@app.post("/api/sync_views")
def sync_views():
    try:
        res = upload_mod.sync_all_views()
    except Exception as e:
        return _fail(e)
    return _ok(result=res, state=build_state())


@app.post("/api/kill")
async def kill(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    on = bool((body or {}).get("on"))
    budget_mod.set_kill(on)
    return _ok(budget=export_mod.public_budget(budget_mod.status()), state=build_state())


# Old links kept working (useful for bookmarks/tests).
@app.get("/approve/{item_id}")
def legacy_approve(item_id: str):
    return RedirectResponse(f"/?view=review&action=approve&id={item_id}", status_code=303)


@app.get("/sync_views")
def legacy_sync_views():
    return RedirectResponse("/?view=settings&action=sync", status_code=303)


@app.get("/kill/{state}")
def legacy_kill(state: str):
    budget_mod.set_kill(state == "on")
    return RedirectResponse("/?view=settings&action=kill", status_code=303)


# Static files last: /styles.css, /app.js, /icons/*, /data/* (docs folder)
app.mount("/", StaticFiles(directory=str(DOCS_DIR), html=True), name="docs")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="info")
