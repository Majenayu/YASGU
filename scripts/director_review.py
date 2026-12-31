"""Run by .github/workflows/director-review.yml. Modes: reject | reserve | upload.

Inputs come from environment variables set by the workflow (never from shell-interpolated text).
Exit codes: 0 done, 1 refused or failed (nothing uploaded unless the message says otherwise), 2 needs link check.
"""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import director_remote as remote  # noqa: E402
from pipeline import upload  # noqa: E402


def _out(name, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def _notify(entry):
    try:  # owner notification only when its secret is set; never affects the outcome
        from pipeline.brains import notify
        notify.upload_outcome(entry)
    except Exception:  # noqa: BLE001
        pass
    try:  # Memory brain stats_collector: remember the styles of every uploaded video (committed with data/)
        from pipeline.brains import memory
        memory.record_upload(entry)
    except Exception:  # noqa: BLE001
        pass


def fetch_thumbnail(job, director, tag, folder, download=None):
    """Best effort: the chosen thumbnail of this preview, or None (the video still uploads without it)."""
    download = download or remote.download_asset
    try:
        v = remote.chosen_thumbnail(remote.find_entry(remote.load_manifest(), job, director))
        if not v:
            return None
        return download(tag, pathlib.Path(folder) / "thumbnail.jpg", name=remote.thumbnail_asset_name(v["id"]))
    except Exception as exc:  # noqa: BLE001 - a thumbnail never blocks an approved upload
        print(f"::warning::Thumbnail not available ({type(exc).__name__}); uploading without a custom thumbnail.")
        return None


def main(argv=None):
    mode = (argv or sys.argv[1:] or [""])[0]
    env = os.environ
    job, director, sha = env.get("JOB_ID"), env.get("DIRECTOR"), env.get("VIDEO_SHA256")
    approval = f"{env.get('GITHUB_RUN_ID', 'local')}-{env.get('GITHUB_RUN_ATTEMPT', '1')}"
    try:
        if mode == "reject":
            e = remote.reject(job, director, sha)
            print(f"Rejected {e['director']} preview {e['job_id']} ({e['sha256']}).")
            return 0
        if mode == "reserve":
            standing = (env.get("STANDING_RIGHTS_EVIDENCE") or "").strip()
            typed = (env.get("RIGHTS_EVIDENCE") or "").strip()
            evidence = typed or standing
            commercial = bool(standing) or (env.get("COMMERCIAL_USE") == "true" and bool(typed))
            if not evidence:
                raise remote.RemoteError("Owner rights attestation is not set up (repository variable DIRECTOR_RIGHTS_EVIDENCE). Nothing was uploaded.")
            job, director, sha, _ = remote.validate(job, director, "approve_upload", sha, commercial, evidence)
            if env.get("GITHUB_ACTIONS") == "true":
                upload.verify_channel()
            tag = remote.asset_tag(job, director, sha)
            dest = ROOT / "output" / "previews" / job / director / "preview.mp4"
            remote.download_asset(tag, dest)
            thumb = fetch_thumbnail(job, director, tag, dest.parent)
            item_id, _ = remote.prepare_upload(job, director, sha, commercial, evidence, dest, approval, thumbnail_file=thumb)
            _out("item_id", item_id)
            _out("approval_id", approval)
            print(f"Reserved queue item {item_id}. Commit it before uploading.")
            return 0
        if mode == "upload":
            e = remote.finish_upload(env["ITEM_ID"], env["APPROVAL_ID"])
            _notify(e)
            print(f"UPLOADED {e['director']} {e['job_id']}: {e.get('youtube_url')}")
            return 0
    except upload.UploadIncomplete as exc:  # subclass of UploadUncertain: must come first
        text = getattr(exc, "note", None) or upload.INCOMPLETE_NOTE
        remote.record_notice(job, director, env.get("GITHUB_RUN_ID"), mode, text)
        _notify({"status": "uncertain", "job_id": job, "director": director})
        print(f"::error::{exc}")
        print(f"UPLOAD INCOMPLETE, NEEDS LINK CHECK: {exc}")
        return 2
    except upload.UploadUncertain as exc:
        remote.record_notice(job, director, env.get("GITHUB_RUN_ID"), mode, "The upload reply was lost. Check YouTube before doing anything else.")
        _notify({"status": "uncertain", "job_id": job, "director": director})
        print(f"::error::Upload outcome unknown ({exc}). Do not upload again; link the existing YouTube video id.")
        print("NEEDS LINK CHECK: do NOT upload again; link the existing YouTube video id.")
        return 2
    except Exception as exc:  # noqa: BLE001
        safe = isinstance(exc, (remote.RemoteError, PermissionError)) or type(exc).__name__ in ("KillSwitchOn", "BudgetExceeded")
        if mode == "upload":
            # finish_upload already decided from the queue item; describe what it decided, never guess.
            e = next((x for x in remote.load_manifest()["entries"] if x.get("queue_item_id") == env.get("ITEM_ID")), None)
            state = (e or {}).get("status")
            if state == "uncertain":
                text = "The upload reply was lost. Check YouTube before doing anything else."
            elif state == "uploaded":
                text = "Uploaded, but a later step failed."
            else:
                text = f"The upload failed before YouTube created a video ({upload._friendly_error(exc)}). Approve again to retry."
        else:
            text = (str(exc) if safe else "The workflow failed before anything was uploaded.") + " Nothing was uploaded."
        remote.record_notice(job, director, env.get("GITHUB_RUN_ID"), mode, text)
        print(f"::error::{exc}" if isinstance(exc, (remote.RemoteError, PermissionError)) else f"::error::{type(exc).__name__}: {exc}")
        print(f"REFUSED/FAILED: {type(exc).__name__}: {exc}")
        return 1
    print("Unknown mode.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
