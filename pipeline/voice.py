"""Voice generation with Edge-TTS. Saves word timings next to the audio for word captions."""
import asyncio
import json
import pathlib
import time

from pipeline import config, runlog


def words_path_for(audio_path):
    return pathlib.Path(audio_path).with_suffix(".words.json")


def _allowed_voices():
    return set(config.load().get("voices", {}).values())


async def _synthesize(text, voice, out, rate=None):
    import edge_tts

    comm = edge_tts.Communicate(text, voice, rate=rate or "+0%", boundary="WordBoundary")
    words = []
    with open(out, "wb") as f:
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                f.write(chunk["data"])
            elif ctype == "WordBoundary":
                start = chunk["offset"] / 1e7
                dur = chunk["duration"] / 1e7
                words.append({"word": chunk["text"], "start": round(start, 3), "end": round(start + dur, 3)})
    return words


def load_words(audio_path):
    p = words_path_for(audio_path)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def make_voice(text, voice, out_path, retries=3, rate=None):
    """Make an MP3 voice file and a .words.json file with word-level timings. Retries on network errors.
    rate is an Edge-TTS speed change like "-10%" or "+10%" (default "+0%")."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Text is empty.")
    allowed = _allowed_voices()
    if allowed and voice not in allowed:
        raise ValueError(f"Voice not in config.json voices. Allowed: {sorted(allowed)}")
    out = pathlib.Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    words = None
    last = None
    for attempt in range(retries + 1):
        out.unlink(missing_ok=True)
        try:
            words = asyncio.run(_synthesize(text, voice, out, rate=rate))
            if not out.exists() or out.stat().st_size == 0:
                raise RuntimeError("Voice file was not written.")
            break
        except Exception as e:  # network hiccup: try again
            last = e
            words = None
            out.unlink(missing_ok=True)
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
    if words is None:
        raise RuntimeError(f"Voice generation failed after retries: {type(last).__name__}: {str(last)[:200]}")
    wp = words_path_for(out)
    wp.write_text(json.dumps(words, ensure_ascii=False, indent=1), encoding="utf-8")
    runlog.log("make_voice", out=str(out), voice=voice, words=len(words), chars=len(text), rate=rate or "+0%")
    return {"audio_path": str(out), "voice": voice, "words_path": str(wp), "words_count": len(words)}
