"""Engine integration tests for opt-in original-song fallback in one-way syncs."""

from __future__ import annotations

import datetime

import pytest

from songmirror.engine import archive, resolve_cache
from songmirror.engine.resolve_cache import (
    load_cache,
    original_lookup,
    reject_original,
    remember_original,
    save_cache,
)
from songmirror.engine.targets.base import (
    MirrorTarget,
    TargetTransientError,
    mirror_pair,
    reconcile,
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


def _run_pair(tmp_path, target, sp_tracks, cache, *, match_originals=False, max_removals=5, today=None, release_days=None):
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
            release_days=release_days,
            match_originals=match_originals,
            source_key="ytmusic",
            source_name="YouTube Music",
            today=today or datetime.date(2026, 12, 5),
        )
    finally:
        songs.close()


def test_release_window_filters_before_resolution_and_retains_aged_tracks(tmp_path):
    source = [
        {**_src_track(str(index), title, "Artist"), "release_date": date}
        for index, (title, date) in enumerate([
            ("Boundary", "2026-11-22"), ("Today", "2026-12-05"), ("Older", "2026-11-21"),
            ("Future", "2026-12-06"), ("Unknown", None), ("Partial", "2026"),
        ])
    ]
    target = FakeOriginalTarget(catalog={
        track["id"]: _cat_track(track["id"], track["name"], "Artist", duration_ms=260_000)
        for track in source
    })
    cache = load_cache(tmp_path / "cache.json")
    stats = _run_pair(tmp_path, target, source, cache, release_days=14)
    assert stats["added"] == 2
    assert stats["deferred"] == stats["missing"] == 0
    assert set(target.resolve_calls) == {"Boundary", "Today"}
    # All tracks have aged out but remain in the source. No removal is authorized.
    stats = _run_pair(tmp_path, target, source, cache, release_days=14,
                      today=datetime.date(2027, 1, 1))
    assert stats["added"] == stats["removed"] == 0
    assert not target.removed_ids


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


@pytest.mark.parametrize("version_bump", [False, True])
def test_switching_off_keeps_existing_originals(tmp_path, monkeypatch, version_bump):
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    path = tmp_path / "cache.json"
    cache = load_cache(path)
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]

    pass1 = _run_pair(tmp_path, target, source, cache, match_originals=True)
    assert pass1["added"] == 1
    save_cache(path, cache)
    if version_bump:
        monkeypatch.setattr(resolve_cache, "MATCHING_CACHE_VERSION", resolve_cache.MATCHING_CACHE_VERSION + 1)

    pass2 = _run_pair(tmp_path, target, source, load_cache(path), match_originals=False)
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
    # The search answers, just with no matching song: a real miss.
    target = FakeOriginalTarget(catalog={"other": _cat_track("other", "Different Song", "Someone Else")})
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
    # The library-only id is never stored; the search is remembered as a miss.
    assert cache["original"][key]["id"] is None


# -- reconcile (N-way / group mirror peers) ----------------------------------
class FakeReconcilePeer(FakeOriginalTarget):
    def __init__(self, source_name, *, catalog=None, initial_tracks=None):
        super().__init__(catalog=catalog, initial_tracks=initial_tracks)
        self.source = source_name
        self.provider = source_name
        self.name = source_name.title()
        self.tag = source_name

    def native_isrc_map(self, cache):
        return {}


def _reconcile_pass(tmp_path, peers, caches, *, authority_sources, match_originals=True, today=None, release_days=None):
    songs = archive.connect(str(tmp_path / "reconcile.db"))
    try:
        playlists = {p.source: {"id": f"pl-{p.source}", "name": "Favorites"} for p in peers}
        return reconcile(
            peers,
            "Favorites",
            playlists,
            caches,
            songs,
            execute=True,
            max_removals=5,
            max_adds=50,
            match_originals=match_originals,
            authority_sources=authority_sources,
            release_days=release_days,
            today=today or datetime.date(2026, 12, 5),
        )
    finally:
        songs.close()


