"""Read-only: list the channel's most recent uploads (id, title, published time, privacy, upload status).

Used by verify-connection.yml to check whether an interrupted upload created a video. It never uploads or edits.
    python scripts/recent_uploads.py [--limit 10]
"""
import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import upload  # noqa: E402


def recent(yt, limit=10):
    ch = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
    playlist = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = yt.playlistItems().list(part="snippet", playlistId=playlist, maxResults=limit).execute().get("items", [])
    ids = [i["snippet"]["resourceId"]["videoId"] for i in items]
    status = {}
    if ids:
        for v in yt.videos().list(part="status", id=",".join(ids)).execute().get("items", []):
            status[v["id"]] = v.get("status", {})
    return [{"id": i, "title": s["snippet"].get("title"), "published": s["snippet"].get("publishedAt"),
             "privacy": status.get(i, {}).get("privacyStatus"), "upload_status": status.get(i, {}).get("uploadStatus")}
            for i, s in zip(ids, items)]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=10)
    args = ap.parse_args(argv)
    rows = recent(upload._youtube_service(), max(1, min(50, args.limit)))
    print(f"Most recent {len(rows)} upload(s), newest first:")
    for r in rows:
        print(f"- {r['published']}  {r['id']}  {r['privacy']}/{r['upload_status']}  {r['title']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
