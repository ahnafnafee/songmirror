"""Engine integration tests for opt-in original-song fallback in one-way syncs."""

from __future__ import annotations

import datetime

from songmirror.engine import archive
from songmirror.engine.resolve_cache import (
    load_cache,
    original_lookup,
    reject_original,
    remember_original,
)
from songmirror.engine.targets.base import (
    MirrorTarget,
    TargetTransientError,
    mirror_pair,
)


class FakeOriginalTarget(MirrorTarget):
    name = "FakeTarget"
    tag = "fake"
    source = "apple"
    provider = "apple"
    cache_file = None

    def __init__(self, *, catalog=None, initial_tracks=None, transient_on_query=None):
        self.catalog = dict(catalog or {})  # tid -> track dict
        self.tracks = list(initial_tracks or [])
        self.transient_on_query = transient_on_query
        self.resolve_calls: list[str] = []
        self.search_queries: list[tuple[str, int]] = []
        self.added_ids: list[str] = []
        self.removed_ids: list[str] = []
        self.membership_only_ids: set[str] = set()

    def playlist_tracks(self, playlist):
        return list(self.tracks)

    def track_id(self, track):
        return track.get("id")

    def is_membership_only_id(self, target_id):
        return str(target_id) in self.membership_only_ids

    def expected_ids(self, sp_tracks, links, cache):
        out = {}
        for tr in sp_tracks:
            sid = tr.get("id")
            if not sid:
                continue
            key = self.search_cache_key(tr.get("name", ""), tr.get("artists") or [])
            found = set()
            if links.get(sid):
                found.add(links[sid])
            cached = (cache.get("search") or {}).get(key)
            if cached:
                found.add(cached)
            if found:
                out[sid] = found
        return out

    def manual_resolution(self, sp_track, cache):
        key = self.search_cache_key(sp_track.get("name", ""), sp_track.get("artists") or [])
        if key in (cache.get("manual") or ()) and (cache.get("search") or {}).get(key):
            return cache["search"][key], "manual"
        return None

    def resolve(self, sp_track, cache):
        self.resolve_calls.append(sp_track["name"])
        key = self.search_cache_key(sp_track.get("name", ""), sp_track.get("artists") or [])
        cached = (cache.get("search") or {}).get(key)
        if cached:
            return cached, "cache"
        # Exact match against catalog only when names match (casefold)
        want = sp_track["name"].casefold()
        for tid, item in self.catalog.items():
            if item["name"].casefold() == want:
                cache["search"][key] = tid
                cache["dirty"] = True
                return tid, "search"
        cache["search"][key] = None
        cache["dirty"] = True
        return None, None

    def search_candidates(self, query, *, limit=5):
        self.search_queries.append((query, limit))
        if self.transient_on_query and self.transient_on_query in query.casefold():
            raise TargetTransientError("rate limited", retry_after=5)
        return list(self.catalog.values())[:limit]

    def add(self, playlist, target_ids):
        for tid in target_ids:
            self.added_ids.append(str(tid))
            item = self.catalog[str(tid)]
            self.tracks.append(
                {
                    "id": str(tid),
                    "name": item["name"],
                    "artists": [item["artist"]],
                    "artist": item["artist"],
                    "duration_ms": item.get("duration_ms", 210_000),
                }
            )

    def remove(self, playlist, track):
        tid = str(track["id"])
        self.removed_ids.append(tid)
        self.tracks = [t for t in self.tracks if str(t["id"]) != tid]
        return True


def _src_track(sid: str, name: str, artist: str, *, duration_ms: int = 260_000) -> dict:
    return {
        "id": sid,
        "name": name,
        "artists": [artist],
        "duration_ms": duration_ms,
        "added_at": "2026-12-01T00:00:00Z",
    }


def _cat_track(tid: str, name: str, artist: str, *, duration_ms: int = 200_000) -> dict:
    return {
        "id": tid,
        "name": name,
        "artist": artist,
        "artists": [artist],
        "duration_ms": duration_ms,
    }