@pytest.mark.parametrize("authorities", [None, {"spotify", "ytmusic"}])
def test_release_window_in_peer_addition_plan(tmp_path, authorities):
    tracks = [
        {**_src_track("1", "Old", "Artist"), "release_date": "2025-12-04"},
        {**_src_track("2", "New", "Artist"), "release_date": "2026-12-04"},
        _src_track("3", "Unknown", "Artist"),
    ]
    destination = FakeReconcilePeer("apple", catalog={
        t["id"]: _cat_track(t["id"], t["name"], "Artist", duration_ms=260_000)
        for t in tracks
    })
    peers = [FakeReconcilePeer(name, initial_tracks=tracks) for name in ("spotify", "ytmusic")]
    peers.append(destination)
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}
    stats = _reconcile_pass(tmp_path, peers, caches, authority_sources=authorities,
                            match_originals=False, release_days=14)
    assert stats["added"] == 1
    assert stats["deferred"] == 0
    assert destination.resolve_calls == ["New"]
    assert destination.added_ids == ["2"]
    stats = _reconcile_pass(tmp_path, peers, caches, authority_sources=authorities,
                            match_originals=False, release_days=14, today=datetime.date(2027, 1, 1))
    assert stats["added"] == stats["removed"] == 0


def test_mirror_peer_gets_original_and_is_stable_over_two_passes(tmp_path):
    slow_track = _src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    yt = FakeReconcilePeer("ytmusic", initial_tracks=[slow_track])
    # Authority 2 (spotify) has the exact slowed track in its catalog so authorities stay clean
    spotify = FakeReconcilePeer(
        "spotify",
        catalog={
            "sp-slow": _cat_track(
                "sp-slow", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel", duration_ms=260_000
            )
        },
        initial_tracks=[
            {
                "id": "sp-slow",
                "name": "Axel Thesleff - Bad Karma (slowed + reverb)",
                "artists": ["FanChannel"],
                "artist": "FanChannel",
                "duration_ms": 260_000,
            }
        ],
    )
    # Mirror peer (apple) only has the plain original
    apple = FakeReconcilePeer(
        "apple",
        catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff", duration_ms=200_000)},
    )
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}
    today = datetime.date(2026, 12, 5)

    pass1 = _reconcile_pass(
        tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], match_originals=True, today=today
    )
    assert pass1["added"] == 1
    assert pass1["originals"] == 1
    assert [t["id"] for t in apple.tracks] == ["ap-orig"]

    # Pass 2: original on mirror is stable — not re-added, not held, not removed
    apple.search_queries.clear()
    pass2 = _reconcile_pass(
        tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], match_originals=True, today=today
    )
    assert pass2["added"] == 0
    assert pass2["removed"] == 0
    assert pass2["missing"] == 0
    assert pass2["held"] == 0
    assert pass2["uncertain_matches"] == 0
    assert [t["id"] for t in apple.tracks] == ["ap-orig"]
    assert apple.search_queries == []

    # Pass 3 with toggle switched off: existing original stays present and is not removed
    pass3 = _reconcile_pass(
        tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], match_originals=False, today=today
    )
    assert pass3["added"] == 0
    assert pass3["removed"] == 0
    assert [t["id"] for t in apple.tracks] == ["ap-orig"]


def test_authoritative_member_never_gets_original(tmp_path):
    slow_track = _src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    yt = FakeReconcilePeer("ytmusic", initial_tracks=[slow_track])
    # Spotify is an authority (both in N-way and in group mode) and only has the plain original
    spotify = FakeReconcilePeer(
        "spotify",
        catalog={"sp-orig": _cat_track("sp-orig", "Bad Karma", "Axel Thesleff", duration_ms=200_000)},
    )
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in (yt, spotify)}

    # Pure N-way (authority_sources=None): every peer is authoritative
    stats_nway = _reconcile_pass(tmp_path, [yt, spotify], caches, authority_sources=None, match_originals=True)
    assert stats_nway["added"] == 0
    assert stats_nway["originals"] == 0
    assert spotify.tracks == []
    assert spotify.search_queries == []

    # Group mode where both yt and spotify are authorities
    apple = FakeReconcilePeer(
        "apple",
        catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff", duration_ms=200_000)},
    )
    caches["apple"] = load_cache(tmp_path / "apple.json")
    stats_group = _reconcile_pass(
        tmp_path, [yt, spotify, apple], caches, authority_sources=["ytmusic", "spotify"], match_originals=True
    )
    # Mirror (apple) gets the original; authority (spotify) does NOT
    assert [t["id"] for t in apple.tracks] == ["ap-orig"]
    assert spotify.tracks == []
    assert spotify.search_queries == []
    assert stats_group["originals"] == 1


