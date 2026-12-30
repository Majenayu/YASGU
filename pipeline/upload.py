"""YouTube Data API upload for approved queue items. Channel: awesomecontents.

Rules:
- Only status 'approved' items upload, and the kill switch must be off.
- Upload is public after Majen approval (config upload.mode; can be 'private' or 'unlisted').
- Chunked upload (1 MB chunks) with retry and progress logs.
- Duplicate guard: an item with a youtube_video_id, or status needs_link_check / uploaded_private,
  NEVER uploads again.
- Timeout recovery: if the upload reply is lost after YouTube may have received the video, the item
  is marked 'needs_link_check'. Majen links the existing YouTube video id instead (link_existing).
- Metadata (title, description, tags, made-for-kids, category) comes from pipeline/metadata.py.
"""
import hashlib
import json
import os
import pathlib
import socket
import time
import urllib.parse

from pipeline import budget, config, metadata as metadata_mod, queue, runlog

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
TOKEN_FILE = config.ROOT / "data" / "youtube_token.json"
CHUNK_SIZE = 1024 * 1024


class UploadUncertain(RuntimeError):
    """The upload reply was lost. YouTube may already have the video. Never upload this item again."""


class UploadIncomplete(UploadUncertain):
    """The resumable upload stopped before its last chunk was sent. The file never finished, but YouTube had already
    created a video record when the session started (seen in run 52714315655: a public record that stays in
    "processing" and never plays). Treated exactly like an uncertain outcome: locked, never retried automatically."""


def incomplete_note(video_id=None):
    where = f"YouTube video {video_id}" if video_id else "a video record on YouTube"
    return (f"The upload stopped before the whole file was sent. YouTube may have created {where} that will never "
            "finish processing. Do not approve again: check YouTube Studio, remove the broken record if there is one, "
            "then link or reset this item.")


INCOMPLETE_NOTE = incomplete_note()


def _client_secret_path(client_secret=None):
    raw = client_secret or config.env("YOUTUBE_CLIENT_SECRET_FILE") or "client_secret.json"
    p = pathlib.Path(raw)
    if not p.is_absolute():
        p = config.ROOT / p
    return p


def _save_token(creds):
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")


def _get_creds(secret=None):
    """Use the saved token (local file or YOUTUBE_TOKEN env secret). Ask for a login only when needed.

    YOUTUBE_TOKEN env: JSON text of a valid authorized-user token (written to data/youtube_token.json).
    YOUTUBE_CLIENT_SECRET env: JSON text of client_secret.json (used when a refresh token must be renewed).
    """
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = None
    env_token = config.env("YOUTUBE_TOKEN").strip()
    if env_token and not TOKEN_FILE.exists():
        try:
            json.loads(env_token)
            TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
            TOKEN_FILE.write_text(env_token, encoding="utf-8")
        except (ValueError, OSError):
            pass  # invalid env token: fall through to normal login path
    if TOKEN_FILE.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
        except Exception:
            creds = None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_token(creds)
            return creds
        except Exception:
            creds = None

    secret_path = pathlib.Path(secret) if secret is not None else _client_secret_path()
    env_secret = config.env("YOUTUBE_CLIENT_SECRET").strip()
    flow = None
    if secret_path.exists():
        flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
    elif env_secret:
        try:
            flow = InstalledAppFlow.from_client_config(json.loads(env_secret), SCOPES)
        except ValueError:
            raise RuntimeError("YOUTUBE_CLIENT_SECRET is not valid JSON.")
    else:
        raise RuntimeError(
            "YouTube client secret file not found and YOUTUBE_CLIENT_SECRET is not set. "
            "Put client_secret.json in the project folder, or set the YOUTUBE_CLIENT_SECRET GitHub secret with a valid YOUTUBE_TOKEN."
        )
    if os.environ.get("CI") or not os.environ.get("DISPLAY") and os.name != "nt":
        raise RuntimeError(
            "No valid YouTube token. Open a browser login locally with scripts/get_youtube_token.py "
            "and set the YOUTUBE_TOKEN GitHub secret."
        )
    creds = flow.run_local_server(port=0)
    _save_token(creds)
    return creds


HTTP_TIMEOUT = 600  # seconds per request: a 1 MB chunk on a slow line must not hit a short write timeout


