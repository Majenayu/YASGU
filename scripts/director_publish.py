"""Publish director previews for review on GitHub Pages. Run locally by the owner after rendering a job.

    python scripts/director_publish.py --job JOBID                     # write docs/data/previews.json only
    python scripts/director_publish.py --job JOBID --create-releases   # also store videos and the job bundle as DRAFT releases

Draft release assets are visible only to people with write access to the repository, so the video is never public
before approval. The manifest holds hashes, metadata and the private (sign-in required) watch link; no media.
The job bundle (storyboard, narration, captions, job.json) lets the Regenerate workflow re-render one director with
the same narration. Nothing is committed, pushed or uploaded by this script; commit docs/data/previews.json yourself.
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

BUNDLE_SUFFIXES = (".json", ".mp3", ".ass", ".srt", ".txt", ".wav")


def bundle_tag(job_id):
    return f"job-{job_id}"


def build_entries(job_id, repo, only=None):
    job = previews.get_job(job_id)
    entries = []
    for director, r in job["renders"].items():
        if only and director not in only:
            continue
        if r.get("status") not in ("preview_ready", "approved"):
            continue
        _, render, sb = pub._load(job_id, director)
        meta, credits = pub._draft(job, director, render, sb)
        tag = remote.asset_tag(job_id, director, r["sha256"])
        entry = {
            "job_id": job_id, "director": director, "topic": job["topic"], "sha256": r["sha256"], "duration": r["duration"],
            "voice": job["voice"], "generation": r.get("generation", 1), "storyboard_hash": job["storyboard_hash"],
            "script": sb["narration"]["text"], "meta": meta, "credits": credits, "status": "awaiting_review",
            "asset_tag": tag, "asset_url": f"https://github.com/{repo}/releases/tag/{tag}", "bundle_tag": bundle_tag(job_id),
            "published": previews._now(), "_file": str(pub._video_path(job_id, render))}
        _attach_brains(entry, previews.job_dir(job_id), director, r["sha256"])
        entries.append(entry)
    return entries


def _attach_brains(entry, jdir, director, sha):
    """Thumbnails and QA made for exactly this video (plan.md 6.6, 6.8). Public-safe parts only; the thumbnail
    images go into the same private draft release as the video (asset thumb_<id>.jpg)."""
    from pipeline.brains import critic, thumbnail
    art = thumbnail.for_render(jdir, director, sha)
    if art:
        entry["thumbnails"] = thumbnail.public(art)
        entry["_thumbs"] = [f"{jdir / director / v['file']}#thumb_{v['id']}.jpg" for v in art["variants"]]
    qa = critic.for_render(jdir, director, sha)
    if qa:
        entry["qa"] = critic.public(qa)


def ensure_release(tag, repo, title, notes, files):
    """Create a draft release unless one with this tag already exists. Returns its (private) page URL."""
    rel = remote.release_by_tag(tag, repo)
    if rel is None:
        subprocess.run(["gh", "release", "create", tag, "--repo", repo, "--draft", "--title", title, "--notes", notes, *files],
                       check=True)
        rel = remote.release_by_tag(tag, repo)
    return rel["html_url"] if rel else None


def bundle_files(job_id):
    """Top-level job files plus the brain artifacts, flattened as brains__<name>.json (release assets have no folders),
    so a new take (director-make mode new_take) can reuse the parent's brief, script and plan."""
    d = previews.job_dir(job_id)
    for p in sorted((d / "brains").glob("*.json")) if (d / "brains").is_dir() else []:
        (d / f"brains__{p.name}").write_bytes(p.read_bytes())
    return [p for p in sorted(d.iterdir()) if p.is_file() and p.suffix in BUNDLE_SUFFIXES and not p.name.startswith("upload_")]


def publish_entries(entries, repo, create_releases, manifest_path=None, job_id=None):
    """Write entries to the manifest, creating draft releases first when asked. Returns the saved manifest."""
    m = remote.load_manifest(manifest_path)
    if create_releases and entries:
        ensure_release(bundle_tag(job_id or entries[0]["job_id"]), repo, f"Job bundle {entries[0]['job_id']}",
                       "Private bundle used to regenerate one director. Not for publication.",
                       [str(f) for f in bundle_files(job_id or entries[0]["job_id"])])
    for e in entries:
        f = e.pop("_file")
        thumbs = e.pop("_thumbs", [])
        if create_releases:
            e["watch_url"] = ensure_release(e["asset_tag"], repo, f"Preview {e['job_id']} {e['director']}",
                                            f"sha256 {e['sha256']}. Private draft for review.", [f"{f}#preview.mp4", *thumbs])
        remote.publish_entry(m, e)
    remote.public_manifest_check(m)
    remote.save_manifest(m, manifest_path)
    return m


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--repo", default="Majenayu/YASGU")
    ap.add_argument("--create-releases", action="store_true")
    ap.add_argument("--only", action="append", help="publish only this director (repeatable)")
    args = ap.parse_args(argv)
    entries = build_entries(args.job, args.repo, args.only)
    if not entries:
        print("No ready previews in this job.")
        return 1
    publish_entries(entries, args.repo, args.create_releases, job_id=args.job)
    for e in entries:
        print(f"{e['director']}: tag {e['asset_tag']} watch {e.get('watch_url')}")
    print("Wrote docs/data/previews.json. Review, commit and push it yourself.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
