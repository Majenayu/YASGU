"""Run 52714340320: realistic_footage regenerate failed with MissingFootageError for brain, typing and morning espresso.

Commons answered those searches with HTTP 200 and {"error": {"code": "cirrussearch-too-busy-error"}}. The old code read that
as "no results". These tests replay that exact case with mocked Commons replies (no network)."""
import hashlib
import json
import pathlib

import pytest

from pipeline.directors import realistic, stories, timeline
from test_directors import cand, fake_tts

BUSY = {"error": {"code": "cirrussearch-too-busy-error", "info": "Search is currently too busy. Please try again later."}}
BUSY_QUERIES = {"brain", "typing", "morning espresso"}


class Resp:
    def __init__(self, data, status=200, ctype="application/json; charset=utf-8", headers=None):
        self.status_code, self._data = status, data
        self.headers = {"content-type": ctype, **(headers or {})}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def page(c):
    return {"pageid": c["page_id"], "title": "File:" + c["title"], "imageinfo": [{
        "url": c["url"], "width": c["width"], "height": c["height"], "size": c["size"], "mime": c["mime"],
        "descriptionurl": c["page_url"], "extmetadata": {"LicenseShortName": {"value": c["license"]},
                                                        "LicenseUrl": {"value": c["license_url"]}, "Artist": {"value": c["creator"]}}}]}


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    slept = []
    monkeypatch.setattr(realistic, "_sleep", lambda s: slept.append(s))
    monkeypatch.setattr(realistic, "MIN_INTERVAL", 0)
    return slept


@pytest.fixture
def sb(tmp_path):
    return timeline.build_storyboard(stories.PROCRASTINATION, tmp_path / "job", "5ae6ca41", tts=fake_tts)


# ---------------- the API reply itself ----------------

def test_busy_reply_is_retried_not_read_as_no_results(monkeypatch, no_wait):
    good = cand(7, "brain scan")
    replies = [Resp(BUSY), Resp(BUSY), Resp({"query": {"pages": [page(good)]}})]
    monkeypatch.setattr(realistic, "_api_get", lambda q, limit: replies.pop(0))
    out = realistic.search_commons("brain")
    assert [c["page_id"] for c in out] == [7] and len(no_wait) == 2 and no_wait[1] > no_wait[0]


def test_commons_that_stays_busy_is_reported_as_unavailable(monkeypatch):
    calls = []
    monkeypatch.setattr(realistic, "_api_get", lambda q, limit: calls.append(q) or Resp(BUSY))
    with pytest.raises(realistic.SearchUnavailable, match="too-busy"):
        realistic.search_commons("typing")
    assert len(calls) == realistic.SEARCH_ATTEMPTS


def test_http_429_with_retry_after_is_honoured(monkeypatch, no_wait):
    replies = [Resp({}, status=429, ctype="text/html", headers={"retry-after": "7"}), Resp({"query": {"pages": []}})]
    monkeypatch.setattr(realistic, "_api_get", lambda q, limit: replies.pop(0))
    assert realistic.search_commons("clock") == [] and no_wait[0] == 7.0


def test_other_api_errors_are_not_hidden(monkeypatch):
    monkeypatch.setattr(realistic, "_api_get", lambda q, limit: Resp({"error": {"code": "badvalue"}}))
    with pytest.raises(RuntimeError, match="badvalue"):
        realistic.search_commons("brain")


def test_empty_result_is_still_a_genuine_no_match(monkeypatch):
    monkeypatch.setattr(realistic, "_api_get", lambda q, limit: Resp({"batchcomplete": True}))
    assert realistic.search_commons("nothing like this") == []


# ---------------- the exact regenerate case ----------------

def pool_for(sb):
    """One licensed clip per scene whose title carries that scene's keywords."""
    return {s["id"]: cand(100 + i, " ".join(s["footage"]["keywords"]) + f" clip {i}") for i, s in enumerate(sb["scenes"])}


def searcher(sb, pool, busy=BUSY_QUERIES):
    by_query = {q: pool[s["id"]] for s in sb["scenes"] for q in s["footage"]["queries"]}

    def search(q):
        if q in busy:
            raise realistic.SearchUnavailable(f"Commons search unavailable for {q!r} (cirrussearch-too-busy-error)")
        return [by_query[q]]
    return search


def fetcher(contents):
    def fetch(url, dest):
        dest = pathlib.Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(contents.get(url, url.encode()))
        return dest
    return fetch


def busy_scenes(sb):
    return {s["id"] for s in sb["scenes"] if set(s["footage"]["queries"]) <= BUSY_QUERIES}


def test_incident_without_previous_footage_says_search_was_busy(sb, tmp_path):
    assert busy_scenes(sb) == {"s1", "s2", "s5"}  # brain, typing, morning espresso
    pool = pool_for(sb)
    with pytest.raises(realistic.MissingFootageError) as err:
        realistic.select_footage(sb, tmp_path, search=searcher(sb, pool), fetch=fetcher({}))
    msg = str(err.value)
    assert "unavailable (too busy)" in msg and "s1" in msg and "s2" in msg and "s5" in msg
    assert "No rights-cleared footage found" not in msg
    assert {m["scene"] for m in err.value.missing} == {"s1", "s2", "s5"}
    assert all(m["reason"] == "search_unavailable" for m in err.value.missing)


