"""Quality checks before queue: clip check (resolution, vertical, watermark flag, sharpness, length)
and final video check (size, duration, audio, loudness, caption sync, hook in first 2 seconds).
"""
import io
import pathlib
import re
import subprocess

from pipeline import config, render, runlog

MIN_HEIGHT = 720
MIN_SHARPNESS = 10.0  # Laplacian variance heuristic on a frame scaled to 480px wide
LOUDNESS_MIN = -35.0
LOUDNESS_MAX = -8.0


def _sharpness(path, at=1.0):
    ffmpeg = config.ffmpeg_bin()
    p = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", str(at), "-i", str(path),
            "-frames:v", "1", "-vf", "scale=480:-1", "-f", "image2pipe", "-vcodec", "png", "-",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=60,
    )
    if p.returncode != 0 or not p.stdout:
        return None
    from PIL import Image
    import numpy as np

    g = np.asarray(Image.open(io.BytesIO(p.stdout)).convert("L"), dtype="float32")
    if g.shape[0] < 3 or g.shape[1] < 3:
        return None
    lap = 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def check_clip(path, need_duration=2.0, meta=None):
    """Check one scene clip. meta can carry 'watermarked' from the stock source."""
    meta = meta or {}
    checks = {}
    failed = []
    info = {"path": str(path), "width": None, "height": None, "duration": None, "sharpness": None}

    p = pathlib.Path(path)
    if not p.exists():
        return {**info, "pass": False, "checks": {"readable": False}, "failed": ["readable"]}

    try:
        data = render.probe(p)
        vstream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    except Exception:
        vstream = None
    if not vstream:
        return {**info, "pass": False, "checks": {"readable": False}, "failed": ["readable"]}

    w, h = int(vstream.get("width") or 0), int(vstream.get("height") or 0)
    dur = float(data.get("format", {}).get("duration") or 0)
    sharp = _sharpness(p)
    info.update(width=w, height=h, duration=round(dur, 2), sharpness=round(sharp, 1) if sharp is not None else None)

    checks["vertical"] = h > w or (meta.get("source") == "wikimedia" and bool(meta.get("safe_crop")) and h >= 1280)
    checks["resolution"] = min(w, h) >= MIN_HEIGHT
    # A clip down to half the scene length passes: the renderer loops it once (real footage, no freeze).
    checks["duration"] = dur >= float(need_duration) * 0.5 - 0.05
    checks["no_watermark"] = not bool(meta.get("watermarked"))
    checks["no_blur"] = sharp is None or sharp >= MIN_SHARPNESS
    failed = [k for k, ok in checks.items() if not ok]
    return {**info, "pass": not failed, "checks": checks, "failed": failed}


def _srt_times(srt_path):
    text = pathlib.Path(srt_path).read_text(encoding="utf-8")
    times = re.findall(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", text)
    out = []
    for g in times:
        h, m, s, ms, h2, m2, s2, ms2 = g
        out.append((int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0,
                    int(h2) * 3600 + int(m2) * 60 + int(s2) + int(ms2) / 1000.0))
    return out


def _mean_volume(path):
    ffmpeg = config.ffmpeg_bin()
    p = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=300,
    )
    text = p.stderr.decode("utf-8", "replace")
    m = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", text)
    return float(m.group(1)) if m else None


def check_video(video_path, srt_path=None, min_seconds=None, max_seconds=None):
    """Check the final video before queue. Returns pass, failed list and all check values."""
    cfg = config.load()
    vcfg = cfg.get("video", {})
    want_w, want_h = int(vcfg.get("width", 1080)), int(vcfg.get("height", 1920))
    hook_seconds = float(vcfg.get("hook_seconds", 2))
    min_seconds = float(vcfg.get("min_seconds", 45)) if min_seconds is None else float(min_seconds)
    max_seconds = float(vcfg.get("max_seconds", 55)) if max_seconds is None else float(max_seconds)

    checks = {}
    info = {"video_path": str(video_path), "width": None, "height": None, "duration": None,
            "has_audio": False, "mean_volume_db": None, "first_caption_start": None, "last_caption_end": None}

    p = pathlib.Path(video_path)
    if not p.exists() or p.stat().st_size == 0:
        return {**info, "pass": False, "checks": {"file": False}, "failed": ["file"]}

    data = render.probe(p)
    vstream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    astream = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    dur = float(data.get("format", {}).get("duration") or 0)
    w = int(vstream.get("width") or 0) if vstream else 0
    h = int(vstream.get("height") or 0) if vstream else 0
    vol = _mean_volume(p) if astream else None
    info.update(width=w, height=h, duration=round(dur, 2), has_audio=bool(astream),
                mean_volume_db=round(vol, 1) if vol is not None else None)

    checks["size"] = (w == want_w and h == want_h)
    checks["duration"] = min_seconds <= dur <= max_seconds
    checks["audio"] = bool(astream)
    checks["audio_clear"] = vol is not None and LOUDNESS_MIN <= vol <= LOUDNESS_MAX

    if srt_path:
        times = _srt_times(srt_path)
        if times:
            first, last = times[0][0], times[-1][1]
            info.update(first_caption_start=round(first, 2), last_caption_end=round(last, 2))
            checks["captions_present"] = True
            checks["hook_in_2s"] = first <= hook_seconds
            checks["caption_sync"] = (dur - 2.5) <= last <= (dur + 0.5)
        else:
            checks["captions_present"] = False
    else:
        checks["captions_present"] = False

    failed = [k for k, ok in checks.items() if not ok]
    result = {**info, "pass": not failed, "checks": checks, "failed": failed}
    runlog.log("quality_check", video=str(video_path), passed=result["pass"], failed=failed,
               duration=info["duration"], mean_volume_db=info["mean_volume_db"])
    return result
