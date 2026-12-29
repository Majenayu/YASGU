"""Free documentary footage, source selection and vertical edits. No upload code."""
import re
import urllib.parse

import requests

from pipeline import config, quality, render, stock, topic_rules

# NASA Scientific Visualization Studio. Use the education footage only, no source
# audio, commercial endorsements, third-party music, people or logo slates.
BASE = "https://assets.science.nasa.gov/content/dam/science/cds/svs/"
GUIDE = "https://www.nasa.gov/nasa-brand-center/images-and-media/"
ASSETS = {
    "red": ("a000000/a004300/a004323/June2015LimbLoops_304A_1080p.mp4", 4323, "SDO • 304 Å", "Tom Bridgman / NASA GSFC / SDO • 304 Å"),
    "gold": ("a000000/a004300/a004323/June2015LimbLoops_171A_1080p30.mp4", 4323, "SDO • 171 Å", "Tom Bridgman / NASA GSFC / SDO • 171 Å"),
    "flare": ("a000000/a004300/a004309/Jan2012Flare_171A_stand_1080p30.mp4", 4309, "SDO • January 2012", "Tom Bridgman / NASA GSFC / SDO"),
    "earth": ("a030000/a030100/a030179/iss029_aurora_20110917_2304p.mp4", 30179, "ISS • Aurora Australis", "NASA / ISS / SVS"),
}

# Each shot specifies the source, a point along the action, and a horizontal
# focus measured across the source image. None means keep the whole disk.
STORIES = [
    {
        "shots": [("red", .12, .66), ("gold", .12, None), ("red", .50, None),
                  ("gold", .54, .68), ("red", .86, .70), ("gold", .86, None)],
        "en": ("Why does the same Sun turn red and gold?", "ONE SUN. TWO VIEWS.",
               "Watch the lower right edge of the Sun. See that bright material lifting away? Now look at the same eruption in gold. "
               "The Sun didn't change colour. The telescope changed what it was looking for. "
               "On June eighteenth, twenty fifteen, NASA's Solar Dynamics Observatory caught this eruption in light our eyes can't see. "
               "Each filter picks out a narrow band of ultraviolet light. Scientists give each band a colour so we can compare them. "
               "The red view brings out cooler material. In gold, hotter gas traces bright arches along magnetic field lines. "
               "Go back to that first shot. Can you spot where the arches start to form?"),
        "hi": ("एक ही सूरज के दो रंग कैसे?", "एक सूरज, दो रंग",
               "सूरज के दाहिने किनारे पर नीचे देखिए। चमकती हुई ये लहर दिखी? अब उसी घटना को सुनहरे रंग में देखिए। "
               "इतनी जल्दी सूरज का रंग कैसे बदल गया? असल में फर्क उस रोशनी का है जिसे कैमरे ने पकड़ा। "
               "अठारह जून दो हज़ार पंद्रह को नासा ने ये नज़ारा ऐसी रोशनी में रिकॉर्ड किया, जो हमारी आँखों को दिखाई नहीं देती। "
               "इसे पराबैंगनी रोशनी कहते हैं। वैज्ञानिक इसकी अलग अलग तरंगों को अलग रंग देते हैं। "
               "लाल रंग में कुछ ठंडा पदार्थ दिखता है। सुनहरे रंग में ज़्यादा गर्म गैस की चमकती हुई मेहराबें दिखती हैं। "
               "अब पहली तस्वीर फिर से देखिए। क्या आप बता सकते हैं कि ये मेहराबें कहाँ बन रही हैं?"),
    },
    {
        "shots": [("earth", .10, None), ("gold", .38, .51), ("earth", .36, .58),
                  ("earth", .60, None), ("earth", .81, .43), ("earth", .98, None)],
        "en": ("What makes the sky glow green from space?", "GREEN ABOVE EARTH",
               "That green glow is above the clouds. You're looking down on the southern lights from the International Space Station. "
               "The story starts at the Sun. It constantly releases a stream of charged particles called the solar wind. "
               "When that wind disturbs Earth's magnetic environment, electrons can race down magnetic field lines toward the poles. "
               "Up in the atmosphere they collide with atoms and molecules, passing on a little energy. "
               "As oxygen atoms lose that extra energy, they can give it back as green light. At higher altitudes, oxygen can also glow red. "
               "Watch the edge of the Earth again. You can see the glow curving around our planet."),
        "hi": ("अंतरिक्ष से आसमान हरा क्यों दिखता है?", "ये हरी रोशनी कैसी?",
               "बादलों के ऊपर ये हरी रोशनी देखी? अंतरराष्ट्रीय अंतरिक्ष स्टेशन से दक्षिणी ध्रुव के पास ऐसा नज़ारा दिखता है। "
               "कहानी सूरज से शुरू होती है। वहाँ से लगातार आवेशित कण निकलते हैं। इस बहाव को सौर पवन कहते हैं। "
               "जब इससे धरती के चुंबकीय क्षेत्र में हलचल होती है, तो इलेक्ट्रॉन ध्रुवों की ओर तेज़ी से बढ़ सकते हैं। "
               "ऊपर वायुमंडल में ये परमाणुओं और अणुओं से टकराते हैं और उन्हें थोड़ी ऊर्जा देते हैं। "
               "ऑक्सीजन के परमाणु ये ऊर्जा हरी रोशनी के रूप में छोड़ सकते हैं। और ऊँचाई पर यही ऑक्सीजन लाल भी चमक सकती है। "
               "अब धरती का किनारा देखिए। रोशनी की ये परत कैसे मुड़ रही है!"),
    },
    {
        "shots": [("flare", .08, .65), ("flare", .26, None), ("flare", .45, .62),
                  ("gold", .72, .68), ("flare", .73, .64), ("flare", .98, None)],
        "en": ("How do you see an invisible magnetic field?", "INVISIBLE LINES",
               "Can you see a magnetic field? Watch the upper right edge of the Sun. Those glowing arches give you a clue. "
               "NASA recorded this sequence in January, twenty twelve. You're seeing the Sun's outer atmosphere, called the corona. "
               "The gas here is so hot that electrons break away from atoms. That leaves a mixture of charged particles called plasma. "
               "Here's another close look. Charged particles move along magnetic field lines, so glowing plasma can trace their shape. "
               "Back in the first sequence, a small flare brightens the region, and a whole row of loops becomes visible. "
               "Look again. The arches are plasma. The invisible part is what's guiding it."),
        "hi": ("सूरज की इन मेहराबों को कौन बनाता है?", "अदृश्य रेखाएँ",
               "क्या चुंबकीय क्षेत्र दिख सकता है? सूरज के ऊपर दाहिनी ओर देखिए। ये चमकती हुई मेहराबें एक सुराग देती हैं। "
               "नासा ने ये नज़ारा जनवरी दो हज़ार बारह में रिकॉर्ड किया था। ये सूरज का बाहरी वायुमंडल है, जिसे कोरोना कहते हैं। "
               "यहाँ गर्मी इतनी है कि इलेक्ट्रॉन परमाणुओं से अलग हो जाते हैं। ऐसे कणों के मिश्रण को प्लाज़्मा कहते हैं। "
               "इस दूसरे नज़ारे में देखिए। ये कण चुंबकीय क्षेत्र की रेखाओं के साथ चलते हैं। उनका रास्ता चमक उठता है। "
               "अब पहली रिकॉर्डिंग में वापस चलते हैं। एक छोटी सी चमक के बाद कई मेहराबें एक साथ दिखती हैं। "
               "मेहराबें तो प्लाज़्मा की हैं। उन्हें रास्ता दिखाने वाला चुंबकीय क्षेत्र अब भी अदृश्य है।"),
    },
]