def test_original_never_flows_back_to_authority(tmp_path):
    slow_track = _src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    yt = FakeReconcilePeer(
        "ytmusic",
        catalog={"yt-orig": _cat_track("yt-orig", "Bad Karma", "Axel Thesleff", duration_ms=200_000)},
        initial_tracks=[slow_track],
    )
    spotify = FakeReconcilePeer(
        "spotify",
        catalog={"sp-orig": _cat_track("sp-orig", "Bad Karma", "Axel Thesleff", duration_ms=200_000)},
        initial_tracks=[
            {
                "id": "sp-slow",
                "name": "Axel Thesleff - Bad Karma (slowed + reverb)",
                "artists": ["FanChannel"],
                "artist": "FanChannel",
                "duration_ms": 260_000,
            }
        ],
    )
    apple = FakeReconcilePeer(
        "apple",
        catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff", duration_ms=200_000)},
    )
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}

    # Pass 1: mirror receives "Bad Karma" (ap-orig)
    _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], match_originals=True)
    assert [t["id"] for t in apple.tracks] == ["ap-orig"]

    # Pass 2: "Bad Karma" on mirror must never propagate back to ytmusic or spotify
    _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], match_originals=True)
    assert [t["id"] for t in yt.tracks] == ["yt-1"]
    assert [t["id"] for t in spotify.tracks] == ["sp-slow"]
    assert yt.added_ids == []
    assert spotify.added_ids == []


def test_reconcile_two_uploads_mapping_to_same_original_stay_stable(tmp_path):
    slow_track = _src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    sped_track = _src_track("yt-2", "Axel Thesleff - Bad Karma (sped up)", "AnotherFan")
    yt = FakeReconcilePeer("ytmusic", initial_tracks=[slow_track, sped_track])
    spotify = FakeReconcilePeer(
        "spotify",
        initial_tracks=[
            {
                "id": "sp-slow",
                "name": "Axel Thesleff - Bad Karma (slowed + reverb)",
                "artists": ["FanChannel"],
                "artist": "FanChannel",
                "duration_ms": 260_000,
            },
            {
                "id": "sp-sped",
                "name": "Axel Thesleff - Bad Karma (sped up)",
                "artists": ["AnotherFan"],
                "artist": "AnotherFan",
                "duration_ms": 170_000,
            },
        ],
    )
    apple = FakeReconcilePeer(
        "apple",
        catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff", duration_ms=200_000)},
    )
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}

    pass1 = _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], match_originals=True)
    assert pass1["added"] == 1
    assert pass1["originals"] == 1
    assert pass1["originals_covered"] == 1
    assert [t["id"] for t in apple.tracks] == ["ap-orig"]

    pass2 = _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], match_originals=True)
    assert pass2["added"] == 0
    assert pass2["removed"] == 0
    assert pass2["deferred"] == 0
    assert pass2["held"] == 0
    assert pass2["originals_covered"] == 1
    assert [t["id"] for t in apple.tracks] == ["ap-orig"]


def test_fmt_counts_includes_originals_only_when_nonzero():
    from songmirror.engine.logs import fmt_counts

    plain = fmt_counts(2, 0, missing=1, originals=0)
    assert "originals" not in plain
    with_orig = fmt_counts(2, 0, missing=1, originals=2)
    assert "2 originals" in with_orig
    assert "1 missing" in with_orig



# -- review follow-ups ---------------------------------------------------------
class RefusingTarget(FakeOriginalTarget):
    """Writes every id except those in ``refused`` and reports what it wrote."""

    def __init__(self, *, refused=(), **kwargs):
        super().__init__(**kwargs)
        self.refused = set(refused)

    def add(self, playlist, target_ids):
        written = [tid for tid in target_ids if str(tid) not in self.refused]
        super().add(playlist, written)
        return written


