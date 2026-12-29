"""FFmpeg render: real clips cut to voice timing, word captions burned, soft music, 1080x1920."""
import json
import os
import pathlib
import re
import subprocess

from pipeline import config, runlog

DEFAULT_STYLE = {
    "font": "Arial",
    "font_size": 84,
    "margin_v": 420,
    "outline": 5,
    "primary_colour": "&H00FFFFFF",
    "outline_colour": "&H00000000",
}


def _run(cmd, cwd=None, timeout=1800):
    p = subprocess.run(
        cmd,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if p.returncode != 0:
        tail = p.stderr.decode("utf-8", "replace").strip().splitlines()[-8:]
        raise RuntimeError("ffmpeg failed: " + " | ".join(tail))
    return p


def probe(path):
    p = _run(
        [config.ffprobe_bin(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        timeout=60,
    )
    return json.loads(p.stdout.decode("utf-8", "replace"))


def duration(path):
    return float(probe(path).get("format", {}).get("duration") or 0)


def has_audio(path):
    return any(s.get("codec_type") == "audio" for s in probe(path).get("streams", []))


def _font_file():
    """Find a bold font file for the watermark text. YASGU_FONT env wins."""
    env = os.environ.get("YASGU_FONT")
    candidates = [env] if env else []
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


def _filter_path(path):
    """Escape a font path for a FFmpeg filter option."""
    p = str(path).replace("\\", "/")
    return p.replace(":", "\\:")


def _escape_drawtext(text):
    return re.sub(r"[\r\n]", " ", str(text)).replace("\\", "").replace("'", "").replace(":", "").replace("%", "")


def watermark_filter(text, width=1080):
    """Small corner watermark text (top right). It stays away from the bottom captions."""
    txt = _escape_drawtext(text or "").strip()
    if not txt:
        return ""
    size = max(18, int(width * 0.032))
    opts = [
        "fontcolor=white@0.80",
        f"fontsize={size}",
        "box=1",
        "boxcolor=black@0.35",
        "boxborderw=10",
        f"x=w-tw-{int(width * 0.03)}",
        f"y={int(width * 0.04)}",
    ]
    font = _font_file()
    if font:
        opts.insert(0, f"fontfile='{_filter_path(font)}'")
    return "drawtext=text='" + txt + "':" + ":".join(opts)


def _parse_srt_time(t):
    hms, ms = t.strip().split(",")
    h, m, s = [int(x) for x in hms.split(":")]
    return h * 3600 + m * 60 + s + int(ms) / 1000.0


def _ass_time(sec):
    cs = int(round(max(0.0, sec) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def srt_to_ass(srt_path, ass_path, width=1080, height=1920, style=None):
    """Convert SRT to ASS with fixed 1080x1920 play size so caption size is stable."""
    st = {**DEFAULT_STYLE, **(style or {})}
    lines = pathlib.Path(srt_path).read_text(encoding="utf-8").splitlines()
    if not (style or {}).get("font") and any("\u0900" <= c <= "\u097f" for line in lines for c in line):
        st["font"] = "Nirmala UI" if os.name == "nt" else "Noto Sans Devanagari"
        st["font_size"] = 78
    events = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if "-->" in line:
            start, end = [x.strip() for x in line.split("-->", 1)]
            i += 1
            text_lines = []
            while i < len(lines) and lines[i].strip():
                text_lines.append(lines[i].strip())
                i += 1
            text = "\\N".join(text_lines).replace("{", "(").replace("}", ")")
            events.append((_ass_time(_parse_srt_time(start)), _ass_time(_parse_srt_time(end)), text))
        else:
            i += 1
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: Default,{st['font']},{st['font_size']},{st['primary_colour']},&H00FFFFFF,{st['outline_colour']},"
        f"&H80000000,-1,0,0,0,100,100,0,0,1,{st['outline']},0,2,80,80,{st['margin_v']},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    body = "".join(f"Dialogue: 0,{s},{e},Default,,0,0,0,,{t}\n" for s, e, t in events)
    out = pathlib.Path(ass_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(header + body, encoding="utf-8")
    return str(out)


def render(
    clips,
    audio,
    srt,
    out,
    music=None,
    durations=None,
    width=1080,
    height=1920,
    fps=30,
    music_volume=0.12,
    min_seconds=45,
    max_seconds=55,
    enforce_duration=False,
    crf=20,
    watermark_text=None,
):
    """Cut each clip to its scene duration, concat, burn captions + corner watermark, mix soft music, normalize loudness."""
    out = pathlib.Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    clips = [str(pathlib.Path(c).resolve()) for c in clips]
    if not clips:
        raise ValueError("No clips given.")
    audio = str(pathlib.Path(audio).resolve())
    voice_dur = duration(audio)
    n = len(clips)
    if durations is None:
        durations = [voice_dur / n] * n
    if len(durations) != n:
        raise ValueError("durations length must match clips length")
    durations = [max(0.2, float(d)) for d in durations]
    total_render = min(sum(durations), voice_dur)

    # Work inside the output folder so the ASS file can be referenced by a simple relative name.
    ass_name = "_captions.ass"
    srt_to_ass(srt, out.parent / ass_name, width=width, height=height)

    ffmpeg = config.ffmpeg_bin()
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-filter_complex_threads", "2"]
    for ci, c in enumerate(clips):
        # A real clip a little shorter than its scene is looped (at most about 2 times), never frozen or zoomed.
        try:
            short = duration(c) < float(durations[ci]) - 0.05
        except Exception:
            short = False
        cmd += (["-stream_loop", "-1"] if short else []) + ["-threads", "2", "-i", c]
    cmd += ["-i", audio]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(pathlib.Path(music).resolve())]

    parts = []
    for i, d in enumerate(durations):
        parts.append(
            f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
            f"fps={fps},setsar=1,trim=start=0:duration={d:.3f},setpts=PTS-STARTPTS[v{i}]"
        )
    parts.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[vcat]")
    wm = watermark_filter(watermark_text, width=width) if watermark_text else ""
    parts.append(f"[vcat]ass={ass_name}" + (f",{wm}" if wm else "") + "[vout]")
    parts.append(f"[{n}:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[voice]")
    if music:
        fade_start = max(0.0, total_render - 2.0)
        parts.append(
            f"[{n + 1}:a]volume={music_volume},atrim=start=0:duration={total_render:.3f},"
            f"afade=t=out:st={fade_start:.3f}:d=2[bg]"
        )
        parts.append("[voice][bg]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.97[aout]")
    else:
        parts.append("[voice]anull[aout]")

    cmd += [
        "-filter_complex",
        ";".join(parts),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-t",
        f"{total_render:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-movflags",
        "+faststart",
        str(out),
    ]
    _run(cmd, cwd=str(out.parent))
    out_dur = duration(out)
    if enforce_duration and not (min_seconds <= out_dur <= max_seconds):
        raise RuntimeError(f"Rendered duration {out_dur:.1f}s is outside {min_seconds}-{max_seconds}s.")
    runlog.log("render_video", out=str(out), clips=n, duration=round(out_dur, 2))
    return {"video_path": str(out), "duration": round(out_dur, 2), "scenes": n}
