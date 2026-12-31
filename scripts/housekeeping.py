"""Weekly housekeeping (plan.md 8, T-21). DRY RUN by default: it only prints what it would remove.

    python scripts/housekeeping.py            # plan only
    python scripts/housekeeping.py --apply    # delete what the plan lists

What may be removed:
- DRAFT preview releases (preview-<job>-<director>-<sha12>) that are not the current version of a manifest entry
  (superseded by a regenerate) or whose entry was rejected, once older than KEEP_DAYS;
- DRAFT job bundles (job-<id>) whose job has no entry waiting for review or in an upload state, once older than
  KEEP_DAYS (a new take of an old job then needs a new video instead);
- local output/cache files older than CACHE_DAYS and logs older than LOG_DAYS.
Never touched: published (non-draft) releases, other tags (voice-audition, anything unknown), the manifest, the queue,
and every preview whose entry is awaiting review, uploading, uploaded or uncertain.
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import config  # noqa: E402
from pipeline import director_remote as remote  # noqa: E402

KEEP_DAYS, CACHE_DAYS, LOG_DAYS = 14, 7, 30
PREVIEW = re.compile(r"^preview-([A-Za-z0-9][A-Za-z0-9_-]{0,63})-(stickman|realistic_footage)-([0-9a-f]{12})$")
BUNDLE = re.compile(r"^job-([A-Za-z0-9][A-Za-z0-9_-]{0,63})$")
ACTIVE = ("awaiting_review", "uploading", "uploaded", "uncertain")


def _age_days(when, now):
    try:
        t = datetime.datetime.fromisoformat(str(when).replace("Z", "+00:00"))
    except ValueError:
        return 0
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    return (now - t).total_seconds() / 86400


def plan_releases(releases, manifest, now=None, keep_days=KEEP_DAYS):
    """[(release, reason)] to delete. releases: GitHub release objects (tag_name, draft, created_at, id)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    entries = manifest.get("entries", [])
    current = {e.get("asset_tag"): e for e in entries}
    by_job = {}
    for e in entries:
        by_job.setdefault(e["job_id"], []).append(e)
    out = []
    for r in releases:
        tag = str(r.get("tag_name") or "")
        if not r.get("draft") or _age_days(r.get("created_at"), now) < keep_days:
            continue
        m = PREVIEW.fullmatch(tag)
        if m:
            e = current.get(tag)
            if e is None:
                live = [x for x in by_job.get(m.group(1), []) if x["director"] == m.group(2) and x.get("status") in ("uploading", "uncertain")]
                if not live:  # an in-flight upload may still download its own asset: never touch that director then
                    out.append((r, "superseded preview"))
            elif e.get("status") == "rejected":
                out.append((r, "rejected preview"))
            continue
        m = BUNDLE.fullmatch(tag)
        if m:
            jobs = by_job.get(m.group(1), [])
            if not any(x.get("status") in ACTIVE for x in jobs):
                out.append((r, "bundle of a finished job"))
    return out


def plan_files(now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc).timestamp()
    out = []
    for folder, days in ((pathlib.Path(config.OUTPUT_DIR) / "cache", CACHE_DAYS), (pathlib.Path(config.LOGS_DIR), LOG_DAYS)):
        if folder.is_dir():
            out += [(p, f"older than {days} days") for p in folder.rglob("*") if p.is_file() and now - p.stat().st_mtime > days * 86400]
    return out


def list_releases(repo):
    data = json.loads(subprocess.run(["gh", "api", f"repos/{repo}/releases", "--paginate", "--slurp"], capture_output=True, text=True,
                                     encoding="utf-8", check=True).stdout or "[]")
    return [r for page in data for r in page]


def delete_release(repo, release):
    subprocess.run(["gh", "api", "-X", "DELETE", f"repos/{repo}/releases/{int(release['id'])}"], check=True, capture_output=True)


def main(argv=None, releases=None, delete=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "Majenayu/YASGU"))
    args = ap.parse_args(argv)
    rels = releases if releases is not None else list_releases(args.repo)
    plan = plan_releases(rels, remote.load_manifest())
    files = plan_files()
    for r, why in plan:
        print(f"{'DELETE' if args.apply else 'would delete'} release {r['tag_name']} ({why})")
    for p, why in files:
        print(f"{'DELETE' if args.apply else 'would delete'} file {p.relative_to(config.ROOT) if config.ROOT in p.parents else p} ({why})")
    if args.apply:
        delete = delete or (lambda r: delete_release(args.repo, r))
        for r, _ in plan:
            delete(r)
        for p, _ in files:
            p.unlink(missing_ok=True)
    print(f"{len(plan)} release(s), {len(files)} file(s) {'removed' if args.apply else 'would be removed (dry run)'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
