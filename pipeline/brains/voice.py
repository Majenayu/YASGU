"""Voice brain (plan.md 6.4): cast, perform, synthesize per utterance, assemble, align, master, check.

One engine per video: the synthesis slot lists engines (edge_tts -> kokoro -> indic_parler); an engine either voices
every utterance or fails, and the next engine starts from scratch, so voices are never mixed. There is deliberately no
robotic fallback. Output: narration.mp3 + brains/voice.json, handed to previews.create_job_from_story as prebuilt
narration (word timings exactly one per script token, plan.md 2.1).
"""
import asyncio
import difflib
import json
import pathlib
import re
import subprocess
import wave

from pipeline import config, render
from pipeline.brains import schemas
from pipeline.brains.core import Agent, AgentError, NeedsAttention, Slot, run_slot
from pipeline.directors import storyboard as sb_mod
from pipeline.directors.timeline import _norm, speech_window

VOICES = config.ROOT / "data" / "voices.json"
SR = 24000
BOUNDS = {"rate": (-12, 10), "pitch": (-6, 4), "volume": (-2, 6)}
EMOTION = {"curious": (0, 0, 0), "surprised": (2, 2, 2), "calm": (-3, -1, 0), "warm": (-4, -1, 0), "urgent": (5, 1, 3)}
PACE = {"slow": -5, "normal": 0, "fast": 4}
ROLE = {"hook": (4, 2, 2), "reveal": (-6, -3, 0), "cta": (-4, -1, 0)}
PAUSE = {"comma": (120, 220), "sentence": (280, 450), "beat": (500, 800), "breath": (600, 900)}
QA = {"wps": (2.2, 3.2), "max_silence": 1.2, "peak_db": -1.0, "words_per_pause": 12}


# ---------------- casting ----------------

def load_personas(path=None):
    return json.loads(pathlib.Path(path or VOICES).read_text(encoding="utf-8"))


def cast(language, personas=None):
    """Primary persona, then the language's fallbacks: one engine each, in order."""
    data = personas or load_personas()
    ids = [data["channel"][language]] + list(data.get("fallbacks", {}).get(language, []))
    out = []
    for pid in ids:
        p = dict(data["personas"][pid], id=pid)
        out.append(p)
    return out


# ---------------- performance plan ----------------

def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _fmt(kind, v):
    return f"{v:+d}%" if kind in ("rate", "volume") else f"{v:+d}Hz"


def split_utterances(text, max_words=14, comma_split=10):
    out = []
    for sent in re.split(r"(?<=[.!?])\s+", text.strip()):
        words = sent.split()
        if not words:
            continue
        if len(words) <= comma_split:
            out.append((sent, "sentence"))
            continue
        parts, cur = [], []
        for w in words:
            cur.append(w)
            if (w.endswith(",") and len(cur) >= 4) or len(cur) >= max_words:
                parts.append(" ".join(cur))
                cur = []
        if cur:
            if parts and len(cur) < 3:
                parts[-1] += " " + " ".join(cur)
            else:
                parts.append(" ".join(cur))
        out += [(p, "comma") for p in parts[:-1]] + [(parts[-1], "sentence")]
    return out


