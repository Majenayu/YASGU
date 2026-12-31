"""Artifact schemas (plan.md section 6) and a small strict validator (no external dependency).

Supported keywords: type, properties, required, additionalProperties (False or a schema), items, enum, const,
minLength, maxLength, minimum, maximum, minItems, maxItems, pattern. Objects default to additionalProperties False.
validate(name, obj) returns None when valid, else a short message naming the path (used as repair feedback).
"""
import re

_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}

S = {"type": "string"}
HTTPS = {"type": "string", "pattern": r"^https://\S+$", "maxLength": 500}
EMOTIONS = ["curious", "surprised", "calm", "warm", "urgent"]


def _num(**kw):
    return {"type": "number", **kw}


def _int(**kw):
    return {"type": "integer", **kw}


def _obj(props, required=None, extra=False):
    return {"type": "object", "properties": props, "required": list(props) if required is None else required,
            "additionalProperties": extra}


def _arr(items, **kw):
    return {"type": "array", "items": items, **kw}


BRIEF = _obj({
    "brief_id": {"type": "string", "pattern": r"^b-\d{8}-\d{2}$"},
    "niche": {"type": "string", "minLength": 1, "maxLength": 40},
    "language": {"enum": ["en", "hi"]},
    "topic": {"type": "string", "minLength": 3, "maxLength": 70},
    "angle": {"type": "string", "minLength": 5, "maxLength": 240},
    "why_now": {"type": "string", "maxLength": 240},
    "format": {"enum": ["explainer", "myth_bust", "story", "list"]},
    "target_seconds": _num(minimum=15, maximum=60),
    "hooks": _arr({"type": "string", "minLength": 3, "maxLength": 120}, minItems=1, maxItems=6),
    "facts": _arr(_obj({"claim": {"type": "string", "minLength": 3, "maxLength": 300}, "source_url": HTTPS,
                        "source_title": {"type": "string", "minLength": 1, "maxLength": 200},
                        "quote": {"type": "string", "minLength": 3, "maxLength": 200}}), minItems=1, maxItems=8),
    "visual_plan": _obj({"realistic_feasible": {"type": "boolean"}, "probe_hits": _int(minimum=0),
                         "stickman_ok": {"type": "boolean"}}),
    "risk_flags": _arr({"type": "string", "maxLength": 80}, maxItems=10),
})

SCRIPT = _obj({
    "language": {"enum": ["en", "hi"]},
    "title_working": {"type": "string", "minLength": 3, "maxLength": 100},
    "beats": _arr(_obj({
        "id": {"type": "string", "pattern": r"^b\d{1,2}$"},
        "role": {"enum": ["hook", "setup", "reveal", "payoff", "cta"]},
        "text": {"type": "string", "minLength": 2, "maxLength": 400},
        "claims": _arr(_obj({"text": {"type": "string", "minLength": 2, "maxLength": 300},
                             "fact_index": _int(minimum=0)}), maxItems=6),
        "emotion": {"enum": EMOTIONS},
        "pace": {"enum": ["slow", "normal", "fast"]},
        "pause_after_ms": _int(minimum=0, maximum=1500)}), minItems=2, maxItems=12),
    "word_count": _int(minimum=10, maximum=250),
    "est_seconds": _num(minimum=10, maximum=70),
    "lint": _obj({"avg_sentence_words": _num(minimum=0), "banned_hits": _arr({"type": "string"})}),
})

VOICE = _obj({
    "persona": _obj({"engine": {"enum": ["edge_tts", "kokoro", "indic_parler"]}, "voice": {"type": "string", "minLength": 2},
                     "base_rate": {"type": "string", "pattern": r"^[+-]\d{1,2}%$"},
                     "base_pitch": {"type": "string", "pattern": r"^[+-]\d{1,2}Hz$"}}),
    "utterances": _arr(_obj({"id": {"type": "string"}, "beat": {"type": "string"}, "text": {"type": "string", "minLength": 1},
                             "rate": {"type": "string", "pattern": r"^[+-]\d{1,2}%$"},
                             "pitch": {"type": "string", "pattern": r"^[+-]\d{1,2}Hz$"},
                             "volume": {"type": "string", "pattern": r"^[+-]\d{1,2}%$"},
                             "pause_before_ms": _int(minimum=0, maximum=2000), "pause_after_ms": _int(minimum=0, maximum=2000),
                             "start": _num(minimum=0), "end": _num(minimum=0)}), minItems=1),
    "audio_file": {"type": "string", "pattern": r"^[\w.-]+$"},
    "audio_sha256": {"type": "string", "pattern": r"^[0-9a-f]{64}$"},
    "words": _arr(_obj({"word": {"type": "string", "minLength": 1}, "start": _num(minimum=0), "end": _num(minimum=0)}), minItems=1),
    "lufs": _num(minimum=-40, maximum=0), "true_peak_db": _num(minimum=-40, maximum=0),
    "engine_notes": _arr({"type": "string", "maxLength": 300}),
})