def test_two_cached_uploads_of_one_original_add_it_once(tmp_path):
    """A dry run caches both uploads' original; the executed pass adds one copy."""
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    cache = load_cache(tmp_path / "cache.json")
    source = [
        _src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel"),
        _src_track("yt-2", "Axel Thesleff - Bad Karma (sped up)", "OtherFan"),
    ]
    today = datetime.date(2026, 12, 5)
    for track in source:
        remember_original(cache, target.search_cache_key(track["name"], track["artists"]), "orig-1", today)

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True)

    assert target.added_ids == ["orig-1"]
    assert stats["originals"] == 1
    assert stats["originals_covered"] == 1
    assert stats["missing"] == 0


def test_refused_original_becomes_a_miss_with_its_covered_uploads(tmp_path):
    target = RefusingTarget(
        refused={"orig-1"},
        catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")},
    )
    cache = load_cache(tmp_path / "cache.json")
    source = [
        _src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel"),
        _src_track("yt-2", "Axel Thesleff - Bad Karma (sped up)", "OtherFan"),
    ]
    today = datetime.date(2026, 12, 5)

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True, today=today)

    assert target.tracks == []
    assert stats["missing"] == 2
    assert stats["originals_covered"] == 0
    for track in source:
        key = target.search_cache_key(track["name"], track["artists"])
        assert original_lookup(cache, key, today) == ("fresh-miss", None)


def test_manual_match_beats_original_already_on_the_destination(tmp_path):
    """A hand-set match wins even when the saved original is already present."""
    orig = _cat_track("orig-1", "Bad Karma", "Axel Thesleff")
    target = FakeOriginalTarget(
        catalog={"orig-1": orig, "manual-1": _cat_track("manual-1", "Bad Karma (Special)", "Axel Thesleff")},
        initial_tracks=[{**orig, "artist": "Axel Thesleff"}],
    )
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]
    key = target.search_cache_key(source[0]["name"], source[0]["artists"])
    cache["search"][key] = "manual-1"
    cache["manual"].add(key)
    remember_original(cache, key, "orig-1", datetime.date(2026, 12, 5))

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True)

    assert target.added_ids == ["manual-1"]
    assert stats["originals"] == 0
    assert target.removed_ids == ["orig-1"]


def test_original_never_writes_an_archive_link(tmp_path):
    """Spotify-sourced originals stay out of archive.links (which anchor identity)."""
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("sp-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]
    songs = archive.connect(str(tmp_path / "songs.db"))
    try:
        stats = mirror_pair(
            target, source, {"id": "sp-pl", "name": "Favorites"}, {"id": "tgt", "name": "Favorites"},
            cache, songs, execute=True, max_removals=5, max_adds=50, match_originals=True,
            source_key="spotify", source_name="Spotify", today=datetime.date(2026, 12, 5),
        )
        assert stats["originals"] == 1
        assert archive.get_links(songs, "apple", ["sp-1"]) == {}
    finally:
        songs.close()


def _authorities(tracks):
    """Two authority peers holding the same rows, so authorities stay in agreement."""
    def rows(prefix):
        return [{**t, "id": f"{prefix}-{t['id']}", "artist": t["artists"][0]} for t in tracks]

    yt = FakeReconcilePeer("ytmusic", initial_tracks=rows("yt"))
    spotify = FakeReconcilePeer("spotify", initial_tracks=rows("sp"))
    return yt, spotify


def test_reconcile_original_never_writes_an_archive_link(tmp_path):
    yt, spotify = _authorities([_src_track("1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")])
    apple = FakeReconcilePeer(
        "apple", catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff")},
    )
    peers = [spotify, yt, apple]  # Spotify first: its row is the canonical one that links key on
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}
    stats = _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"])

    assert stats["originals"] == 1
    songs = archive.connect(str(tmp_path / "reconcile.db"))
    try:
        assert archive.get_links(songs, "apple", ["sp-1"]) == {}
    finally:
        songs.close()


