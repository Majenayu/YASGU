"""Run by .github/workflows/director-regenerate.yml: render ONE director again and replace its preview.

Inputs come from environment variables (JOB_ID, DIRECTOR, VIDEO_SHA256, GENERATION). The fresh preview becomes a new,
pending, generation+1 entry that needs a new approval; the other director and every old approval are untouched.
Nothing is uploaded. Exit codes: 0 done, 1 refused or failed (manifest unchanged).
"""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import previews  # noqa: E402
from pipeline import director_remote as remote  # noqa: E402


def regenerate(job_id, director, sha, generation, repo, manifest_path=None, bundle_dir=None, create_releases=True):
    """Core of the workflow. bundle_dir: a folder that already holds the job bundle (tests); else it is downloaded."""
    from scripts import director_publish as publish
    old = remote.check_regen(job_id, director, sha, generation, manifest_path)
    jdir = previews.job_dir(job_id)
    if bundle_dir is None:
        remote.download_bundle(old["bundle_tag"], jdir, repo)
    else:
        import shutil
        jdir.mkdir(parents=True, exist_ok=True)
        for f in pathlib.Path(bundle_dir).iterdir():
            if f.is_file():
                shutil.copyfile(f, jdir / f.name)
    job = previews.regenerate(job_id, director)
    r = job["renders"][director]
    if r.get("status") != "preview_ready":
        raise remote.RemoteError(f"The fresh render failed: {r.get('error') or r.get('status')}")
    new = publish.build_entries(job_id, repo, only=[director])[0]
    new["bundle_tag"] = old["bundle_tag"]
    f = new.pop("_file")
    thumbs = new.pop("_thumbs", [])
    if create_releases:
        new["watch_url"] = publish.ensure_release(new["asset_tag"], repo, f"Preview {job_id} {director}",
                                                  f"sha256 {new['sha256']}. Private draft for review.", [f"{f}#preview.mp4", *thumbs])
    return remote.replace_after_regen(old, new, manifest_path)


def main():
    env = os.environ
    try:
        e = regenerate(env.get("JOB_ID"), env.get("DIRECTOR"), env.get("VIDEO_SHA256"), env.get("GENERATION"),
                       env.get("GITHUB_REPOSITORY", "Majenayu/YASGU"))
    except Exception as exc:  # noqa: BLE001
        safe = isinstance(exc, remote.RemoteError) or type(exc).__name__ in ("KillSwitchOn", "BudgetExceeded")
        remote.record_notice(env.get("JOB_ID"), env.get("DIRECTOR"), env.get("GITHUB_RUN_ID"), "regenerate",
                             (str(exc) if safe else "The fresh render failed.") + " The current version is unchanged.")
        print(f"::error::{exc}")
        print(f"REFUSED/FAILED: {type(exc).__name__}: {exc}")
        return 1
    print(f"Regenerated {e['director']} {e['job_id']}: generation {e['generation']}, new preview awaiting approval.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
