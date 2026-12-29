"""All-in-one YouTube metadata: title, description, hashtags, tags, thumbnail text, watermark.
Channel: awesomecontents (Majen, 28 Dec 2026). Upload public after approval.

Use build_metadata() everywhere: dashboard, upload, thumbnail, description, hashtags.
"""
CHANNEL_NAME = "awesomecontents"
WATERMARK_TEXT = "awesomecontents"


def build_metadata(topic, niche, script, language="en"):
    topic = (topic or "Daily Short").strip()
    niche = (niche or "facts").strip()
    script = (script or "").strip()
    language = (language or "en").strip()
    title = f"{topic} #Shorts"[:100]
    hashtags = [f"#{niche}", "#Shorts", "#viral", f"#{CHANNEL_NAME}"]
    description = (
        f"{script[:300]}\n\n"
        f"Daily {niche} Shorts on {CHANNEL_NAME}. Follow for one perfect video every day.\n\n"
        + " ".join(hashtags)
    )
    tags = [niche, "shorts", "viral", CHANNEL_NAME, topic.lower()[:30], "daily shorts", language]
    thumbnail_text = topic.upper()[:40]
    return {
        "channel": CHANNEL_NAME,
        "title": title,
        "description": description,
        "hashtags": hashtags,
        "tags": tags,
        "thumbnail_text": thumbnail_text,
        "watermark": WATERMARK_TEXT,
        "privacy": "public",
        "made_for_kids": niche == "kids",
        "category_id": "22",
    }


def with_credits(meta, credits):
    """Append the actual footage credits and notices to the YouTube description."""
    result = dict(meta)
    lines = []
    seen = set()
    for c in credits or []:
        source, url = c.get("source"), str(c.get("page_url") or "")
        if not url.startswith("https://") or url in seen:
            continue
        seen.add(url)
        fields = [str(c.get("title") or "Footage")[:100], str(c.get("creator") or source or "")[:100], url[:300]]
        if c.get("license"):
            fields.extend((str(c["license"])[:50], str(c.get("license_url") or "")[:150], "Edited/cropped for this video"))
        lines.append(" | ".join(x.replace("\n", " ").replace("\r", " ") for x in fields if x))
    if any(c.get("source") == "original_motion_graphic" for c in credits or []):
        note="Visuals include original animated illustrations by YASGU Studio (not live-action footage)."
        if note not in result.get("description",""):
            result["description"] = str(result.get("description","")) + "\n\n" + note
    if lines:
        original = str(result.get("description") or "").split("\n\nFootage credits:\n", 1)[0]
        # Credits must survive the final API description limit; truncate narration if necessary.
        credit_text = "\n\nFootage credits:\n" + "\n".join(lines)
        if len(credit_text) > 4500:
            raise ValueError("Footage attribution exceeds the YouTube description limit.")
        result["description"] = original[:4900-len(credit_text)] + credit_text
    return result


def for_item(item):
    """Metadata for a queue item: use saved metadata, else build it from topic/niche/script."""
    meta = item.get("metadata")
    if isinstance(meta, dict) and meta.get("title"):
        base = build_metadata(item.get("topic"), item.get("niche"), item.get("script"), item.get("language") or "en")
        merged = {**base, **meta}
        merged["hashtags"] = meta.get("hashtags") or base["hashtags"]
        return with_credits(merged, item.get("source_credits"))
    return with_credits(build_metadata(item.get("topic"), item.get("niche"), item.get("script"), item.get("language") or "en"), item.get("source_credits"))