def test_reconcile_real_song_replaces_queued_upload_original(tmp_path):
    """Upload queued first, real song resolves to the same id: one add, no blocker."""
    upload = _src_track("1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    upload["added_at"] = "2026-11-01T00:00:00Z"
    real = _src_track("2", "Bad Karma", "Axel Thesleff", duration_ms=200_000)
    yt, spotify = _authorities([upload, real])
    apple = FakeReconcilePeer(
        "apple", catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff")},
    )
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}

    pass1 = _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"])
    assert apple.added_ids == ["ap-orig"]
    assert pass1["deferred"] == 0
    assert pass1["originals"] == 0  # the one addition now stands for the real song
    assert pass1["originals_covered"] == 1

    pass2 = _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"])
    assert pass2["added"] == 0
    assert pass2["removed"] == 0
    assert pass2["deferred"] == 0
    assert pass2["held"] == 0
    assert [t["id"] for t in apple.tracks] == ["ap-orig"]


def test_reconcile_refused_original_becomes_a_miss(tmp_path):
    class RefusingPeer(FakeReconcilePeer):
        def add(self, playlist, target_ids):
            return []

    slow = _src_track("1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    yt, spotify = _authorities([slow])
    apple = RefusingPeer("apple", catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff")})
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}
    today = datetime.date(2026, 12, 5)

    stats = _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], today=today)

    assert stats["missing"] == 1
    key = apple.search_cache_key(slow["name"], slow["artists"])
    assert original_lookup(caches["apple"], key, today) == ("fresh-miss", None)


class _ErrorTarget(FakeOriginalTarget):
    def __init__(self, error, **kwargs):
        super().__init__(**kwargs)
        self.error = error

    def search_candidates(self, query, *, limit=5):
        raise self.error


def test_auth_error_in_fallback_is_fatal_and_caches_nothing(tmp_path):
    from songmirror.engine.targets.base import TargetAuthError

    target = _ErrorTarget(TargetAuthError("signed out"))
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]

    with pytest.raises(TargetAuthError):
        _run_pair(tmp_path, target, source, cache, match_originals=True)
    assert cache["original"] == {}


@pytest.mark.parametrize("error", [NotImplementedError(), RuntimeError("bad response")])
def test_unsupported_or_failing_search_is_a_miss_that_is_not_cached(tmp_path, error):
    target = _ErrorTarget(error)
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True)

    assert stats["missing"] == 1
    assert cache["original"] == {}


def test_reconcile_original_claim_yields_to_the_real_song_on_the_mirror(tmp_path):
    """The mirror already holds the original; the real song and an upload both
    point at it. The real song keeps the entry, the upload is served by it,
    and nothing is deferred or held."""
    upload = _src_track("1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    upload["added_at"] = "2026-11-01T00:00:00Z"
    real = _src_track("2", "Bad Karma", "Axel Thesleff", duration_ms=200_000)
    yt, spotify = _authorities([upload, real])
    # A remaster-titled entry: the same recording as the real song, but under
    # its own identity, so the real song claims it as an equivalent entry.
    existing = {**_cat_track("ap-orig", "Bad Karma - 2019 Remaster", "Axel Thesleff"), "artist": "Axel Thesleff"}
    apple = FakeReconcilePeer(
        "apple",
        catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma - 2019 Remaster", "Axel Thesleff")},
        initial_tracks=[existing],
    )
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}
    today = datetime.date(2026, 12, 5)
    remember_original(caches["apple"], apple.search_cache_key(upload["name"], upload["artists"]), "ap-orig", today)

    for _ in range(2):
        stats = _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], today=today)
        assert stats["added"] == 0
        assert stats["removed"] == 0
        assert stats["deferred"] == 0
        assert stats["held"] == 0
        assert [t["id"] for t in apple.tracks] == ["ap-orig"]


def test_option_off_never_adds_a_cached_original_that_is_absent(tmp_path):
    """An original cached earlier (say by a dry run) is not added once the option is off."""
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]
    key = target.search_cache_key(source[0]["name"], source[0]["artists"])
    remember_original(cache, key, "orig-1", datetime.date(2026, 12, 5))

    stats = _run_pair(tmp_path, target, source, cache, match_originals=False)

    assert target.added_ids == []
    assert stats["missing"] == 1