def performance_plan(story, script, rng, flat=False):
    """Utterances with bounded rate/pitch/volume and pauses. flat=True is the fallback plan (no jitter, fixed pauses)."""
    beats = script["beats"] if script else []
    utts, n = [], 0
    for si, seg in enumerate(story["segments"]):
        beat = _beat_for(seg["text"], beats)
        role = (beat or {}).get("role") or ("hook" if si == 0 else "setup")
        emo = EMOTION.get((beat or {}).get("emotion"), (0, 0, 0))
        pace = PACE.get((beat or {}).get("pace"), 0)
        rr, pp, vv = ROLE.get(role, (0, 0, 0))
        parts = split_utterances(seg["text"])
        for pi, (text, kind) in enumerate(parts):
            n += 1
            last_in_seg = pi == len(parts) - 1
            if flat:
                rate, pitch, vol = 0, 0, 0
                pause = 350 if last_in_seg else 150
            else:
                rate = _clamp(emo[0] + pace + rr + round(rng.uniform(-3, 3)), *BOUNDS["rate"])
                pitch = _clamp(emo[1] + pp + round(rng.uniform(-1, 1)), *BOUNDS["pitch"])
                vol = _clamp(emo[2] + vv, *BOUNDS["volume"])
                lo, hi = PAUSE["beat" if last_in_seg else ("sentence" if kind == "sentence" else "comma")]
                pause = round(rng.uniform(lo, hi))
                if last_in_seg and beat and beat.get("pause_after_ms") is not None:
                    pause = _clamp(int(beat["pause_after_ms"]), lo, hi)
            next_role = None
            if last_in_seg and si + 1 < len(story["segments"]):
                nb = _beat_for(story["segments"][si + 1]["text"], beats)
                next_role = (nb or {}).get("role")
            if next_role == "reveal" and not flat:
                pause = max(pause, round(rng.uniform(*PAUSE["breath"])))
            utts.append({"id": f"u{n}", "beat": (beat or {}).get("id") or seg["id"], "text": text, "rate": _fmt("rate", rate),
                         "pitch": _fmt("pitch", pitch), "volume": _fmt("volume", vol), "pause_before_ms": 0,
                         "pause_after_ms": 0 if (si == len(story["segments"]) - 1 and last_in_seg) else int(pause), "start": 0.0, "end": 0.0})
    return utts


def _beat_for(seg_text, beats):
    """The script beat that contains the segment's first sentence."""
    first = (re.split(r"(?<=[.!?])\s+", seg_text.strip()) or [""])[0]
    for b in beats:
        if first and first in b["text"]:
            return b
    return None


# ---------------- engines ----------------

async def _edge(text, voice, out, rate, pitch, volume):
    import edge_tts
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=volume, boundary="WordBoundary")
    words = []
    with open(out, "wb") as f:
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                f.write(chunk["data"])
            elif chunk.get("type") == "WordBoundary":
                s = chunk["offset"] / 1e7
                words.append({"word": chunk["text"], "start": round(s, 3), "end": round(s + chunk["duration"] / 1e7, 3)})
    return words


def edge_synth(text, voice, out, rate="+0%", pitch="+0Hz", volume="+0%", retries=3):
    allowed = set(config.load().get("voices", {}).values())
    if allowed and voice not in allowed:
        raise AgentError("fatal", f"voice {voice} is not in config.json voices")
    last = None
    for attempt in range(retries + 1):
        try:
            words = asyncio.run(_edge(text, voice, out, rate, pitch, volume))
            if pathlib.Path(out).stat().st_size > 0:
                return words
        except Exception as e:  # noqa: BLE001 - network hiccups: retry, then transient
            last = e
    raise AgentError("transient", f"edge-tts failed after retries: {type(last).__name__ if last else 'empty audio'}")


def kokoro_synth(text, voice, out, rate="+0%", pitch="+0Hz", volume="+0%"):
    """Kokoro-82M on CPU (optional dependency, requirements-optional.txt). No native word timings: the aligner fills them."""
    try:
        import numpy as np
        import soundfile as sf
        from kokoro import KPipeline
    except ImportError:
        raise AgentError("unavailable", "kokoro is not installed (pip install -r requirements-optional.txt)")
    speed = 1.0 + int(rate.rstrip("%")) / 100.0
    pipe = KPipeline(lang_code="h" if voice.startswith("h") else "a")
    chunks = [a for _, _, a in pipe(text, voice=voice, speed=speed)]
    if not chunks:
        raise AgentError("fatal", "kokoro returned no audio")
    sf.write(str(out), np.concatenate([np.asarray(c, dtype="float32") for c in chunks]), 24000)
    return None


def indic_parler_synth(text, voice, out, rate="+0%", pitch="+0Hz", volume="+0%"):
    """Indic Parler-TTS (Apache-2.0) for Hindi. Behind a timing gate: used only after a measured synthesis time for a
    30 s script is under 4 minutes on the runner (plan.md 6.4). Until the owner records that (env INDIC_PARLER_OK=true)
    it is skipped as unavailable."""
    if (config.env("INDIC_PARLER_OK") or "").strip().lower() != "true":
        raise AgentError("unavailable", "indic_parler timing gate not passed (INDIC_PARLER_OK is not true)")
    try:
        import soundfile as sf
        import torch
        from parler_tts import ParlerTTSForConditionalGeneration
        from transformers import AutoTokenizer
    except ImportError:
        raise AgentError("unavailable", "parler-tts is not installed")
    model = ParlerTTSForConditionalGeneration.from_pretrained("ai4bharat/indic-parler-tts")
    tok = AutoTokenizer.from_pretrained("ai4bharat/indic-parler-tts")
    desc = tok(f"{voice} speaks clearly at a moderate pace in a quiet room.", return_tensors="pt").input_ids
    prompt = tok(text, return_tensors="pt").input_ids
    with torch.no_grad():
        audio = model.generate(input_ids=desc, prompt_input_ids=prompt).cpu().numpy().squeeze()
    sf.write(str(out), audio, model.config.sampling_rate)
    return None


