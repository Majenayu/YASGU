"""Approve & Upload for one director preview, through the existing production queue and upload safeguards.

Only a fresh, explicit owner Approve & Upload for the exact preview (job, director, video sha256) reaches
YouTube. Nothing else does: not a review-only approval, a pending, rejected, regenerated, failed or test
preview, and not an unrelated queue item. The preview approval is created here, at click time, and is
bound to the SHA-256 of a private copy of the video that is re-hashed again by pipeline/upload.py.

Safeguards reused from the existing pipeline: kill switch and daily budget (pipeline.budget), narration
rights check (upload._check_series_rights), the approved-only queue gate, the duplicate and
needs_link_check guards, and the "reply lost" recovery (UploadUncertain -> needs_link_check).

Per preview, persisted in job.json under renders[director]["upload"]:
  reserved -> uploading -> uploaded | uncertain | failed
'uncertain' is final here: YouTube may already hold the video, so it is never retried; the owner links the
existing video id on the queue item. 'failed' means nothing reached YouTube; a new fresh approval may retry,
using a NEW queue item (the failed one is set to rejected so no other process can pick it up).
"""
import json
import os
import shutil
import threading
import uuid

from pipeline import budget, config, metadata as metadata_mod, previews, queue, runlog, upload
from pipeline.directors import storyboard as sb_mod

NICHE = "facts"
SERIES_KEY = "director_preview"
ELIGIBLE_STATUS = ("preview_ready", "approved")  # 'approved' = legacy review-only mark; still needs a fresh click
_UPLOAD_GUARD = threading.Lock()  # one upload at a time in this backend
_IN_FLIGHT = set()


class PublishRefused(previews.ApprovalError):
    """The request is not allowed (maps to HTTP 409)."""


class UploadBusy(PublishRefused):
    """Another upload is running in this backend."""


def _rights_clean(rights):
    rights = rights or {}
    ref = str(rights.get("evidence_reference") or "").strip()
    if rights.get("commercial_use") is not True or not ref or len(ref) > 200 or any(ord(c) < 32 for c in ref):
        raise PublishRefused("Confirm commercial-use narration rights and give a short evidence reference "
                             "(1-200 characters, no line breaks) before uploading.")
    return {"commercial_use": True, "evidence_reference": ref}


def _video_path(job_id, render):
    """The preview file, only if it is a regular, readable, non-symlink file inside its own job folder."""
    d = previews.job_dir(job_id).resolve()
    p = d / render["video_path"]
    if p.is_symlink() or not p.is_file():
        raise PublishRefused("The preview file is missing or is not a regular file.")
    real = p.resolve()
    if d not in real.parents:
        raise PublishRefused("The preview file is outside its job folder.")
    if not os.access(real, os.R_OK):
        raise PublishRefused("The preview file is not readable.")
    return real


def _credits(director, render):
    if director == "realistic_footage":
        credits = []
        for s in render.get("sources") or []:
            if not (str(s.get("page_url") or "").startswith("https://") and s.get("license") and s.get("title")):
                raise PublishRefused("Footage rights are incomplete (a clip has no license or page link). Upload refused.")
            credits.append({k: s.get(k) for k in ("source", "title", "creator", "license", "license_url", "page_url")})
        if not credits:
            raise PublishRefused("Footage rights are incomplete (no clip sources recorded). Upload refused.")
        return credits
    return [{"source": "original_motion_graphic"}]


def _load(job_id, director):
    job = previews.get_job(job_id)
    render = previews._render(job, director)
    sb = json.loads((previews.job_dir(job_id) / "storyboard.json").read_text(encoding="utf-8"))
    return job, render, sb


def _draft(job, director, render, sb, rights=None, binding=None):
    """Metadata exactly as it would be sent to YouTube. Jobs made by the brains pipeline carry packaging.json
    (plan.md 6.7); older jobs fall back to the template metadata."""
    script = sb["narration"]["text"]
    from pipeline.brains import packaging
    pack = packaging.load(previews.job_dir(job["job_id"]))
    language = (pack or {}).get("language") or "en"
    meta = packaging.meta(pack) if pack else metadata_mod.build_metadata(job["topic"], NICHE, script, "en")
    item = {"topic": job["topic"], "niche": NICHE, "script": script, "language": language,
            "metadata": meta, "source_credits": _credits(director, render)}
    final = metadata_mod.for_item(item)
    final["series_key"] = SERIES_KEY
    final["made_for_kids"] = False
    if rights:
        final["narration_rights"] = {**rights, "voice": job["voice"]}
    if binding:
        final["preview_binding"] = binding
    return final, item["source_credits"]


