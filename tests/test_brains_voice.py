"""T-08..T-11 Voice brain with fake engines (no network): plan, assembly, mastering, alignment, engine restart, QA, Hindi."""
import json
import pathlib
import subprocess

import pytest

from pipeline import config
from pipeline.brains import voice
from pipeline.brains.core import JobContext, NeedsAttention
from pipeline.directors import timeline

def _seg(i, text):
    first = text.split()[0].strip(".,?!")
    return {"id": i, "text": text, "stickman": {"setting": "room", "template": "reaction", "cues": [{"id": "pop", "on": first}]},
            "footage": {"queries": ["octopus"], "keywords": ["octopus"], "exclude": []}}


STORY = {"slug": "s", "topic": "Octopus hearts", "voice": "en-US-GuyNeural", "target_seconds": 20.0, "language": "en",
         "segments": [{"id": "s1", "text": "Ever wondered why octopuses have three hearts? You'll want to remember this."},
                      {"id": "s2", "text": "An octopus has two hearts for its gills, and one for the body."},
                      {"id": "s3", "text": "Here's the twist. The body heart stops when it swims."},
                      {"id": "s4", "text": "Follow so you don't miss tomorrow's surprising fact."}]}
STORY["segments"] = [_seg(s["id"], s["text"]) for s in STORY["segments"]]
SCRIPT = {"beats": [{"id": "b1", "role": "hook", "text": STORY["segments"][0]["text"], "emotion": "curious", "pace": "fast", "pause_after_ms": 400},
                    {"id": "b2", "role": "setup", "text": STORY["segments"][1]["text"], "emotion": "calm", "pace": "normal", "pause_after_ms": 350},
                    {"id": "b3", "role": "reveal", "text": STORY["segments"][2]["text"], "emotion": "surprised", "pace": "slow", "pause_after_ms": 700},
                    {"id": "b4", "role": "cta", "text": STORY["segments"][3]["text"], "emotion": "warm", "pace": "slow", "pause_after_ms": 300}]}
PERSONAS = {"personas": {"en_primary": {"language": "en", "engine": "edge_tts", "voice": "en-US-GuyNeural", "base_rate": "+0%", "base_pitch": "+0Hz"},
                         "en_kokoro": {"language": "en", "engine": "kokoro", "voice": "af_heart", "base_rate": "+0%", "base_pitch": "+0Hz"}},
            "channel": {"en": "en_primary"}, "fallbacks": {"en": ["en_kokoro"]}}


def tone(path, seconds, freq=220, amp=0.3, lead=0.05):
    """Speech-like test audio: a tone with a little silence before it."""
    subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"aevalsrc='if(gt(t,{lead}),{amp}*sin(2*PI*{freq}*t),0)':s=24000:d={seconds + lead}", "-c:a", "libmp3lame", "-q:a", "4", str(path)], check=True)


def fake_engine(wps=2.6, timings=True, fail_on=None, calls=None):
    def synth(text, voice_name, out, rate="+0%", pitch="+0Hz", volume="+0%"):
        if calls is not None:
            calls.append((voice_name, text, rate, pitch, volume))
        if fail_on and fail_on in text:
            from pipeline.brains.core import AgentError
            raise AgentError("transient", "engine went down mid-job")
        words = text.split()
        speed = 1 + int(rate.rstrip("%")) / 100
        secs = len(words) / (wps * speed)
        tone(out, secs)
        if not timings:
            return None
        step = secs / len(words)
        return [{"word": w.strip(".,?!"), "start": 0.05 + i * step, "end": 0.05 + (i + 0.85) * step} for i, w in enumerate(words)]
    return synth


@pytest.fixture
def ctx(tmp_path):
    return JobContext("v1", tmp_path / "job", sleep=lambda s: None)


