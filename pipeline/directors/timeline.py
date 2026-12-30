"""Narration, caption timeline and shared compose stage.

The narration is synthesized once per job. Word timings come from the voice engine and drive the
captions, the scene boundaries and the animation cues. Both directors then use the same audio file,
the same ASS caption file and the same compose step.
"""
import json
import pathlib
import re

from pipeline import config, render, runlog
from pipeline.directors import stories as stories_mod
from pipeline.directors import storyboard as sb_mod

WORD_RE = re.compile(r"[\w']+", re.UNICODE)
SPEECH_END_TARGET = 19.0   # seconds; leaves about one second of tail inside the 20 second preview
SPEECH_END_RANGE = (17.8, 19.7)
RATE_LIMITS = (-20, 30)
MAX_CUE_WORDS = 3
MAX_CUE_CHARS = 18
BREAK_CHARS = ".,!?;:"


def _norm(word):
    return "".join(WORD_RE.findall(str(word))).casefold()


def default_tts(text, voice, out_path, rate=None):
    from pipeline import voice as voice_mod
    from pipeline.voice import load_words
    voice_mod.make_voice(text, voice, str(out_path), rate=rate)
    return load_words(out_path)


def _fit_rate(first_end, target):
    pct = round((first_end / target - 1.0) * 100)
    return max(RATE_LIMITS[0], min(RATE_LIMITS[1], pct))


def synthesize_narration(text, voice, out_path, target=SPEECH_END_TARGET, tts=default_tts):
    """Synthesize once, then once more at a corrected rate so speech ends near `target` seconds."""
    words = tts(text, voice, out_path, None)
    rate_text = "+0%"
    end = words[-1]["end"]
    pct = _fit_rate(end, target)
    if abs(pct) >= 2:
        rate_text = f"{pct:+d}%"
        words = tts(text, voice, out_path, rate_text)
        end = words[-1]["end"]
    if not SPEECH_END_RANGE[0] <= end <= SPEECH_END_RANGE[1]:
        raise RuntimeError(f"Narration ends at {end:.2f}s, outside {SPEECH_END_RANGE}. Adjust the script.")
    return words, rate_text


def align_segments(segments, words):
    """Assign the voice engine's word timings to story segments by word count."""
    tokens = [seg["text"].split() for seg in segments]
    expected = sum(len(t) for t in tokens)
    if expected != len(words):
        raise RuntimeError(f"Voice returned {len(words)} words but the script has {expected}.")
    out, i = [], 0
    for seg, toks in zip(segments, tokens):
        part = words[i:i + len(toks)]
        for tok, w in zip(toks, part):
            if _norm(tok) != _norm(w["word"]):
                raise RuntimeError(f"Word mismatch: script {tok!r} vs voice {w['word']!r}.")
        out.append({"id": seg["id"], "text": seg["text"], "word_start": i, "word_count": len(toks),
                    "start": part[0]["start"], "end": part[-1]["end"]})
        i += len(toks)
    return out


def caption_cues(display_words, timings, max_words=MAX_CUE_WORDS, max_chars=MAX_CUE_CHARS):
    """Group words (display text with punctuation, voice timings) into short timed cues."""
    cues, cur = [], []

    def flush():
        if cur:
            cues.append({"start": cur[0][1]["start"], "end": cur[-1][1]["end"],
                         "text": " ".join(d for d, _ in cur)})
            cur.clear()

    for disp, w in zip(display_words, timings):
        if cur and (len(cur) >= max_words or sum(len(d) + 1 for d, _ in cur) + len(disp) > max_chars):
            flush()
        cur.append((disp, w))
        if disp[-1] in BREAK_CHARS:
            flush()
    flush()
    for i, cue in enumerate(cues):
        nxt = cues[i + 1]["start"] if i + 1 < len(cues) else None
        if nxt is not None and cue["end"] > nxt - 0.03:
            cue["end"] = max(cue["start"] + 0.08, nxt - 0.03)
        cue["start"], cue["end"] = round(cue["start"], 3), round(cue["end"], 3)
    return cues


def resolve_cues(plan_cues, seg_timing, words):
    """Turn word-anchored cues into seconds."""
    first = seg_timing["word_start"]
    toks = [_norm(w["word"]) for w in words[first:first + seg_timing["word_count"]]]
    out = []
    for cue in plan_cues:
        target = _norm(cue["on"])
        if target not in toks:
            raise RuntimeError(f"Cue {cue['id']!r} is anchored to {cue['on']!r}, which is not in the segment.")
        w = words[first + toks.index(target)]
        out.append({"id": cue["id"], "on": cue["on"], "t": round(w["start"], 3)})
    return out


