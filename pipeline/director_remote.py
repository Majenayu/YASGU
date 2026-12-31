"""Pages-only approval of director previews through GitHub Actions.

Flow (nothing here needs a server):
1. Locally, scripts/director_publish.py writes docs/data/previews.json (hash + metadata, no media) and stores each
   video as a DRAFT GitHub release asset (visible only to people with write access to the repository).
2. The owner reviews the video through GitHub (signed in), then uses the Pages UI to dispatch
   .github/workflows/director-review.yml for ONE director: approve_upload or reject.
3. The workflow (owner only, main only) calls prepare_upload() then pipeline.upload.upload_approved() with the
   same persisted-reservation steps as upload-approved.yml. Only that exact job, director and video sha256 can upload.

Safeguards reused: kill switch and daily budget (pipeline.budget), narration rights (upload._check_series_rights),
approved-only queue gate, reservation commit before upload, duplicate and needs_link_check guards.
"""
import datetime
import json
import os
import pathlib
import re

from pipeline import budget, config, queue, runlog, upload

MANIFEST = config.ROOT / "docs" / "data" / "previews.json"
DIRECTORS = ("stickman", "realistic_footage")
DECISIONS = ("approve_upload", "reject")
NICHE = "facts"
SERIES_KEY = "director_preview"
_JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_VARIANT = re.compile(r"^[a-c]$")
BLOCKING = ("uploading", "uploaded", "uncertain", "rejected")


class RemoteError(ValueError):
    """The request is refused. Nothing was uploaded."""


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def asset_tag(job_id, director, sha):
    return f"preview-{job_id}-{director}-{sha[:12]}"


def load_manifest(path=None):
    p = pathlib.Path(path or MANIFEST)
    if not p.exists():
        return {"schema": 1, "updated": None, "entries": []}
    return json.loads(p.read_text(encoding="utf-8"))


