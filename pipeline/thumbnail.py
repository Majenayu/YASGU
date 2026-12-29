"""Thumbnail: 1080x1920 frame grab + bold topic text + small channel watermark."""
import pathlib
import subprocess

from pipeline import config, runlog


def _bold_font_file(text=""):
    import os

    env = os.environ.get("YASGU_FONT")
    hindi = any("\u0900" <= ch <= "\u097f" for ch in text)
    candidates = (["/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
                   "C:/Windows/Fonts/NirmalaB.ttf"] if hindi else [])
    candidates += [env] if env else []
    candidates += [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for c in candidates:
        if c and pathlib.Path(c).exists():
            return c
    return None


def _grab_frame(video_path, at, width, height):
    """Grab one frame from the video as PNG bytes."""
    cmd = [
        config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, float(at)):.2f}", "-i", str(video_path),
        "-frames:v", "1",
        "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}",
        "-f", "image2pipe", "-vcodec", "png", "-",
    ]
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError("Thumbnail frame grab failed: " + p.stderr.decode("utf-8", "replace")[-200:])
    return p.stdout


def _wrap(draw, text, font, max_width):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font) <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def make_thumbnail(video_path, out_path, text, watermark="awesomecontents", at=None, width=1080, height=1920):
    """Build a 1080x1920 thumbnail JPG: frame grab + big bold text + small watermark."""
    import io

    from PIL import Image, ImageDraw, ImageFont

    video_path = pathlib.Path(video_path)
    if not video_path.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    from pipeline import render

    try:
        dur = float(render.duration(video_path) or 0)
    except Exception:
        dur = 0.0
    if at is None:
        at = min(1.5, max(0.0, dur * 0.2))
    at = max(0.0, min(float(at), max(0.0, dur - 0.15)))
    frame = Image.open(io.BytesIO(_grab_frame(video_path, at, width, height))).convert("RGB")
    if frame.size != (width, height):
        frame = frame.resize((width, height))

    # Dark gradient behind the text so bold text stays readable on any frame.
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    band_top, band_bottom = int(height * 0.50), int(height * 0.82)
    for y in range(band_top, band_bottom):
        t = (y - band_top) / max(1, band_bottom - band_top)
        alpha = int(170 * (1 - abs(2 * t - 1)))
        od.line([(0, y), (width, y)], fill=(0, 0, 0, max(0, alpha)))
    frame = Image.alpha_composite(frame.convert("RGBA"), overlay).convert("RGB")

    draw = ImageDraw.Draw(frame)
    txt = (text or "").strip().upper()
    bold = _bold_font_file(txt)
    max_w = width - 2 * 70
    size = 132
    font = None
    lines = []
    while size >= 56:
        try:
            font = ImageFont.truetype(bold, size) if bold else ImageFont.load_default()
        except Exception:
            font = ImageFont.load_default()
        lines = _wrap(draw, txt, font, max_w)
        if len(lines) <= 3 and all(draw.textlength(ln, font=font) <= max_w for ln in lines):
            break
        size -= 8

    line_h = int(size * 1.18)
    total_h = line_h * len(lines)
    y = int((band_top + band_bottom) / 2 - total_h / 2)
    for ln in lines:
        w = draw.textlength(ln, font=font)
        x = (width - w) / 2
        draw.text((x, y), ln, font=font, fill=(255, 255, 255), stroke_width=8, stroke_fill=(0, 0, 0))
        y += line_h

    # Small watermark, top right (same place as the burned video watermark).
    wm = (watermark or "").strip()
    if wm:
        try:
            wm_font = _bold_font_file(wm)
            wfont = ImageFont.truetype(wm_font, 34) if wm_font else ImageFont.load_default()
        except Exception:
            wfont = ImageFont.load_default()
        tw = draw.textlength(wm, font=wfont)
        x, y2 = width - tw - 40, 40
        draw.rectangle([x - 14, y2 - 10, x + tw + 14, y2 + 44], fill=(0, 0, 0))
        draw.text((x, y2), wm, font=wfont, fill=(255, 255, 255))

    out = pathlib.Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.save(out, "JPEG", quality=90)
    runlog.log("make_thumbnail", out=str(out), text=txt[:60], width=width, height=height)
    return {"thumbnail_path": str(out), "width": width, "height": height, "text": txt}