ENGINES = {"edge_tts": edge_synth, "kokoro": kokoro_synth, "indic_parler": indic_parler_synth}


# ---------------- audio helpers ----------------

def _to_pcm(src):
    """Decode any audio file to mono 24 kHz int16 samples (numpy array)."""
    import numpy as np
    raw = subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-i", str(src), "-f", "s16le", "-ac", "1",
                          "-ar", str(SR), "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0


def _trim(x, thresh_db=-45.0, pad=0.03):
    """Trim leading/trailing silence; returns (samples, seconds trimmed at the start)."""
    import numpy as np
    thr = 10 ** (thresh_db / 20)
    idx = np.where(np.abs(x) > thr)[0]
    if not len(idx):
        return x, 0.0
    a = max(0, idx[0] - int(pad * SR))
    b = min(len(x), idx[-1] + int(pad * SR))
    return x[a:b], a / SR


def _fade(x, ms=10):
    n = min(len(x) // 2, int(SR * ms / 1000))
    if n > 1:
        import numpy as np
        ramp = np.linspace(0, 1, n, dtype="float32")
        x = x.copy()
        x[:n] *= ramp
        x[-n:] *= ramp[::-1]
    return x


def _write_wav(path, x):
    import numpy as np
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def assemble(clips, utts, out_wav, pause_scale=1.0):
    """clips: [(path, words_or_None)] per utterance. Joins trimmed clips with planned silences (10 ms fades against clicks).
    Returns (global word list or None per clip, utterance start/end)."""
    import numpy as np
    parts, t, words, spans = [], 0.0, [], []
    for (path, ws), u in zip(clips, utts):
        x, cut = _trim(_to_pcm(path))
        x = _fade(x)
        start = t
        if ws is not None:
            for w in ws:
                words.append({"word": w["word"], "start": round(max(0.0, start + w["start"] - cut), 3), "end": round(max(0.0, start + w["end"] - cut), 3)})
        parts.append(x)
        t += len(x) / SR
        spans.append((round(start, 3), round(t, 3)))
        gap = int(SR * u["pause_after_ms"] * pause_scale / 1000)
        if gap:
            parts.append(np.zeros(gap, dtype="float32"))
            t += gap / SR
    _write_wav(out_wav, np.concatenate(parts) if parts else np.zeros(1, dtype="float32"))
    return (words if all(ws is not None for _, ws in clips) else None), spans


def master(src_wav, out_mp3, lufs=-14.0, tp=-1.5):
    """highpass + gentle compression + two-pass loudnorm. Returns measured {lufs, true_peak_db}."""
    base = f"highpass=f=70,acompressor=threshold=-18dB:ratio=2:attack=20:release=250"
    probe = subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(src_wav), "-af",
                            f"{base},loudnorm=I={lufs}:TP={tp}:LRA=11:print_format=json", "-f", "null", "-"],
                           capture_output=True, text=True)
    m = json.loads(probe.stderr[probe.stderr.rfind("{"):probe.stderr.rfind("}") + 1])
    second = (f"{base},loudnorm=I={lufs}:TP={tp}:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
              f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    render._run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src_wav), "-af", second,
                 "-ar", "44100", "-c:a", "libmp3lame", "-q:a", "2", str(out_mp3)], timeout=300)
    return measure(out_mp3, lufs, tp)


def measure(path, lufs=-14.0, tp=-1.5):
    r = subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(path), "-af",
                        f"loudnorm=I={lufs}:TP={tp}:print_format=json", "-f", "null", "-"], capture_output=True, text=True)
    m = json.loads(r.stderr[r.stderr.rfind("{"):r.stderr.rfind("}") + 1])
    return {"lufs": round(float(m["input_i"]), 2), "true_peak_db": round(float(m["input_tp"]), 2)}


