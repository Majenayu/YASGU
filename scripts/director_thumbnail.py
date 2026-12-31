"""Run by .github/workflows/director-thumbnail.yml: record the owner's thumbnail choice for one preview.

Inputs from env only: JOB_ID, DIRECTOR, VIDEO_SHA256, VARIANT (a, b or c). Changes docs/data/previews.json only;
nothing is uploaded. Exit codes: 0 done, 1 refused.
"""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import director_remote as remote  # noqa: E402


def main(env=None):
    env = os.environ if env is None else env
    try:
        e = remote.choose_thumbnail(env.get("JOB_ID"), env.get("DIRECTOR"), env.get("VIDEO_SHA256"), env.get("VARIANT"))
    except Exception as exc:  # noqa: BLE001
        safe = isinstance(exc, remote.RemoteError)
        remote.record_notice(env.get("JOB_ID"), env.get("DIRECTOR"), env.get("GITHUB_RUN_ID"), "thumbnail",
                             (str(exc) if safe else "The thumbnail choice failed.") + " The current choice is unchanged.")
        print(f"::error::{exc}")
        return 1
    print(f"Thumbnail {e['thumbnails']['chosen']} chosen for {e['director']} {e['job_id']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
