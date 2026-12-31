"""Make a new director job on GitHub Actions and publish it for review (plan.md 8, T-04).

    python scripts/director_make.py make     # build the job in output/previews/<JOB_ID> (long; group yasgu-make)
    python scripts/director_make.py publish  # draft Releases + docs/data/previews.json (short; group yasgu-state)

Inputs come from env only: JOB_ID (optional, else generated), NICHE, LANGUAGE, TOPIC, MODE (new_video|new_take),
PARENT_JOB, TAKE (new_take only: script = same brief, new script; voice = same brief, script and plan, new performance),
DIRECTORS (comma list). Exit codes: 0 ready, 3 needs_attention (artifacts kept, reason recorded in
docs/data/make_status.json and shown on the Pages screen), 1 unexpected error.
Nothing here uploads to YouTube. Approval still goes through director-review.yml only.
"""
import datetime
import json
import os
import pathlib
import re
import sys
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import config, previews, runlog  # noqa: E402
from pipeline import director_remote as remote  # noqa: E402
from pipeline.directors import storyboard as sb_mod  # noqa: E402

STATUS_FILE = config.ROOT / "docs" / "data" / "make_status.json"
RESULT = "make_result.json"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
MODES = ("new_video", "new_take")
TAKES = {"script": ("strategist",), "voice": ("strategist", "writer", "planner")}


class Refused(ValueError):
    pass


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def read_inputs(env=os.environ):
    job_id = (env.get("JOB_ID") or "").strip() or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d") + uuid.uuid4().hex[:4]
    if not _ID.fullmatch(job_id):
        raise Refused("Invalid JOB_ID.")
    mode = (env.get("MODE") or "new_video").strip()
    if mode not in MODES:
        raise Refused(f"MODE must be one of {MODES}.")
    language = (env.get("LANGUAGE") or "en").strip()
    if language not in ("en", "hi"):
        raise Refused("LANGUAGE must be en or hi.")
    directors = [d.strip() for d in (env.get("DIRECTORS") or ",".join(sb_mod.DIRECTOR_NAMES)).split(",") if d.strip()]
    if not directors or any(d not in sb_mod.DIRECTOR_NAMES for d in directors):
        raise Refused(f"DIRECTORS must be chosen from {sb_mod.DIRECTOR_NAMES}.")
    parent = (env.get("PARENT_JOB") or "").strip() or None
    if parent and not _ID.fullmatch(parent):
        raise Refused("Invalid PARENT_JOB.")
    if mode == "new_take" and not parent:
        raise Refused("new_take needs PARENT_JOB.")
    take = (env.get("TAKE") or "script").strip() if mode == "new_take" else None
    if take is not None and take not in TAKES:
        raise Refused(f"TAKE must be one of {sorted(TAKES)}.")
    topic = " ".join((env.get("TOPIC") or "").split())[:70] or None
    niche = re.sub(r"[^a-z_]", "", (env.get("NICHE") or "").lower())[:30] or None
    return {"job_id": job_id, "mode": mode, "language": language, "directors": directors, "parent_job": parent,
            "topic": topic, "niche": niche, "take": take}


def seed_take(inputs, fetch_bundle=None):
    """new_take: copy the parent's brain artifacts that this take keeps into the new job, so those brains resume
    instead of running again. fetch_bundle(tag, dest_dir) downloads the parent's private job bundle."""
    import tempfile
    keep = TAKES[inputs["take"]]
    fetch_bundle = fetch_bundle or remote.download_bundle
    with tempfile.TemporaryDirectory() as tmp:
        fetch_bundle(f"job-{inputs['parent_job']}", tmp)
        brains = previews.job_dir(inputs["job_id"]) / "brains"
        brains.mkdir(parents=True, exist_ok=True)
        missing = []
        for name in keep:
            src = pathlib.Path(tmp) / f"brains__{name}.json"
            if not src.is_file():
                missing.append(name)
                continue
            (brains / f"{name}.json").write_bytes(src.read_bytes())
    if missing:
        raise Refused(f"The parent job has no saved {', '.join(missing)} result; make a new video instead.")
    return keep


def default_maker(inputs, **kw):
    """Build the job with the brains orchestrator (Strategist -> Writer -> Planner -> ... -> directors)."""
    from pipeline.brains import orchestrator
    return orchestrator.make_job(inputs, **kw)


def story_maker(inputs, **kw):
    """Built-in story only (the T-04 skeleton), kept for tests and as a manual fallback."""
    from pipeline.directors import stories
    story = dict(stories.STORIES[previews.DEFAULT_STORY])
    return {"job": previews.create_job_from_story(story, inputs["directors"], job_id=inputs["job_id"], **kw),
            "extras": {"mode": inputs["mode"], "parent_job_id": inputs["parent_job"]}}


