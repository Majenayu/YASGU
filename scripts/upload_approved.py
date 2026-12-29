"""Upload one approved queue item (public), or safely link an existing YouTube video id.

Used by .github/workflows/upload-approved.yml.
    python scripts/upload_approved.py --item-id abc12305
    python scripts/upload_approved.py --item-id abc12305 --link-youtube-id https://youtu.be/XXXXXXXXXXX

Exit codes: 0 = done, 1 = error (nothing uploaded or item refused), 2 = needs link check (do NOT upload again).
"""
import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from pipeline import queue, upload  # noqa: E402
import export_dashboard_data  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="Upload an approved Short, or link an existing YouTube video id.")
    ap.add_argument("--item-id", required=True)
    ap.add_argument("--link-youtube-id", default=None,
                    help="Existing YouTube video id or URL. When given, NO upload happens; the item is linked.")
    ap.add_argument("--reserve-run", default=None)
    ap.add_argument("--reservation", default=None)
    args = ap.parse_args(argv)

    if args.reserve_run:
        if args.link_youtube_id or args.reservation:
            ap.error("Reservation must be a separate operation.")
        try:
            if __import__("os").environ.get("GITHUB_ACTIONS") == "true":
                upload.verify_channel()
            upload.reserve_for_workflow(args.item_id, args.reserve_run)
            export_dashboard_data.export_all()
        except Exception as exc:
            print(f"Reservation refused: {type(exc).__name__}: {exc}")
            return 1
        print("Reservation saved; push it before upload.")
        return 0

    if args.link_youtube_id:
        try:
            item = queue.link_existing(args.item_id, args.link_youtube_id)
        except Exception as e:
            print(f"ERROR: {type(e).__name__}: {e}")
            return 1
        export_dashboard_data.export_all()
        print(f"LINKED: item {item['id']} -> YouTube video {item['youtube_video_id']}. Status: {item['status']}. No upload was done.")
        return 0

    try:
        res = upload.upload_approved(args.item_id, reservation=args.reservation)
    except upload.UploadUncertain as e:
        export_dashboard_data.export_all()
        print(f"NEEDS LINK CHECK: {e}")
        print(
            f"Item {args.item_id} is marked needs_link_check. Do NOT upload it again. "
            "Open YouTube Studio, find the video, copy its id or link, and run this workflow again "
            "with link_youtube_id set."
        )
        return 2
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    export_dashboard_data.export_all()
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
