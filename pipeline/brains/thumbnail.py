"""Thumbnail brain (plan.md 6.6): one idea, 2-4 words, strong contrast, the channel's look.

Per ready director: concept (optional: llm_concept, then rule_concept) -> frame_scout (frames sampled every 0.25 s,
scored by sharpness, luma contrast and centre edge density, at least 0.3 s away from scene cuts; the stickman
director also gets a dedicated `thumb_hero` frame) -> compose (Pillow, 1280x720 plus 1080x1920, at most 2 MB, text on
a panel with a stroke and shadow, 6% margins, nothing in the bottom-right duration-badge corner) -> judge (WCAG
contrast >= 4.5 against the pixels behind the text, text height >= 8% of the image height, OCR of a 168x94 copy when
pytesseract and tesseract are installed, clutter below a limit). The judge's top variant is `chosen_by: judge`; the
owner can override it from the Pages card (director-thumbnail.yml).

Artifact output/previews/<job>/brains/thumbnail.json: {"directors": {name: <thumbnails schema> + "video_sha256"}}.
Images: output/previews/<job>/<director>/thumb_<id>_1280x720.jpg and thumb_<id>_1080x1920.jpg.
"""
import difflib
import hashlib
import io
import json
import pathlib
import re
import shutil
import subprocess
import tempfile

from pipeline import config
from pipeline.brains import schemas
from pipeline.brains.core import Agent, AgentError, NeedsAttention, Slot, run_slot
from pipeline.brains.llm import ask

KIT_FILE = config.ROOT / "assets" / "brand" / "kit.json"
H_SIZE, V_SIZE = (1280, 720), (1080, 1920)
MAX_BYTES = 2 * 1024 * 1024
MIN_CONTRAST, MIN_TEXT_PCT, MAX_CLUTTER = 4.5, 8.0, 0.16
SMALL = (168, 94)
CUT_GAP = 0.3
EVERY = 0.25
LAYOUTS = ("subject_right", "subject_left", "center_object", "split")
STOP = set("""the a an and or of to in on for with is are was were it its it's this that these those you your we our they
their be been has have had do does did not no but so as at by from about into than then there here what which who whom
how why when where can could will would just very more most some any all one's each other only also even still""".split())
NUMBER_WORDS = set("""two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen
eighteen nineteen twenty thirty forty fifty hundred thousand million billion trillion half double triple""".split())


def load_kit(path=None):
    return json.loads(pathlib.Path(path or KIT_FILE).read_text(encoding="utf-8"))


def is_hindi(text):
    return any("\u0900" <= ch <= "\u097f" for ch in str(text or ""))


def font_file(language, text=""):
    """Bundled OFL font from the brand kit (Devanagari for Hindi text), else a system bold font."""
    rel = load_kit()["fonts"]["hi" if language == "hi" or is_hindi(text) else "en"]
    p = config.ROOT / rel
    if p.exists():
        return str(p)
    from pipeline.thumbnail import _bold_font_file
    return _bold_font_file(text)


def clean_text(text):
    """Letters, digits, spaces and a few marks only: never emoji (font gaps)."""
    t = re.sub(r"[^\w\s'%!?\-\u0900-\u097f]", " ", str(text or ""), flags=re.U)
    return " ".join(t.replace("_", " ").split())


# ---------------- concept ----------------

def _palette(kit, rng, avoid=None):
    choices = [p for p in kit["palettes"] if p["name"] != avoid] or kit["palettes"]
    p = rng.choice(choices)
    return {"bg": p["bg"], "accent": p["accent"], "text": p["text"]}, p["name"]


def overlay_problems(text, title):
    t = clean_text(text)
    words = t.split()
    if not 1 <= len(words) <= 4:
        return "overlay text must be 1-4 words"
    if len(t) > 22:
        return "overlay text is longer than 22 characters"
    if title and t.casefold() == clean_text(title).casefold():
        return "overlay text repeats the title"
    return None


