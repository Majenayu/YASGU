"""Word-by-word captions (SRT).

Uses word timings from make_voice (.words.json). Falls back to local faster-whisper when installed.
"""
import pathlib

from pipeline import runlog
from pipeline.voice import load_words

MAX_WORDS_PER_CUE = 3
MAX_CHARS_PER_CUE = 18
_BREAK_CHARS = ".,!?;:।"


def _fmt(sec):
    ms = int(round(max(0.0, sec) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _cues_from_words(words, max_words=MAX_WORDS_PER_CUE, max_chars=MAX_CHARS_PER_CUE):
    """Group word timings into short caption cues (1-3 words per cue)."""
    cues = []
    cur = []

    def flush():
        if cur:
            cues.append({"start": cur[0]["start"], "end": cur[-1]["end"], "words": [w["word"] for w in cur]})
            cur.clear()

    for w in words:
        word = str(w.get("word", "")).strip()
        if not word:
            continue
        start = float(w.get("start", 0.0))
        end = float(w.get("end", start + 0.2))
        if cur and (len(cur) >= max_words or sum(len(x["word"]) + 1 for x in cur) + len(word) > max_chars):
            flush()
        cur.append({"word": word, "start": start, "end": max(end, start + 0.05)})
        if word[-1] in _BREAK_CHARS:
            flush()
    flush()

    for i, c in enumerate(cues):
        if i + 1 < len(cues):
            nxt = cues[i + 1]["start"]
            if c["end"] > nxt - 0.02:
                c["end"] = max(c["start"] + 0.05, nxt - 0.02)
        if c["end"] <= c["start"]:
            c["end"] = c["start"] + 0.05
    return cues


def _words_from_whisper(audio_path):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(audio_path, word_timestamps=True)
    words = []
    for seg in segments:
        for w in (seg.words or []):
            words.append({"word": w.word.strip(), "start": float(w.start), "end": float(w.end)})
    return words or None


def make_captions(audio_path, out_srt, words=None):
    """Write word-level SRT captions for the audio file."""
    words = words or load_words(audio_path)
    source = "edge-tts-word-boundaries"
    if not words:
        words = _words_from_whisper(audio_path)
        source = "faster-whisper"
    if not words:
        raise RuntimeError(
            "No word timings found. Run make_voice first (it saves .words.json) or install faster-whisper."
        )
    cues = _cues_from_words(words)
    if not cues:
        raise RuntimeError("No caption cues were built.")
    lines = []
    for i, c in enumerate(cues, 1):
        lines += [str(i), f"{_fmt(c['start'])} --> {_fmt(c['end'])}", " ".join(c["words"]), ""]
    out = pathlib.Path(out_srt)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    runlog.log("make_captions", out=str(out), cues=len(cues), words=len(words), source=source)
    return {
        "srt_path": str(out),
        "cues": len(cues),
        "words": len(words),
        "first_start": cues[0]["start"],
        "last_end": cues[-1]["end"],
        "source": source,
    }