# ---------------- alignment ----------------

def align_tokens(tokens, asr_words, min_ratio=0.9):
    """Map ASR words onto script tokens (difflib); interpolate unmatched tokens. Exactly one entry per token."""
    a = [_norm(t) for t in tokens]
    b = [_norm(w["word"]) for w in asr_words]
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    times = [None] * len(tokens)
    matched = 0
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            w = asr_words[blk.b + k]
            times[blk.a + k] = (float(w["start"]), float(w["end"]))
            matched += 1
    if not tokens or matched / len(tokens) < min_ratio:
        raise AgentError("invalid", f"aligner matched {matched}/{len(tokens)} words")
    known = [i for i, x in enumerate(times) if x]
    for i in range(len(times)):
        if times[i] is None:
            prev = max([k for k in known if k < i], default=None)
            nxt = min([k for k in known if k > i], default=None)
            s = times[prev][1] if prev is not None else 0.0
            e = times[nxt][0] if nxt is not None else s + 0.3
            span = (e - s) / ((nxt if nxt is not None else i + 1) - (prev if prev is not None else i - 1))
            pos = i - (prev if prev is not None else i - 1)
            times[i] = (s + span * (pos - 1) + 0.01, s + span * pos)
    out, last = [], 0.0
    for tok, (s, e) in zip(tokens, times):
        s = max(s, last)
        e = max(e, s + 0.02)
        out.append({"word": tok.strip(".,!?;:"), "start": round(s, 3), "end": round(e, 3)})
        last = e
    return out


def faster_whisper_words(path, model_size="base"):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise AgentError("unavailable", "faster-whisper is not installed (pip install -r requirements-optional.txt)")
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segs, _ = model.transcribe(str(path), word_timestamps=True)
    return [{"word": w.word.strip(), "start": w.start, "end": w.end} for s in segs for w in (s.words or [])]


# ---------------- QA ----------------

def voice_qa(words, levels, language="en"):
    problems = []
    if not words:
        return ["no words"]
    speech = words[-1]["end"] - words[0]["start"]
    wps = len(words) / speech if speech > 0 else 0
    lo, hi = QA["wps"] if language == "en" else (1.8, 3.4)
    if not lo <= wps <= hi:
        problems.append(f"speaking rate {wps:.2f} words/s outside {lo}-{hi}")
    gaps = [b["start"] - a["end"] for a, b in zip(words, words[1:])]
    if gaps and max(gaps) > QA["max_silence"]:
        problems.append(f"silence of {max(gaps):.2f}s")
    if levels["true_peak_db"] > QA["peak_db"]:
        problems.append(f"peak {levels['true_peak_db']} dBTP above {QA['peak_db']}")
    if sum(1 for g in gaps if g >= 0.2) < len(words) // QA["words_per_pause"]:
        problems.append("too few pauses")
    return problems


# ---------------- the brain ----------------

def _engine_agent(persona, utts, work, synth=None, aligner=None):
    engine = persona["engine"]

    def fn(ctx, data, feedback):
        fn_synth = synth or ENGINES.get(engine)
        if fn_synth is None:
            raise AgentError("unavailable", f"engine {engine} not available")
        clips = []
        for u in utts:
            out = work / f"{persona['id']}_{u['id']}.mp3"
            ws = fn_synth(u["text"], persona["voice"], out, rate=u["rate"], pitch=u["pitch"], volume=u["volume"])
            toks = u["text"].split()
            if ws is not None and [_norm(w["word"]) for w in ws] != [_norm(t) for t in toks]:
                ws = None  # word events do not match the tokens: the aligner will time this clip
            clips.append((out, ws))
        return {"persona": persona, "clips": clips}
    return Agent(engine, fn, provider=engine)


