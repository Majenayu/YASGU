"""Local MCP server for FreeBuff (yasgu-tools). Tools wrap pipeline modules.

Every work step is guarded by the daily 5-hour budget and the kill switch.
Secrets stay in local .env and are never returned or logged.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from pipeline import config

config.load_env()

from pipeline import previews as _previews
from pipeline.budget import ensure_can_run, session, set_kill, status as budget_status
from pipeline.captions import make_captions as _make_captions
from pipeline.produce import render_scenes
from pipeline.queue import add as queue_add, list_items, niche_stats
from pipeline.stock import search_all
from pipeline.upload import sync_all_views as _sync_all_views, upload_approved as _upload_approved
from pipeline.voice import make_voice as _make_voice


def search_stock_video(query: str, per_page: int = 5, sources: list = None):
    """Search realistic stock video clips from multiple free sources (pexels, pixabay, coverr, mixkit,
    local_clips; ai_fallback only when configured). Returns results with source, resolution and duration."""
    with session("search_stock_video"):
        return search_all(query, per_page=per_page, sources=sources)


def make_voice(text: str, voice: str, out_path: str):
    """Make the voice audio (Edge-TTS) from the script text. Voice must be one from config.json voices.
    Saves word timings next to the audio for word captions."""
    with session("make_voice"):
        return _make_voice(text, voice, out_path)


def make_captions(audio_path: str, out_srt: str):
    """Make word-by-word captions (SRT) from the voice audio and its word timings."""
    with session("make_captions"):
        return _make_captions(audio_path, out_srt)


def render_video(
    clips: list,
    audio_path: str,
    srt_path: str,
    out_path: str,
    durations: list = None,
    scene_queries: list = None,
    music_path: str = None,
):
    """Render the 1080x1920 Short with FFmpeg: clips cut to voice timing, captions burned, soft music.
    clips: list of local paths or stock result dicts (one per scene).
    durations: scene seconds (default: voice length split equally).
    scene_queries: search words per scene. A scene that fails the quality check is replaced alone."""
    with session("render_video"):
        return render_scenes(
            clips,
            audio_path,
            srt_path,
            out_path,
            durations=durations,
            scene_queries=scene_queries,
            music_path=music_path,
        )


def queue_for_approval(
    topic: str,
    niche: str,
    script: str,
    video_path: str,
    language: str = None,
    voice: str = None,
    checks: dict = None,
    duration: float = None,
):
    """Put a checked video in the approval queue (status pending_approval). Nothing uploads from here."""
    if checks is not None and checks.get("pass") is False:
        raise ValueError(f"Quality check failed. Fix the video before queue: {checks.get('failed')}")
    with session("queue_for_approval"):
        if not pathlib.Path(video_path).exists():
            raise FileNotFoundError(f"Video file not found: {video_path}")
        return queue_add(
            topic, niche, script, video_path,
            checks=checks, duration=duration, language=language, voice=voice,
        )


def budget():
    """Daily run budget: used seconds/minutes, left seconds/minutes, kill switch state, videos today."""
    return budget_status()


def queue_list():
    """List all queue items with status, niche, topic and views."""
    return list_items()


def upload_approved(item_id: str):
    """Upload ONE approved queue item to YouTube Data API as private. Refuses unapproved items."""
    ensure_can_run()
    return _upload_approved(item_id)


def sync_views():
    """Read view counts of uploaded videos from YouTube and save views per niche."""
    return _sync_all_views()


def kill_switch(on: bool):
    """Turn the kill switch on (True) or off (False). When on, all work and uploads stop."""
    return set_kill(on)


def niche_views():
    """Views per niche, highest first."""
    return niche_stats()


def create_preview_job(story: str = "why-your-brain-loves-procrastination", directors: list = None):
    """Render local 1080x1920 previews of one shared storyboard with the chosen directors
    ('stickman', 'realistic_footage'). Same narration and captions in each. No music. Never queues,
    uploads or publishes. Returns job id, paths and the video sha256 needed to approve a preview."""
    job = _previews.create_job(story, directors or list(_previews.DEFAULT_DIRECTORS))
    return _previews.public(job)


def list_preview_jobs():
    """List preview jobs with per-director status and video sha256."""
    return [_previews.public(j) for j in _previews.list_jobs()]


def approve_preview(job_id: str, director: str, video_sha256: str):
    """Approve one preview. Valid only for the exact video file (sha256) and storyboard. Does not publish."""
    return _previews.public(_previews.approve(job_id, director, video_sha256))

TOOLS = [
    search_stock_video,
    make_voice,
    make_captions,
    render_video,
    queue_for_approval,
    budget,
    queue_list,
    upload_approved,
    sync_views,
    kill_switch,
    niche_views,
    create_preview_job,
    list_preview_jobs,
    approve_preview,
]

try:
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("yasgu-tools")
    for _fn in TOOLS:
        mcp.tool()(_fn)
except ImportError:
    mcp = None

if __name__ == "__main__":
    if mcp is None:
        raise SystemExit("Install mcp: pip install mcp")
    mcp.run()