def rule_concept(brief, script, title=None, rng=None, kit=None):
    """The two most striking words of the hook: a number first, then the longest proper or content nouns."""
    import random
    rng = rng or random.Random(0)
    kit = kit or load_kit()
    hook = script["beats"][0]["text"]
    lang = script.get("language", "en")
    tokens = re.findall(r"[\w'\u0900-\u097f]+", hook, flags=re.U)
    nums = [t for t in tokens if t.isdigit() or t.lower() in NUMBER_WORDS]
    nouns = [t for t in tokens if t.lower() not in STOP and t.lower() not in NUMBER_WORDS and (len(t) > 3 or is_hindi(t))]
    ranked = sorted(dict.fromkeys(nouns), key=lambda w: (not w[:1].isupper() or w == tokens[0], -len(w)))
    picks = nums[:1] + [w for w in ranked if w.lower() not in {n.lower() for n in nums[:1]}]
    if len(picks) < 2:
        picks += [w for w in clean_text(brief["topic"]).split() if w.lower() not in STOP][-1:]
    picks = list(dict.fromkeys(picks))[:2] or [clean_text(brief["topic"]).split()[0]]
    text = " ".join(picks)
    while len(text) > 22 and len(picks) > 1:
        picks = sorted(picks, key=len)[:1] if len(picks) == 2 else picks[:-1]
        text = " ".join(picks)
    text = text[:22].strip()
    if lang == "en":
        text = text.upper()
    if title and text.casefold() == clean_text(title).casefold():
        text = (text.split()[0] + " ?") if len(text) < 20 else text.split()[0]
    palette, _ = _palette(kit, rng)
    return {"overlay_text": text, "emotion": script["beats"][0].get("emotion", "curious")[:20],
            "focal": clean_text(brief["topic"])[:40] or "subject", "palette": palette, "layout": "subject_right"}


def llm_concept_agent(router, brief, script, title, rng, kit):
    def fn(ctx, data, feedback):
        res = ask(router, "complete", ctx, "thumbnail", "concept", "creative", [
            {"role": "system", "content": "You design YouTube thumbnails. Overlay text: 2 to 4 words, at most 22 characters, "
             "must not repeat the title, must not promise anything the video does not show. No emoji. Answer in JSON."},
            {"role": "user", "content": f"Title: {title}\nTopic: {brief['topic']}\nAngle: {brief['angle']}\n"
             f"Hook: {script['beats'][0]['text']}\n" + (f"Fix this: {feedback}\n" if feedback else "") +
             "JSON: {\"concepts\": [{\"overlay_text\": str, \"emotion\": str, \"focal\": str}], \"best\": index}"}],
            validator=lambda o: None if isinstance(o.get("concepts"), list) and o["concepts"] and isinstance(o.get("best"), int)
            and 0 <= o["best"] < len(o["concepts"]) else "need concepts and a best index")
        c = res["concepts"][res["best"]]
        text = clean_text(c.get("overlay_text"))
        problem = overlay_problems(text, title)
        if problem or len(text.split()) < 2:
            raise AgentError("invalid", problem or "overlay text needs 2-4 words")
        palette, _ = _palette(kit, rng)
        return {"overlay_text": text.upper() if script.get("language", "en") == "en" else text,
                "emotion": clean_text(c.get("emotion"))[:20] or "curious", "focal": clean_text(c.get("focal"))[:40] or brief["topic"][:40],
                "palette": palette, "layout": "subject_right"}
    return Agent("llm_concept", fn, provider="llm")


def concept(ctx, brief, script, cfg=None, router=None, title=None):
    from pipeline.brains import config as bcfg
    kit = load_kit()
    rng = ctx.rng("thumbnail", "concept")
    registry = {"llm_concept": llm_concept_agent(router, brief, script, title, rng, kit),
                "rule_concept": Agent("rule_concept", lambda c, d, f: rule_concept(brief, script, title, rng, kit), provider="local")}
    cfg = cfg or {}
    if "thumbnail.concept" in (cfg.get("slots") or {}):
        slot = bcfg.slot_from_config(cfg, "thumbnail.concept", registry)
    else:
        slot = Slot("concept", [registry["llm_concept"], registry["rule_concept"]], required=False)
    slot.validator = lambda c: overlay_problems(c.get("overlay_text"), title) if isinstance(c, dict) else "not a concept"
    return run_slot(ctx, "thumbnail", slot, brief) or rule_concept(brief, script, title, rng, kit)


# ---------------- frame scout ----------------

def _edges(gray):
    from PIL import ImageFilter
    return gray.filter(ImageFilter.FIND_EDGES)