def _download(key, folder, guard):
    asset = ASSETS[key][0]
    out = folder / (key + ".mp4")
    if out.is_file() and out.stat().st_size:
        return out
    for base in (BASE, "https://svs.gsfc.nasa.gov/vis/"):
        guard.check()
        try:
            stock.download(base + asset, out, retries=0, timeout=28)
            if render.duration(out) < 5:
                raise ValueError("Footage is too short")
            return out
        except (requests.RequestException, RuntimeError, ValueError, OSError) as exc:
            out.unlink(missing_ok=True)
            status = getattr(getattr(exc, "response", None), "status_code", None)
            print(f"Source {key} ({urllib.parse.urlparse(base).hostname}) unavailable: {status or type(exc).__name__}")
            if status in (403, 429):
                break
    return None


def _shot(key, raw, at, focus, out):
    """Edit the real recording. Keep context views intact, cut to the limb for detail."""
    duration = render.duration(raw)
    span = min(10.0, duration - .22)
    seek = max(0, (duration - span - .1) * at)
    if focus is None:
        # Fit the solar disk inside the frame with a dimmed moving background.
        fg = "scale=1778:1000,crop=1000:1000" if key != "earth" else "scale=1080:608"
        filters = ("split=2[base][scene];[base]scale=216:384:force_original_aspect_ratio=increase,"
                   "crop=216:384,gblur=sigma=15,eq=brightness=-0.16:saturation=0.8,scale=1080:1920[bg];"
                   f"[scene]{fg}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2-110")
    else:
        filters = (f"crop=trunc(ih*9/32)*2:ih:max(0\\,min(iw-ow\\,iw*{focus}-ow/2)):0,"
                   "scale=1080:1920:flags=lanczos")
    # Keep every cut moving even for a short source. No source soundtrack.
    filters += f",setpts={10/span:.7f}*(PTS-STARTPTS),fps=30,setsar=1,format=yuv420p"
    render._run([config.ffmpeg_bin(), "-v", "error", "-y", "-ss", str(seek),
                 "-t", str(span), "-i", str(raw), "-an", "-vf", filters,
                 "-threads", "2", "-c:v", "libx264", "-crf", "17", "-preset", "veryfast", str(out)])
    _, ref, label, credit = ASSETS[key]
    if ref == 4323:
        label = "Solar eruption in two wavelengths, 304 and 171 Å"
        credit = "Tom Bridgman / NASA GSFC / SDO"
    return {"path": str(out), "source": "nasa_svs", "id": key, "title": label, "creator": credit,
            "page_url": f"https://svs.gsfc.nasa.gov/{ref}/", "license": "NASA media guidelines",
            "license_url": GUIDE}


