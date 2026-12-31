"""Voice audition (plan.md 6.4, T-09): render the same sample with every candidate voice so the owner can listen once.

    python scripts/voice_audition.py [--out output/voice_samples] [--release]

Writes one mastered MP3 per candidate (data/voices.json audition_candidates). --release stores them as a private
draft GitHub Release (needs gh and a token with write access). Picking the channel voice is a human decision:
set data/voices.json "channel" (and add the voice to config.json voices) after listening.
"""
import argparse
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import config  # noqa: E402
from pipeline.brains import voice  # noqa: E402


def render_samples(out_dir, synth=None, candidates=None, sample=None, allow_any=True):
    data = voice.load_personas()
    candidates = candidates or data["audition_candidates"]
    sample = sample or data["audition_sample"]
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for v in candidates:
        raw = out_dir / f"{v}.raw.mp3"
        try:
            if synth is not None:
                synth(sample, v, raw)
            else:
                import asyncio
                asyncio.run(voice._edge(sample, v, raw, "+0%", "+0Hz", "+0%"))  # audition only: any Edge voice may be tried
            wav = out_dir / f"{v}.wav"
            voice._write_wav(wav, voice._to_pcm(raw))
            levels = voice.master(wav, out_dir / f"{v}.mp3")
            wav.unlink(missing_ok=True)
            raw.unlink(missing_ok=True)
            results.append({"voice": v, "file": f"{v}.mp3", **levels, "in_config": v in set(config.load().get("voices", {}).values())})
        except Exception as e:  # noqa: BLE001
            results.append({"voice": v, "error": f"{type(e).__name__}: {str(e)[:120]}"})
    (out_dir / "audition.json").write_text(json.dumps({"sample": sample, "results": results}, indent=2), encoding="utf-8")
    return results


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(config.ROOT / "output" / "voice_samples"))
    ap.add_argument("--release", action="store_true")
    ap.add_argument("--repo", default="Majenayu/YASGU")
    args = ap.parse_args(argv)
    results = render_samples(args.out)
    for r in results:
        print(r)
    if args.release:
        files = [str(pathlib.Path(args.out) / r["file"]) for r in results if r.get("file")]
        subprocess.run(["gh", "release", "create", "voice-audition", "--repo", args.repo, "--draft", "--title", "Voice audition",
                        "--notes", "Listen and pick the channel voice (data/voices.json). Private draft.", *files], check=True)
    return 0 if any(r.get("file") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