def describe(job_id, director):
    """What the owner is about to publish: title, description, tags, visibility. No secrets."""
    job, render, sb = _load(job_id, director)
    if render.get("status") in ("failed", "regenerating"):
        return None
    try:
        meta, _ = _draft(job, director, render, sb)
    except PublishRefused as e:
        return {"error": str(e)}
    return {"title": meta["title"], "description": meta["description"], "tags": meta["tags"],
            "category_id": meta["category_id"], "made_for_kids": meta["made_for_kids"],
            "visibility": upload._privacy_from_config(), "channel": config.load().get("channel_name"),
            "voice": job["voice"]}


def check_eligible(job_id, director, sha256):
    """Everything that must hold before an intent is minted or an upload reserved. Returns (job, render, sb, path)."""
    job, render, sb = _load(job_id, director)
    status, state = render.get("status"), previews.upload_state(render)
    if state in previews.UPLOAD_ACTIVE:
        raise PublishRefused({"uploaded": "This preview is already uploaded.",
                              "uncertain": "A previous upload of this preview may already be on YouTube. Link the existing video instead of uploading again."
                              }.get(state, "An upload of this preview is in progress."))
    if status not in ELIGIBLE_STATUS:
        raise PublishRefused(f"Preview is {status}; only a ready preview can be approved for upload.")
    if not sha256 or str(sha256).lower() != render["sha256"]:
        raise PublishRefused("The approval does not match this preview (video hash differs).")
    path = _video_path(job_id, render)
    if sb_mod.sha256_file(path) != render["sha256"]:
        raise PublishRefused("The preview file changed after rendering. Regenerate the preview.")
    if sb_mod.storyboard_hash(sb) != job["storyboard_hash"]:
        raise PublishRefused("The storyboard changed after rendering. Regenerate the preview.")
    if sb_mod.sha256_file(path.parent.parent / sb["narration"]["audio_file"]) != job["narration_sha256"]:
        raise PublishRefused("The narration audio changed after rendering. Regenerate the preview.")
    budget.ensure_can_run()
    _credits(director, render)
    return job, render, sb, path


def _set(job_id, director, **changes):
    """Update the render record under the job lock. 'status' and 'approval' go on the render, the rest on upload."""
    with previews.job_lock(job_id):
        job = previews.get_job(job_id)
        r = job["renders"][director]
        for k in ("status", "approval"):
            if k in changes:
                r[k] = changes.pop(k)
        if changes:
            r["upload"] = {**(r.get("upload") or {}), **changes}
        previews._save(job)
        return job


def _reserve(job_id, director, sha256, rights):
    with previews.job_lock(job_id):
        job, render, sb, path = check_eligible(job_id, director, sha256)
        rights = _rights_clean(rights)
        approval_id = uuid.uuid4().hex
        attempts = int((render.get("upload") or {}).get("attempts", 0)) + 1
        render["status"] = "uploading"
        render["approval"] = {"approved_at": previews._now(), "video_sha256": render["sha256"],
                              "storyboard_hash": job["storyboard_hash"], "scope": "upload", "approval_id": approval_id}
        render["upload"] = {"state": "reserved", "approval_id": approval_id, "attempts": attempts,
                            "requested_at": previews._now()}
        previews._save(job)
    runlog.log("preview_upload_reserved", job=job_id, director=director, approval=approval_id[:8])
    return approval_id, rights, path, sb


def _queue_path(path):
    try:
        return path.relative_to(config.ROOT).as_posix()
    except ValueError:
        return str(path)


def approve_and_upload(job_id, director, sha256, rights):
    """Reserve, stage, queue, approve and upload exactly this preview. Raises PublishRefused when not allowed.
    Returns the public upload record. Never retries by itself."""
    if not _UPLOAD_GUARD.acquire(blocking=False):
        raise UploadBusy("Another upload is running. Wait for it to finish, then confirm again.")
    try:
        reconcile(_guard_held=True)
        approval_id, rights, path, sb = _reserve(job_id, director, sha256, rights)
        _IN_FLIGHT.add((job_id, director))
        try:
            return _run(job_id, director, approval_id, rights, path, sb)
        finally:
            _IN_FLIGHT.discard((job_id, director))
    finally:
        _UPLOAD_GUARD.release()