THUMBNAILS = _obj({
    "concept": _obj({"overlay_text": {"type": "string", "minLength": 1, "maxLength": 22},
                     "emotion": {"type": "string", "maxLength": 20}, "focal": {"type": "string", "maxLength": 40},
                     "palette": _obj({"bg": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
                                      "accent": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
                                      "text": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"}}),
                     "layout": {"enum": ["subject_right", "subject_left", "center_object", "split"]}}),
    "variants": _arr(_obj({"id": {"type": "string", "pattern": "^[a-z]$"}, "file": {"type": "string", "pattern": r"^[\w.-]+\.jpg$"},
                           "vertical": {"type": "string", "pattern": r"^[\w.-]+\.jpg$"},
                           "sha256": {"type": "string", "pattern": r"^[0-9a-f]{64}$"},
                           "scores": _obj({"contrast": _num(minimum=0), "text_height_pct": _num(minimum=0, maximum=100),
                                           "legible_small": {"type": "boolean"}, "clutter": _num(minimum=0, maximum=1)})}),
                     minItems=1, maxItems=3),
    "chosen": {"type": "string", "pattern": "^[a-z]$"},
    "chosen_by": {"enum": ["judge", "owner"]},
})

PACKAGING = _obj({
    "channel": {"type": "string", "minLength": 1}, "title": {"type": "string", "minLength": 3, "maxLength": 100},
    "description": {"type": "string", "maxLength": 5000}, "hashtags": _arr({"type": "string", "pattern": r"^#\S+$"}, maxItems=3),
    "tags": _arr({"type": "string", "maxLength": 50}, maxItems=15), "thumbnail_text": {"type": "string", "maxLength": 40},
    "watermark": {"type": "string"}, "privacy": {"enum": ["public", "private", "unlisted"]},
    "made_for_kids": {"type": "boolean"}, "category_id": {"type": "string", "pattern": r"^\d+$"},
    "title_candidates": _arr({"type": "string", "maxLength": 100}, maxItems=8),
    "sources": _arr(_obj({"title": {"type": "string", "maxLength": 200}, "url": HTTPS}), maxItems=10),
    "language": {"enum": ["en", "hi"]},
})
PACKAGING["required"] = [k for k in PACKAGING["properties"] if k != "language"]

QA_REPORT = _obj({
    "verdict": {"enum": ["pass", "retry", "needs_attention"]},
    "retry": {"anyOf": [{"type": "null"}, _obj({"brain": {"type": "string"}, "reason": {"type": "string", "maxLength": 300}})]},
    "scores": {"type": "object", "additionalProperties": _num(minimum=0, maximum=100), "properties": {}, "required": []},
    "findings": _arr({"type": "string", "maxLength": 300}, maxItems=30),
})

SCHEMAS = {"brief": BRIEF, "script": SCRIPT, "voice": VOICE, "thumbnails": THUMBNAILS, "packaging": PACKAGING,
           "qa_report": QA_REPORT}


def _check(schema, obj, path):
    if "anyOf" in schema:
        errors = [_check(s, obj, path) for s in schema["anyOf"]]
        return None if any(e is None for e in errors) else errors[0]
    if "const" in schema and obj != schema["const"]:
        return f"{path}: must be {schema['const']!r}"
    if "enum" in schema and obj not in schema["enum"]:
        return f"{path}: must be one of {schema['enum']}"
    t = schema.get("type")
    if t == "number":
        if isinstance(obj, bool) or not isinstance(obj, (int, float)):
            return f"{path}: must be a number"
    elif t == "integer":
        if isinstance(obj, bool) or not isinstance(obj, int):
            return f"{path}: must be an integer"
    elif t is not None and not isinstance(obj, _TYPES[t]):
        return f"{path}: must be {t}"
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        if "minimum" in schema and obj < schema["minimum"]:
            return f"{path}: must be >= {schema['minimum']}"
        if "maximum" in schema and obj > schema["maximum"]:
            return f"{path}: must be <= {schema['maximum']}"
    if isinstance(obj, str):
        if len(obj) < schema.get("minLength", 0):
            return f"{path}: too short (min {schema['minLength']})"
        if "maxLength" in schema and len(obj) > schema["maxLength"]:
            return f"{path}: too long (max {schema['maxLength']})"
        if "pattern" in schema and not re.search(schema["pattern"], obj):
            return f"{path}: does not match {schema['pattern']}"
    if isinstance(obj, list):
        if len(obj) < schema.get("minItems", 0):
            return f"{path}: needs at least {schema['minItems']} items"
        if "maxItems" in schema and len(obj) > schema["maxItems"]:
            return f"{path}: at most {schema['maxItems']} items"
        for i, item in enumerate(obj):
            if "items" in schema:
                e = _check(schema["items"], item, f"{path}[{i}]")
                if e:
                    return e
    if isinstance(obj, dict) and (t == "object" or "properties" in schema):
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in obj:
                return f"{path}: missing {k!r}"
        extra = schema.get("additionalProperties", False)
        for k, v in obj.items():
            if k in props:
                e = _check(props[k], v, f"{path}.{k}")
            elif extra is False:
                return f"{path}: unexpected key {k!r}"
            elif isinstance(extra, dict):
                e = _check(extra, v, f"{path}.{k}")
            else:
                e = None
            if e:
                return e
    return None


def validate(name, obj):
    """None when obj matches schema `name`, else a one-line problem description."""
    if name not in SCHEMAS:
        raise KeyError(f"Unknown schema {name!r}")
    return _check(SCHEMAS[name], obj, name)


def validator(name):
    """Slot validator for core.Slot(validator=...)."""
    return lambda obj: validate(name, obj)