def test_reconcile_option_off_never_adds_a_cached_original_that_is_absent(tmp_path):
    slow = _src_track("1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    yt, spotify = _authorities([slow])
    apple = FakeReconcilePeer("apple", catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff")})
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}
    today = datetime.date(2026, 12, 5)
    remember_original(caches["apple"], apple.search_cache_key(slow["name"], slow["artists"]), "ap-orig", today)

    stats = _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"],
                            match_originals=False, today=today)

    assert apple.added_ids == []
    assert stats["originals"] == 0
    assert apple.search_queries == []


def test_cached_membership_only_original_is_ignored(tmp_path):
    target = FakeOriginalTarget(catalog={"i.lib1": _cat_track("i.lib1", "Bad Karma", "Axel Thesleff")})
    target.membership_only_ids.add("i.lib1")
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]
    remember_original(cache, target.search_cache_key(source[0]["name"], source[0]["artists"]),
                      "i.lib1", datetime.date(2026, 12, 5))

    stats = _run_pair(tmp_path, target, source, cache, match_originals=True)

    assert target.added_ids == []
    assert stats["missing"] == 1


class _ErrorPeer(FakeReconcilePeer):
    def __init__(self, source_name, error, **kwargs):
        super().__init__(source_name, **kwargs)
        self.error = error

    def search_candidates(self, query, *, limit=5):
        raise self.error


@pytest.mark.parametrize(("error", "deferred"), [
    (TargetTransientError("rate limited", retry_after=5), 1),
    (RuntimeError("bad response"), 0),
])
def test_reconcile_fallback_errors_cache_nothing(tmp_path, error, deferred):
    slow = _src_track("1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    yt, spotify = _authorities([slow])
    apple = _ErrorPeer("apple", error)
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}

    stats = _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"])

    assert stats["deferred"] == deferred
    assert apple.added_ids == []
    assert caches["apple"]["original"] == {}


def test_mirror_pair_relabels_a_queued_original_for_the_real_song(tmp_path):
    """Upload first, real song second, same id: one add, counted as the real song."""
    target = FakeOriginalTarget(catalog={"orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff")})
    cache = load_cache(tmp_path / "cache.json")
    upload = _src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    upload["added_at"] = "2026-11-01T00:00:00Z"
    real = _src_track("yt-2", "Bad Karma", "Axel Thesleff", duration_ms=200_000)

    stats = _run_pair(tmp_path, target, [upload, real], cache, match_originals=True)

    assert target.added_ids == ["orig-1"]
    assert stats["originals"] == 0
    assert stats["originals_covered"] == 1
    assert stats["missing"] == 0


def test_reconcile_never_adds_a_cached_original_for_an_unavailable_row(tmp_path):
    """A row that turned unavailable (its title restored from the archive) keeps
    no right to a new original copy on the mirror."""
    slow = _src_track("1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")
    yt, spotify = _authorities([slow])
    apple = FakeReconcilePeer("apple", catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff")})
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}
    today = datetime.date(2026, 12, 5)
    _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"],
                    match_originals=False, today=today)
    remember_original(caches["apple"], apple.search_cache_key(slow["name"], slow["artists"]), "ap-orig", today)
    for peer in (yt, spotify):
        peer.tracks = [{**row, "unavailable": True, "name": ""} for row in peer.tracks]

    _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"], today=today)

    assert apple.added_ids == []


def test_promoted_real_song_keeps_its_place_in_source_order(tmp_path):
    """Upload of A, then B, then the real A: B is written before A."""
    target = FakeOriginalTarget(catalog={
        "orig-a": _cat_track("orig-a", "Bad Karma", "Axel Thesleff"),
        "song-b": _cat_track("song-b", "Other Song", "Someone Else"),
    })
    cache = load_cache(tmp_path / "cache.json")
    upload = {**_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel"),
              "added_at": "2026-11-01T00:00:00Z"}
    other = {**_src_track("yt-2", "Other Song", "Someone Else"), "added_at": "2026-11-02T00:00:00Z"}
    real = {**_src_track("yt-3", "Bad Karma", "Axel Thesleff", duration_ms=200_000),
            "added_at": "2026-11-03T00:00:00Z"}

    _run_pair(tmp_path, target, [upload, other, real], cache, match_originals=True)

    assert target.added_ids == ["song-b", "orig-a"]


