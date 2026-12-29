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


def for_item(item):
    """Metadata for a queue item: use saved metadata, else build it from topic/niche/script."""
    meta = item.get("metadata")
    if isinstance(meta, dict) and meta.get("title"):
        base = build_metadata(item.get("topic"), item.get("niche"), item.get("script"), item.get("language") or "en")
        merged = {**base, **meta}
        merged["hashtags"] = meta.get("hashtags") or base["hashtags"]
        return merged
    return build_metadata(item.get("topic"), item.get("niche"), item.get("script"), item.get("language") or "en")