def test_performance_plan_respects_bounds_and_pauses(ctx):
    utts = voice.performance_plan(STORY, SCRIPT, ctx.rng("voice", "plan"))
    assert all(len(u["text"].split()) <= 14 for u in utts)
    for u in utts:
        r, p, v = int(u["rate"].rstrip("%")), int(u["pitch"].rstrip("Hz")), int(u["volume"].rstrip("%"))
        assert -12 <= r <= 10 and -6 <= p <= 4 and -2 <= v <= 6
    assert " ".join(u["text"] for u in utts) == " ".join(s["text"] for s in STORY["segments"])
    reveal_prev = next(i for i, u in enumerate(utts) if u["text"].startswith("Here's the twist")) - 1
    assert utts[reveal_prev]["pause_after_ms"] >= 600  # a breath before every reveal
    assert utts[-1]["pause_after_ms"] == 0
    again = voice.performance_plan(STORY, SCRIPT, ctx.rng("voice", "plan"))
    assert again == utts  # seeded, reproducible
    flat = voice.performance_plan(STORY, SCRIPT, ctx.rng("voice", "plan"), flat=True)
    assert {u["rate"] for u in flat} == {"+0%"}


def test_narration_is_assembled_mastered_and_fits_the_storyboard(ctx):
    nar = voice.narrate(ctx, STORY, SCRIPT, cfg={"voice": {"lufs": -14.0, "true_peak_db": -1.5}}, synth=fake_engine(), personas=PERSONAS)
    words = nar["words"]
    tokens = [t for s in STORY["segments"] for t in s["text"].split()]
    assert len(words) == len(tokens) and nar["engine"] == "edge_tts" and nar["persona"] == "en_primary"
    assert all(b["start"] >= a["end"] - 1e-6 for a, b in zip(words, words[1:]))  # monotonic
    _, window = timeline.speech_window(20.0)
    assert window[0] <= words[-1]["end"] <= window[1]
    art = json.loads(ctx.artifact_path("voice").read_text())
    assert abs(art["lufs"] - (-14.0)) <= 1.0 and art["true_peak_db"] <= -1.0
    sb = timeline.build_storyboard({**STORY, "narration_prebuilt": nar}, ctx.job_dir / "sb", "v1", duration=20.0)
    assert sb["narration"]["engine"] == "edge_tts" and sb["version"] == 2


def test_mastering_hits_the_loudness_target_on_a_test_tone(tmp_path):
    src = tmp_path / "t.mp3"
    tone(src, 6.0, amp=0.05)
    wav = tmp_path / "t.wav"
    voice._write_wav(wav, voice._to_pcm(src))
    levels = voice.master(wav, tmp_path / "out.mp3", -14.0, -1.5)
    assert abs(levels["lufs"] + 14.0) <= 1.0 and levels["true_peak_db"] <= -1.0


def test_engine_failure_mid_job_restarts_everything_on_the_next_engine(ctx):
    calls = []
    synth = {"edge_tts": fake_engine(fail_on="twist", calls=calls), "kokoro": fake_engine(timings=False, calls=calls)}

    def aligner(path):
        # ASR spread over the real audio length, with two dropped words and one mis-heard word
        import wave
        with wave.open(str(path)) as w:
            dur = w.getnframes() / w.getframerate()
        toks = [t for s in STORY["segments"] for t in s["text"].split()]
        step = (dur - 0.2) / len(toks)
        asr = [{"word": t, "start": 0.1 + i * step, "end": 0.1 + (i + 0.8) * step} for i, t in enumerate(toks)]
        del asr[5], asr[12]
        asr[20]["word"] = "harts"
        return asr
    nar = voice.narrate(ctx, STORY, SCRIPT, synth=synth, aligner=aligner, personas=PERSONAS)
    assert nar["engine"] == "kokoro" and nar["persona"] == "en_kokoro"
    voices_used_after_failure = [c[0] for c in calls[[i for i, c in enumerate(calls) if "twist" in c[1] and c[0] != "af_heart"][-1] + 1:]]
    assert set(voices_used_after_failure) == {"af_heart"}  # never mixed: kokoro voiced the whole script from the start
    assert sum(1 for c in calls if c[0] == "af_heart") >= len(voice.performance_plan(STORY, SCRIPT, ctx.rng("voice", "plan0")))
    assert len(nar["words"]) == len([t for s in STORY["segments"] for t in s["text"].split()])


def test_all_engines_failing_needs_attention_and_no_robotic_fallback(ctx):
    synth = {"edge_tts": fake_engine(fail_on="Ever"), "kokoro": fake_engine(fail_on="Ever")}
    with pytest.raises(NeedsAttention, match="voice.synthesis"):
        voice.narrate(ctx, STORY, SCRIPT, synth=synth, personas=PERSONAS)


