"""Deterministic script linters and TTS normalisation (plan.md 6.2).

lint_script(text, language="en") -> {"ok": bool, "problems": [...], "avg_sentence_words": float, "banned_hits": [...]}
normalize_for_tts(text) spells numbers and symbols out, so the voice engine returns one timed word per script token
(the storyboard requires that, plan.md 2.1).
"""
import json
import pathlib
import re

from pipeline import config

PRONUNCIATIONS = config.ROOT / "data" / "pronunciations.json"
BANNED = ("delve", "tapestry", "in conclusion", "it is important to note", "in today's video", "did you know",
          "unlock", "game-changer", "game changer", "let's dive in")
CONTRACTIONS = re.compile(r"\b\w+'(s|re|ve|ll|d|t|m)\b", re.I)
SYMBOLS = re.compile(r"[0-9%&$@#()\[\]{}<>*/+=_|~^\\]")
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
WORD = re.compile(r"[\w'’-]+", re.U)

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
SCALES = [(10 ** 12, "trillion"), (10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand")]


def number_words(n):
    """Integer to English words without hyphens or 'and' (one word per token): 73 -> 'seventy three'."""
    n = int(n)
    if n < 0:
        return "minus " + number_words(-n)
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("" if n % 10 == 0 else " " + ONES[n % 10])
    if n < 1000:
        return ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + number_words(n % 100))
    for size, word in SCALES:
        if n >= size:
            head, rest = divmod(n, size)
            return number_words(head) + " " + word + ("" if rest == 0 else " " + number_words(rest))
    raise ValueError(n)


def _decimal_words(text):
    whole, _, frac = text.partition(".")
    out = number_words(int(whole.replace(",", "") or 0))
    if frac:
        out += " point " + " ".join(ONES[int(d)] for d in frac)
    return out


def load_pronunciations(path=None):
    p = pathlib.Path(path or PRONUNCIATIONS)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except ValueError:
        return {}


def normalize_for_tts(text, pronunciations=None):
    """'73%' -> 'seventy three percent'; '$5' -> 'five dollars'; '&' -> 'and'; 'GIF' -> respelling from
    data/pronunciations.json. Removes emoji and brackets. Output has no digits or symbols."""
    prons = load_pronunciations() if pronunciations is None else pronunciations
    t = EMOJI.sub("", str(text))
    for word, spoken in sorted(prons.items(), key=lambda kv: -len(kv[0])):
        t = re.sub(rf"(?<![\w.]){re.escape(word)}(?!\w)", spoken, t)
    t = re.sub(r"\$\s?(\d[\d,]*(?:\.\d+)?)", lambda m: _decimal_words(m.group(1)) + " dollars", t)
    t = re.sub(r"(\d[\d,]*(?:\.\d+)?)\s?%", lambda m: _decimal_words(m.group(1)) + " percent", t)
    t = re.sub(r"(\d+)(st|nd|rd|th)\b", lambda m: _ordinal(int(m.group(1))), t)
    t = re.sub(r"\d[\d,]*(?:\.\d+)?", lambda m: _decimal_words(m.group(0)), t)
    t = t.replace("&", " and ").replace("%", " percent ").replace("+", " plus ").replace("=", " equals ")
    t = t.replace("@", " at ").replace("/", " or ")
    t = re.sub(r"[()\[\]{}<>*#_|~^\\$]", " ", t)
    t = re.sub(r"(?<=\w)-(?=\w)", " ", t)  # hyphenated words become separate tokens, like the TTS reads them
    return re.sub(r"\s+", " ", t).strip()


_ORD = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
        "twelve": "twelfth"}


def _ordinal(n):
    words = number_words(n).split()
    last = words[-1]
    if last in _ORD:
        words[-1] = _ORD[last]
    elif last.endswith("y"):
        words[-1] = last[:-1] + "ieth"
    else:
        words[-1] = last + "th"
    return " ".join(words)


def sentences(text):
    return [s.strip() for s in SENTENCE_SPLIT.split(str(text).strip()) if s.strip()]


def words(text):
    return WORD.findall(str(text))


def lint_script(text, language="en"):
    """Rules from plan.md 6.2. English-specific rules (contractions, 'you') apply only to language 'en'."""
    problems, ss = [], sentences(text)
    lens = [len(words(s)) for s in ss]
    avg = round(sum(lens) / len(lens), 2) if lens else 0.0
    low = " " + re.sub(r"\s+", " ", str(text).casefold().replace("’", "'")) + " "
    banned = [b for b in BANNED if re.search(rf"(?<![\w']){re.escape(b)}(?![\w'])", low)]
    if not ss:
        problems.append("empty script")
    else:
        if not 8 <= avg <= 14:
            problems.append(f"average sentence length {avg} words (want 8 to 14)")
        long_ = [i + 1 for i, n in enumerate(lens) if n > 22]
        if long_:
            problems.append(f"sentence(s) {long_} longer than 22 words")
        if min(lens) > 5:
            problems.append("no short sentence of 5 words or less")
        starts = [(words(s)[:1] or [""])[0].casefold() for s in ss]
        for i in range(len(starts) - 2):
            if starts[i] and starts[i] == starts[i + 1] == starts[i + 2]:
                problems.append(f"three sentences in a row start with {starts[i]!r}")
                break
    if banned:
        problems.append(f"banned phrase(s): {banned}")
    if SYMBOLS.search(str(text)) or EMOJI.search(str(text)):
        problems.append("digits or symbols left; run normalize_for_tts")
    if language == "en":
        if len(re.findall(r"\byou(r|'re|rs|rself)?\b", low)) < 2:
            problems.append("address the viewer as 'you' at least twice")
        if not CONTRACTIONS.search(str(text).replace("’", "'")):
            problems.append("no contractions; write it the way people speak")
    return {"ok": not problems, "problems": problems, "avg_sentence_words": avg, "banned_hits": banned}
