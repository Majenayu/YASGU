"""Preview jobs for the directors. Separate from the production queue.

A preview job lives in output/previews/<job_id>/ with one shared storyboard and one render per director.
Nothing here writes to queue/queue.json, uploads or publishes. Approval is bound to the exact preview:
it stores the SHA-256 of the video file and the storyboard hash, and is valid only while both still match.
"""
import contextlib
import datetime
import json
import os
import pathlib
import threading
import uuid

from pipeline import config, render, runlog
from pipeline.directors import get_director, stories, storyboard as sb_mod, timeline

SCHEMA = 1
DEFAULT_STORY = "why-your-brain-loves-procrastination"
DEFAULT_DIRECTORS = ("stickman", "realistic_footage")
SIZE = (1080, 1920)
DURATION_TOLERANCE = 0.15


class PreviewError(RuntimeError):
    pass


class ApprovalError(PreviewError):
    pass


def root():
    return pathlib.Path(config.OUTPUT_DIR) / "previews"


def job_dir(job_id):
    if not job_id or not str(job_id).replace("-", "").isalnum():
        raise PreviewError("Invalid job id.")
    return root() / str(job_id)


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


_LOCKS = {}
_LOCKS_GUARD = threading.Lock()
_REGENERATING = set()
# Upload states that must never be changed, re-rendered, rejected or uploaded again.
UPLOAD_ACTIVE = ("reserved", "uploading", "uploaded", "uncertain")


@contextlib.contextmanager
def job_lock(job_id):
    """Serialise read-modify-write of one job.json inside this process (the backend runs a single worker)."""
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(str(job_id), threading.RLock())
    with lock:
        yield