def test_reconcile_promoted_real_song_keeps_its_place_in_source_order(tmp_path):
    upload = {**_src_track("1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel"),
              "added_at": "2026-11-01T00:00:00Z"}
    other = {**_src_track("2", "Other Song", "Someone Else"), "added_at": "2026-11-02T00:00:00Z"}
    real = {**_src_track("3", "Bad Karma", "Axel Thesleff", duration_ms=200_000), "added_at": "2026-11-03T00:00:00Z"}
    yt, spotify = _authorities([upload, other, real])
    apple = FakeReconcilePeer("apple", catalog={
        "ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff"),
        "ap-b": _cat_track("ap-b", "Other Song", "Someone Else"),
    })
    peers = [yt, spotify, apple]
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}

    _reconcile_pass(tmp_path, peers, caches, authority_sources=["ytmusic", "spotify"])

    assert apple.added_ids == ["ap-b", "ap-orig"]


def test_search_that_returned_nothing_is_retried_the_next_day(tmp_path):
    """An empty answer to every query may be a failed read, so it is not a 30-day miss."""
    target = FakeOriginalTarget(catalog={})
    cache = load_cache(tmp_path / "cache.json")
    source = [_src_track("yt-1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")]
    day0 = datetime.date(2026, 11, 1)

    _run_pair(tmp_path, target, source, cache, match_originals=True, today=day0)
    target.search_queries.clear()
    _run_pair(tmp_path, target, source, cache, match_originals=True, today=day0)
    assert target.search_queries == []  # not hammered within the same day

    target.catalog["orig-1"] = _cat_track("orig-1", "Bad Karma", "Axel Thesleff")
    stats = _run_pair(tmp_path, target, source, cache, match_originals=True,
                      today=day0 + datetime.timedelta(days=1))
    assert stats["originals"] == 1


def test_removing_an_upload_removes_its_original_even_if_the_source_lacks_the_original(tmp_path):
    """The removal check asks the source about the upload that left, not about
    the original, which the source catalog may never have had."""
    upload_name = "Axel Thesleff - Bad Karma (slowed + reverb)"

    class SourceCatalog(FakeOriginalTarget):
        source = provider = "ytmusic"

        def search_candidates(self, query, *, limit=5):
            return [_cat_track("yt-1", upload_name, "FanChannel")]  # never the plain original

        def resolve(self, sp_track, cache):
            return None, None

    other_src = _src_track("yt-2", "Other Song", "Someone Else", duration_ms=200_000)
    target = FakeOriginalTarget(catalog={
        "orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff"),
        "other": _cat_track("other", "Other Song", "Someone Else"),
    })
    cache = load_cache(tmp_path / "cache.json")
    upload = _src_track("yt-1", upload_name, "FanChannel")
    peer = SourceCatalog()
    songs = archive.connect(str(tmp_path / "songs.db"))
    try:
        def run(tracks):
            return mirror_pair(
                target, tracks, {"id": "yt-pl", "name": "Favorites"}, {"id": "tgt", "name": "Favorites"},
                cache, songs, execute=True, max_removals=5, max_adds=50, match_originals=True,
                source_key="ytmusic", source_name="YouTube Music", today=datetime.date(2026, 12, 5),
                catalog_peers={"ytmusic": (peer, load_cache(tmp_path / "yt.json"))}, check_key="check:fav",
            )

        run([upload, other_src])
        assert sorted(t["id"] for t in target.tracks) == ["orig-1", "other"]

        stats = run([other_src])  # the upload left the YouTube playlist
        assert stats["removed"] == 1
        assert [t["id"] for t in target.tracks] == ["other"]
    finally:
        songs.close()