def write_status(entry, path=None):
    p = pathlib.Path(path or STATUS_FILE)
    data = {"runs": []}
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            pass
    data["runs"] = ([entry] + [r for r in data.get("runs", []) if r.get("job_id") != entry["job_id"]])[:10]
    data["last"] = entry
    remote.public_manifest_check(data)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def make(env=None, maker=None, **kw):
    env = os.environ if env is None else env
    maker = maker or default_maker
    inputs = read_inputs(env)
    d = previews.job_dir(inputs["job_id"])
    res_file = d / RESULT
    if res_file.exists():  # resume: a finished make is not repeated
        prev = json.loads(res_file.read_text(encoding="utf-8"))
        if prev.get("status") == "ready":
            return prev
    try:
        if inputs["mode"] == "new_take" and not (d / "brains" / f"{TAKES[inputs['take']][-1]}.json").exists():
            seed_take(inputs, kw.pop("fetch_bundle", None))
        kw.pop("fetch_bundle", None)
        out = maker(inputs, **kw)
        job = out["job"]
        ready = [n for n, r in job["renders"].items() if r.get("status") == "preview_ready"]
        status = "ready" if ready else "needs_attention"
        reason = None if ready else "; ".join(f"{n}: {r.get('error')}" for n, r in job["renders"].items())[:400]
        result = {"job_id": inputs["job_id"], "status": status, "reason": reason, "ready": ready, "inputs": inputs,
                  "extras": out.get("extras") or {}, "at": _now()}
    except Exception as e:  # noqa: BLE001
        kind = type(e).__name__
        reason = str(getattr(e, "reason", e))[:400]
        status = "needs_attention" if kind in ("NeedsAttention", "KillSwitchOn", "BudgetExceeded", "PreviewError", "Refused") else "error"
        result = {"job_id": inputs["job_id"], "status": status, "reason": f"{kind}: {reason}", "ready": [],
                  "inputs": inputs, "extras": {}, "at": _now()}
    d.mkdir(parents=True, exist_ok=True)
    res_file.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    runlog.log("director_make", job=inputs["job_id"], status=result["status"])
    return result


SAFE_EXTRAS = ("mode", "parent_job_id", "brief", "trace_summary", "styles")  # thumbnails and qa: per director, in build_entries


def publish(job_id, repo, create_releases=True, manifest_path=None, status_path=None):
    """Publish a made job: draft Releases for the videos and bundle, manifest entries, make_status. Public-safe only."""
    from scripts import director_publish
    d = previews.job_dir(job_id)
    result = json.loads((d / RESULT).read_text(encoding="utf-8"))
    entries = director_publish.build_entries(job_id, repo) if result["status"] == "ready" else []
    for e in entries:
        for k in SAFE_EXTRAS:
            if result["extras"].get(k) is not None:
                e[k] = result["extras"][k]
    if entries:
        director_publish.publish_entries(entries, repo, create_releases, manifest_path=manifest_path, job_id=job_id)
        try:  # clips used today count against the 14-day reuse rule (plan.md 6.5)
            from pipeline.directors import footage_providers
            for e in entries:
                footage_providers.record_use(previews.get_job(job_id)["renders"][e["director"]].get("sources") or [])
        except (KeyError, OSError, ValueError):
            pass
        topic = (result["extras"].get("brief") or {}).get("topic")
        if topic:  # topics are burnt only when published, so rejected jobs do not use them up (plan.md 6.1)
            from pipeline.brains import strategist
            strategist.mark_used(topic)
    status = {"job_id": job_id, "status": result["status"], "reason": result.get("reason"),
              "published": [e["director"] for e in entries], "at": _now()}
    write_status(status, status_path)
    try:  # owner notification (ntfy / Telegram) only when its secret is set
        from pipeline.brains import notify
        notify.job_published(status)
    except Exception:  # noqa: BLE001
        pass
    return status


def main(argv=None):
    mode = (argv or sys.argv[1:] or [""])[0]
    try:
        if mode == "make":
            r = make()
            out = os.environ.get("GITHUB_OUTPUT")
            if out:
                with open(out, "a", encoding="utf-8") as f:
                    f.write(f"job_id={r['job_id']}\nstatus={r['status']}\n")
            print(f"{r['status'].upper()}: job {r['job_id']}" + (f" ({r['reason']})" if r.get("reason") else ""))
            if r["status"] == "needs_attention":
                print(f"::warning::Job {r['job_id']} needs attention: {r['reason']}")
            return {"ready": 0, "needs_attention": 3}.get(r["status"], 1)
        if mode == "publish":
            job_id = os.environ.get("JOB_ID", "")
            if not _ID.fullmatch(job_id):
                raise Refused("Invalid JOB_ID.")
            s = publish(job_id, os.environ.get("GITHUB_REPOSITORY", "Majenayu/YASGU"))
            print(f"PUBLISHED {s['published']} for job {job_id} ({s['status']})")
            return 0
    except Refused as e:
        print(f"::error::{e}")
        return 1
    print("usage: director_make.py make|publish")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