def _save(job):
    d = job_dir(job["job_id"])
    tmp = d / f"job.json.{uuid.uuid4().hex[:6]}.tmp"
    tmp.write_text(json.dumps(job, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / "job.json")  # atomic: a reader never sees half a file


def upload_state(render):
    return (render.get("upload") or {}).get("state")


def get_job(job_id):
    p = job_dir(job_id) / "job.json"
    if not p.exists():
        raise KeyError(job_id)
    return json.loads(p.read_text(encoding="utf-8"))


def list_jobs():
    out = []
    if root().exists():
        for p in sorted(root().glob("*/job.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except ValueError:
                continue
    return sorted(out, key=lambda j: j.get("created", ""), reverse=True)


def verify_video(path, duration):
    """Probe the rendered file. Returns facts, raises PreviewError when it is not a valid 1080x1920 preview."""
    info = render.probe(path)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v or (int(v["width"]), int(v["height"])) != SIZE:
        raise PreviewError(f"Preview is not {SIZE[0]}x{SIZE[1]}.")
    if not a:
        raise PreviewError("Preview has no narration audio.")
    dur = float(info["format"]["duration"])
    if abs(dur - duration) > DURATION_TOLERANCE:
        raise PreviewError(f"Preview duration {dur:.2f}s differs from {duration}s.")
    return {"width": int(v["width"]), "height": int(v["height"]), "duration": round(dur, 3)}


STORY_KEYS = ("slug", "topic", "voice", "target_seconds", "segments")


def create_job(story_slug=DEFAULT_STORY, directors=DEFAULT_DIRECTORS, tts=timeline.default_tts,
               cache_dir=None, search=None, fetch=None, job_id=None):
    """Build a job from a built-in story (stories.STORIES)."""
    story = stories.STORIES.get(story_slug)
    if story is None:
        raise PreviewError(f"Unknown story {story_slug!r}.")
    return create_job_from_story(story, directors, tts=tts, cache_dir=cache_dir, search=search, fetch=fetch,
                                 job_id=job_id)


def create_job_from_story(story, directors=DEFAULT_DIRECTORS, narration=None, job_id=None, tts=timeline.default_tts,
                          cache_dir=None, search=None, fetch=None):
    """Build one shared storyboard from a story dict (plan.md 2.1 contract, for example made by the Planner brain)
    and render a preview for each selected director. narration: optional prebuilt narration from the Voice brain
    ({"audio_file", "words", "rate", "persona", "engine"}); without it the story's voice is synthesized."""
    from pipeline.budget import session
    if not isinstance(story, dict) or any(k not in story for k in STORY_KEYS):
        raise PreviewError(f"Story must have {list(STORY_KEYS)}.")
    if not story["segments"]:
        raise PreviewError("Story has no segments.")
    try:
        timeline.speech_window(story["target_seconds"])
    except ValueError as e:
        raise PreviewError(str(e))
    if narration is not None:
        story = {**story, "narration_prebuilt": narration}
    story_slug = story["slug"]
    directors = list(directors)
    if not directors or any(d not in sb_mod.DIRECTOR_NAMES for d in directors):
        raise PreviewError(f"Directors must be chosen from {list(sb_mod.DIRECTOR_NAMES)}.")
    job_id = job_id or uuid.uuid4().hex[:8]
    d = job_dir(job_id)
    with session("create_preview_job"):
        sb = timeline.build_storyboard(story, d, job_id, duration=story["target_seconds"], tts=tts)
        timeline.save_storyboard(sb, d / "storyboard.json")
        timeline.write_caption_files(sb, d)
        job = {"schema": SCHEMA, "job_id": job_id, "kind": "preview", "production": False, "published": False,
               "topic": sb["topic"], "story": story_slug, "created": _now(), "duration": sb["duration"],
               "storyboard_version": sb["version"], "storyboard_hash": sb["storyboard_hash"],
               "narration_sha256": sb["narration"]["audio_sha256"],
               "captions_sha256": sb_mod.sha256_file(d / "captions.ass"),
               "voice": sb["narration"]["voice"], "music": None, "renders": {}}
        _save(job)
        for name in directors:
            director = get_director(name)
            out = d / name / "preview.mp4"
            kwargs = {}
            if name == "realistic_footage":
                kwargs = {k: v for k, v in (("cache_dir", cache_dir), ("search", search), ("fetch", fetch)) if v is not None}
            try:
                rec = director.render_job(sb, d, out, **kwargs)
                facts = verify_video(out, sb["duration"])
                job["renders"][name] = {"status": "preview_ready", "video_path": out.relative_to(d).as_posix(),
                                        "sha256": sb_mod.sha256_file(out), "size": out.stat().st_size,
                                        "sources": rec.get("sources", []), "notes": rec.get("notes"),
                                        "rendered": _now(), "approval": None, "upload": None, "generation": 1, **facts}
            except Exception as e:
                job["renders"][name] = {"status": "failed", "error": f"{type(e).__name__}: {str(e)[:400]}", "approval": None, "upload": None, "generation": 1}
                runlog.log("preview_render_failed", job=job_id, director=name, error=str(e)[:200])
            _save(job)
    runlog.log("preview_job_created", job=job_id, directors=directors)
    return job


def _render(job, director):
    r = job["renders"].get(director)
    if not r:
        raise KeyError(f"No render for director {director!r}")
    return r


def video_file(job_id, director):
    job = get_job(job_id)
    r = _render(job, director)
    if r.get("status") in ("failed", "regenerating"):
        raise PreviewError("That director has no playable render.")
    return job_dir(job_id) / r["video_path"]


def approve(job_id, director, video_sha256):
    """Mark one preview as reviewed (scope preview_only). This never uploads and never allows an upload:
    publishing needs a fresh Approve & Upload (pipeline/preview_publish.py)."""
    with job_lock(job_id):
        return _approve_locked(job_id, director, video_sha256)


def _approve_locked(job_id, director, video_sha256):
    job = get_job(job_id)
    r = _render(job, director)
    if r.get("status") != "preview_ready":
        raise ApprovalError(f"Render is {r.get('status')}; only a ready preview can be approved.")
    if not video_sha256 or video_sha256.lower() != r["sha256"]:
        raise ApprovalError("The approval does not match this preview (video hash differs).")
    d = job_dir(job_id)
    actual = sb_mod.sha256_file(d / r["video_path"])
    if actual != r["sha256"]:
        raise ApprovalError("The preview file changed after rendering. Render a new preview.")
    sb = json.loads((d / "storyboard.json").read_text(encoding="utf-8"))
    if sb_mod.storyboard_hash(sb) != job["storyboard_hash"]:
        raise ApprovalError("The storyboard changed after rendering. Render a new preview.")
    r["status"] = "approved"
    r["approval"] = {"approved_at": _now(), "video_sha256": actual, "storyboard_hash": job["storyboard_hash"],
                     "scope": "preview_only"}
    _save(job)
    runlog.log("preview_approved", job=job_id, director=director, sha=actual[:12])
    return job


def reject(job_id, director):
    with job_lock(job_id):
        job = get_job(job_id)
        r = _render(job, director)
        if upload_state(r) in UPLOAD_ACTIVE:
            raise ApprovalError(f"Upload is {upload_state(r)}; this preview can no longer be rejected here.")
        if r.get("status") == "regenerating":
            raise ApprovalError("This preview is being regenerated.")
        r["status"] = "rejected"
        r["approval"] = None
        _save(job)
        runlog.log("preview_rejected", job=job_id, director=director)
        return job


def regenerate(job_id, director, cache_dir=None, search=None, fetch=None):
    """Render this one director again from the same storyboard. The old video, its hash and any approval are
    replaced, so nothing approved earlier can be uploaded. Other directors are untouched."""
    from pipeline.budget import ensure_can_run, session
    ensure_can_run()  # kill switch / budget first: a refused regenerate must not discard the current preview
    with job_lock(job_id):
        job = get_job(job_id)
        r = _render(job, director)
        if upload_state(r) in UPLOAD_ACTIVE:
            raise ApprovalError(f"Upload is {upload_state(r)}; this preview cannot be regenerated.")
        if r.get("status") == "regenerating" and (job_id, director) in _REGENERATING:
            raise ApprovalError("This preview is already being regenerated.")
        d = job_dir(job_id)
        sb = json.loads((d / "storyboard.json").read_text(encoding="utf-8"))
        if sb_mod.storyboard_hash(sb) != job["storyboard_hash"]:
            raise ApprovalError("The storyboard changed after rendering. Create a new preview job.")
        gen = int(r.get("generation", 1)) + 1
        job["renders"][director] = {"status": "regenerating", "approval": None, "upload": None, "generation": gen}
        _save(job)
        _REGENERATING.add((job_id, director))
    out = d / director / "preview.mp4"
    try:
        with session("regenerate_preview"):
            kwargs = {}
            if director == "realistic_footage":
                kwargs = {k: v for k, v in (("cache_dir", cache_dir), ("search", search), ("fetch", fetch)) if v is not None}
            tmp = out.with_name("regenerating.mp4")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            rec = get_director(director).render_job(sb, d, tmp, **kwargs)
            facts = verify_video(tmp, sb["duration"])
            os.replace(tmp, out)
            new = {"status": "preview_ready", "video_path": out.relative_to(d).as_posix(),
                   "sha256": sb_mod.sha256_file(out), "size": out.stat().st_size,
                   "sources": rec.get("sources", []), "notes": rec.get("notes"),
                   "rendered": _now(), "approval": None, "upload": None, "generation": gen, **facts}
    except Exception as e:
        new = {"status": "failed", "error": f"{type(e).__name__}: {str(e)[:400]}", "approval": None, "upload": None,
               "generation": gen}
        runlog.log("preview_regenerate_failed", job=job_id, director=director, error=str(e)[:200])
    with job_lock(job_id):
        job = get_job(job_id)
        job["renders"][director] = new
        _save(job)
        _REGENERATING.discard((job_id, director))
    runlog.log("preview_regenerated", job=job_id, director=director, status=new["status"])
    return job


def approval_is_valid(job_id, director, video_sha256):
    """Gate for any later production step: true only when the approval matches this exact file and storyboard."""
    try:
        job = get_job(job_id)
        r = _render(job, director)
        a = r.get("approval")
        if r.get("status") != "approved" or not a:
            return False
        d = job_dir(job_id)
        sb = json.loads((d / "storyboard.json").read_text(encoding="utf-8"))
        return (a["video_sha256"] == video_sha256 == sb_mod.sha256_file(d / r["video_path"])
                and a["storyboard_hash"] == sb_mod.storyboard_hash(sb) == job["storyboard_hash"])
    except (KeyError, OSError, ValueError, PreviewError):
        return False


def public(job):
    """Job view for the dashboard and MCP: no absolute paths."""
    out = {k: v for k, v in job.items() if k != "renders"}
    out["renders"] = {n: {k: v for k, v in r.items() if k != "sources"} | {"source_count": len(r.get("sources", []))}
                      for n, r in job["renders"].items()}
    return out
