"""Safety and content tests for the no-key path. No live requests."""
from types import SimpleNamespace

import pytest
import requests

from pipeline import metadata, render, stock, topic_rules
from scripts import field_stories as fs

GUARD = SimpleNamespace(check=lambda: None)


def test_poor_matches_are_rejected():
    assert not fs.matches("wallet cash coins", {"title": "Medicare improvement fund payments"})
    assert not fs.matches("woman shopping", {"title": "Woman in a park"})
    assert fs.matches("wallet cash coins", {"title": "Cash from a wallet"})
    assert fs.matches("penguin", {"title": "Two penguins at the zoo"})


def test_rate_limit_stops_calls_and_keeps_local(tmp_path, monkeypatch):
    hit = []
    def limit(*args, **kwargs):
        hit.append(1)
        response = requests.Response()
        response.status_code = 429
        raise requests.HTTPError(response=response)
    monkeypatch.setattr(stock, "search_wikimedia", limit)
    monkeypatch.setattr(stock, "search_local", lambda query, **kw:
        [] if query != "clouds" else [{"title": "Clouds", "path": "owned.mp4"}])
    monkeypatch.setattr(fs.quality, "check_clip", lambda *args, **kwargs: {"pass": True})
    clips = fs.keyless_stock({"topic": "Weather", "scenes": ["water", "storm", "clouds"]}, tmp_path, GUARD)
    assert clips[:2] == [None, None] and clips[-1]["path"] == "owned.mp4"
    assert len(hit) == 1
    monkeypatch.setattr(stock, "_download_once", limit)
    with pytest.raises(requests.HTTPError):
        stock.download("https://example.org/video", tmp_path / "clip.mp4")
    assert len(hit) == 2


def test_story_sources_are_tied_to_script_and_unused_in_both_languages(tmp_path, monkeypatch):
    calls = []
    def source(key, folder, guard):
        calls.append(key)
        return folder / key
    monkeypatch.setattr(fs, "_download", source)
    monkeypatch.setattr(fs, "_shot", lambda key, raw, at, focus, out: {"title": key, "path": str(out)})
    monkeypatch.setattr(fs.quality, "check_clip", lambda *a, **k: {"pass": True, "sharpness": 50})
    first, shots = fs.documentary("hi", tmp_path, GUARD)
    assert len(shots) == len(first["scenes"]) == 6
    assert calls == ["red", "gold"]
    topic_rules.mark_used(first["topic"])
    second, _ = fs.documentary("en", tmp_path, GUARD)
    assert second["topic"] == fs.STORIES[1]["en"][0]
    retry, _ = fs.documentary("hi", tmp_path, GUARD, requested=first["topic"])
    assert retry["script"] == first["script"]
    assert fs.documentary("en", tmp_path, GUARD, requested="A different story") is None


def test_source_failure_does_not_mix_unrelated_footage(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "_download", lambda *a: None)
    assert fs.documentary("en", tmp_path, GUARD) is None


def test_hindi_captions_and_credits(tmp_path):
    source = tmp_path / "hi.srt"
    source.write_text("1\n00:00:00,000 --> 00:00:01,500\nसूरज\n", encoding="utf-8")
    dest = tmp_path / "overlay.ass"
    render.srt_to_ass(source, dest)
    assert any(name in dest.read_text(encoding="utf-8") for name in ("Devanagari", "Nirmala UI"))
    credit = {"source": "nasa_svs", "title": "Sun", "page_url": "https://svs.gsfc.nasa.gov/4323/",
              "creator": "NASA / SDO", "license": "NASA media guidelines", "license_url": fs.GUIDE}
    desc = metadata.with_credits({"description": "Sun"}, [credit, credit])["description"]
    assert desc.count(fs.GUIDE) == 1 and "NASA / SDO" in desc