def frame_scores(gray):
    from PIL import ImageStat
    e = _edges(gray)
    w, h = gray.size
    centre = e.crop((w // 4, h // 4, 3 * w // 4, 3 * h // 4))
    return {"sharpness": ImageStat.Stat(e).var[0], "contrast": ImageStat.Stat(gray).stddev[0],
            "centre_edges": ImageStat.Stat(centre).mean[0] / 255.0}


def sample_frames(video, every=EVERY, size=(216, 384)):
    """[(t, grayscale small frame)] every `every` seconds (ffmpeg fps filter)."""
    from PIL import Image
    d = pathlib.Path(tempfile.mkdtemp(prefix="yasgu_scout_"))
    try:
        subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-i", str(video), "-vf",
                        f"fps={1 / every:g},scale={size[0]}:{size[1]}", str(d / "f%05d.png")],
                       check=True, timeout=600, stdin=subprocess.DEVNULL, capture_output=True)
        out = []
        for i, f in enumerate(sorted(d.glob("f*.png"))):
            with Image.open(f) as im:
                out.append((round(i * every, 2), im.convert("L").copy()))
        return out
    finally:
        shutil.rmtree(d, ignore_errors=True)


def scout(frames, duration, boundaries, top=3, min_gap=1.0):
    """Best frame times: away from cuts and the ends, ranked by a normalised mix of the three scores."""
    usable = [(t, frame_scores(g)) for t, g in frames
              if CUT_GAP <= t <= duration - CUT_GAP and all(abs(t - b) >= CUT_GAP for b in boundaries)]
    if not usable:
        return [round(duration / 2, 2)]
    peak = {k: max(s[k] for _, s in usable) or 1.0 for k in ("sharpness", "contrast", "centre_edges")}
    ranked = sorted(usable, key=lambda x: -(0.4 * x[1]["sharpness"] / peak["sharpness"] + 0.3 * x[1]["contrast"] / peak["contrast"]
                                            + 0.3 * x[1]["centre_edges"] / peak["centre_edges"]))
    picked = []
    for t, _ in ranked:
        if all(abs(t - p) >= min_gap for p in picked):
            picked.append(t)
        if len(picked) >= top:
            break
    return picked


def grab(video, t):
    from PIL import Image
    from pipeline.thumbnail import _grab_frame
    return Image.open(io.BytesIO(_grab_frame(video, t, V_SIZE[0], V_SIZE[1]))).convert("RGB")


def hero_frame(sb, palette, work):
    """A dedicated stickman frame from the `thumb_hero` template (big mascot, one prop, flat background)."""
    from PIL import Image
    from pipeline.directors import stickman
    stickman.check_ready()
    board = json.loads(json.dumps(sb))
    props = [((s.get("visual") or {}).get("prop")) for s in board["scenes"]]
    prop = next((p for p in props if p), None)
    for s in board["scenes"]:
        s["stickman"]["template"] = "thumb_hero"
        s["visual"] = {"bg": palette["accent"], **({"prop": prop} if prop else {})}
    work.mkdir(parents=True, exist_ok=True)
    path = work / "hero_board.json"
    path.write_text(json.dumps(board), encoding="utf-8")
    first = board["scenes"][0]
    t = round(first["start"] + min(1.0, (first["end"] - first["start"]) * 0.6), 2)
    r = subprocess.run([stickman.node_bin(), str(stickman.NODE_DIR / "render.js"), str(path), str(work / "unused.mp4"),
                        config.ffmpeg_bin(), "--frames", str(work / "hero"), f"{t:.2f}"], capture_output=True, text=True, timeout=300)
    png = work / "hero" / f"t{t:.2f}.png"
    if r.returncode != 0 or not png.exists():
        raise RuntimeError(f"hero frame failed: {r.stderr[-200:]}")
    with Image.open(png) as im:
        return im.convert("RGB").copy()


# ---------------- compose ----------------

def _rgb(hexcolor):
    h = hexcolor.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _wrap(draw, text, font, width):
    lines, cur = [], ""
    for w in text.split():
        trial = (cur + " " + w).strip()
        if not cur or draw.textlength(trial, font=font) <= width:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    return lines + ([cur] if cur else [])


def _fit(draw, text, font_path, box_w, box_h, start, min_size=28):
    from PIL import ImageFont
    size = start
    while True:
        font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default()
        lines = _wrap(draw, text, font, box_w)
        tops = [draw.textbbox((0, 0), ln, font=font) for ln in lines] or [(0, 0, 0, size)]
        line_h = int(max(b[3] - b[1] for b in tops) * 1.12)
        if size <= min_size or (len(lines) <= 3 and all(draw.textlength(ln, font=font) <= box_w for ln in lines)
                                and line_h * len(lines) <= box_h):
            return font, lines[:3], line_h
        size -= 6


