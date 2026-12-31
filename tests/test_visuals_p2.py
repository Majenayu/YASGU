"""P2 (T-12..T-14): footage providers, licence allowlist, cache, 14-day reuse, broader search, scene card, xfade,
remaining stickman templates. No network."""
import json
import pathlib
import shutil
import subprocess

import pytest

from pipeline import config, render
from pipeline.directors import footage_providers as fp, realistic, timeline
from test_storyboard_v2 import make_story, tts_for

PIXABAY = {"hits": [{"id": 101, "pageURL": "https://pixabay.com/videos/octopus-101/", "tags": "octopus, sea, ocean", "user": "Ann",
                     "videos": {"large": {"url": "https://cdn.pixabay.com/video/101_large.mp4", "width": 1080, "height": 1920, "size": 9000000},
                                "tiny": {"url": "https://cdn.pixabay.com/video/101_tiny.mp4", "width": 360, "height": 640, "size": 10}}},
                    {"id": 102, "pageURL": "https://pixabay.com/videos/low-102/", "tags": "octopus", "user": "Bo",
                     "videos": {"medium": {"url": "https://cdn.pixabay.com/video/102.mp4", "width": 640, "height": 360, "size": 1}}}]}
PEXELS = {"videos": [{"id": 7, "url": "https://www.pexels.com/video/octopus-swimming-7/", "user": {"name": "Cy"},
                      "video_files": [{"link": "https://videos.pexels.com/video-files/7/hd.mp4", "width": 1080, "height": 1920, "file_type": "video/mp4"}]}]}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(fp, "HISTORY", tmp_path / "clip_history.json")


def counting(data):
    calls = []

    def get(url, params, headers):
        calls.append((url, params, headers))
        return data
    get.calls = calls
    return get


def test_pixabay_parsing_rights_fields_and_24h_cache(tmp_path):
    get = counting(PIXABAY)
    out = fp.pixabay_search("octopus", key="k", getter=get)
    assert [c["page_id"] for c in out] == ["pixabay:101"]  # the low-resolution hit is dropped
    c = out[0]
    assert c["license"] == "Pixabay Content License" and c["license_url"] == fp.LICENSES["Pixabay Content License"]
    assert c["creator"] == "Ann" and c["page_url"].startswith("https://") and realistic.usable(c)
    fp.pixabay_search("octopus", key="k", getter=get)
    assert len(get.calls) == 1  # cached for 24 h
    p = next((pathlib.Path(config.OUTPUT_DIR) / "cache" / "footage").glob("*.json"))
    import os
    os.utime(p, (p.stat().st_mtime - 25 * 3600,) * 2)
    fp.pixabay_search("octopus", key="k", getter=get)
    assert len(get.calls) == 2
    assert "k" not in json.dumps([c["params"] for c in [{"params": {k: v for k, v in get.calls[0][1].items() if k != "key"}}]])
    assert not any("key" in p.name for p in p.parent.iterdir())


def test_providers_need_keys_and_pexels_needs_verified_licence():
    assert fp.pixabay_search("x", key="", getter=counting(PIXABAY)) == []
    assert fp.pexels_search("x", key="k", getter=counting(PEXELS)) == []  # not enabled
    out = fp.pexels_search("x", key="k", getter=counting(PEXELS), enabled=True)
    assert out[0]["license"] == "Pexels License" and realistic.usable(out[0]) and out[0]["creator"] == "Cy"


@pytest.mark.parametrize("change, ok", [({}, True), ({"license_url": "https://evil.example/license"}, False), ({"creator": ""}, False),
                                        ({"license": "Some Other Licence"}, False), ({"url": "https://evil.example/x.mp4"}, False),
                                        ({"page_url": "http://pixabay.com/x"}, False)])
def test_licence_allowlist_is_explicit(change, ok):
    c = {**fp.pixabay_search("octopus", key="k", getter=counting(PIXABAY))[0], **change}
    assert realistic.usable(c) is ok


