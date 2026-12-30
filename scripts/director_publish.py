"""Publish director previews for review on GitHub Pages. Run locally by the owner after rendering a job.

    python scripts/director_publish.py --job JOBID                     # write docs/data/previews.json only
    python scripts/director_publish.py --job JOBID --create-releases   # also store each video as a DRAFT release asset

Draft release assets are visible only to people with write access to the repository, so the video is never public
before approval. The manifest holds hashes and metadata only (no media). Nothing is committed, pushed or uploaded
by this script; commit docs/data/previews.json yourself.
"""
import argparse
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import director_remote as remote  # noqa: E402
from pipeline import preview_publish as pub  # noqa: E402
from pipeline import previews  # noqa: E402


def build_entries(job_id, repo):
    job = previews.get_job(job_id)
    entries = []
    for director, r in job["renders"].items():
        if r.get("status") not in ("preview_ready", "approved"):
            continue
        _, render, sb = pub._load(job_id, director)
        meta, credits = pub._draft(job, director, render, sb)
        tag = remote.asset_tag(job_id, director, r["sha256"])
        entries.append({
            "job_id": job_id, "director": director, "topic": job["topic"], "sha256": r["sha256"], "duration": r["duration"],
            "voice": job["voice"], "generation": r.get("generation", 1), "storyboard_hash": job["storyboard_hash"],
            "script": sb["narration"]["text"], "meta": meta, "credits": credits, "status": "awaiting_review",
            "asset_tag": tag, "asset_url": f"https://github.com/{repo}/releases/tag/{tag}",
            "published": previews._now(), "_file": str(pub._video_path(job_id, render))})
    return entries


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--repo", default="Majenayu/YASGU")
    ap.add_argument("--create-releases", action="store_true")
    args = ap.parse_args(argv)
    entries = build_entries(args.job, args.repo)
    if not entries:
        print("No ready previews in this job.")
        return 1
    m = remote.load_manifest()
    for e in entries:
        f = e.pop("_file")
        if args.create_releases:
            subprocess.run(["gh", "release", "create", e["asset_tag"], "--repo", args.repo, "--draft", "--title",
                            f"Preview {e['job_id']} {e['director']}", "--notes", f"sha256 {e['sha256']}. Private draft for review.",
                            f"{f}#preview.mp4"], check=True)
        remote.publish_entry(m, e)
        print(f"{e['director']}: sha256 {e['sha256']} tag {e['asset_tag']}")
    remote.public_manifest_check(m)
    remote.save_manifest(m)
    print("Wrote docs/data/previews.json. Review, commit and push it yourself.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