def _previous(sb, pool):
    prev, contents = {}, {}
    for sid in ("s1", "s2", "s5"):
        c = pool[sid]
        data = f"previous footage {sid}".encode()
        contents[c["url"]] = data
        prev[sid] = {"scene": sid, "title": c["title"], "file_url": c["url"], "sha256": hashlib.sha256(data).hexdigest(),
                     "page_url": c["page_url"], "license": c["license"], "query": sb["scenes"][int(sid[1]) - 1]["footage"]["queries"][0],
                     "keyword_hits": 1}
    return prev, contents


def test_incident_reuses_previous_clips_after_a_fresh_licence_check(sb, tmp_path):
    pool = pool_for(sb)
    prev, contents = _previous(sb, pool)
    looked = []
    lookup = lambda title: looked.append(title) or next(c for c in pool.values() if c["title"] == title)  # noqa: E731
    chosen = realistic.select_footage(sb, tmp_path, search=searcher(sb, pool), fetch=fetcher(contents), previous=prev, lookup=lookup)
    by_scene = {scene["id"]: c for scene, c, *_ in chosen}
    assert set(by_scene) == {s["id"] for s in sb["scenes"]}
    assert {sid for sid, c in by_scene.items() if c.get("reused_from_previous")} == {"s1", "s2", "s5"}
    assert sorted(looked) == sorted(prev[s]["title"] for s in ("s1", "s2", "s5"))
    for sid in ("s1", "s2", "s5"):
        assert by_scene[sid]["license"] == "CC0" and by_scene[sid]["page_url"].startswith("https://commons.wikimedia.org/")


def test_previous_clip_whose_licence_changed_is_not_reused(sb, tmp_path):
    pool = pool_for(sb)
    prev, contents = _previous(sb, pool)
    relicensed = {**pool["s1"], "license": "CC BY-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-sa/4.0/"}
    lookup = lambda title: relicensed if title == pool["s1"]["title"] else next(c for c in pool.values() if c["title"] == title)  # noqa: E731
    with pytest.raises(realistic.MissingFootageError) as err:
        realistic.select_footage(sb, tmp_path, search=searcher(sb, pool), fetch=fetcher(contents), previous=prev, lookup=lookup)
    assert [m["scene"] for m in err.value.missing] == ["s1"]


def test_previous_clip_whose_file_changed_is_not_reused(sb, tmp_path):
    pool = pool_for(sb)
    prev, contents = _previous(sb, pool)
    contents[pool["s2"]["url"]] = b"a different file under the same name"
    lookup = lambda title: next(c for c in pool.values() if c["title"] == title)  # noqa: E731
    with pytest.raises(realistic.MissingFootageError) as err:
        realistic.select_footage(sb, tmp_path, search=searcher(sb, pool), fetch=fetcher(contents), previous=prev, lookup=lookup)
    assert [m["scene"] for m in err.value.missing] == ["s2"]


def test_search_results_still_win_over_previous_clips(sb, tmp_path):
    pool = pool_for(sb)
    prev, contents = _previous(sb, pool)
    chosen = realistic.select_footage(sb, tmp_path, search=searcher(sb, pool, busy=set()), fetch=fetcher(contents), previous=prev,
                                      lookup=lambda t: (_ for _ in ()).throw(AssertionError("no lookup needed")))
    assert not any(c.get("reused_from_previous") for _, c, *_ in chosen)


def test_render_reads_previous_sources_from_the_job_bundle(sb, tmp_path, monkeypatch):
    jd = tmp_path / "job"
    (jd / "footage_sources.json").write_text(json.dumps([{"scene": "s1", "title": "x"}]), encoding="utf-8")
    seen = {}

    def fake_select(sb_, cache, search=None, fetch=None, previous=None, lookup=None, **kw):
        seen["previous"] = previous
        raise realistic.MissingFootageError([{"scene": "s1", "queries": ["brain"], "reason": "search_unavailable"}])
    monkeypatch.setattr(realistic, "select_footage", fake_select)
    with pytest.raises(realistic.MissingFootageError):
        realistic.render_video(sb, jd, jd / "out.mp4")
    assert seen["previous"] == {"s1": {"scene": "s1", "title": "x"}}


def test_regenerate_failure_keeps_the_playable_version_and_explains_why(tmp_path, monkeypatch, capsys):
    from pipeline import director_remote as remote
    from scripts import director_regen
    path = tmp_path / "previews.json"
    monkeypatch.setattr(remote, "MANIFEST", path)
    entry = {"job_id": "5ae6ca41", "director": "realistic_footage", "sha256": "f" * 64, "generation": 1, "status": "awaiting_review",
             "bundle_tag": "job-5ae6ca41"}
    remote.save_manifest({"schema": 1, "entries": [dict(entry)]})

    def boom(*a, **k):
        raise remote.RemoteError("The fresh render failed: " + str(realistic.MissingFootageError(
            [{"scene": "s1", "queries": ["brain"], "reason": "search_unavailable"}])))
    monkeypatch.setattr(director_regen, "regenerate", boom)
    for k, v in dict(JOB_ID="5ae6ca41", DIRECTOR="realistic_footage", VIDEO_SHA256="f" * 64, GENERATION="1", GITHUB_RUN_ID="52714340320").items():
        monkeypatch.setenv(k, v)
    assert director_regen.main() == 1
    e = remote.load_manifest()["entries"][0]
    assert e["sha256"] == "f" * 64 and e["generation"] == 1 and e["status"] == "awaiting_review"  # old version kept
    assert "too busy" in e["notice"]["message"] and "current version is unchanged" in e["notice"]["message"]