def test_provider_credits_pass_the_upload_rights_check():
    from pipeline import preview_publish
    c = fp.pixabay_search("octopus", key="k", getter=counting(PIXABAY))[0]
    rec = {"scene": "s1", "source": "pixabay", "title": c["title"], "creator": c["creator"], "license": c["license"],
           "license_url": c["license_url"], "page_url": c["page_url"]}
    assert preview_publish._credits("realistic_footage", {"sources": [rec, {"scene": "s2", **realistic.CARD_RECORD}]})


def test_recent_clips_are_skipped_for_14_days(tmp_path):
    import datetime
    fp.record_use([{"clip_key": "pixabay:pixabay:101"}, {"source": "original_motion_graphic", "clip_key": "x"}])
    assert fp.recently_used("pixabay:pixabay:101")
    assert not fp.recently_used("pixabay:pixabay:101", today=datetime.date.today() + datetime.timedelta(days=15))
    assert not fp.recently_used("x")
    c = {**fp.pixabay_search("octopus", key="k", getter=counting(PIXABAY))[0], "query": "octopus"}
    assert realistic.pick([c], ["octopus"], set(), set(), recent=lambda x: bool(fp.recently_used(realistic.clip_key(x))))[0] is None


def _write(dest, content):
    dest = pathlib.Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(str(content).encode())
    return dest


def _sb(tmp_path):
    return timeline.build_storyboard(make_story(language="en"), tmp_path / "j", "j", duration=30.0, tts=tts_for(29.2))


def test_broader_pass_uses_keywords_then_jokers(tmp_path):
    sb = _sb(tmp_path)
    joker = {"page_id": 9, "provider": "commons", "title": "Waves at sunset", "url": "https://upload.wikimedia.org/x/9.webm",
             "width": 1920, "height": 1080, "size": 10, "mime": "video/webm", "creator": "Ann", "license": "CC0",
             "license_url": "", "restrictions": "", "page_url": "https://commons.wikimedia.org/wiki/File:9"}
    search = lambda q: [joker] if q == "water" else []  # noqa: E731
    sb["scenes"] = sb["scenes"][:1]
    chosen = realistic.select_footage(sb, tmp_path, search=search, fetch=lambda u, d: _write(d, u), broaden=True)
    assert chosen[0][1]["page_id"] == 9 and chosen[0][1]["query"] == "water"
    with pytest.raises(realistic.MissingFootageError):
        realistic.select_footage(sb, tmp_path, search=search, fetch=lambda u, d: _write(d, u))  # old behaviour without broaden


def _stickman():
    from pipeline.directors import stickman
    try:
        stickman.check_ready()
    except stickman.StickmanUnavailable as e:
        pytest.skip(str(e))
    return stickman


def _clip(path, seconds=8, color="green"):
    subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c={color}:s=1920x1080:r=30:d={seconds}", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def test_unresolvable_scene_gets_a_labelled_stickman_card_and_credits_stay_complete(tmp_path, monkeypatch):
    _stickman()
    sb = _sb(tmp_path)
    colors = ["red", "green", "blue", "yellow", "purple", "orange"]
    srcs = {i: _clip(tmp_path / f"src{i}.mp4", color=c) for i, c in enumerate(colors)}

    def fetch(u, d):
        pathlib.Path(d).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(srcs[int(u.rsplit("/", 1)[1].split(".")[0])], d)
        return pathlib.Path(d)
    good = lambda i: {"page_id": i, "provider": "commons", "title": " ".join(s["footage"]["keywords"]) + f" clip {i}",  # noqa: E731
                      "url": f"https://upload.wikimedia.org/x/{i}.webm", "width": 1920, "height": 1080, "size": 10, "mime": "video/webm",
                      "creator": "Ann", "license": "CC0", "license_url": "", "restrictions": "", "page_url": f"https://commons.wikimedia.org/wiki/File:{i}"}
    pools = {}
    for i, s in enumerate(sb["scenes"]):
        for q in s["footage"]["queries"]:
            pools[q] = [] if s["id"] == "s3" else [{**good(i), "title": " ".join(s["footage"]["keywords"]) + f" clip {i}"}]

    def search(q):
        return pools.get(q, [])
    monkeypatch.setattr(realistic, "visuals_config", lambda: {"scene_card": True, "avoid_recent": False})
    monkeypatch.setattr(realistic.timeline, "compose", lambda silent, audio, ass, out_path, dur: shutil.copyfile(silent, out_path))  # fake narration is not real audio
    out = tmp_path / "j" / "realistic_footage" / "preview.mp4"
    rec = realistic.render_video(sb, tmp_path / "j", out, cache_dir=tmp_path / "cache", search=search,
                                 fetch=fetch)
    cards = [r for r in rec["sources"] if r["source"] == "original_motion_graphic"]
    assert [r["scene"] for r in cards] == ["s3"] and "scene card" in rec["notes"]
    assert all(r["license"] and r["title"] and r["page_url"].startswith("https://") for r in rec["sources"])
    assert abs(render.duration(out) - 30.0) < 0.2  # xfade overlap compensated
    from pipeline import preview_publish
    assert preview_publish._credits("realistic_footage", {"sources": rec["sources"]})