def save_manifest(m, path=None):
    p = pathlib.Path(path or MANIFEST)
    p.parent.mkdir(parents=True, exist_ok=True)
    m["updated"] = _now()
    p.write_text(json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8")


def find_entry(m, job_id, director):
    for e in m["entries"]:
        if e["job_id"] == job_id and e["director"] == director:
            return e
    return None


def validate(job_id, director, decision, sha256, commercial_use=False, evidence=""):
    if not _JOB_ID.fullmatch(str(job_id or "")):
        raise RemoteError("Invalid preview job id.")
    if director not in DIRECTORS:
        raise RemoteError("Unknown director.")
    if decision not in DECISIONS:
        raise RemoteError("Decision must be approve_upload or reject.")
    sha = str(sha256 or "").strip().lower()
    if not _SHA256.fullmatch(sha):
        raise RemoteError("A 64-character video SHA-256 is required.")
    evidence = str(evidence or "").strip()
    if decision == "approve_upload":
        if commercial_use is not True:
            raise RemoteError("Confirm commercial-use rights for the narration and footage before uploading.")
        if not evidence or len(evidence) > 200 or any(ord(c) < 32 for c in evidence):
            raise RemoteError("A short rights evidence reference (1-200 characters, one line) is required.")
    return str(job_id), director, sha, evidence


def publish_entry(manifest, entry):
    """Add or replace one preview in the manifest. A preview already uploading/uploaded/uncertain is never replaced."""
    old = find_entry(manifest, entry["job_id"], entry["director"])
    if old:
        if old["status"] in ("uploading", "uploaded", "uncertain"):
            raise RemoteError(f"{entry['director']} of job {entry['job_id']} is {old['status']}; it cannot be replaced.")
        manifest["entries"].remove(old)
    manifest["entries"].append(entry)
    return manifest


def _bound_items(job_id, director, sha):
    out = []
    for i in queue.list_items():
        b = (i.get("metadata") or {}).get("preview_binding") or {}
        if (b.get("job_id"), b.get("director"), b.get("video_sha256")) == (job_id, director, sha):
            out.append(i)
    return out


def reject(job_id, director, sha256, manifest_path=None):
    job_id, director, sha, _ = validate(job_id, director, "reject", sha256)
    m = load_manifest(manifest_path)
    e = find_entry(m, job_id, director)
    if not e or e["sha256"] != sha:
        raise RemoteError("No preview with that hash is published for this director (stale decision).")
    if e["status"] in ("uploading", "uploaded", "uncertain"):
        raise RemoteError(f"Preview is {e['status']}; it can no longer be rejected.")
    e["status"], e["decided"] = "rejected", _now()
    save_manifest(m, manifest_path)
    runlog.log("director_rejected", job=job_id, director=director)
    return e


def chosen_thumbnail(entry):
    """The variant the judge (or the owner) chose for this preview, or None."""
    t = (entry or {}).get("thumbnails") or {}
    return next((v for v in t.get("variants") or [] if v.get("id") == t.get("chosen") and _VARIANT.fullmatch(str(v.get("id")))), None)


def thumbnail_asset_name(variant_id):
    if not _VARIANT.fullmatch(str(variant_id or "")):
        raise RemoteError("Invalid thumbnail variant.")
    return f"thumb_{variant_id}.jpg"


def choose_thumbnail(job_id, director, sha256, variant, manifest_path=None):
    """Owner's tap on a thumbnail variant (director-thumbnail.yml). Only changes the choice on the current preview."""
    job_id, director, sha, _ = validate(job_id, director, "reject", sha256)
    thumbnail_asset_name(variant)
    m = load_manifest(manifest_path)
    e = find_entry(m, job_id, director)
    if not e or e["sha256"] != sha:
        raise RemoteError("No preview with that hash is published for this director (stale choice).")
    if e["status"] in BLOCKING:
        raise RemoteError(f"Preview is {e['status']}; its thumbnail can no longer change.")
    t = e.get("thumbnails") or {}
    if not any(v.get("id") == variant for v in t.get("variants") or []):
        raise RemoteError("This preview has no such thumbnail variant.")
    t.update(chosen=variant, chosen_by="owner")
    public_manifest_check(m)
    save_manifest(m, manifest_path)
    runlog.log("director_thumbnail_chosen", job=job_id, director=director, variant=variant)
    return e


def prepare_upload(job_id, director, sha256, commercial_use, evidence, asset_file, approval_id, manifest_path=None,
                   thumbnail_file=None):
    """Check everything, create the approved queue item and persist the reservation. Returns (item_id, reservation).
    thumbnail_file: the downloaded chosen thumbnail; used only when its SHA-256 matches the chosen variant (else the
    video uploads without a custom thumbnail, which upload.py already treats as optional).

    The caller commits queue/queue.json and the manifest BEFORE calling finish_upload (same rule as upload-approved.yml).
    """
    job_id, director, sha, evidence = validate(job_id, director, "approve_upload", sha256, commercial_use, evidence)
    m = load_manifest(manifest_path)
    e = find_entry(m, job_id, director)
    if not e or e["sha256"] != sha:
        raise RemoteError("No preview with that hash is published for this director (stale approval).")
    if e["status"] in BLOCKING:
        raise RemoteError({"uploaded": "This preview is already uploaded.",
                           "uploading": "An upload of this preview is in progress.",
                           "uncertain": "A previous upload may already be on YouTube. Link the existing video id instead.",
                           "rejected": "This preview was rejected. Regenerate and publish a new one."}[e["status"]])
    if any(i["status"] != "rejected" or i.get("youtube_video_id") for i in _bound_items(job_id, director, sha)):
        raise RemoteError("This exact preview already has a queue item. No second upload.")
    budget.ensure_can_run()  # kill switch and daily budget
    p = pathlib.Path(asset_file)
    if not p.is_file() or upload._sha256_file(p) != sha:
        raise RemoteError("The downloaded video does not match the approved SHA-256. Nothing was uploaded.")
    credits = e.get("credits") or []
    if director == "realistic_footage" and not (credits and all(
            str(c.get("page_url") or "").startswith("https://") and c.get("license") and c.get("title") for c in credits)):
        raise RemoteError("Footage rights are incomplete (a clip has no license or page link). Upload refused.")
    meta = dict(e["meta"])
    meta.update(series_key=SERIES_KEY, made_for_kids=False,
                narration_rights={"commercial_use": True, "evidence_reference": evidence, "voice": e["voice"]},
                preview_binding={"job_id": job_id, "director": director, "video_sha256": sha,
                                 "storyboard_hash": e.get("storyboard_hash"), "approval_id": approval_id})
    def _rel(path):
        try:
            return pathlib.Path(path).resolve().relative_to(config.ROOT).as_posix()
        except ValueError:
            return str(path)
    rel = _rel(p)
    thumb = None
    v = chosen_thumbnail(e)
    if thumbnail_file and v and pathlib.Path(thumbnail_file).is_file() and upload._sha256_file(thumbnail_file) == v.get("sha256"):
        thumb = _rel(thumbnail_file)
    elif thumbnail_file:
        runlog.log("director_thumbnail_skipped", job=job_id, director=director, reason="hash mismatch or no chosen variant")
    item = queue.add(e["topic"], NICHE, e["script"], rel, duration=e.get("duration"), language="en", voice=e["voice"],
                     video_url=e["asset_url"], metadata=meta, thumbnail_path=thumb)
    queue.update(item["id"], source_credits=credits)
    queue.set_status(item["id"], "approved")
    try:
        upload.reserve_for_workflow(item["id"], approval_id)
    except Exception:
        queue.set_status(item["id"], "rejected")  # never leave an approved item behind
        raise
    e["status"], e["decided"], e["queue_item_id"] = "uploading", _now(), item["id"]
    save_manifest(m, manifest_path)
    runlog.log("director_reserved", job=job_id, director=director, item=item["id"])
    return item["id"], approval_id


def finish_upload(item_id, approval_id, manifest_path=None):
    """Upload the reserved item and record the outcome. Never retries; an unknown outcome stays locked."""
    m = load_manifest(manifest_path)
    e = next((x for x in m["entries"] if x.get("queue_item_id") == item_id), None)
    if e is None:
        raise RemoteError("No reserved preview for this queue item.")
    try:
        res = upload.upload_approved(item_id, reservation=approval_id, preview_approval=approval_id)
        e.update(status="uploaded", youtube_video_id=res["youtube_video_id"], youtube_url=res.get("youtube_url") or res.get("url"),
                 privacy=res.get("privacy"), uploaded_at=_now(), error=None)
        outcome = None
    except BaseException as exc:  # noqa: BLE001
        outcome = exc
        item = queue.get(item_id)
        st = item["status"]
        if st == "uploaded_private":
            e.update(status="uploaded", youtube_video_id=item.get("youtube_video_id"), youtube_url=item.get("youtube_url"))
            outcome = None
        elif st in ("uploading", "needs_link_check") or item.get("youtube_video_id"):
            if st != "needs_link_check":
                queue.mark_needs_link_check(item_id, "Upload outcome unknown. Link the existing YouTube video id.")
            e.update(status="uncertain", error=upload._friendly_error(exc)[:300])
        else:
            if st == "approved":
                queue.set_status(item_id, "rejected")
            e.update(status="awaiting_review", error=upload._friendly_error(exc)[:300])
    save_manifest(m, manifest_path)
    if outcome is not None:
        raise outcome
    return e


def check_regen(job_id, director, sha256, generation, manifest_path=None):
    """Refuse a regenerate that is stale, duplicated or touches an upload in flight. Returns the current entry."""
    job_id, director, sha, _ = validate(job_id, director, "reject", sha256)
    m = load_manifest(manifest_path)
    e = find_entry(m, job_id, director)
    if not e or e["sha256"] != sha:
        raise RemoteError("This preview was already replaced (stale request).")
    try:
        gen = int(generation)
    except (TypeError, ValueError):
        raise RemoteError("Invalid generation.")
    if gen != int(e.get("generation", 1)):
        raise RemoteError("This preview was already regenerated (stale request).")
    if e["status"] in ("uploading", "uploaded", "uncertain"):
        raise RemoteError(f"Preview is {e['status']}; it cannot be regenerated.")
    if any(i["status"] != "rejected" or i.get("youtube_video_id") for i in _bound_items(job_id, director, sha)):
        raise RemoteError("This preview already has a queue item; it cannot be regenerated.")
    budget.ensure_can_run()  # kill switch and daily budget
    return e


def replace_after_regen(old, new, manifest_path=None):
    """Swap in the fresh render: pending again, new generation, so nothing approved earlier can apply to it."""
    m = load_manifest(manifest_path)
    cur = find_entry(m, old["job_id"], old["director"])
    if not cur or cur["sha256"] != old["sha256"] or cur.get("generation", 1) != old.get("generation", 1):
        raise RemoteError("The preview changed while it was regenerating; keeping the current one.")
    new = dict(new, status="awaiting_review", generation=int(old.get("generation", 1)) + 1,
               replaced_sha256=old["sha256"], regenerated=_now())
    new.pop("error", None)
    m["entries"].remove(cur)
    m["entries"].append(new)
    save_manifest(m, manifest_path)
    runlog.log("director_regenerated", job=old["job_id"], director=old["director"], generation=new["generation"])
    return new


def record_notice(job_id, director, run_id, action, message, manifest_path=None):
    """Store why a run was refused on the director's current card, for the Pages screen (the Checks API is not
    available to fine-grained tokens). Plain text only; never raises."""
    try:
        m = load_manifest(manifest_path)
        e = next((x for x in m["entries"] if x.get("job_id") == job_id and x.get("director") == director), None)
        if e is None or director not in DIRECTORS:
            return None
        text = " ".join(str(message or "").split())[:300]
        e["notice"] = {"run_id": str(run_id or ""), "action": str(action), "message": text, "at": _now()}
        public_manifest_check(m)
        save_manifest(m, manifest_path)
        return e["notice"]
    except Exception:  # noqa: BLE001
        return None


def public_manifest_check(m):
    """The manifest is published on Pages: it may hold hashes and metadata only."""
    text = json.dumps(m)
    for bad in ("narration_rights", "preview_binding", "evidence_reference", "refresh_token", "client_secret", '"_file"', '"_thumbs"'):
        if bad in text:
            raise RemoteError(f"Manifest contains {bad}; refusing to publish.")
    return True


def download_asset(tag, dest, repo=None, name="preview.mp4"):
    """Download one asset (preview.mp4 or thumb_<id>.jpg) from a DRAFT release with the workflow token (gh CLI)."""
    import subprocess
    if name != "preview.mp4" and not re.fullmatch(r"thumb_[a-c]\.jpg", name):
        raise RemoteError("Invalid asset name.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", str(tag or "")):
        raise RemoteError("Invalid release tag.")
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    rel = subprocess.run(["gh", "api", f"repos/{repo}/releases", "--paginate", "--jq",
                          f'.[] | select(.tag_name=="{tag}") | .assets[] | select(.name=="{name}") | .id'],
                         capture_output=True, text=True, check=True).stdout.split()
    if len(rel) != 1:
        raise RemoteError("Preview asset not found (or ambiguous) in the draft release.")
    dest = pathlib.Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f:
        subprocess.run(["gh", "api", "-H", "Accept: application/octet-stream", f"repos/{repo}/releases/assets/{rel[0]}"],
                       stdout=f, check=True)
    return dest


def _gh_json(args):
    import subprocess
    return json.loads(subprocess.run(["gh", "api", *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout or "null")


def release_by_tag(tag, repo=None):
    """The (draft) release with this tag name, or None. Drafts only show for a token with write access."""
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    found = [r for page in _gh_json([f"repos/{repo}/releases", "--paginate", "--slurp"]) for r in page if r.get("tag_name") == tag]
    if len(found) > 1:
        raise RemoteError("More than one release has that tag.")
    return found[0] if found else None


def download_bundle(tag, dest_dir, repo=None):
    """Download every asset of the job bundle release (storyboard, narration, captions, job.json) into dest_dir."""
    import subprocess
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    rel = release_by_tag(tag, repo)
    if not rel or not rel.get("assets"):
        raise RemoteError("The job bundle for this preview is missing. Publish it again with scripts/director_publish.py.")
    dest_dir = pathlib.Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for a in rel["assets"]:
        name = pathlib.Path(a["name"]).name
        with open(dest_dir / name, "wb") as f:
            subprocess.run(["gh", "api", "-H", "Accept: application/octet-stream", f"repos/{repo}/releases/assets/{a['id']}"],
                           stdout=f, check=True)
    return dest_dir
