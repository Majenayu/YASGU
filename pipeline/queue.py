"""Approval queue + views per niche.

Nothing uploads without status 'approved'. Queue: queue/queue.json. Views: data/views.json.
Item ids are short random strings.

Status 'needs_link_check' means: YouTube may already have the video, but we have no video id
(for example the upload reply timed out). Such an item must NEVER upload again. Link the
existing YouTube video id to it instead (link_existing).
"""
import datetime
import json
import pathlib
import re
import uuid

from pipeline import config, runlog

FILE = config.ROOT / "queue" / "queue.json"
VIEWS_FILE = config.ROOT / "data" / "views.json"
_TEST_MODE = False
_NORMAL_FILE = None
def set_test_mode(on=True):
    """Test queue: a separate file next to the real one (queue/test_queue.json). Test items can never be uploaded."""
    global FILE, _TEST_MODE, _NORMAL_FILE
    on = bool(on)
    if on and not _TEST_MODE:
        _NORMAL_FILE = FILE
        FILE = FILE.with_name("test_queue.json")
    elif not on and _TEST_MODE:
        FILE = _NORMAL_FILE
    _TEST_MODE = on
    return FILE
STATUSES = {
    "pending_approval",
    "needs_preview",
    "approved",
    "rejected",
    "needs_regenerate",
    "needs_link_check",
    "uploading",
    "uploaded_private",
}
ALLOWED_TRANSITIONS = {
    "pending_approval": {"approved", "rejected", "needs_regenerate", "needs_preview"},
    "needs_preview": {"pending_approval", "needs_regenerate", "rejected"},
    "needs_regenerate": {"pending_approval", "rejected"},
    "approved": {"rejected", "needs_regenerate", "needs_link_check", "uploading", "uploaded_private"},
    "uploading": {"approved", "needs_link_check", "uploaded_private"},
    "needs_link_check": {"uploaded_private", "rejected"},
    "rejected": {"pending_approval", "needs_regenerate"},
    "uploaded_private": set(),
}


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _load():
    return json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else []


def _save(items):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")


def add(
    topic,
    niche,
    script,
    video_path,
    checks=None,
    duration=None,
    language=None,
    voice=None,
    video_url=None,
    thumbnail_path=None,
    thumbnail_url=None,
    metadata=None,
):
    niches = config.load().get("niches_test", [])
    if niches and niche not in niches:
        raise ValueError(f"Niche must be one of {niches}")
    item = {
        "id": str(uuid.uuid4())[:8],
        "topic": topic,
        "niche": niche,
        "script": script,
        "video_path": video_path,
        "video_url": video_url,
        "thumbnail_path": thumbnail_path,
        "thumbnail_url": thumbnail_url,
        "metadata": metadata,
        "status": "pending_approval",
        "created": _now(),
        "views": None,
        "checks": checks,
        "duration": duration,
        "language": language,
        "voice": voice,
        "youtube_video_id": None,
        "youtube_url": None,
        "privacy": None,
        "uploaded_at": None,
        "link_source": None,
        "upload_note": None,
        "test": _TEST_MODE,
    }
    items = _load()
    items.append(item)
    _save(items)
    runlog.log("queue_add", id=item["id"], niche=niche, topic=topic)
    return item


def get(item_id):
    for i in _load():
        if i["id"] == item_id:
            return i
    raise KeyError(f"Queue item not found: {item_id}")


def set_status(item_id, status):
    if status not in STATUSES:
        raise ValueError(f"Unknown status: {status}")
    items = _load()
    target = None
    for i in items:
        if i["id"] == item_id:
            target = i
            break
    if target is None:
        raise KeyError(f"Queue item not found: {item_id}")
    current = target["status"]
    if status != current and status not in ALLOWED_TRANSITIONS.get(current, set()):
        raise ValueError(f"Cannot change status from {current} to {status}")
    target["status"] = status
    target["updated"] = _now()
    _save(items)
    runlog.log("queue_status", id=item_id, old=current, new=status)
    return target


def update(item_id, **fields):
    """Set simple fields on a queue item (for example video_url after a release is created)."""
    items = _load()
    target = None
    for i in items:
        if i["id"] == item_id:
            target = i
            break
    if target is None:
        raise KeyError(f"Queue item not found: {item_id}")
    for k, v in fields.items():
        target[k] = v
    target["updated"] = _now()
    _save(items)
    return target


def list_items():
    return _load()


def approved_items():
    return [i for i in _load() if i["status"] == "approved"]


def request_regenerate(item_id):
    return set_status(item_id, "needs_regenerate")


def mark_needs_link_check(item_id, note=""):
    """Mark an item whose upload reply was lost. It is locked until a YouTube id is linked."""
    set_status(item_id, "needs_link_check")
    item = update(item_id, upload_note=note or "Upload reply was lost. Link the existing YouTube video id.")
    runlog.log("queue_needs_link_check", id=item_id)
    return item