def documentary(language, folder, guard, requested=None):
    """Only select a story after verifying its sources. A retry keeps its original topic."""
    folder.mkdir(parents=True, exist_ok=True)
    missing = set()
    for story in STORIES:
        title, cover, script = story[language]
        if requested and requested != title:
            continue
        if not requested and any(topic_rules.topic_used(story[l][0]) for l in ("en", "hi")):
            continue
        assets = {}
        for key, _, _ in story["shots"]:
            if key in missing:
                break
            if key not in assets:
                raw = _download(key, folder, guard)
                if not raw:
                    missing.add(key)
                    break
                assets[key] = raw
        else:
            cuts = []
            for idx, (key, at, focus) in enumerate(story["shots"]):
                guard.check()
                try:
                    clip = _shot(key, assets[key], at, focus, folder / f"{key}-{idx}.mp4")
                except RuntimeError as exc:
                    print(f"Could not prepare {key} shot: {str(exc)[-400:]}")
                    break
                verdict = quality.check_clip(clip["path"], need_duration=9, meta=clip)
                if not verdict["pass"] or verdict.get("sharpness") is None:
                    print(f"Rejected {key} shot {idx}: {verdict['failed']}, sharpness {verdict.get('sharpness')}")
                    break
                cuts.append(clip)
            else:
                print(f"Verified {len(cuts)} real shots from NASA SVS for {title}")
                return {"topic": title, "cover": cover, "source": "nasa_svs",
                        "niche": "facts", "script": script,
                        "scenes": [c["title"] for c in cuts]}, cuts
    return None


def _terms(value):
    generic = {"people", "person", "woman", "man", "close", "shot", "view", "from",
               "that", "with", "into", "down", "near", "video", "file", "using", "over"}
    return {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", value.lower()) if w not in generic}


def matches(query, candidate):
    """Never accept a random result solely because it has the right resolution."""
    wanted = _terms(query)
    title = _terms(candidate.get("title") or "")
    if not wanted or not title:
        return False
    overlap = wanted & title
    return len(overlap) >= min(2, len(wanted)) or (len(wanted) <= 2 and any(len(w) >= 5 for w in overlap))


def keyless_stock(data, folder, guard):
    """Use owned clips or attributed stock. Stop querying a provider on throttling."""
    folder.mkdir(exist_ok=True, parents=True)
    clips, used, limited = [], set(), False
    for idx, query in enumerate(data["scenes"]):
        guard.check()
        selected = None
        for source in (stock.search_local, stock.search_wikimedia):
            if source == stock.search_wikimedia and limited:
                break
            try:
                candidates = [m for m in source(query, per_page=8) if matches(query, m)]
                for attempt in range(2):
                    m = stock.pick_best(candidates, exclude=used, min_duration=5)
                    if not m:
                        break
                    used.add(m.get("url") or m.get("path"))
                    path = m.get("path") or stock.download(m["url"], folder / f"source-{idx}-{attempt}.mp4",
                                                          timeout=24, retries=0)
                    if quality.check_clip(path, need_duration=10, meta=m)["pass"]:
                        selected = dict(m, path=str(path), topic=data["topic"])
                        break
            except requests.HTTPError as exc:
                if getattr(exc.response, "status_code", None) in (429, 403):
                    limited = True
                    print("Stock provider limited this request. No further calls to this provider.")
            except (requests.RequestException, ValueError, OSError, RuntimeError):
                limited = True
            if selected:
                break
        clips.append(selected)
    return clips