def _build_http():
    """httplib2 client for the YouTube API with our long timeout.

    YouTube answers every non-final chunk of a resumable upload with "308 Resume Incomplete" and no Location header.
    httplib2 treats 308 as a permanent redirect and raises RedirectMissingLocation on the first chunk, which is exactly
    what googleapiclient.http.build_http() prevents by removing 308 from the redirect codes. Building our own
    httplib2.Http (to set the timeout) skipped that, so we do the same here.
    """
    import httplib2
    http = httplib2.Http(timeout=HTTP_TIMEOUT)
    http.redirect_codes = set(http.redirect_codes) - {308}
    return http


def _youtube_service(client_secret=None):
    from googleapiclient.discovery import build
    secret = _client_secret_path(client_secret)
    creds = _get_creds(secret if client_secret is not None else None)
    try:
        import google_auth_httplib2
        http = google_auth_httplib2.AuthorizedHttp(creds, http=_build_http())
        return build("youtube", "v3", http=http)
    except ImportError:
        return build("youtube", "v3", credentials=creds)
def _sleep(seconds):
    time.sleep(seconds)
def _is_timeout_error(exc):
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionError)):
        return True
    text = f"{type(exc).__name__}: {exc}".lower()
    return any(w in text for w in ("timed out", "timeout", "connection reset", "connection aborted",
                                   "remote end closed", "10054", "broken pipe", "ssl"))
def _is_retryable(exc):
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status is not None:
        return int(status) in (408, 429, 500, 502, 503, 504)
    return _is_timeout_error(exc) or isinstance(exc, OSError)
def _friendly_error(exc):
    """Short plain-English reason for the dashboard. No secrets."""
    text = f"{type(exc).__name__}: {exc}"
    low = text.lower()
    status = getattr(getattr(exc, "resp", None), "status", None)
    if "quotaexceeded" in low or "uploadlimitexceeded" in low:
        return "YouTube daily quota or upload limit reached. Try again after midnight Pacific time."
    if status in (401, 403) or "invalid_grant" in low:
        return "YouTube login expired or not allowed. Run scripts/get_youtube_token.py again."
    if _is_timeout_error(exc):
        return "Network timed out while sending the video."
    return text[:200]
def _find_recent_upload(yt, title, since_epoch):
    """Read-only recovery: look for a video we just sent (same title, published after upload start)."""
    import datetime
    try:
        up = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        for v in yt.playlistItems().list(part="snippet", playlistId=up, maxResults=10).execute().get("items", []):
            sn = v["snippet"]
            pub = datetime.datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00")).timestamp()
            if sn.get("title") == str(title)[:100] and pub >= since_epoch - 120:
                return sn["resourceId"]["videoId"]
    except Exception:
        return None
    return None
def _privacy_from_config():
    mode = str(config.load().get("upload", {}).get("mode", "public")).lower()
    return mode if mode in ("public", "private", "unlisted") else "public"