def test_card_disabled_keeps_the_explicit_error(tmp_path, monkeypatch):
    sb = _sb(tmp_path)
    monkeypatch.setattr(realistic, "visuals_config", lambda: {"scene_card": False})
    with pytest.raises(realistic.MissingFootageError):
        realistic.render_video(sb, tmp_path / "j", tmp_path / "o.mp4", search=lambda q: [], fetch=lambda u, d: d)


def test_xfade_join_preserves_length(tmp_path):
    parts = [_clip(tmp_path / f"p{i}.mp4", seconds=2.25 if i < 2 else 2.0, color=c) for i, c in enumerate(("red", "green", "blue"))]
    scaled = []
    for p in parts:
        o = p.with_name(p.stem + "_v.mp4")
        subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(p), "-vf", "scale=1080:1920,setsar=1,fps=30", "-pix_fmt", "yuv420p", str(o)], check=True)
        scaled.append(o)
    how = realistic._join(scaled, [2.0, 2.0, 2.0], tmp_path / "joined.mp4")
    assert how == "xfade" and abs(render.duration(tmp_path / "joined.mp4") - 6.0) < 0.1


@pytest.mark.parametrize("template", ["compare", "list_reveal", "timeline", "chart_bar", "story_scene", "cta_wave", "thumb_hero"])
def test_golden_frames_for_remaining_templates(tmp_path, template):
    from PIL import Image
    stickman = _stickman()
    story = make_story(language="en")
    for s in story["segments"]:
        s["stickman"]["template"] = template
        s["visual"] = {"title": "Three hearts", "items": ["gills", "body", "blood"], "values": [2, 1, 3], "left": "fish", "right": "octopus",
                       "winner": "right", "place": "space", "prop": "clock", "label": "awesomecontents"}
    sb = timeline.build_storyboard(story, tmp_path / "g", "g", duration=30.0, tts=tts_for(29.2))
    board = tmp_path / "sb.json"
    timeline.save_storyboard(sb, board)
    times = [s["start"] + (s["end"] - s["start"]) * 0.9 for s in sb["scenes"]][:2]
    r = subprocess.run([stickman.node_bin(), str(stickman.NODE_DIR / "render.js"), str(board), "x.mp4", config.ffmpeg_bin(),
                        "--frames", str(tmp_path / "f"), ",".join(f"{t:.2f}" for t in times)], capture_output=True, text=True)
    assert r.returncode == 0 and "using reaction" not in r.stderr, r.stderr
    for f in sorted((tmp_path / "f").glob("*.png")):
        im = Image.open(f).convert("RGB")
        assert im.size == (1080, 1920)
        colors = im.resize((108, 192)).getcolors(108 * 192)
        assert len(colors) > 20 and any(sum(abs(a - b) for a, b in zip(c[1], (0x1b, 0x1f, 0x3b))) < 60 for c in colors)


def test_render_range_mode_renders_only_that_part(tmp_path):
    stickman = _stickman()
    sb = _sb(tmp_path)
    board = tmp_path / "sb.json"
    timeline.save_storyboard(sb, board)
    out = tmp_path / "range.mp4"
    subprocess.run([stickman.node_bin(), str(stickman.NODE_DIR / "render.js"), str(board), str(out), config.ffmpeg_bin(), "--range", "3,5"], check=True)
    assert abs(render.duration(out) - 2.0) < 0.1