def _run(job_id, director, approval_id, rights, path, sb):
    item_id = None
    try:
        job, render, _ = _load(job_id, director)
        staged = path.parent / f"upload_{approval_id[:12]}.mp4"
        shutil.copyfile(path, staged)
        if sb_mod.sha256_file(staged) != render["sha256"]:
            staged.unlink(missing_ok=True)
            raise PublishRefused("The preview changed while it was being prepared. Nothing was uploaded.")
        binding = {"job_id": job_id, "director": director, "video_sha256": render["sha256"],
                   "storyboard_hash": job["storyboard_hash"], "approval_id": approval_id}
        meta, credits = _draft(job, director, render, sb, rights=rights, binding=binding)
        item = queue.add(job["topic"], NICHE, sb["narration"]["text"], _queue_path(staged), duration=render["duration"],
                         language="en", voice=job["voice"], metadata=meta)
        item_id = item["id"]
        queue.update(item_id, source_credits=credits)
        queue.set_status(item_id, "approved")
        _set(job_id, director, state="uploading", queue_item_id=item_id, started_at=previews._now())
        res = upload.upload_approved(item_id, preview_approval=approval_id)
    except BaseException as exc:  # noqa: BLE001 - settle the state even for KeyboardInterrupt
        return _settle_failure(job_id, director, item_id, exc)
    _set(job_id, director, status="uploaded", state="uploaded", youtube_video_id=res["youtube_video_id"],
         youtube_url=res.get("youtube_url") or res.get("url"), privacy=res.get("privacy"), uploaded_at=previews._now(),
         error=None)
    runlog.log("preview_uploaded", job=job_id, director=director, youtube_video_id=res["youtube_video_id"])
    return public_upload(job_id, director)


def _settle_failure(job_id, director, item_id, exc):
    """Decide from the queue item what really happened, then record it. Never leaves an approved item behind."""
    msg = upload._friendly_error(exc) if not isinstance(exc, PublishRefused) else str(exc)
    item = None
    try:
        item = queue.get(item_id) if item_id else None
    except KeyError:
        pass
    prior = (previews.get_job(job_id)["renders"][director].get("upload") or {}).get("state")
    maybe_sent = item is None and prior == "uploading"  # queue record lost after the upload began: assume it may exist
    if item is not None:
        status = item["status"]
        if status == "uploaded_private":
            _set(job_id, director, status="uploaded", state="uploaded", youtube_video_id=item.get("youtube_video_id"),
                 youtube_url=item.get("youtube_url"), privacy=item.get("privacy"), uploaded_at=item.get("uploaded_at"))
            return public_upload(job_id, director)
        if status == "uploading" or item.get("youtube_video_id"):
            if status != "needs_link_check":
                try:
                    queue.mark_needs_link_check(item_id, "Upload outcome unknown. Link the existing YouTube video id.")
                except ValueError:
                    pass
            maybe_sent = True
        elif status == "needs_link_check":
            maybe_sent = True
        elif status == "approved":
            queue.set_status(item_id, "rejected")  # never leave it approved for some other caller to upload
            queue.update(item_id, upload_note="Preview upload did not start. Item closed; a new approval is needed.")
    if maybe_sent:
        _set(job_id, director, status="upload_uncertain", state="uncertain", error=msg[:300])
        runlog.log("preview_upload_uncertain", job=job_id, director=director, item=item_id)
    else:
        _set(job_id, director, status="preview_ready", approval=None, state="failed", error=msg[:300])
        runlog.log("preview_upload_failed", job=job_id, director=director, error=msg[:160])
    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc
    if isinstance(exc, PublishRefused) and not maybe_sent:
        raise exc
    return public_upload(job_id, director)


def public_upload(job_id, director):
    job = previews.get_job(job_id)
    r = job["renders"][director]
    u = dict(r.get("upload") or {})
    return {"job_id": job_id, "director": director, "status": r.get("status"), "state": u.get("state"),
            "youtube_video_id": u.get("youtube_video_id"), "youtube_url": u.get("youtube_url"),
            "error": u.get("error"), "attempts": u.get("attempts", 0), "privacy": u.get("privacy")}


def reconcile(_guard_held=False):
    """Close anything an interrupted backend left half done. Safe to call often; does nothing while an upload runs."""
    if not _guard_held:
        if not _UPLOAD_GUARD.acquire(blocking=False):
            return 0
    fixed = 0
    try:
        for job in previews.list_jobs():
            for director, r in (job.get("renders") or {}).items():
                u = r.get("upload") or {}
                if u.get("state") not in ("reserved", "uploading") or (job["job_id"], director) in _IN_FLIGHT:
                    continue
                _settle_failure(job["job_id"], director, u.get("queue_item_id"), RuntimeError("Upload interrupted."))
                fixed += 1
        for item in queue.list_items():
            b = (item.get("metadata") or {}).get("preview_binding")
            if b and item["status"] == "approved" and (b["job_id"], b["director"]) not in _IN_FLIGHT:
                queue.set_status(item["id"], "rejected")
                fixed += 1
    finally:
        if not _guard_held:
            _UPLOAD_GUARD.release()
    return fixed