def upload_video(
    video_path,
    title,
    description,
    tags=None,
    privacy="public",
    made_for_kids=False,
    category_id="22",
    client_secret=None,
    thumbnail_path=None,
    max_retries=8,
    on_video_id=None,
):
    """Upload one video with the official YouTube Data API. Returns the YouTube video id.
    Resumable 1 MB chunks. A failed chunk is retried from the last confirmed byte with backoff
    (the request object keeps its position), so one timeout does not lose the upload.
    on_video_id(video_id) is called the moment YouTube returns the id, before the thumbnail.
    Raises UploadUncertain only when retries are used up AFTER bytes were sent and a read-only
    lookup found no matching video. Raises RuntimeError when nothing reached YouTube.
    """
    from googleapiclient.http import MediaFileUpload
    yt = _youtube_service(client_secret)
    video = pathlib.Path(video_path)
    body = {
        "snippet": {
            "title": str(title)[:100],
            "description": str(description)[:4900],
            "tags": [str(t)[:50] for t in (tags or [])][:30],
            "categoryId": str(category_id),
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": bool(made_for_kids),
        },
    }
    media = MediaFileUpload(str(video), chunksize=CHUNK_SIZE, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    size = video.stat().st_size if video.exists() else 0
    started = time.time()
    resp, retries, sent = None, 0, 0
    runlog.log("upload_start", bytes=size, chunk=CHUNK_SIZE, privacy=privacy)
    while resp is None:
        # Where this request starts. If it fails before the last chunk was sent, the upload cannot have completed.
        pos = int(getattr(req, "resumable_progress", 0) or 0)
        final_chunk = size <= 0 or pos + CHUNK_SIZE >= size
        try:
            status, resp = req.next_chunk()
            retries = 0  # a good chunk resets the retry counter
            if status:
                sent = max(sent, int(getattr(status, "resumable_progress", 0) or 0))
                runlog.log("upload_progress", percent=int(status.progress() * 100), sent_bytes=sent, total_bytes=size)
        except Exception as e:
            retries += 1
            msg = _friendly_error(e)
            retryable = _is_retryable(e)
            runlog.log("upload_retry", attempt=retries, error=msg, sent_bytes=sent, retryable=retryable)
            if retryable and retries <= max_retries:
                _sleep(min(60, 2 ** retries))
                continue
            session = getattr(req, "resumable_uri", "unknown")  # fakes without the attribute stay conservative
            if session not in (None, "unknown") and not final_chunk:
                # Run 52714315655 showed YouTube creates a public video record (uploadStatus "uploaded", never
                # processed) as soon as the session starts. A retry would add a second record, so lock instead.
                partial = _find_recent_upload(yt, title, started)
                runlog.log("upload_incomplete", sent_bytes=max(sent, pos), total_bytes=size, error=msg, partial_video_id=partial)
                err = UploadIncomplete(f"Upload stopped at byte {max(sent, pos)} of {size} ({msg}). " + incomplete_note(partial))
                err.note, err.partial_video_id = incomplete_note(partial), partial
                raise err from e
            maybe_sent = sent > 0 or pos > 0 or _is_timeout_error(e) or (session not in (None, "unknown") and final_chunk)
            found = _find_recent_upload(yt, title, started) if maybe_sent else None
            if found:
                runlog.log("upload_recovered_by_lookup", youtube_video_id=found)
                resp = {"id": found}
                break
            if maybe_sent:
                raise UploadUncertain(
                    f"Upload reply was lost after {retries} tries ({msg}). YouTube may already have the video."
                ) from e
            raise RuntimeError(f"Upload failed: {msg}") from e
    video_id = resp["id"]
    if on_video_id:
        on_video_id(video_id)
    runlog.log("upload_done", youtube_video_id=video_id, privacy=privacy, bytes=size)
    if thumbnail_path and pathlib.Path(thumbnail_path).exists():
        try:
            yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(thumbnail_path))).execute()
            runlog.log("thumbnail_set", youtube_video_id=video_id)
        except Exception as e:  # thumbnail is nice to have, never fail the upload for it
            runlog.log("thumbnail_failed", youtube_video_id=video_id, error=_friendly_error(e))
    return video_id


def upload_private(video_path, title, description, client_secret=None, made_for_kids=False, tags=None, privacy=None):
    """Old name kept for callers and tests. Privacy comes from config upload.mode (public by default)."""
    return upload_video(
        video_path, title, description,
        tags=tags, privacy=privacy or _privacy_from_config(), made_for_kids=made_for_kids,
        client_secret=client_secret,
    )


def _resolve_asset(item, kind):
    """Find a local file (relative to project root) or download it from the release URL."""
    raw = item.get(f"{kind}_path") or ""
    if raw:
        p = pathlib.Path(raw)
        if not p.is_absolute():
            p = config.ROOT / p
        if p.exists() and p.stat().st_size > 0:
            return p
    url = item.get(f"{kind}_url")
    if not url:
        raise FileNotFoundError(f"{kind} file not found locally and no {kind}_url to download: {raw or '(empty)'}")
    import requests

    ext = ".mp4" if kind == "video" else ".jpg"
    out = config.ROOT / "output" / str(item["id"]) / f"{kind}{ext}"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".part")
    last = None
    for _ in range(3):
        try:
            with requests.get(url, timeout=180, stream=True) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1024 * 256):
                        if chunk:
                            f.write(chunk)
            tmp.replace(out)
            runlog.log("asset_downloaded", kind=kind, bytes=out.stat().st_size, item_id=item["id"])
            return out
        except Exception as e:
            last = e
            tmp.unlink(missing_ok=True)
            time.sleep(2)
    raise RuntimeError(f"Could not download {kind} from {url}: {type(last).__name__}: {str(last)[:160]}")


