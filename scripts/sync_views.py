"""Fetch view counts for uploaded videos and update queue + views per niche.

Used by .github/workflows/sync-views.yml and locally:
    python scripts/sync_views.py
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from pipeline import queue, upload  # noqa: E402
import export_dashboard_data  # noqa: E402


def main():
    uploaded = [i for i in queue.list_items() if i.get("youtube_video_id")]
    if not uploaded:
        export_dashboard_data.export_all()
        print(json.dumps({"updated": 0, "results": [], "note": "No uploaded videos with a YouTube id yet."}))
        return 0
    try:
        res = upload.sync_all_views()
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    try:  # Memory brain: views at 48 h and 7 d feed the style bandit (plan.md 6.9)
        from pipeline.brains import memory
        res["memory_updated"] = memory.update_views(queue.list_items())
    except Exception as e:  # noqa: BLE001
        print(f"memory update skipped: {type(e).__name__}")
    export_dashboard_data.export_all()
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