def mark_uploading(item_id):
    """Lock an approved item while an upload runs. Another upload of it is refused until it finishes."""
    set_status(item_id, "uploading")
    return update(item_id, upload_note="Upload in progress.", upload_started=_now(), upload_error=None)
def save_video_id(item_id, youtube_video_id):
    """Write the YouTube id the moment YouTube returns it, before the thumbnail or anything else."""
    vid = str(youtube_video_id)
    runlog.log("queue_video_id_saved", id=item_id, youtube_video_id=vid)
    return update(item_id, youtube_video_id=vid, youtube_url="https://www.youtube.com/watch?v=" + vid)
def mark_upload_failed(item_id, error, note=None):
    """Upload failed and YouTube cannot have a finished video (safe to retry). Back to approved with a clear message."""
    set_status(item_id, "approved")
    return update(item_id, upload_reservation=None, upload_error=str(error)[:400],
                  upload_note=note or "Upload failed. Nothing reached YouTube. You can retry.")
def mark_uploaded(item_id, youtube_video_id, privacy="public", source="upload"):
    set_status(item_id, "uploaded_private")
    vid = str(youtube_video_id)
    item = update(
        item_id,
        youtube_video_id=vid,
        youtube_url="https://www.youtube.com/watch?v=" + vid,
        privacy=privacy,
        uploaded_at=_now(),
        link_source=source,
        upload_reservation=None,
    )
    return item


def parse_video_id(value):
    """Accept a YouTube video id (11 chars) or a full watch / shorts / youtu.be link."""
    text = str(value or "").strip()
    if not text:
        return None
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text
    m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/|live/)([A-Za-z0-9_-]{11})", text)
    return m.group(1) if m else None


def link_existing(item_id, youtube_video_id, note=""):
    """Safely link an already uploaded YouTube video to a queue item. Never uploads anything.

    Refuses to overwrite a different existing id. Works for approved / pending / needs_link_check items.
    """
    vid = parse_video_id(youtube_video_id)
    if not vid:
        raise ValueError("YouTube video id or URL is not valid. Use an 11-character id or a full YouTube link.")
    item = get(item_id)
    if item.get("test"):
        raise ValueError("Test items cannot be linked to YouTube.")
    if any(other["id"] != item_id and other.get("youtube_video_id") == vid for other in _load()):
        raise ValueError("This YouTube video is already linked to another queue item.")
    existing = item.get("youtube_video_id")
    if existing and existing != vid:
        raise ValueError(
            f"Item {item_id} is already linked to YouTube video {existing}. Clear it first if that is wrong."
        )
    if existing == vid and item["status"] == "uploaded_private":
        return item
    if item["status"] not in ("approved", "pending_approval", "needs_link_check", "uploading", "rejected"):
        raise ValueError(f"Item {item_id} status is '{item['status']}' and cannot be linked.")
    if item["status"] in ("approved", "pending_approval", "rejected", "uploading"):
        # keep old status reachable for transitions, then move straight to uploaded_private
        items = _load()
        for i in items:
            if i["id"] == item_id:
                i["status"] = "approved"
        _save(items)
    set_status(item_id, "uploaded_private")
    updated = update(
        item_id,
        youtube_video_id=vid,
        youtube_url="https://www.youtube.com/watch?v=" + vid,
        uploaded_at=_now(),
        link_source="manual",
        link_note=note or None,
    )
    runlog.log("queue_link_existing", id=item_id, youtube_video_id=vid)
    return updated


def _load_views():
    if VIEWS_FILE.exists():
        try:
            return json.loads(VIEWS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def record_views(niche, video_id, views):
    """Set the view count of one uploaded video and update the niche total."""
    data = _load_views()
    slot = data.setdefault(niche, {"total_views": 0, "videos": {}})
    views = int(views or 0)
    old = int(slot["videos"].get(video_id, 0))
    slot["videos"][video_id] = views
    slot["total_views"] = int(slot.get("total_views", 0)) + views - old
    slot["updated"] = _now()
    VIEWS_FILE.parent.mkdir(parents=True, exist_ok=True)
    VIEWS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    items = _load()
    changed = False
    for i in items:
        if i.get("youtube_video_id") == video_id:
            i["views"] = views
            changed = True
    if changed:
        _save(items)
    runlog.log("record_views", niche=niche, video_id=video_id, views=views)
    return slot


def niche_stats():
    """Views per niche, highest first."""
    data = _load_views()
    rows = [
        {"niche": niche, "total_views": int(v.get("total_views", 0)), "videos": len(v.get("videos", {}))}
        for niche, v in data.items()
    ]
    rows.sort(key=lambda r: r["total_views"], reverse=True)
    return rows