def verify_channel():
    """Check the configured channel before sending anything to YouTube."""
    yt = _youtube_service()
    items = yt.channels().list(part="id,snippet", mine=True).execute().get("items", [])
    expected_id = config.env("YOUTUBE_CHANNEL_ID").strip()
    expected = str(config.load().get("channel_name", "")).strip().casefold()
    def normalize(value):
        return str(value or "").strip().lstrip("@").casefold()
    matching = [i for i in items if (i.get("id") == expected_id if expected_id else
               expected in (normalize(i.get("snippet", {}).get("title")),
                            normalize(i.get("snippet", {}).get("customUrl"))))]
    if len(matching) != 1:
        raise RuntimeError("Signed-in YouTube account does not match the configured channel. Set YOUTUBE_CHANNEL_ID or refresh the channel token.")
    return matching[0]["id"]


def _check_series_rights(item):
    meta = item.get("metadata") or {}
    if not meta.get("series_key"):
        return
    rights = meta.get("narration_rights") or {}
    if (rights.get("commercial_use") is not True
            or not str(rights.get("evidence_reference") or "").strip()
            or rights.get("voice") != item.get("voice")
            or not item.get("voice")):
        raise PermissionError("Field Notes preview only. Verify commercial narration rights for the rendered audio before upload.")


def reserve_for_workflow(item_id, reservation):
    """Persist an approval lock before an irreversible cloud upload."""
    if not reservation:
        raise ValueError("Workflow reservation required.")
    item = queue.get(item_id)
    if item.get("test") or item.get("youtube_video_id") or item["status"] != "approved":
        raise PermissionError("Only approved, non-test, not-yet-uploaded items may be reserved.")
    if not item.get("video_url"):
        raise PermissionError("No published preview asset. Re-render before uploading.")
    _check_series_rights(item)
    budget.ensure_can_run()
    queue.mark_uploading(item_id)
    return queue.update(item_id, upload_reservation=reservation)


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def upload_approved(item_id, title=None, description=None, client_secret=None, reservation=None, preview_approval=None):
    """Upload one APPROVED queue item. Public after approval. Refuses unapproved or already-uploaded items."""
    cfg = config.load()
    if os.environ.get("GITHUB_ACTIONS") == "true" and not reservation:
        raise PermissionError("Cloud uploads require a persisted reservation.")
    item = queue.get(item_id)
    binding = (item.get("metadata") or {}).get("preview_binding")
    if binding:
        rights = (item.get("metadata") or {}).get("narration_rights") or {}
        reference = str(rights.get("evidence_reference") or "").strip()
        if (rights.get("commercial_use") is not True or not reference or len(reference) > 200
                or any(ord(c) < 32 for c in reference) or rights.get("voice") != item.get("voice")
                or not item.get("voice")):
            raise PermissionError("Preview upload requires valid narration-rights evidence.")
        if not preview_approval or preview_approval != binding.get("approval_id"):
            raise PermissionError("This item comes from a director preview. Only a fresh Approve & Upload of that exact preview can upload it.")
    _check_series_rights(item)
    if item.get("test"):
        raise PermissionError(f"Item {item_id} is a test item and can never be uploaded.")
    if item.get("youtube_video_id"):
        raise RuntimeError(
            f"Item {item_id} is already uploaded: {item['youtube_video_id']}. Do not upload again."
        )
    if item["status"] == "needs_link_check":
        raise RuntimeError(
            f"Item {item_id} needs link check: YouTube may already have this video. "
            "Do not upload again. Link the existing YouTube video id instead."
        )
    if item["status"] == "uploaded_private":
        raise RuntimeError(f"Item {item_id} is already uploaded. Do not upload again.")
    owned = bool(reservation and item["status"] == "uploading" and item.get("upload_reservation") == reservation)
    if reservation and not owned:
        raise PermissionError("Workflow reservation not found; no upload attempted.")
    if item["status"] == "uploading" and not owned:
        queue.mark_needs_link_check(item_id, "An earlier upload never reported back. Link the existing YouTube video id.")
        raise RuntimeError(
            f"Item {item_id} is already uploading or was interrupted. Do not upload again. "
            "It now needs link check: link the existing YouTube video id."
        )
    if item["status"] != "approved" and not owned:
        raise PermissionError(f"Item {item_id} status is '{item['status']}'. Only 'approved' items can upload.")
    try:
        budget.ensure_can_run()
        video_path = _resolve_asset(item, "video")
        if binding and _sha256_file(video_path) != binding.get("video_sha256"):
            raise PermissionError("The video file no longer matches the approved preview (sha256 differs). Nothing was uploaded.")
    except Exception as exc:
        if owned:
            queue.mark_upload_failed(item_id, _friendly_error(exc))
        raise
    try:
        thumbnail_path = _resolve_asset(item, "thumbnail")
    except Exception:
        thumbnail_path = None
    meta = metadata_mod.for_item(item)
    title = title or meta["title"]
    description = description or meta["description"]
    privacy = _privacy_from_config()
    made_for_kids = bool(meta.get("made_for_kids", item.get("niche") == "kids"))
    if not owned:
        queue.mark_uploading(item_id)
    runlog.log("upload_locked", id=item_id)
    try:
        video_id = upload_video(
            video_path, title, description,
            tags=meta.get("tags"), privacy=privacy, made_for_kids=made_for_kids,
            category_id=str(meta.get("category_id", "22")), client_secret=client_secret,
            thumbnail_path=str(thumbnail_path) if thumbnail_path else None,
            on_video_id=lambda vid: queue.save_video_id(item_id, vid),
        )
    except UploadUncertain as e:
        queue.mark_needs_link_check(item_id, str(e)[:300])
        runlog.log("upload_needs_link_check", id=item_id)
        raise
    except Exception as e:
        if queue.get(item_id).get("youtube_video_id"):
            queue.mark_needs_link_check(item_id, f"Video id saved but a later step failed: {_friendly_error(e)}")
        else:
            queue.mark_upload_failed(item_id, _friendly_error(e))
        raise
    updated = queue.mark_uploaded(item_id, video_id, privacy=privacy, source="upload")
    runlog.log("upload_approved", id=item_id, youtube_video_id=video_id, privacy=privacy)
    return {
        "ok": True,
        "item_id": item_id,
        "youtube_video_id": video_id,
        "youtube_url": updated.get("youtube_url"),
        "privacy": privacy,
        "url": "https://www.youtube.com/watch?v=" + urllib.parse.quote(str(video_id)),
        "status": updated["status"],
        "thumbnail_set": bool(thumbnail_path),
        "title": title,
    }


