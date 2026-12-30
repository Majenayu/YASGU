"""Minimal authenticated backend for director previews. This is the only app to put behind an HTTPS tunnel.

It serves nothing but /api/auth/* and /api/previews/* (plus /api/health). No queue, kill switch, state or
static files, so exposing it cannot expose the rest of the dashboard.

Required environment (never commit values):
  YASGU_OWNER_TOKEN      owner secret, at least 24 random characters
  YASGU_ALLOWED_ORIGINS  comma list of browser origins allowed to call it, e.g. https://<user>.github.io
  YASGU_ALLOWED_HOSTS    comma list of public host names the tunnel uses, e.g. yasgu-previews.example.com
Run:  python -m dashboard.preview_server   (binds 127.0.0.1:8790 by default; point the tunnel at that port)
"""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

from dashboard import preview_api
from pipeline import config, preview_auth


def build_app():
    app = FastAPI(title="YASGU previews", docs_url=None, redoc_url=None, openapi_url=None)
    extra = [h.strip() for h in (config.env("YASGU_ALLOWED_HOSTS") or "").split(",") if h.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"] + extra)

    @app.get("/api/health")
    def health():
        return {"ok": True, "auth_configured": preview_auth.configured()}

    return preview_api.install(app)


app = build_app()


def main():
    import uvicorn
    if not preview_auth.configured():
        raise SystemExit("Set YASGU_OWNER_TOKEN (at least 24 characters) before starting the preview backend.")
    if not preview_auth.allowed_origins():
        print("Warning: YASGU_ALLOWED_ORIGINS is empty. Browsers on other origins (GitHub Pages) will be blocked.")
    port = int(os.environ.get("YASGU_PREVIEW_PORT", "8790"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info", proxy_headers=False, server_header=False)


if __name__ == "__main__":
    main()
