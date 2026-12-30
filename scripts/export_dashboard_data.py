"""Export public dashboard data into docs/data/ for GitHub Pages.

No secrets and no local machine paths go into docs/data. Run locally or from workflows:
    python scripts/export_dashboard_data.py
"""
import datetime
import json
import pathlib
import os
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import budget, config, metadata, queue  # noqa: E402

DATA_DIR = ROOT / "docs" / "data"

ITEM_FIELDS = [
    "id", "topic", "niche", "script", "status", "created", "updated", "views", "checks", "duration",
    "language", "voice", "youtube_video_id", "youtube_url", "video_url", "thumbnail_url", "metadata",
    "upload_note", "upload_error", "link_source", "link_note", "privacy", "uploaded_at",
    "source_credits", "replaces_id", "replaced_by",
]

BUDGET_FIELDS = (
    "date", "used_seconds", "limit_seconds", "left_seconds", "used_minutes", "left_minutes",
    "kill_switch", "videos_today", "daily_video_target", "can_run",
)


def public_checks(checks):
    """Quality check values without local machine paths."""
    if not isinstance(checks, dict):
        return checks
    out = dict(checks)
    out.pop("video_path", None)
    return out


def public_item(item):
    out = {k: item.get(k) for k in ITEM_FIELDS}
    out["checks"] = public_checks(item.get("checks"))
    out["metadata"] = metadata.for_item(item)
    if isinstance(out["metadata"], dict) and out["metadata"].get("preview_binding"):
        # Director-preview uploads: hashes, approval ids and the owner's rights reference stay private.
        out["metadata"] = {k: v for k, v in out["metadata"].items() if k not in ("preview_binding", "narration_rights")}
    # Local file paths are never exported (laptop paths, private storage).
    out["has_local_preview"] = bool(item.get("video_path"))
    return out


def public_budget(b):
    return {k: b.get(k) for k in BUDGET_FIELDS}


def public_config(cfg=None):
    cfg = cfg or config.load()
    return {
        "channel_name": cfg.get("channel_name"),
        "daily_video_target": cfg.get("daily_video_target"),
        "daily_run_limit_hours": cfg.get("daily_run_limit_hours"),
        "languages": cfg.get("languages"),
        "voices": cfg.get("voices"),
        "random_voice_language_daily": cfg.get("random_voice_language_daily"),
        "niches_test": cfg.get("niches_test"),
        "sources": cfg.get("sources"),
        "video": cfg.get("video"),
        "upload": {k: cfg.get("upload", {}).get(k) for k in ("mode", "require_approval", "api")},
    }


def _write(name, data):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / name
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return str(path)


def export_all():
    cfg = config.load()
    b = budget.status()
    items = [public_item(i) for i in queue.list_items()]
    last_render = {}
    try:
        value = json.loads((ROOT / "data" / "last_render.json").read_text(encoding="utf-8"))
        if isinstance(value, dict):
            last_render = {k: value.get(k) for k in ("status", "message", "updated", "run_id")}
    except (OSError, ValueError):
        pass
    snapshot = {"mode": "cloud", "items": items, "budget": public_budget(b),
                "niches": queue.niche_stats(), "config": public_config(cfg),
                "channel": cfg.get("channel_name"), "updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "repo": os.environ.get("GITHUB_REPOSITORY"), "last_render": last_render}
    written = [
        _write("state.json", snapshot),
        _write("queue.json", items),
        _write("budget.json", public_budget(b)),
        _write("niches.json", queue.niche_stats()),
        _write("config.json", public_config(cfg)),
        _write("meta.json", {
            "updated": datetime.datetime.now().isoformat(timespec="seconds"),
            "channel": cfg.get("channel_name"),
            "items": len(items),
            "repository": os.environ.get("GITHUB_REPOSITORY"),
        }),
    ]
    return {"ok": True, "items": len(items), "written": written}


if __name__ == "__main__":
    print(json.dumps(export_all(), ensure_ascii=False))