def fetch_views(item_id, client_secret=None):
    """Read the view count of one uploaded item from YouTube and save it under its niche."""
    item = queue.get(item_id)
    vid = item.get("youtube_video_id")
    if not vid:
        raise ValueError(f"Item {item_id} has no youtube_video_id")
    yt = _youtube_service(client_secret)
    resp = yt.videos().list(part="statistics", id=vid).execute()
    found = resp.get("items") or []
    if not found:
        raise RuntimeError("Video not found on YouTube")
    views = int(found[0].get("statistics", {}).get("viewCount", 0))
    slot = queue.record_views(item["niche"], vid, views)
    return {"item_id": item_id, "youtube_video_id": vid, "niche": item["niche"], "views": views,
            "niche_total": slot["total_views"]}


def sync_all_views(client_secret=None):
    """Refresh view counts for all uploaded items in one YouTube API call. Saves views per niche."""
    items = [i for i in queue.list_items() if i.get("youtube_video_id")]
    if not items:
        return {"updated": 0, "results": []}
    yt = _youtube_service(client_secret)
    ids = [i["youtube_video_id"] for i in items]
    by_id = {}
    ids = list(dict.fromkeys(ids))
    for start in range(0, len(ids), 50):
        resp = yt.videos().list(part="statistics", id=",".join(ids[start:start+50])).execute()
        by_id.update({x["id"]: int(x.get("statistics", {}).get("viewCount", 0))
                      for x in resp.get("items", [])})
    results = []
    for i in items:
        vid = i["youtube_video_id"]
        if vid in by_id:
            slot = queue.record_views(i["niche"], vid, by_id[vid])
            results.append({"item_id": i["id"], "youtube_video_id": vid, "niche": i["niche"],
                            "views": by_id[vid], "niche_total": slot["total_views"]})
    return {"updated": len(results), "results": results}
