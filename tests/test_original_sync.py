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


def _reconcile_pass(tmp_path, peers, caches, *, authority_sources, match_originals=True, today=None):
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
            today=today or datetime.date(2026, 12, 5),
        )
    finally:
        songs.close()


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