def _run_pair(tmp_path, target, sp_tracks, cache, *, match_originals=False, max_removals=5, today=None):
    songs = archive.connect(str(tmp_path / "songs.db"))
    try:
        return mirror_pair(
            target,
            sp_tracks,
            {"id": "yt-pl-1", "name": "Favorites"},
            {"id": "tgt-pl-1", "name": "Favorites"},
            cache,
            songs,
            execute=True,
            max_removals=max_removals,
            max_adds=50,
            match_originals=match_originals,
            source_key="ytmusic",
            source_name="YouTube Music",
            today=today or datetime.date(2026, 12, 5),
        )
    finally:
        songs.close()


def test_off_by_default_leaves_upload_missing(tmp_path):
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]

    stats = _run_pair(tmp_path, target, source, cache, match_originals=False)

    assert stats["added"] == 0
    assert stats["missing"] == 1
    assert stats["originals"] == 0
    assert target.search_queries == []
    assert cache["original"] == {}


def test_on_adds_original_once_and_caches_it(tmp_path):
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]
    today = datetime.date(2026, 12, 5)

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True, today=today)

    assert stats["added"] == 1
    assert stats["missing"] == 0
    assert stats["originals"] == 1
    assert stats["originals_covered"] == 0
    assert target.added_ids == ["orig-1"]
    key = target.search_cache_key(source[0]["name"], source[0]["artists"])
    assert original_lookup(cache, key, today) == ("hit", "orig-1")


def test_second_pass_neither_readds_nor_holds_nor_removes(tmp_path):
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]
    today = datetime.date(2026, 12, 5)

    pass1 = _run_pair(tmp_path, target, source, cache, match_originals=True, today=today)
    assert pass1["added"] == 1
    assert len(target.tracks) == 1

    target.search_queries.clear()
    pass2 = _run_pair(tmp_path, target, source, cache, match_originals=True, today=today)

    assert pass2["added"] == 0
    assert pass2["removed"] == 0
    assert pass2["missing"] == 0
    assert pass2["held"] == 0
    assert pass2["uncertain_matches"] == 0
    assert pass2["originals"] == 0
    assert target.search_queries == []
    assert [t["id"] for t in target.tracks] == ["orig-1"]


def test_original_already_in_playlist_is_not_added_twice(tmp_path):
    # Playlist contains both the plain original (already present) and the slowed upload.
    orig_item = _cat_track("orig-1", "Bad Karma", "Axel Thesleff", duration_ms=200_000)
    target = FakeOriginalTarget(
        catalog={"orig-1": orig_item},
        initial_tracks=[
            {
                "id": "orig-1",
                "name": "Bad Karma",
                "artists": ["Axel Thesleff"],
                "artist": "Axel Thesleff",
                "duration_ms": 200_000,
            }
        ],
    )
    cache = load_cache(tmp_path / "cache.json")
    source = [
        _src_track("yt-orig", "Bad Karma", "Axel Thesleff", duration_ms=200_000),
        _src_track("yt-slow", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel", duration_ms=260_000),
    ]

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True)

    assert stats["added"] == 0
    assert stats["missing"] == 0
    assert stats["originals"] == 0
    assert stats["originals_covered"] == 1
    assert target.added_ids == []
    assert len(target.tracks) == 1


def test_switching_off_keeps_existing_originals(tmp_path):
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]

    pass1 = _run_pair(tmp_path, target, source, cache, match_originals=True)
    assert pass1["added"] == 1

    pass2 = _run_pair(tmp_path, target, source, cache, match_originals=False)
    assert pass2["added"] == 0
    assert pass2["removed"] == 0
    assert pass2["missing"] == 0
    assert pass2["held"] == 0
    assert [t["id"] for t in target.tracks] == ["orig-1"]


def test_rejected_original_is_not_searched(tmp_path):
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]
    key = target.search_cache_key(source[0]["name"], source[0]["artists"])
    reject_original(cache, key, datetime.date(2026, 12, 5))

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True)

    assert stats["added"] == 0
    assert stats["missing"] == 1
    assert target.search_queries == []


