"""Inventory only public uploads. Never export private playlists or analytics."""
import json
from pipeline.upload import _youtube_service, verify_channel


def inventory(yt, channel):
    info = yt.channels().list(part="contentDetails,statistics", id=channel).execute()["items"][0]
    playlist = info["contentDetails"]["relatedPlaylists"]["uploads"]
    page = None
    rows = {}
    while True:
        result = yt.playlistItems().list(part="contentDetails", playlistId=playlist,
                                         maxResults=50, pageToken=page).execute()
        ids = [i["contentDetails"]["videoId"] for i in result["items"]]
        if ids:
            videos = yt.videos().list(part="snippet,statistics,status,contentDetails", id=",".join(ids)).execute()
            for v in videos["items"]:
                if v["status"]["privacyStatus"] != "public" or v["snippet"]["channelId"] != channel:
                    continue
                s = v["statistics"]
                rows[v["id"]] = [v["snippet"]["title"], v["snippet"]["publishedAt"][:10],
                                 v["contentDetails"]["duration"], int(s.get("viewCount",0)),
                                 int(s.get("likeCount",0)), int(s.get("commentCount",0))]
        page = result.get("nextPageToken")
        if not page:
            return rows


if __name__ == "__main__":
    print("PUBLIC_REPORT=" + json.dumps(inventory(_youtube_service(), verify_channel())))
