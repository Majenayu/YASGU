"""Attach public release URLs (video + thumbnail) to a queue item, then refresh docs/data.

Used by daily-render.yml after the GitHub Release asset is created:
    python scripts/publish_item.py --item-id abc123 --video-url https://.../final.mp4 --thumbnail-url https://.../thumbnail.jpg
"""
import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from pipeline import queue  # noqa: E402
import export_dashboard_data  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--item-id", required=True)
    ap.add_argument("--video-url", default=None)
    ap.add_argument("--thumbnail-url", default=None)
    ap.add_argument("--release-tag", default=None)
    args = ap.parse_args(argv)
    fields = {}
    if args.video_url:
        fields["video_url"] = args.video_url
    if args.thumbnail_url:
        fields["thumbnail_url"] = args.thumbnail_url
    if args.release_tag:
        fields["release_tag"] = args.release_tag
    item = queue.update(args.item_id, **fields)
    if item["status"] == "needs_preview" and item.get("video_url"):
        item = queue.set_status(args.item_id, "pending_approval")
        if item.get("replaces_id"):
            prior = queue.get(item["replaces_id"])
            if prior["status"] == "needs_regenerate":
                queue.set_status(prior["id"], "rejected")
                queue.update(prior["id"], replaced_by=item["id"])
    import os
    if os.environ.get("GITHUB_ACTIONS") == "true" and item.get("video_url"):
        status_path = ROOT / "data" / "last_render.json"
        try:
            state = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        state.update(status="preview_ready", message="New preview ready for review.")
        status_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    exported = export_dashboard_data.export_all()
    print(json.dumps({"ok": True, "item_id": item["id"], "video_url": item.get("video_url"),
                      "thumbnail_url": item.get("thumbnail_url"), "exported": exported["items"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
