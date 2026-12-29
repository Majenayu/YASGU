"""Change the approval status of one queue item from GitHub Actions (or locally).
    python scripts/queue_action.py --item-id abc12345 --action approve
Actions: approve, reject, regenerate. Never uploads. Refreshes docs/data.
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

STATUS_FOR = {"approve": "approved", "reject": "rejected", "regenerate": "needs_regenerate"}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--item-id", required=True)
    ap.add_argument("--action", required=True, choices=sorted(STATUS_FOR))
    args = ap.parse_args(argv)
    try:
        item = queue.set_status(args.item_id, STATUS_FOR[args.action])
    except (KeyError, ValueError) as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    export_dashboard_data.export_all()
    print(json.dumps({"ok": True, "item_id": item["id"], "status": item["status"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())