def test_aligner_returns_exactly_one_entry_per_token():
    toks = "one two three four five six seven eight nine ten".split()
    asr = [{"word": w, "start": i, "end": i + 0.5} for i, w in enumerate(toks)]
    del asr[3]
    out = voice.align_tokens(toks, asr)
    assert [w["word"] for w in out] == toks and all(b["start"] >= a["end"] for a, b in zip(out, out[1:]))
    with pytest.raises(Exception):
        voice.align_tokens(toks, asr[:4])  # too few matches


def test_voice_qa_flags_bad_audio():
    words = [{"word": "a", "start": i * 0.2, "end": i * 0.2 + 0.15} for i in range(30)]
    words[10]["start"] += 2.0
    for w in words[10:]:
        pass
    probs = voice.voice_qa(words, {"lufs": -14, "true_peak_db": -0.2})
    assert any("peak" in p for p in probs) and any("rate" in p or "silence" in p for p in probs)


def test_unknown_or_unlisted_voice_is_refused():
    from pipeline.brains.core import AgentError
    with pytest.raises(AgentError):
        voice.edge_synth("hello", "xx-YY-NotAVoice", "x.mp3")


def test_optional_engines_are_unavailable_without_their_packages(monkeypatch, tmp_path):
    from pipeline.brains.core import AgentError
    monkeypatch.delenv("INDIC_PARLER_OK", raising=False)
    with pytest.raises(AgentError) as e:
        voice.indic_parler_synth("नमस्ते", "Rohit", tmp_path / "x.wav")
    assert e.value.kind == "unavailable" and "timing gate" in e.value.message
    import importlib.util
    if importlib.util.find_spec("kokoro") is None:
        with pytest.raises(AgentError) as e:
            voice.kokoro_synth("hello", "af_heart", tmp_path / "k.wav")
        assert e.value.kind == "unavailable"


def test_hindi_story_uses_the_hindi_persona(ctx):
    story = {**STORY, "language": "hi", "voice": "hi-IN-MadhurNeural", "target_seconds": 30.0, "segments": [
        {"id": "s1", "text": "एक ऑक्टोपस के तीन दिल होते हैं, और तैरते समय दो दिल रुक जाते हैं।"},
        {"id": "s2", "text": "इसीलिए ऑक्टोपस तैरने के बजाय रेंगना पसंद करता है, क्योंकि तैरना उसे जल्दी थका देता है।"},
        {"id": "s3", "text": "उसका खून नीला होता है, क्योंकि उसमें तांबा होता है जो ठंडे पानी में ऑक्सीजन ले जाता है।"},
        {"id": "s4", "text": "ऐसे ही रोचक तथ्यों के लिए फॉलो करें।"}]}
    calls = []
    personas = {"personas": {"hi_primary": {"language": "hi", "engine": "edge_tts", "voice": "hi-IN-MadhurNeural", "base_rate": "+0%", "base_pitch": "+0Hz"}},
                "channel": {"hi": "hi_primary"}, "fallbacks": {}}
    nar = voice.narrate(ctx, story, None, synth=fake_engine(wps=2.4, calls=calls), personas=personas)
    assert nar["persona"] == "hi_primary" and {c[0] for c in calls} == {"hi-IN-MadhurNeural"}


def test_repo_voices_file_is_consistent_with_config():
    data = voice.load_personas()
    edge = {p["voice"] for p in data["personas"].values() if p["engine"] == "edge_tts"}
    assert edge <= set(config.load()["voices"].values())
    for lang, pid in data["channel"].items():
        assert data["personas"][pid]["language"] == lang


def test_audition_renders_one_mastered_sample_per_candidate(tmp_path, monkeypatch):
    from scripts import voice_audition
    res = voice_audition.render_samples(tmp_path, synth=lambda text, v, out: tone(out, 4.0), candidates=["en-US-GuyNeural", "en-US-AvaNeural"])
    assert [r["voice"] for r in res] == ["en-US-GuyNeural", "en-US-AvaNeural"] and all((tmp_path / r["file"]).exists() for r in res)
    assert res[0]["in_config"] is True and res[1]["in_config"] is False
    assert json.loads((tmp_path / "audition.json").read_text())["results"]


def test_tts_argument_keeps_the_legacy_storyboard_synthesis(ctx):
    assert voice.narrate(ctx, STORY, SCRIPT, tts=lambda *a: None) is None