def build_storyboard(story, job_dir, job_id, duration=20.0, tts=default_tts, audio_name="narration.mp3"):
    """Create the shared, versioned storyboard (and narration audio) for a story."""
    job_dir = pathlib.Path(job_dir)
    job_dir.mkdir(parents=True, exist_ok=True)
    text = " ".join(seg["text"] for seg in story["segments"])
    audio = job_dir / audio_name
    words, rate = synthesize_narration(text, story["voice"], audio, tts=tts)
    words = [{"word": w["word"], "start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3)} for w in words]
    segs = align_segments(story["segments"], words)
    display = text.split()
    captions = caption_cues(display, words)
    scenes = []
    for i, (seg, timing) in enumerate(zip(story["segments"], segs)):
        start = 0.0 if i == 0 else round((segs[i - 1]["end"] + timing["start"]) / 2, 3)
        end = round(duration, 3) if i == len(segs) - 1 else round((timing["end"] + segs[i + 1]["start"]) / 2, 3)
        stick = dict(seg["stickman"])
        stick["cues"] = resolve_cues(seg["stickman"]["cues"], timing, words)
        scenes.append({"id": seg["id"], "start": start, "end": end, "narration": seg["text"],
                       "stickman": stick, "footage": dict(seg["footage"])})
    sb = {
        "version": sb_mod.STORYBOARD_VERSION,
        "job_id": job_id,
        "topic": story["topic"],
        "canvas": dict(sb_mod.CANVAS),
        "duration": duration,
        "narration": {"text": text, "voice": story["voice"], "rate": rate, "audio_file": audio.name,
                      "audio_sha256": sb_mod.sha256_file(audio), "words": words, "segments": segs},
        "captions": captions,
        "characters": stories_mod.CHARACTERS,
        "scenes": scenes,
        "music": None,
    }
    sb_mod.validate(sb)
    sb["storyboard_hash"] = sb_mod.storyboard_hash(sb)
    runlog.log("storyboard_built", job=job_id, hash=sb["storyboard_hash"][:12], rate=rate, cues=len(captions))
    return sb


# ---------- captions file and compose ----------

def _ass_time(sec):
    cs = int(round(max(0.0, sec) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def write_caption_files(sb, folder):
    """Write captions.ass (burned in) and captions.srt (reference) from the storyboard cues."""
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    w, h = sb["canvas"]["width"], sb["canvas"]["height"]
    head = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        "Style: Cap,Arial,92,&H00FFFFFF,&H00FFFFFF,&H00201010,&H80000000,-1,0,0,0,100,100,0,0,1,8,3,2,60,60,330,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    ass = head + "".join(
        f"Dialogue: 0,{_ass_time(c['start'])},{_ass_time(c['end'])},Cap,,0,0,0,,{c['text'].replace(chr(10), ' ')}\n"
        for c in sb["captions"])
    (folder / "captions.ass").write_text(ass, encoding="utf-8")

    def srt_time(sec):
        ms = int(round(sec * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    srt = "\n".join(f"{i}\n{srt_time(c['start'])} --> {srt_time(c['end'])}\n{c['text']}\n"
                    for i, c in enumerate(sb["captions"], 1))
    (folder / "captions.srt").write_text(srt, encoding="utf-8")
    return folder / "captions.ass"


def _filter_path(path):
    p = str(pathlib.Path(path).resolve()).replace("\\", "/")
    return p.replace(":", r"\:").replace("'", r"\'")


def compose(silent_video, audio_path, ass_path, out_path, duration):
    """Mux narration (no music), burn the shared caption file, and encode 1080x1920 H.264/AAC."""
    out = pathlib.Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fonts = _filter_path("C:/Windows/Fonts") if pathlib.Path("C:/Windows/Fonts").exists() else None
    sub = f"subtitles='{_filter_path(ass_path)}'" + (f":fontsdir='{fonts}'" if fonts else "")
    render._run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
                 "-i", str(silent_video), "-i", str(audio_path),
                 "-filter_complex", f"[0:v]{sub},format=yuv420p[v];[1:a]apad,atrim=0:{duration},aresample=48000[a]",
                 "-map", "[v]", "-map", "[a]", "-t", f"{duration}",
                 "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-r", "30",
                 "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)], timeout=900)
    return out


def save_storyboard(sb, path):
    pathlib.Path(path).write_text(json.dumps(sb, indent=2, ensure_ascii=False), encoding="utf-8")
    return path
