"""Render local preview videos with one or both directors. Never queues, uploads or publishes.

    python scripts/director_preview.py --directors stickman realistic_footage
"""
import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import previews  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story", default=previews.DEFAULT_STORY)
    ap.add_argument("--directors", nargs="+", default=list(previews.DEFAULT_DIRECTORS))
    args = ap.parse_args(argv)
    job = previews.create_job(args.story, args.directors)
    d = previews.job_dir(job["job_id"])
    for name, r in job["renders"].items():
        r["full_path"] = str((d / r["video_path"]).resolve()) if r.get("video_path") else None
    print(json.dumps(previews.public(job) | {"folder": str(d.resolve())}, indent=2))
    return 0 if all(r["status"] == "preview_ready" for r in job["renders"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
