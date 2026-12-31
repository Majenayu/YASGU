"""Versioned storyboard shared by every director.

One storyboard holds the narration, the word timings, the caption timeline and the scene plan.
Each director (stickman, realistic_footage) renders from the same storyboard, so narration and
captions are identical between renders. `storyboard_hash` covers everything a viewer can see or hear.
"""
import hashlib
import json

STORYBOARD_VERSION = 1  # what the current story path writes
SUPPORTED_VERSIONS = (1, 2)
# v2 adds optional top-level keys and narration keys; v1 storyboards are unchanged and keep their hashes.
V2_KEYS = ("language", "brief_id")
V2_NARRATION_KEYS = ("persona", "engine")
CANVAS = {"width": 1080, "height": 1920, "fps": 30}
DIRECTOR_NAMES = ("stickman", "realistic_footage")


class StoryboardError(ValueError):
    pass


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                return h.hexdigest()
            h.update(block)


def storyboard_hash(sb):
    """Hash of the content that defines what the viewer sees and hears (not file locations)."""
    keep = {
        "version": sb["version"],
        "topic": sb["topic"],
        "canvas": sb["canvas"],
        "duration": sb["duration"],
        "narration": {k: sb["narration"][k] for k in ("text", "voice", "rate", "audio_sha256", "words", "segments")},
        "captions": sb["captions"],
        "characters": sb["characters"],
        "scenes": sb["scenes"],
        "music": sb.get("music"),
    }
    if sb["version"] == 2:  # v1 hashes stay exactly as they were
        keep.update({k: sb.get(k) for k in V2_KEYS})
        keep["narration"].update({k: sb["narration"].get(k) for k in V2_NARRATION_KEYS})
    return sha256_text(canonical(keep))


def validate(sb):
    """Raise StoryboardError when the storyboard is malformed or timings are inconsistent."""
    if not isinstance(sb, dict):
        raise StoryboardError("Storyboard must be an object.")
    if sb.get("version") not in SUPPORTED_VERSIONS:
        raise StoryboardError(f"Unsupported storyboard version {sb.get('version')!r}; expected one of {SUPPORTED_VERSIONS}.")
    if sb["version"] == 1 and (any(k in sb for k in V2_KEYS) or any(k in sb.get("narration", {}) for k in V2_NARRATION_KEYS)
                               or any("visual" in s for s in sb.get("scenes", []))):
        raise StoryboardError("Version 1 storyboards cannot carry version 2 fields.")
    if sb["version"] == 2:
        if "language" in sb and sb["language"] not in ("en", "hi"):
            raise StoryboardError(f"Unsupported language {sb['language']!r}.")
        for s in sb.get("scenes", []):
            if "visual" in s and not isinstance(s["visual"], dict):
                raise StoryboardError(f"Scene {s.get('id')} visual must be an object.")
    for key in ("job_id", "topic", "canvas", "duration", "narration", "captions", "characters", "scenes"):
        if key not in sb:
            raise StoryboardError(f"Storyboard is missing '{key}'.")
    if sb.get("music"):
        raise StoryboardError("Music is not allowed in this storyboard version.")
    dur = float(sb["duration"])
    nar = sb["narration"]
    for key in ("text", "voice", "audio_sha256", "words", "segments"):
        if key not in nar:
            raise StoryboardError(f"Narration is missing '{key}'.")
    prev = 0.0
    for cue in sb["captions"]:
        if not 0 <= cue["start"] < cue["end"] <= dur + 1e-6:
            raise StoryboardError(f"Caption cue outside the timeline: {cue}")
        if cue["start"] < prev - 1e-6:
            raise StoryboardError("Caption cues overlap or are out of order.")
        prev = cue["end"]
    scenes = sb["scenes"]
    if not scenes:
        raise StoryboardError("Storyboard has no scenes.")
    t = 0.0
    for scene in scenes:
        if abs(scene["start"] - t) > 1e-3 or scene["end"] <= scene["start"]:
            raise StoryboardError(f"Scene {scene.get('id')} is not contiguous with the previous scene.")
        t = scene["end"]
    if abs(t - dur) > 1e-3:
        raise StoryboardError("Scenes must cover the whole duration.")
    last_word = nar["words"][-1]["end"] if nar["words"] else 0
    if last_word > dur + 1e-6:
        raise StoryboardError("Narration is longer than the storyboard duration.")
    return True