def compose(frame, concept_, language="en", size=H_SIZE, layout=None, panel=True, font_scale=1.0, kit=None):
    """One thumbnail image. Returns (image, info) where info has the text box, the image behind the text (for the
    judge), the text colour and the measured glyph height."""
    from PIL import Image, ImageDraw, ImageFilter, ImageOps
    kit = kit or load_kit()
    W, H = size
    layout = layout or concept_.get("layout", "subject_right")
    pal = {k: _rgb(v) for k, v in concept_["palette"].items()}
    mx, my = int(W * kit.get("margin_pct", 6) / 100), int(H * kit.get("margin_pct", 6) / 100)
    base = ImageOps.fit(frame, size, Image.LANCZOS)
    if W > H:
        img = Image.blend(base.filter(ImageFilter.GaussianBlur(22)), Image.new("RGB", size, pal["bg"]), 0.55)
        sh = H - 2 * my
        sw = int(sh * frame.width / frame.height)
        subject = frame.resize((sw, sh), Image.LANCZOS)
        right = layout in ("subject_right", "center_object")
        sx = W - mx - sw - 40 if right else mx
        sy = my
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rectangle([sx + 14, sy + 14, sx + sw + 14, sy + sh + 14], fill=(0, 0, 0, 150))
        img = Image.alpha_composite(img.convert("RGBA"), shadow.filter(ImageFilter.GaussianBlur(10))).convert("RGB")
        ImageDraw.Draw(img).rectangle([sx - 8, sy - 8, sx + sw + 7, sy + sh + 7], fill=(255, 255, 255))
        img.paste(subject, (sx, sy))
        box = (mx, my + 40, sx - mx // 2, H - my) if right else (sx + sw + mx // 2 + 8, my + 40, W - mx, H - my)
        start = int(H * 0.2 * font_scale)
    else:
        img = base.copy()
        box = (mx, my + 80, W - mx, int(H * 0.42))
        start = int(H * 0.085 * font_scale)
    draw = ImageDraw.Draw(img)
    text = clean_text(concept_["overlay_text"])
    font, lines, line_h = _fit(draw, text, font_file(language, text), box[2] - box[0] - 40, box[3] - box[1] - 40, start,
                               min_size=max(8, int(start * 0.3)) if font_scale < 1 else 28)
    total = line_h * len(lines)
    y0 = box[1] + max(0, (box[3] - box[1] - total) // 2) if W > H else box[1]
    tx0 = box[0] + 20
    # place each line by its real ink box (display fonts sit far below their nominal top)
    spots = []
    for i, ln in enumerate(lines):
        bb = draw.textbbox((0, 0), ln, font=font)
        spots.append((ln, tx0 - bb[0], y0 + i * line_h - bb[1], bb))
    ink = [(x + bb[0], y + bb[1], x + bb[2], y + bb[3]) for ln, x, y, bb in spots]
    pad = max(16, line_h // 6)
    tb = (int(min(b[0] for b in ink) - pad), int(min(b[1] for b in ink) - pad),
          int(max(b[2] for b in ink) + pad), int(max(b[3] for b in ink) + pad))
    if panel:
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        ImageDraw.Draw(layer).rounded_rectangle(tb, radius=18, fill=pal["bg"] + (215,))
        img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
        draw = ImageDraw.Draw(img)
        draw.rectangle([tb[0], tb[3] - 8, tb[0] + int((tb[2] - tb[0]) * 0.35), tb[3]], fill=pal["accent"])
    behind = img.crop(tb)
    glyph_h = 0
    stroke = max(2, int(line_h * 0.05))
    for ln, x, y, bb in spots:
        draw.text((x + 5, y + 5), ln, font=font, fill=(0, 0, 0))
        draw.text((x, y), ln, font=font, fill=pal["text"], stroke_width=stroke, stroke_fill=(0, 0, 0))
        glyph_h = max(glyph_h, bb[3] - bb[1])
    wm = (kit.get("watermark") or {}).get("text")
    if wm:
        from PIL import ImageFont
        wf = ImageFont.truetype(font_file("en", wm), max(14, int(H * 0.028))) if font_file("en", wm) else ImageFont.load_default()
        wx = mx // 2 if not (W > H and layout in ("subject_left", "split")) else W - mx // 2 - int(draw.textlength(wm, font=wf))
        draw.text((wx, my // 3), wm, font=wf, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
    return img, {"text_box": tb, "behind": behind, "text_rgb": pal["text"], "glyph_h": glyph_h, "lines": lines}


def save_jpeg(img, path, max_bytes=MAX_BYTES):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for q in (90, 84, 76, 68, 60, 50, 40):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q, optimize=True)
        if buf.tell() <= max_bytes:
            path.write_bytes(buf.getvalue())
            return path
    raise ValueError(f"{path.name} cannot be saved under {max_bytes} bytes")


# ---------------- judge ----------------

def _lum(rgb):
    def ch(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb[:3]
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast_ratio(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def text_contrast(text_rgb, behind):
    """WCAG contrast of the text colour against the pixels behind it: the 10th percentile (worst areas count)."""
    small = behind.convert("RGB").resize((max(1, behind.width // 4), max(1, behind.height // 4)))
    raw = small.tobytes()
    ratios = sorted(contrast_ratio(text_rgb, raw[i:i + 3]) for i in range(0, len(raw), 3))
    return round(ratios[len(ratios) // 10], 2)


def clutter(img):
    from PIL import ImageStat
    return round(ImageStat.Stat(_edges(img.convert("L").resize((320, 180)))).mean[0] / 255.0, 3)


def ocr(img):
    """Text read from a 168x94 copy (scaled back up so tesseract can work), or None when OCR is not installed."""
    try:
        import pytesseract
    except ImportError:
        return None
    from PIL import Image
    small = img.resize(SMALL, Image.LANCZOS).resize((SMALL[0] * 4, SMALL[1] * 4), Image.LANCZOS)
    try:
        # two page-segmentation modes: a text block, and sparse text (catches a line the block mode drops)
        return "\n".join(pytesseract.image_to_string(small, config=f"--psm {m}") for m in (6, 11))
    except Exception:  # noqa: BLE001 - tesseract binary missing or failing
        return None


def text_recovered(expected, got):
    want = [w for w in re.findall(r"\w+", expected.casefold(), flags=re.U) if len(w) >= 2]
    seen = re.findall(r"\w+", (got or "").casefold(), flags=re.U)
    return bool(want) and all(any(difflib.SequenceMatcher(None, w, s).ratio() >= 0.75 for s in seen) for w in want)


def judge(img, info, overlay_text, ocr_fn=ocr):
    """Deterministic scores for one 16:9 variant. Returns (scores, ocr_used)."""
    contrast = text_contrast(info["text_rgb"], info["behind"])
    pct = round(100.0 * info["glyph_h"] / img.height, 1)
    read = ocr_fn(img) if ocr_fn else None
    legible = text_recovered(overlay_text, read) if read is not None else (contrast >= MIN_CONTRAST and pct >= MIN_TEXT_PCT)
    return {"contrast": contrast, "text_height_pct": min(100.0, pct), "legible_small": bool(legible),
            "clutter": min(1.0, clutter(img))}, read is not None


def passes(scores):
    return (scores["contrast"] >= MIN_CONTRAST and scores["text_height_pct"] >= MIN_TEXT_PCT and scores["legible_small"]
            and scores["clutter"] <= MAX_CLUTTER)


def rank(scores):
    return (passes(scores), scores["legible_small"], min(scores["contrast"], 12) / 12 + scores["text_height_pct"] / 20 - scores["clutter"])


# ---------------- the brain ----------------

def _sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def build_for(ctx, job, director, concept_, sb, language="en", ocr_fn=ocr, frames_fn=None, hero_fn=None, attempt=0):
    """attempt > 0 (a Critic retry) uses the next-best frames and other palettes."""
    frames_fn, hero_fn = frames_fn or sample_frames, hero_fn or hero_frame
    d = ctx.job_dir
    r = job["renders"][director]
    video = d / r["video_path"]
    boundaries = [s["start"] for s in sb["scenes"][1:]]
    kit = load_kit()
    rng = ctx.rng("thumbnail", f"{director}:{attempt}")
    sources = []
    if director == "stickman":
        try:
            sources.append(("hero", hero_fn(sb, concept_["palette"], d / director / "thumb_work")))
        except Exception as e:  # noqa: BLE001 - the scouted frames still make thumbnails
            ctx.record(brain="thumbnail", slot="frame_scout", agent="thumb_hero", provider="local", status="fatal", note=str(e))
    want = 3 - len(sources)
    times = scout(frames_fn(video), float(r.get("duration") or sb["duration"]), boundaries, top=want * (attempt + 1))
    times = times[-want:] if len(times) > want else times
    sources += [(f"t{t}", grab(video, t)) for t in times]
    ctx.record(brain="thumbnail", slot="frame_scout", agent="frame_scout", provider="local", status="ok",
               note=f"{director}: {[s for s, _ in sources]}")
    first = concept_.get("layout") if concept_.get("layout") in LAYOUTS else "subject_right"
    layouts = ["center_object" if sources[0][0] == "hero" else first, "subject_left" if first != "subject_left" else "subject_right", first]
    variants, ocr_used = [], False
    for i, (_, frame) in enumerate(sources[:3]):
        vid = "abc"[i]
        c = dict(concept_)
        if i or attempt:
            c["palette"], _ = _palette(kit, rng)
        img, info = compose(frame, c, language, H_SIZE, layout=layouts[i], kit=kit)
        vimg, _ = compose(frame, c, language, V_SIZE, kit=kit)
        scores, used = judge(img, info, c["overlay_text"], ocr_fn)
        ocr_used = ocr_used or used
        f = save_jpeg(img, d / director / f"thumb_{vid}_1280x720.jpg")
        v = save_jpeg(vimg, d / director / f"thumb_{vid}_1080x1920.jpg")
        variants.append({"id": vid, "file": f.name, "vertical": v.name, "sha256": _sha(f), "scores": scores})
    ctx.record(brain="thumbnail", slot="compose", agent="pillow_compose", provider="local", status="ok", note=f"{len(variants)} variants")
    best = max(variants, key=lambda v: rank(v["scores"]))
    ctx.record(brain="thumbnail", slot="judge", agent="rule_judge", provider="local",
               status="ok" if passes(best["scores"]) else "invalid", note=f"ocr: {'tesseract' if ocr_used else 'unavailable'}")
    if not passes(best["scores"]):
        raise NeedsAttention(f"thumbnail: no {director} variant passed the judge ({best['scores']})", "thumbnail", "judge")
    art = {"concept": {k: concept_[k] for k in ("overlay_text", "emotion", "focal", "palette", "layout")}, "variants": variants,
           "chosen": best["id"], "chosen_by": "judge"}
    problem = schemas.validate("thumbnails", art)
    if problem:
        raise NeedsAttention(f"thumbnail: {problem}", "thumbnail", "compose")
    return {**art, "video_sha256": r["sha256"]}


def public(art):
    """Manifest-safe part: ids, hashes, scores and the choice. No paths."""
    return {"chosen": art["chosen"], "chosen_by": art["chosen_by"], "judge_pick": art["chosen"], "overlay_text": art["concept"]["overlay_text"],
            "variants": [{"id": v["id"], "sha256": v["sha256"], "scores": v["scores"]} for v in art["variants"]]}


def load(job_dir):
    p = pathlib.Path(job_dir) / "brains" / "thumbnail.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("directors", {}) if p.exists() else {}
    except ValueError:
        return {}


def for_render(job_dir, director, video_sha256):
    """The thumbnails made for exactly this video (a regenerated video does not inherit old thumbnails)."""
    art = load(job_dir).get(director)
    return art if art and art.get("video_sha256") == video_sha256 else None


def after_render(ctx, job, brief=None, script=None, story=None, cfg=None, router=None, only=None, feedback=None, styles=None,
                 title_exemplars=None, **tools):
    sb = json.loads((ctx.job_dir / "storyboard.json").read_text(encoding="utf-8"))
    language = (script or {}).get("language") or sb.get("language") or "en"
    title = (script or {}).get("title_working")
    c = concept(ctx, brief, script, cfg=cfg, router=router, title=title)
    if styles and styles.get("thumb_layout") in LAYOUTS:  # Memory brain's style_bandit choice
        c = {**c, "layout": styles["thumb_layout"]}
    done = load(ctx.job_dir)
    attempts = getattr(ctx, "thumbnail_attempts", {})
    ctx.thumbnail_attempts = attempts
    for director, r in job["renders"].items():
        if r.get("status") != "preview_ready" or (only and director not in only):
            continue
        try:
            attempts[director] = attempts.get(director, -1) + 1
            done[director] = build_for(ctx, job, director, c, sb, language, attempt=attempts[director], **tools)
        except (NeedsAttention, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
            done.pop(director, None)
            ctx.flag(f"degraded:thumbnail.{director}")
            ctx.record(brain="thumbnail", slot="publish", agent="thumbnail", provider="local", status="fatal",
                       note=f"{director}: {getattr(e, 'reason', e)}")
    ctx.write_json(ctx.artifact_path("thumbnail"), {"directors": done})
    return {"thumbnails": {d: public(a) for d, a in done.items()}}
