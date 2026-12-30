"""Stickman director: original Node Canvas animation driven by the shared storyboard.

Principles taken from stickman-video-director (skeletal rig, eased keyframed poses, timeline-driven
scenes, frames piped to ffmpeg). The code, characters and scenes here are original.
"""
import json
import pathlib
import shutil
import subprocess

from pipeline import config
from pipeline.directors import timeline

NAME = "stickman"
NODE_DIR = config.ROOT / "directors" / "stickman"


class StickmanUnavailable(RuntimeError):
    pass


def node_bin():
    exe = shutil.which("node")
    if not exe:
        raise StickmanUnavailable("Node.js is not on PATH.")
    return exe


def check_ready():
    node_bin()
    if not (NODE_DIR / "node_modules" / "@napi-rs" / "canvas").exists():
        raise StickmanUnavailable(f"Run 'npm install' in {NODE_DIR} (project-local dependency).")


def render(sb, job_dir, out_path):
    """Render the animation, then compose narration and the shared captions. Returns a render record."""
    check_ready()
    job_dir = pathlib.Path(job_dir)
    work = job_dir / "stickman"
    work.mkdir(parents=True, exist_ok=True)
    board = work / "storyboard.json"
    timeline.save_storyboard(sb, board)
    silent = work / "silent.mp4"
    proc = subprocess.run([node_bin(), str(NODE_DIR / "render.js"), str(board), str(silent), config.ffmpeg_bin()],
                          capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0 or not silent.exists():
        raise RuntimeError(f"Stickman render failed: {(proc.stderr or proc.stdout)[-600:]}")
    ass = timeline.write_caption_files(sb, job_dir)
    timeline.compose(silent, job_dir / sb["narration"]["audio_file"], ass, out_path, sb["duration"])
    return {"director": NAME, "video_path": str(out_path), "sources": [], "notes": "Original animation; no third-party footage."}


render_job = render