def test_exact_row_claims_the_entry_before_a_trusted_original():
    from songmirror.engine.targets.base import _ordered_current_matches

    upload = {**_src_track("u", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")}
    real = _src_track("r", "Bad Karma", "Axel Thesleff", duration_ms=200_000)
    entry = {**_cat_track("orig", "Bad Karma", "Axel Thesleff"), "artist": "Axel Thesleff"}

    matches = _ordered_current_matches(
        [upload, real], [entry], {"u": {"orig"}, "r": {"orig"}}, lambda t: t["id"],
        trusted={("u", "orig")},
    )

    assert id(real) in matches and id(upload) not in matches


def test_deleting_the_real_song_removes_it_even_if_an_upload_shares_its_id(tmp_path):
    """A real song the user deleted is a removal, even when its id is also some
    upload's saved original and that upload is no longer offered."""
    class SourceCatalog(FakeOriginalTarget):
        source = provider = "ytmusic"

        def search_candidates(self, query, *, limit=5):
            return [_cat_track("yt-r", "Bad Karma", "Axel Thesleff")]  # offers the real song only

        def resolve(self, sp_track, cache):
            return None, None

    real = _src_track("yt-r", "Bad Karma", "Axel Thesleff", duration_ms=200_000)
    other_src = _src_track("yt-2", "Other Song", "Someone Else", duration_ms=200_000)
    target = FakeOriginalTarget(catalog={
        "orig-1": _cat_track("orig-1", "Bad Karma", "Axel Thesleff"),
        "other": _cat_track("other", "Other Song", "Someone Else"),
    })
    cache = load_cache(tmp_path / "cache.json")
    remember_original(cache, "gone upload|fanchannel", "orig-1", datetime.date(2026, 12, 5))
    cache["search"][target.search_cache_key(real["name"], real["artists"])] = "orig-1"
    peer = SourceCatalog()
    songs = archive.connect(str(tmp_path / "songs.db"))
    try:
        def run(tracks):
            return mirror_pair(
                target, tracks, {"id": "yt-pl", "name": "Favorites"}, {"id": "tgt", "name": "Favorites"},
                cache, songs, execute=True, max_removals=5, max_adds=50, match_originals=True,
                source_key="ytmusic", source_name="YouTube Music", today=datetime.date(2026, 12, 5),
                catalog_peers={"ytmusic": (peer, load_cache(tmp_path / "yt.json"))}, check_key="check:fav",
            )

        run([real, other_src])
        assert sorted(t["id"] for t in target.tracks) == ["orig-1", "other"]
        stats = run([other_src])
        assert stats["removed"] == 1
    finally:
        songs.close()


def test_empty_query_plan_is_not_marked_for_a_daily_retry(tmp_path):
    target = FakeOriginalTarget(catalog={})
    cache = load_cache(tmp_path / "cache.json")
    source = [{**_src_track("yt-1", "Untitled", ""), "artists": []}]

    _run_pair(tmp_path, target, source, cache, match_originals=True)

    entry = next(iter(cache["original"].values()), {})
    assert "retry_days" not in entry


def test_refused_original_keeps_the_saved_exact_link(tmp_path):
    class RefusingPeer(FakeReconcilePeer):
        def add(self, playlist, target_ids):
            return []

    yt, spotify = _authorities([_src_track("1", "Axel Thesleff - Bad Karma (slowed + reverb)", "FanChannel")])
    apple = RefusingPeer("apple", catalog={"ap-orig": _cat_track("ap-orig", "Bad Karma", "Axel Thesleff")})
    peers = [spotify, yt, apple]  # Spotify first: its row is the canonical one that links key on
    caches = {p.source: load_cache(tmp_path / f"{p.source}.json") for p in peers}
    songs = archive.connect(str(tmp_path / "reconcile.db"))
    try:
        archive.set_links(songs, "apple", {"sp-1": "ap-exact"})
    finally:
        songs.close()

    _reconcile_pass(tmp_path, peers, caches, authority_sources=["spotify", "ytmusic"])

    songs = archive.connect(str(tmp_path / "reconcile.db"))
    try:
        assert archive.get_links(songs, "apple", ["sp-1"]) == {"sp-1": "ap-exact"}
    finally:
        songs.close()