def narrate(ctx, story, script, cfg=None, tts=None, synth=None, aligner=None, personas=None, max_rounds=3):
    """Voice the story. tts (tests, legacy) skips this brain entirely and lets the storyboard synthesize."""
    if tts is not None:
        return None
    cfg = cfg or {}
    vcfg = cfg.get("voice") or {}
    language = story.get("language", "en")
    duration = float(story["target_seconds"])
    _, window = speech_window(duration)
    work = ctx.job_dir / "voice_work"
    work.mkdir(parents=True, exist_ok=True)
    tokens = [t for s in story["segments"] for t in s["text"].split()]
    locked = None
    for attempt in range(max_rounds):
        utts = performance_plan(story, script, ctx.rng("voice", f"plan{attempt}"), flat=attempt == max_rounds - 1)
        base_rates = [int(u["rate"].rstrip("%")) for u in utts]
        rate_shift, mid = 0, (window[0] + window[1]) / 2
        total_pause = sum(u["pause_after_ms"] for u in utts) / 1000
        for _round in range(3):
            for u, r in zip(utts, base_rates):
                u["rate"] = _fmt("rate", _clamp(r + rate_shift, -15, 15))
            # once an engine has voiced the script it stays the engine for every later round (never mix voices)
            agents = [_engine_agent(p, utts, work, synth=synth.get(p["engine"]) if isinstance(synth, dict) else synth) for p in (locked or cast(language, personas))]
            got = run_slot(ctx, "voice", Slot("synthesis", agents), story)
            persona = got["persona"]
            locked = [persona]
            raw = work / "narration_raw.wav"
            timed, spans = assemble(got["clips"], utts, raw)
            native = timed is not None and len(timed) == len(tokens)
            # speech time without the planned pauses, then pick a pause scale (0.4-1.8) that lands on the window middle
            end0 = timed[-1]["end"] if native else spans[-1][1]
            speech = end0 - total_pause
            scale = _clamp((mid - speech) / total_pause, 0.4, 1.8) if total_pause > 0 else 1.0
            timed, spans = assemble(got["clips"], utts, raw, pause_scale=scale)
            if timed is not None and len(timed) == len(tokens):
                words = [{"word": t.strip(".,!?;:"), "start": w["start"], "end": w["end"]} for t, w in zip(tokens, timed)]
            else:
                asr = run_slot(ctx, "voice", Slot("alignment", [Agent("faster_whisper", lambda c, d, f: faster_whisper_words(raw) if aligner is None else aligner(raw), provider="local")]), None)
                words = align_tokens(tokens, asr)
            end = words[-1]["end"]
            if window[0] <= end <= window[1]:
                break
            want_speech = mid - total_pause * scale
            rate_shift += round((speech / max(want_speech, 1.0) - 1) * 100)
            if abs(rate_shift) > 15:
                rate_shift = 15 if rate_shift > 0 else -15
        else:
            ctx.record(brain="voice", slot="fit", agent="fitter", status="invalid", note=f"speech ends at {words[-1]['end']:.2f}s")
            continue
        out = ctx.job_dir / "narration_master.mp3"
        levels = master(raw, out, float(vcfg.get("lufs", -14.0)), float(vcfg.get("true_peak_db", -1.5)))
        problems = voice_qa(words, levels, language)
        if problems and attempt < max_rounds - 1:
            ctx.record(brain="voice", slot="voice_qa", agent="voice_qa", status="invalid", note="; ".join(problems))
            continue
        ctx.record(brain="voice", slot="voice_qa", agent="voice_qa", status="ok" if not problems else "invalid", note="; ".join(problems) or None)
        if problems:
            ctx.flag("degraded:voice.voice_qa")
        for u, (s, e) in zip(utts, spans):
            u["start"], u["end"] = s, e
        art = {"persona": {k: persona[k] for k in ("engine", "voice", "base_rate", "base_pitch")}, "utterances": utts,
               "audio_file": out.name, "audio_sha256": sb_mod.sha256_file(out), "words": words,
               "lufs": max(-40.0, min(0.0, levels["lufs"])), "true_peak_db": max(-40.0, min(0.0, levels["true_peak_db"])),
               "engine_notes": problems}
        problem = schemas.validate("voice", art)
        if problem:
            raise NeedsAttention(f"voice: {problem}", "voice", "assembly")
        ctx.write_json(ctx.artifact_path("voice"), art)
        return {"audio_file": str(out), "words": words, "rate": persona.get("base_rate", "+0%"), "persona": persona["id"], "engine": persona["engine"]}
    raise NeedsAttention("voice: narration could not be fitted to the video length", "voice", "fit")