def test_fresh_miss_is_not_searched_again_within_30_days(tmp_path):
    target = FakeOriginalTarget(catalog={})
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Unknown Song (slowed + reverb)", "Unknown Artist")]
    day0 = datetime.date(2026, 11, 1)

    stats1 = _run_pair(tmp_path, target, source, cache, match_originals=True, today=day0)
    assert stats1["missing"] == 1
    assert len(target.search_queries) > 0

    # Day 29: fresh miss -> no search
    target.search_queries.clear()
    stats2 = _run_pair(
        tmp_path, target, source, cache, match_originals=True, today=day0 + datetime.timedelta(days=29)
    )
    assert stats2["missing"] == 1
    assert target.search_queries == []

    # Day 30: stale miss -> searched again
    target.catalog["orig-1"] = _cat_track("orig-1", "Unknown Song", "Unknown Artist")
    stats3 = _run_pair(
        tmp_path, target, source, cache, match_originals=True, today=day0 + datetime.timedelta(days=30)
    )
    assert stats3["added"] == 1
    assert stats3["originals"] == 1


def test_source_removal_removes_the_original(tmp_path):
    target = FakeOriginalTarget(
        catalog={
            "orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff"),
            "keep-1": _cat_track("keep-1", "Keep Me", "Artist", duration_ms=200_000),
        }
    )
    cache = load_cache(tmp_path / "cache.json")
    keep = _src_track("yt-keep", "Keep Me", "Artist", duration_ms=200_000)
    slowed = _src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")

    pass1 = _run_pair(tmp_path, target, [keep, slowed], cache, match_originals=True)
    assert pass1["added"] == 2
    assert {t["id"] for t in target.tracks} == {"orig-1", "keep-1"}

    # Fan upload leaves the source playlist -> original becomes a normal removal
    pass2 = _run_pair(tmp_path, target, [keep], cache, match_originals=True, max_removals=5)
    assert pass2["removed"] == 1
    assert target.removed_ids == ["orig-1"]
    assert [t["id"] for t in target.tracks] == ["keep-1"]


def test_transient_error_in_fallback_defers_like_resolve(tmp_path):
    target = FakeOriginalTarget(
        catalog={"other-1": _cat_track("other-1", "Later Song", "Artist", duration_ms=200_000)},
        transient_on_query="bad karma",
    )
    cache = load_cache(tmp_path / "cache.json")
    source = [
        {**_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel"), "added_at": "2026-12-01T00:00:00Z"},
        {**_src_track("yt-2", "Later Song", "Artist", duration_ms=200_000), "added_at": "2026-12-02T00:00:00Z"},
    ]

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True)

    assert stats["clean"] is False
    assert stats["deferred"] == 2
    assert stats["added"] == 0
    # Nothing cached for the throttled track
    key = target.search_cache_key(source[0]["name"], source[0]["artists"])
    assert key not in cache["original"]


def test_manual_match_beats_original(tmp_path):
    target = FakeOriginalTarget(
        catalog={
            "orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff"),
            "manual-1": _cat_track("manual-1", "Bad Karma (Special)", "Axel Thesleff"),
        }
    )
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]
    key = target.search_cache_key(source[0]["name"], source[0]["artists"])
    cache["search"][key] = "manual-1"
    cache["manual"].add(key)
    remember_original(cache, key, "orig-1", datetime.date(2026, 12, 5))

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True)

    assert stats["added"] == 1
    assert stats["originals"] == 0
    assert target.added_ids == ["manual-1"]
    assert target.search_queries == []


def test_membership_only_id_is_never_stored(tmp_path):
    target = FakeOriginalTarget(catalog={"i.lib123": _cat_track("i.lib123", "Bad Karma", "Axel Thesleff")})
    target.membership_only_ids.add("i.lib123")
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True)

    assert stats["added"] == 0
    assert stats["missing"] == 1
    assert stats["originals"] == 0
    key = target.search_cache_key(source[0]["name"], source[0]["artists"])
    assert key not in cache["original"]
