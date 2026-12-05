"""Isolated transfer() copy engine + conflict reporting, and TransferService."""

import asyncio
from types import SimpleNamespace

import pytest

from songmirror.services.events import EventBus
from songmirror.services.account_profiles import AccountProfileStore
from songmirror.services.settings import SettingsStore
from songmirror.services.sync_service import SyncService
from songmirror.services.transfers import (
    TransferPreviewError, TransferService, transfer,
)


class _Src:
    source = "spotify"

    def playlist_tracks(self, pl):
        return [
            {"id": "a", "name": "Match", "artists": ["A"], "duration_ms": 1000, "isrc": "I1", "added_at": "2020"},
            {"id": "b", "name": "NoMatch", "artists": ["B"], "duration_ms": 1000, "isrc": "I2", "added_at": "2021"},
            {"id": "c", "name": "Dup", "artists": ["C"], "duration_ms": 1000, "isrc": "I3", "added_at": "2019"},
        ]


def _dst_factory(added):
    class _Dst:
        source = "apple"  # Apple-shaped tracks: singular `artist`, no `artists`

        def playlist_tracks(self, pl):
            return [{"id": "z", "name": "Dup", "artist": "C", "duration_ms": 1000}]

        def resolve(self, norm, cache):
            return ("dest-" + norm["name"], "search") if norm["name"] == "Match" else (None, None)

        def add(self, pl, ids):
            added.extend(ids)

    return _Dst()


def test_transfer_copies_matches_skips_dupes_reports_conflicts():
    added = []
    res = transfer(_Src(), _dst_factory(added), {"id": "s"}, {"id": "d"},
                   {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100)
    assert res["added"] == 1
    assert added == ["dest-Match"]                          # matchable track added
    assert [c["name"] for c in res["not_found"]] == ["NoMatch"]  # unresolvable -> conflict
    # "Dup" already exists on the destination (same track_key) -> skipped, not re-added


def test_transfer_enriches_pending_tracks_before_destination_prefetch():
    source, added, calls = _Src(), [], []
    destination = _dst_factory(added)

    def enrich(tracks, **kwargs):
        calls.append(("enrich", [track["id"] for track in tracks]))
        kwargs["on_progress"](1, len(tracks))
        for track in tracks:
            track["isrc"] = "GBAYE9200070"

    def prefetch(tracks, cache, *, should_continue=None):
        calls.append(("prefetch", [track["isrc"] for track in tracks]))

    source.enrich_isrcs = enrich
    destination.prefetch = prefetch
    metadata_progress, matching_progress = [], []
    transfer(source, destination, {"id": "s"}, {"id": "d"},
             {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100,
             on_metadata_progress=lambda n, total: metadata_progress.append((n, total)),
             on_progress=lambda n, total, added: matching_progress.append((n, total)))
    assert calls == [("enrich", ["a", "b"]), ("prefetch", ["GBAYE9200070", "GBAYE9200070"])]
    assert metadata_progress == [(1, 2)]
    assert matching_progress[1] == (0, 3)  # restore the source total after metadata preparation
    assert added == ["dest-Match"]


def test_transfer_metadata_failure_prevents_destination_writes():
    source, added = _Src(), []

    def enrich(*args, **kwargs):
        raise RuntimeError("metadata rate limited")

    source.enrich_isrcs = enrich
    with pytest.raises(RuntimeError, match="metadata rate limited"):
        transfer(source, _dst_factory(added), {"id": "s"}, {"id": "d"},
                 {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100)
    assert added == []


@pytest.mark.parametrize("action", ["pause", "stop"])
@pytest.mark.parametrize("provider", ["qobuz", "amazon_music", "deezer"])
def test_transfer_interrupts_destination_prefetch(monkeypatch, provider, action):
    from importlib import import_module

    module = import_module(f"songmirror.engine.targets.{provider}")
    cls = getattr(module, {"qobuz": "QobuzTarget", "amazon_music": "AmazonMusicTarget",
                           "deezer": "DeezerTarget"}[provider])
    target = cls.__new__(cls)
    target.playlist_tracks = lambda _: []
    state, calls = ["run"], []

    def lookup(*args):
        calls.append(args)
        state[0] = action
        return {} if provider == "deezer" else []

    target._search = lookup
    target._catalog_get = lookup
    target.resolve = lambda *_: pytest.fail("resolved after interruption")
    target.add = lambda *_: pytest.fail("wrote after interruption")
    monkeypatch.setattr(module, "polite_sleep", lambda _: None)
    cache = {"search": {}, "isrc": {}, "dirty": False}
    result = transfer(_Src(), target, {"id": "s"}, {"id": "d"}, cache,
                      execute=True, max_adds=100, should_continue=lambda: state[0])
    assert len(calls) == 1
    assert len(cache["isrc"]) == 1
    assert result["completed"] is False


def test_symbol_title_manual_mapping_does_not_claim_another_track():
    from songmirror.engine.matching import track_key

    first, second = "##", '(> ﹏ <")'
    tracks = [
        {"id": str(index), "name": title, "artists": ["DEHA INC."],
         "duration_ms": 1000}
        for index, title in enumerate((first, second))
    ]
    source = _Prov(None, tracks, source="ytmusic")
    destination = _Prov(None, [], source="deezer")
    resolved, added = [], []

    def resolve(norm, _cache):
        resolved.append(norm["name"])
        return None, None

    destination.resolve = resolve
    destination.add = lambda _playlist, ids: added.extend(ids)
    key = track_key(first, "DEHA INC.")
    cache = {"isrc": {}, "search": {key: "chosen-id"}, "manual": {key}, "dirty": False}

    result = transfer(source, destination, {"id": "s"}, {"id": "d"}, cache,
                      execute=True, max_adds=100)

    assert added == ["chosen-id"]
    assert resolved == [second]
    assert result["not_found"] == [{"name": second, "artist": "DEHA INC.",
                                     "key": track_key(second, "DEHA INC.")}]


@pytest.mark.parametrize("manual_id", ["70711820", "https://www.deezer.com/tr/track/70711820"])
@pytest.mark.parametrize("already_present", [False, True])
@pytest.mark.parametrize("automatic_match", [None, "12345"])
def test_transfer_manual_conflict_mapping_precedes_automatic_resolution(
    manual_id, already_present, automatic_match,
):
    from songmirror.engine.matching import track_key
    from songmirror.engine.targets.deezer import DeezerTarget

    track = {"id": "video", "name": "Song (Album Version)",
             "artist": "Artist", "artists": ["Artist", "Guest"], "isrc": "ISRC"}
    source = _Prov(None, [track], source="ytmusic")
    destination = DeezerTarget.__new__(DeezerTarget)
    destination.playlist_tracks = lambda _playlist: (
        [{"id": "70711820", "name": "Catalog title", "artists": ["Catalog artist"]}]
        if already_present else []
    )
    added = []
    destination.add = lambda _playlist, ids: added.extend(ids)
    conflict_key = track_key(track["name"], track["artist"])
    search_key = track_key(track["name"], " ".join(track["artists"]))
    cache = {"isrc": {}, "search": {search_key: None, conflict_key: manual_id},
             "manual": {conflict_key}, "dirty": False}
    if automatic_match:
        cache["isrc"]["ISRC"] = [{**track, "id": automatic_match}]

    result = transfer(source, destination, {"id": "s"}, {"id": "d"}, cache,
                      execute=True, max_adds=100)

    assert result["not_found"] == []
    assert result["added"] == (0 if already_present else 1)
    assert added == ([] if already_present else ["70711820"])
    assert cache["search"][conflict_key] == "70711820"


@pytest.mark.parametrize(("has_manual_marker", "cached_id"), [
    (False, "ignored-id"), (True, None), (True, ""),
])
def test_transfer_without_a_usable_manual_choice_uses_the_resolver(has_manual_marker, cached_id):
    from songmirror.engine.matching import track_key

    track = {"id": "video", "name": "Song", "artists": ["Artist"]}
    source = _Prov(None, [track], source="ytmusic")
    destination = _Prov(None, [], source="deezer")
    resolved, added = [], []

    def resolve(norm, _cache):
        resolved.append(norm["name"])
        return "automatic-id", "search"

    destination.resolve = resolve
    destination.add = lambda _playlist, ids: added.extend(ids)
    key = track_key("Song", "Artist")
    cache = {"isrc": {}, "search": {key: cached_id}, "dirty": False}
    if has_manual_marker:
        cache["manual"] = {key}

    result = transfer(source, destination, {"id": "s"}, {"id": "d"}, cache,
                      execute=True, max_adds=100)

    assert result["not_found"] == []
    assert added == ["automatic-id"]
    assert resolved == ["Song"]


def test_transfer_reports_a_provider_rejected_match_and_keeps_copying():
    written = []

    class _Source:
        source = "spotify"

        def playlist_tracks(self, playlist):
            return [
                {"id": "blocked", "name": "Blocked", "artists": ["Artist"],
                 "duration_ms": 1000, "isrc": "I1", "added_at": "2020"},
                {"id": "later", "name": "Later", "artists": ["Artist"],
                 "duration_ms": 1000, "isrc": "I2", "added_at": "2021"},
            ]

    class _Destination:
        source = "apple"

        def playlist_tracks(self, playlist):
            return []

        def resolve(self, track, cache):
            return f"dest-{track['name'].casefold()}", "search"

        def add(self, playlist, ids):
            written.append("dest-later")
            return ["dest-later"]

    result = transfer(
        _Source(),
        _Destination(),
        {"id": "source"},
        {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True,
        max_adds=100,
    )

    assert written == ["dest-later"]
    assert result["added"] == 1
    assert [conflict["name"] for conflict in result["not_found"]] == ["Blocked"]


def test_transfer_skips_unavailable_tidal_entries_without_aborting():
    added = []
    progress = []

    class _TidalSource:
        source = "tidal"

        def playlist_tracks(self, playlist):
            raise AssertionError("one-off transfers must use the tolerant source reader")

        def playlist_tracks_for_transfer(self, playlist):
            return [
                {
                    "id": "hidden",
                    "name": "Unavailable TIDAL track",
                    "artist": "Catalog ID hidden",
                    "unavailable": True,
                },
                {
                    "id": "available",
                    "name": "Available",
                    "artists": ["Artist"],
                    "duration_ms": 1000,
                    "isrc": "USAAA2600001",
                },
            ]

    class _Destination:
        source = "apple"

        def playlist_tracks(self, playlist):
            return []

        def resolve(self, track, cache):
            return "apple-track", "isrc"

        def add(self, playlist, ids):
            added.extend(ids)

    result = transfer(
        _TidalSource(),
        _Destination(),
        {"id": "source"},
        {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True,
        max_adds=100,
        on_progress=lambda processed, total, added_count: progress.append(
            (processed, total, added_count)
        ),
    )

    assert result["added"] == 1
    assert result["unavailable"] == 1
    assert result["not_found"] == []
    assert added == ["apple-track"]
    assert progress == [(1, 2, 0), (2, 2, 0), (2, 2, 1)]


def test_transfer_ignores_unavailable_tidal_destination_entries_during_dedup():
    added = []

    class _Source:
        source = "apple"

        def playlist_tracks(self, playlist):
            return [{
                "id": "source-track",
                "name": "Available",
                "artists": ["Artist"],
                "duration_ms": 1000,
                "isrc": "USAAA2600001",
            }]

    class _TidalDestination:
        source = "tidal"

        def playlist_tracks(self, playlist):
            raise AssertionError("add-only destination dedup must use the tolerant reader")

        def playlist_tracks_for_transfer(self, playlist):
            return [{
                "id": "hidden",
                "name": "Unavailable TIDAL track",
                "artist": "Catalog ID hidden",
                "unavailable": True,
            }]

        def resolve(self, track, cache):
            return "tidal-track", "isrc"

        def add(self, playlist, ids):
            added.extend(ids)

    result = transfer(
        _Source(),
        _TidalDestination(),
        {"id": "source"},
        {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True,
        max_adds=100,
    )

    assert result["added"] == 1
    assert result["unavailable"] == 0
    assert added == ["tidal-track"]


def test_transfer_same_provider_copies_by_id_without_resolving():
    # Spotify -> Spotify (e.g. a followed list into a new owned one): the track's own
    # id is already valid on the destination, so transfer() copies it directly and
    # never invokes the fuzzy resolver.
    added, resolved = [], []

    class _SpotifySrc:
        source = "spotify"

        def playlist_tracks(self, pl):
            return [{"id": "t1", "name": "One", "artists": ["A"], "duration_ms": 1, "added_at": "1"},
                    {"id": "t2", "name": "Two", "artists": ["B"], "duration_ms": 1, "added_at": "2"}]

        def track_id(self, raw):
            return raw["id"]

    class _SpotifyDst:
        source = "spotify"

        def playlist_tracks(self, pl):
            return []

        def resolve(self, norm, cache):
            resolved.append(norm["name"])  # must never be called for same-provider
            return (None, None)

        def add(self, pl, ids):
            added.extend(ids)

    res = transfer(_SpotifySrc(), _SpotifyDst(), {"id": "s"}, {"id": "d"},
                   {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100)
    assert res["added"] == 2
    assert added == ["t1", "t2"]   # copied by their own ids, oldest-first
    assert resolved == []          # resolver never invoked


@pytest.mark.parametrize("play_params", [None, {"id": "i.local", "kind": "song", "isLibrary": True}])
def test_transfer_between_apple_accounts_never_sends_a_library_id(play_params):
    # A delisted Apple entry has only a library id, which belongs to the source
    # account. The destination must not receive it, and the copy goes on.
    from songmirror.engine.targets.apple import AppleMusicTarget, _normalized_playlist_track

    rows = [
        {"id": "i.local", "attributes": {"name": "Delisted", "artistName": "A", "durationInMillis": 1,
                                         "playParams": play_params}},
        {"id": "i.listed", "attributes": {
            "name": "Listed", "artistName": "B", "durationInMillis": 1,
            "playParams": {"id": "i.listed", "catalogId": "123"}}},
    ]
    source = AppleMusicTarget.__new__(AppleMusicTarget)
    source.playlist_tracks = lambda pl: [_normalized_playlist_track(row) for row in rows]
    added = []

    class _AppleDst:
        source = "apple"

        def playlist_tracks(self, pl):
            return []

        def add(self, pl, ids):
            added.extend(ids)

    res = transfer(source, _AppleDst(), {"id": "s"}, {"id": "d"},
                   {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100)

    assert added == ["123"]
    assert res["added"] == 1
    assert [row["name"] for row in res["not_found"]] == ["Delisted"]


def test_transfer_same_provider_keeps_unavailable_destination_ids_in_dedup():
    added = []

    class _SpotifySrc:
        source = "spotify"

        def playlist_tracks(self, pl):
            return [
                {"id": "t1", "name": "One", "artists": ["A"], "duration_ms": 1, "added_at": "1"},
                {"id": "t2", "name": "Two", "artists": ["B"], "duration_ms": 1, "added_at": "2"},
            ]

        def track_id(self, raw):
            return raw["id"]

    class _SpotifyDst:
        source = "spotify"

        def playlist_tracks(self, pl):
            return [
                {"id": "t1", "name": "", "artists": [""], "duration_ms": 0, "unavailable": True},
            ]

        def track_id(self, raw):
            return raw["id"]

        def resolve(self, norm, cache):
            raise AssertionError("same-provider copy must not call resolve")

        def add(self, pl, ids):
            added.extend(ids)

    res = transfer(_SpotifySrc(), _SpotifyDst(), {"id": "s"}, {"id": "d"},
                   {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100)
    assert res["added"] == 1
    assert added == ["t2"]


@pytest.mark.parametrize("provider", ["spotify", "ytmusic"])
def test_transfer_service_builds_both_selected_profiles_for_cross_account_copy(
    monkeypatch, tmp_path, provider
):
    """Two accounts of one provider stay distinct all the way to construction.

    The copy path must still recognize the underlying provider as identical so
    Catalog track ids can be written directly into the other account.
    """
    built, added, resolved = [], [], []
    settings = SettingsStore(dir=tmp_path)
    profiles = AccountProfileStore(settings)
    source_profile = profiles.create(provider, "Alice")
    dest_profile = profiles.create(provider, "Bob")

    src = _Prov(
        str(tmp_path / "alice-cache.json"),
        [{"id": "catalog-track", "name": "Song", "artists": ["Artist"],
          "duration_ms": 1, "isrc": "I", "added_at": "1"}],
        source=provider,
    )
    dst = _Prov(str(tmp_path / "bob-cache.json"), [], source=provider)
    src.track_id = lambda raw: raw["id"]
    dst.resolve = lambda norm, cache: resolved.append(norm["name"])
    dst.add = lambda playlist, ids: added.extend(ids)

    def build(_self, account_id, _opts):
        built.append(account_id)
        return src if account_id == source_profile.id else dst

    monkeypatch.setattr(TransferService, "_build", build)

    async def scenario():
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        sync = SyncService(settings, bus, profiles=profiles)
        service = TransferService(settings, bus, sync, profiles=profiles)
        job = service.submit({
            "source_account": source_profile.id,
            "source_playlist_id": "p1",
            "dest_account": dest_profile.id,
            "dest_playlist_id": "p1",
        })
        return service.public(await _await_job(service, job["id"]))

    job = asyncio.run(scenario())

    assert built == [source_profile.id, dest_profile.id]
    assert job["source"]["account"] == source_profile.id
    assert job["source"]["provider"] == provider
    assert job["dest"]["account"] == dest_profile.id
    assert job["dest"]["provider"] == provider
    assert job["status"] == "done"
    assert added == ["catalog-track"]
    assert resolved == []


def test_transfer_orders_mixed_timestamp_formats_chronologically():
    added = []

    class _MixedTimestampSource:
        source = "spotify"

        def playlist_tracks(self, pl):
            return [
                {"id": "new", "name": "Unix Newer", "artists": ["A"],
                 "duration_ms": 1, "added_at": "1704067200"},
                {"id": "old", "name": "ISO Older", "artists": ["A"],
                 "duration_ms": 1, "added_at": "2023-01-01T00:00:00Z"},
            ]

        def track_id(self, raw):
            return raw["id"]

    class _Destination:
        source = "apple"

        def playlist_tracks(self, pl):
            return []

        def resolve(self, norm, cache):
            return f"dest-{norm['_raw']['id']}", "search"

        def add(self, pl, ids):
            added.extend(ids)

    transfer(
        _MixedTimestampSource(),
        _Destination(),
        {"id": "s"},
        {"id": "d"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True,
        max_adds=100,
    )

    assert added == ["dest-old", "dest-new"]


@pytest.mark.parametrize("only_resolved", [False, True])
def test_resumed_transfer_replays_newer_tracks_after_a_resolved_conflict(only_resolved):
    class Source:
        source = "spotify"

        def playlist_tracks(self, playlist):
            return [
                {"id": value.lower(), "name": value, "artists": ["Artist"],
                 "duration_ms": 1, "added_at": f"202{index}-01-01T00:00:00Z"}
                for index, value in enumerate(("A", "B", "C", "D"))
            ]

    class Destination:
        source = "apple"

        def __init__(self):
            self.replayed = []

        def playlist_tracks(self, playlist):
            return [
                {"id": value.lower(), "name": value, "artist": "Artist", "duration_ms": 1}
                for value in ("A", "C", "D")
            ]

        def resolve(self, track, cache):
            return ("b", "manual") if track["name"] == "B" else (None, None)

        def track_id(self, track):
            return track["id"]

        def replay_chronology(self, playlist, ordered_entries):
            self.replayed.append([
                (target_id, None if original is None else original[0])
                for target_id, original in ordered_entries
            ])

        def add(self, playlist, ids):
            raise AssertionError("the resumed gap must use chronology repair")

    destination = Destination()
    result = transfer(
        Source(), destination, {"id": "source"}, {"id": "destination"},
        {"search": {"b|artist": "b"}, "manual": {"b|artist"}, "isrc": {}, "dirty": False},
        execute=True, max_adds=200, preserve_order=True,
        only_keys={"b|artist"} if only_resolved else None,
    )

    assert destination.replayed == [[("b", None), ("c", 1), ("d", 2)]]
    assert result["added"] == 1
    assert result["chronology_replayed"] == 2


def test_transfer_replay_uses_a_resolved_existing_id_despite_metadata_drift():
    class Source:
        source = "spotify"

        def playlist_tracks(self, playlist):
            return [
                {"id": key, "name": name, "artists": ["Artist"],
                 "duration_ms": 1, "added_at": f"202{index}-01-01T00:00:00Z"}
                for index, (key, name) in enumerate((
                    ("a", "A"), ("b", "B"), ("c", "The Middle"), ("d", "D")
                ))
            ]

    class Destination:
        source = "apple"

        def __init__(self):
            self.replayed = []

        def playlist_tracks(self, playlist):
            return [
                {"id": key, "name": name, "artist": "Artist", "duration_ms": 1}
                for key, name in (("a", "A"), ("c", "Middle"), ("d", "D"))
            ]

        def resolve(self, track, cache):
            return {"B": "b", "The Middle": "c"}.get(track["name"]), "search"

        def track_id(self, track):
            return track["id"]

        def replay_chronology(self, playlist, ordered_entries):
            self.replayed.append([
                (target_id, None if original is None else original[0])
                for target_id, original in ordered_entries
            ])

        def add(self, playlist, ids):
            raise AssertionError("the resolved existing id must not be added as a duplicate")

    destination = Destination()
    result = transfer(
        Source(), destination, {"id": "source"}, {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True, max_adds=200, preserve_order=True,
    )

    assert destination.replayed == [[("b", None), ("c", 1), ("d", 2)]]
    assert result["added"] == 1
    assert result["chronology_replayed"] == 2


class _OrderedSource:
    source = "spotify"

    def playlist_tracks(self, playlist):
        return [
            {"id": f"s{index}", "name": f"T{index}", "artists": ["Artist"],
             "duration_ms": 1, "added_at": f"2020-01-01T00:00:{index:02d}Z"}
            for index in range(6)
        ]


class _OrderedDestination:
    """Holds the two NEWEST source tracks, so filling the gap below them needs a
    replay of the whole tail — more ordered writes than a small cap allows."""
    source = "apple"

    def __init__(self):
        self.added, self.replayed = [], []

    def playlist_tracks(self, playlist):
        return [
            {"id": f"s{index}", "name": f"T{index}", "artist": "Artist", "duration_ms": 1}
            for index in (4, 5)
        ]

    def resolve(self, track, cache):
        return f"s{track['name'][1:]}", "search"

    def track_id(self, track):
        return track["id"]

    def replay_chronology(self, playlist, ordered_entries):
        self.replayed.append([target_id for target_id, _original in ordered_entries])

    def add(self, playlist, ids):
        self.added.extend(ids)


def test_transfer_appends_in_source_order_unless_asked_to_preserve_it():
    """The ordered repair is opt-in: it rewrites tracks already on the
    destination, so a plain copy appends even where the service could replay."""
    destination = _OrderedDestination()
    result = transfer(
        _OrderedSource(), destination, {"id": "source"}, {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True, max_adds=2,
    )

    assert destination.replayed == []
    assert destination.added == ["s0", "s1", "s2", "s3"]     # oldest-first, all of them
    assert result["added"] == 4 and result["deferred"] == 0
    assert result["chronology_replayed"] == 0


def test_transfer_preserving_order_spends_past_the_write_budget():
    """A one-off copy has no next pass to drain a deferral. Asked to preserve
    order, it pays the repair's real cost instead of writing nothing."""
    destination = _OrderedDestination()
    result = transfer(
        _OrderedSource(), destination, {"id": "source"}, {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True, max_adds=2, preserve_order=True,
    )

    assert destination.added == []
    assert destination.replayed == [["s0", "s1", "s2", "s3", "s4", "s5"]]
    assert result["added"] == 4 and result["deferred"] == 0
    assert result["chronology_replayed"] == 2               # s4 and s5 were already there


def _qobuz_transfer_destination(monkeypatch, unavailable):
    from songmirror.engine.targets import qobuz

    target = qobuz.QobuzTarget.__new__(qobuz.QobuzTarget)
    rows = [
        {"id": f"s{index}", "name": f"T{index}", "artists": ["Artist"],
         "duration_ms": 1, "relationship_id": f"old-{index}"}
        for index in (4, 5)
    ]
    removed = []
    target.playlist_tracks = lambda _playlist: list(rows)
    target.resolve = lambda track, _cache: (f"s{track['name'][1:]}", "search")
    monkeypatch.setattr(qobuz, "polite_sleep", lambda _seconds: None)

    def request(method, endpoint, params=None):
        if endpoint == "track/get":
            track_id = params["track_id"]
            return {"id": track_id, "streamable": track_id not in unavailable}
        if endpoint == "playlist/addTracks":
            track_id = params["track_ids"]
            assert params["no_duplicate"] == "true"
            if track_id in unavailable:
                raise qobuz.QobuzRequestRejected(400, "track unavailable")
            rows.append({"id": track_id, "name": f"T{track_id[1:]}",
                         "artists": ["Artist"], "duration_ms": 1,
                         "relationship_id": f"new-{track_id}"})
            return {"id": params["playlist_id"], "tracks_count": len(rows)}
        assert endpoint == "playlist/deleteTracks"
        relationship_id = params["playlist_track_ids"]
        removed.append(relationship_id)
        rows[:] = [row for row in rows if row["relationship_id"] != relationship_id]
        return {}

    target._request = request
    return target, rows, removed


@pytest.mark.parametrize("preserve_order", [False, True])
@pytest.mark.parametrize("unavailable", [{"s0", "s2"}, {"s0", "s1", "s2", "s3"}])
def test_qobuz_transfer_keeps_available_tracks_and_reports_refusals(
    monkeypatch, preserve_order, unavailable,
):
    target, rows, removed = _qobuz_transfer_destination(monkeypatch, unavailable)

    result = transfer(
        _OrderedSource(), target, {"id": "source"}, {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True, max_adds=100, preserve_order=preserve_order,
    )

    accepted = [f"s{index}" for index in range(4) if f"s{index}" not in unavailable]
    assert result["completed"] is True
    assert result["added"] == len(accepted)
    assert {conflict["name"] for conflict in result["not_found"]} == {
        f"T{track_id[1:]}" for track_id in unavailable
    }
    assert [row["id"] for row in rows] == ["s4", "s5", *accepted]
    assert removed == []


def test_qobuz_transfer_reports_confirmed_writes_before_a_later_failure(monkeypatch):
    target, rows, removed = _qobuz_transfer_destination(monkeypatch, set())
    request = target._request
    progress = []

    def fail_second_write(method, endpoint, params=None):
        if endpoint == "playlist/addTracks" and params["track_ids"] == "s1":
            raise RuntimeError("playlist write failed")
        return request(method, endpoint, params=params)

    target._request = fail_second_write
    with pytest.raises(RuntimeError, match="playlist write failed"):
        transfer(
            _OrderedSource(), target, {"id": "source"}, {"id": "destination"},
            {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100,
            on_write_progress=lambda written, total: progress.append((written, total)),
        )

    assert [row["id"] for row in rows] == ["s4", "s5", "s0"]
    assert progress == [(0, 4), (1, 4)]
    assert removed == []


def test_qobuz_ordered_transfer_preserves_an_unavailable_existing_entry(monkeypatch):
    target, rows, removed = _qobuz_transfer_destination(monkeypatch, {"s4"})

    result = transfer(
        _OrderedSource(), target, {"id": "source"}, {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True, max_adds=100, preserve_order=True,
    )

    assert result["added"] == 4 and result["chronology_replayed"] == 0
    assert [row["relationship_id"] for row in rows] == [
        "old-4", "old-5", "new-s0", "new-s1", "new-s2", "new-s3",
    ]
    assert removed == []


class _DeezerChronologySource:
    source = "spotify"

    def playlist_tracks(self, playlist):
        return [
            {"id": f"source-{name.lower()}", "name": name, "artists": ["Artist"],
             "duration_ms": 1, "added_at": f"2020-01-01T00:00:0{index}Z"}
            for index, name in enumerate(("A", "B", "C", "D"))
        ]


def _lagging_deezer_destination():
    """A real Deezer adapter with provider I/O replaced by a stale read model."""
    from songmirror.engine.targets.deezer import DeezerTarget

    destination = DeezerTarget.__new__(DeezerTarget)
    existing = [
        {"id": name.lower(), "name": name, "artist": "Artist", "duration_ms": 1}
        for name in ("C", "D")
    ]
    calls = {"adds": [], "removes": []}

    def playlist_tracks(_playlist):
        # Model Deezer's replication lag: even after an append, the next read
        # still exposes only the two entries that preceded the transfer.
        return existing

    destination.playlist_tracks = playlist_tracks
    destination.resolve = lambda track, _cache: (track["name"].lower(), "search")
    destination.add = lambda _playlist, ids: calls["adds"].append(list(ids))
    destination.remove = lambda _playlist, track: calls["removes"].append(track["id"])
    return destination, calls


def test_deezer_transfer_appends_every_match_past_the_sync_write_cap():
    """A one-off Deezer copy has no next pass, so MAX_ADDS must not stall it."""
    destination, calls = _lagging_deezer_destination()

    result = transfer(
        _DeezerChronologySource(), destination,
        {"id": "source"}, {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True, max_adds=1,
    )

    assert calls["adds"] == [["a"], ["b"]]
    assert calls["removes"] == []
    assert result["added"] == 2 and result["deferred"] == 0
    assert result["chronology_replayed"] == 0


@pytest.mark.parametrize("count", [5000, 42])
def test_deezer_transfer_stops_on_unconfirmed_write(monkeypatch, count):
    from songmirror.deezer_web import DeezerWebClient
    from songmirror.engine.targets.deezer import DeezerTarget

    target = DeezerTarget.__new__(DeezerTarget)
    target._web = DeezerWebClient.__new__(DeezerWebClient)
    target.playlist_tracks = lambda _: []
    target.prefetch = lambda *args, **kwargs: None
    target.resolve = lambda norm, _: (str("ABCD".index(norm["name"]) + 1), "search")
    calls, progress = [], []

    def execute(operation, query, variables, *, mutation=False):
        if operation == "SongMirrorDeezerPlaylist":
            assert variables == {"playlistId": "destination"}
            return {"playlist": {"estimatedTracksCount": count}}
        track_id, = variables["input"]["trackIds"]
        calls.append(track_id)
        return {"addTracksToPlaylist": {
            "addedTrackIds": [1] if track_id == "1" else [],
            "duplicatedTrackIds": ["2"] if track_id == "2" else [],
        }}

    target._web.execute = execute
    monkeypatch.setattr("songmirror.engine.targets.deezer.polite_sleep", lambda _: None)
    message = "reached its 5,000-track limit" if count == 5000 else "did not confirm track 3"
    with pytest.raises(RuntimeError, match=message):
        transfer(
            _DeezerChronologySource(), target, {"id": "source"}, {"id": "destination"},
            {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100,
            on_write_progress=lambda written, total: progress.append((written, total)),
        )
    assert calls == ["1", "2", "3"]
    assert progress == [(0, 4), (1, 4), (1, 4)]


def test_deezer_transfer_never_replays_chronology_on_a_lagging_read():
    """A stale Deezer read must never drive catalog-ID removal after staging."""
    # Exercise both the safe default and a stale/direct API client that still
    # asks for preservation. Provider capability wins in either case.
    for options in ({}, {"preserve_order": True}):
        destination, calls = _lagging_deezer_destination()

        result = transfer(
            _DeezerChronologySource(), destination,
            {"id": "source"}, {"id": "destination"},
            {"search": {}, "isrc": {}, "dirty": False},
            execute=True, max_adds=100, **options,
        )

        assert calls["adds"] == [["a"], ["b"]]
        assert calls["removes"] == []
        assert result["added"] == 2 and result["deferred"] == 0
        assert result["chronology_replayed"] == 0


def test_transfer_does_not_truncate_a_copy_at_the_write_cap():
    added = []
    source_tracks = [
        {"id": f"s{index}", "name": f"T{index}", "artists": ["Artist"],
         "duration_ms": 1, "added_at": f"2020-01-01T00:00:{index:02d}Z"}
        for index in range(5)
    ]

    class Source:
        source = "spotify"

        def playlist_tracks(self, playlist):
            return source_tracks

    class Destination:
        source = "apple"

        def playlist_tracks(self, playlist):
            return []

        def resolve(self, track, cache):
            return f"s{track['name'][1:]}", "search"

        def track_id(self, track):
            return track["id"]

        def add(self, playlist, ids):
            added.extend(ids)

    result = transfer(
        Source(), Destination(), {"id": "source"}, {"id": "destination"},
        {"search": {}, "isrc": {}, "dirty": False},
        execute=True, max_adds=2,
    )

    assert added == ["s0", "s1", "s2", "s3", "s4"]
    assert result["added"] == 5 and result["deferred"] == 0


def test_transfer_dry_run_adds_nothing():
    added = []
    res = transfer(_Src(), _dst_factory(added), {"id": "s"}, {"id": "d"},
                   {"search": {}, "isrc": {}, "dirty": False}, execute=False, max_adds=100)
    assert res["added"] == 1 and added == []               # counted, but not written


def test_transfer_reports_progress():
    added, calls = [], []
    transfer(_Src(), _dst_factory(added), {"id": "s"}, {"id": "d"},
             {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100,
             on_progress=lambda p, t, a: calls.append((p, t, a)))
    assert calls[0] == (0, 3, 0)                            # total published before matching
    assert sorted(set(p for p, _, _ in calls)) == [0, 1, 2, 3]
    assert [p for p, _, _ in calls] == sorted(p for p, _, _ in calls)
    assert calls[-1] == (3, 3, 1)                           # every track scanned, 1 added


@pytest.mark.parametrize("pause_after_first", [False, True])
def test_tidal_transfer_reports_each_confirmed_write(monkeypatch, pause_after_first):
    from songmirror.engine.targets.tidal import TidalTarget

    target = TidalTarget.__new__(TidalTarget)
    target.playlist_tracks_for_transfer = lambda _: []
    target.prefetch = lambda *_, **kwargs: None
    target.resolve = lambda track, _: (track["_raw"]["id"], "isrc")
    written, progress = [], []

    def request(method, path, *, json_body):
        assert method == "POST" and path == "playlists/d/relationships/items"
        assert progress[-1] == (len(written), 3)
        written.append(json_body["data"][0]["id"])

    target._request = request
    monkeypatch.setattr("songmirror.engine.targets.tidal.polite_sleep", lambda _: None)
    result = transfer(
        _Src(), target, {"id": "s"}, {"id": "d"},
        {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100,
        on_write_progress=lambda n, total: progress.append((n, total)),
        should_continue=lambda: "pause" if pause_after_first and written else "run",
    )
    expected = ["c"] if pause_after_first else ["c", "a", "b"]
    assert written == expected
    assert progress == [(n, 3) for n in range(len(expected) + 1)]
    assert result["added"] == len(expected)
    assert result["completed"] is not pause_after_first


def test_transfer_stops_early_on_signal():
    added, progress = [], []

    def gate():
        return "stop" if len(progress) >= 2 else "run"  # break before the 3rd track

    res = transfer(_Src(), _dst_factory(added), {"id": "s"}, {"id": "d"},
                   {"search": {}, "isrc": {}, "dirty": False}, execute=True, max_adds=100,
                   on_progress=lambda p, t, a: progress.append(p) if p else None,
                   should_continue=gate)
    assert res["completed"] is False                       # bailed before finishing
    assert res["added"] == 1 and added == ["dest-Match"]   # adds gathered so far still written


def test_transfer_service_control_transitions(tmp_path):
    svc = TransferService(SettingsStore(dir=tmp_path), EventBus(), None)
    svc._jobs = {
        "run1": {"id": "run1", "status": "running", "_control": "run", "_spec": {}},
        "pause1": {"id": "pause1", "status": "paused", "added": 5, "_control": "pause", "_spec": {}},
        "done1": {"id": "done1", "status": "done", "_control": "run"},
    }
    assert {j["id"] for j in svc.list_active()} == {"run1", "pause1"}   # terminal jobs dropped
    assert all("_spec" not in j for j in svc.list_active())            # internals stripped
    assert svc.pause("run1") and svc._jobs["run1"]["_control"] == "pause"
    assert svc.pause("done1") is False                                # only a running job pauses
    assert svc.stop("pause1") and svc._jobs["pause1"]["status"] == "stopped"  # no worker -> mark now
    assert svc.stop("done1") is False                                 # terminal can't be stopped


def test_transfer_service_resume_reruns(monkeypatch, tmp_path):
    async def scenario():
        svc = TransferService(SettingsStore(dir=tmp_path), EventBus(), None)
        ran = []

        async def fake_run(job, spec):
            ran.append((job["id"], spec))

        monkeypatch.setattr(svc, "_run", fake_run)
        svc._jobs["p"] = {"id": "p", "status": "paused", "added": 5,
                          "_control": "pause", "_spec": {"k": 1}}
        assert svc.resume("p") is True
        assert svc._jobs["p"]["status"] == "queued"
        await asyncio.sleep(0)                             # let the scheduled task run
        assert ran == [("p", {"k": 1})]
        assert svc.resume("p") is False                    # already queued, not paused

    asyncio.run(scenario())


def test_run_exclusive_queues_behind_sync(monkeypatch, tmp_path):
    order = []

    async def scenario():
        import songmirror.services.sync_service as m

        async def fake_pass(opts, should_continue=None):
            order.append("sync-start")
            await asyncio.sleep(0.05)
            order.append("sync-end")
            return {"ok": True, "per_target": []}

        monkeypatch.setattr(m, "_run_pass_async", fake_pass)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        from songmirror.services.syncs import SyncJob, SyncStore

        store = SyncStore(dir=tmp_path)
        job = store.upsert(SyncJob(name="J"))
        sync = SyncService(SettingsStore(dir=tmp_path), bus, store)
        await asyncio.gather(sync.run_job(job.id, False), sync.run_exclusive(lambda: order.append("transfer")))

    asyncio.run(scenario())
    assert order == ["sync-start", "sync-end", "transfer"]  # the transfer waited for the sync


def test_cancelled_run_exclusive_holds_the_engine_until_its_worker_ends(tmp_path):
    import threading

    order = []
    release = threading.Event()

    def worker():
        order.append("worker-start")
        release.wait(5)
        order.append("worker-end")

    async def scenario():
        sync = SyncService(SettingsStore(dir=tmp_path), EventBus(), None)
        task = asyncio.create_task(sync.run_exclusive(worker))
        while "worker-start" not in order:
            await asyncio.sleep(0.01)
        task.cancel()
        follower = asyncio.create_task(sync.run_exclusive(lambda: order.append("next")))
        await asyncio.sleep(0.1)
        assert "next" not in order, "a cancelled request must not release the slot early"
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await follower

    asyncio.run(scenario())
    assert order == ["worker-start", "worker-end", "next"]


@pytest.mark.parametrize("stop_queued", [False, True])
def test_transfer_stays_queued_without_provider_work_until_engine_is_available(monkeypatch, tmp_path, stop_queued):
    async def scenario():
        _service(monkeypatch, tmp_path)
        import threading
        event_loop_thread = threading.get_ident()
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        settings = SettingsStore(dir=tmp_path)
        sync = SyncService(settings, bus)
        service = TransferService(settings, bus, sync)
        setup_calls = []
        original_build = service._build

        def build(*args):
            assert threading.get_ident() != event_loop_thread, "Blocking setup must run off the event loop"
            setup_calls.append(args[0])
            return original_build(*args)

        monkeypatch.setattr(service, "_build", build)
        await sync._lock.acquire()
        try:
            job = service.submit({"source_provider": "apple", "source_playlist_id": "p1",
                                  "dest_provider": "ytmusic", "dest_playlist_id": "p1"})
            await asyncio.sleep(0)
            assert job["status"] == "queued", "Waiting for a sync is not a running source read"
            assert job.get("started_at") is None
            assert setup_calls == [], "Provider setup must wait behind the engine queue too"
            assert service.history.get(job["id"])["status"] == "queued"
            assert [j["id"] for j in service.list_active()] == [job["id"]]
            if stop_queued:
                assert service.stop(job["id"])
                assert job["status"] == "stopped"
                assert service.list_active() == []
        finally:
            sync._lock.release()
        if stop_queued:
            await asyncio.sleep(0)
            assert setup_calls == [], "Stopping a queued job must not create or read a playlist"
            assert job.get("started_at") is None
        else:
            await _await_job(service, job["id"])
            assert job["status"] == "done", job["error"]
            assert setup_calls == ["apple", "ytmusic"]
            assert job["started_at"]

    asyncio.run(scenario())


def test_transfer_waits_for_another_transfer_before_starting(monkeypatch, tmp_path):
    import threading

    async def scenario():
        source, _ = _service(monkeypatch, tmp_path)
        started, release = threading.Event(), threading.Event()
        settings, bus = SettingsStore(dir=tmp_path), EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        service = TransferService(settings, bus, SyncService(settings, bus))
        original_read = source.playlist_tracks

        def read(playlist):
            started.set()
            assert release.wait(2)
            return original_read(playlist)

        source.playlist_tracks = read
        spec = {"source_provider": "apple", "source_playlist_id": "p1",
                "dest_provider": "ytmusic", "dest_playlist_id": "p1"}
        first = service.submit(spec)
        assert await asyncio.to_thread(started.wait, 1)
        try:
            second = service.submit(spec)
            await asyncio.sleep(0)
            assert first["status"] == "running"
            assert second["status"] == "queued"
            assert second.get("started_at") is None
        finally:
            release.set()
        await _await_job(service, first["id"])
        await _await_job(service, second["id"])
        assert first["status"] == second["status"] == "done"

    asyncio.run(scenario())


class _Prov:
    def is_editable(self, playlist):
        return True

    def __init__(self, cache_file, tracks, source="apple"):
        self.name, self.source, self.cache_file = "Prov", source, cache_file
        self._tracks = tracks

    def list_playlists(self):
        return {"x": {"id": "p1", "name": "X"}}

    def playlist_id(self, pl):
        return pl.get("id")

    def find_playlist(self, playlist_id):
        return next((pl for pl in self.list_playlists().values() if self.playlist_id(pl) == playlist_id), None)

    def fetch_playlist(self, playlist_id):
        # Stands in for a provider that can read a playlist outside the library.
        return {"id": playlist_id, "name": f"Public {playlist_id}", "_public": True}

    def playlist_count(self, pl):
        return 7

    def playlist_name(self, pl):
        return pl.get("name", "")

    def playlist_description(self, pl):
        return ""

    def playlist_tracks(self, pl):
        return self._tracks

    def resolve(self, norm, cache):
        return (None, None)  # nothing resolves -> everything becomes a conflict

    def add(self, pl, ids):
        pass

    def create(self, spec):
        return {"id": "new", "name": spec["name"]}


async def _await_job(svc, job_id):
    for _ in range(100):
        if svc.get(job_id)["status"] in ("done", "error"):
            break
        await asyncio.sleep(0.02)
    return svc.get(job_id)


def _service(monkeypatch, tmp_path):
    src = _Prov(str(tmp_path / "s.json"),
                [{"id": "t", "name": "Song", "artists": ["A"], "artist": "A",
                  "duration_ms": 1, "isrc": "I", "added_at": "1"}])
    dst = _Prov(str(tmp_path / "d.json"), [], source="ytmusic")  # empty destination, other provider
    monkeypatch.setattr(TransferService, "_build",
                        lambda self, pid, opts, s=src, d=dst: s if pid == "apple" else d)
    return src, dst


def test_transfer_service_reports_conflicts(monkeypatch, tmp_path):
    out = {}

    async def scenario():
        _service(monkeypatch, tmp_path)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        sync = SyncService(SettingsStore(dir=tmp_path), bus)
        svc = TransferService(SettingsStore(dir=tmp_path), bus, sync)
        job = svc.submit({"source_provider": "apple", "source_playlist_id": "p1",
                          "dest_provider": "ytmusic", "dest_playlist_id": "p1"})
        out["job"] = await _await_job(svc, job["id"])

    asyncio.run(scenario())
    j = out["job"]
    assert j["status"] == "done"
    assert j["added"] == 0
    assert j["total"] == 1 and j["processed"] == 1          # live counters populated via the service
    assert [c["name"] for c in j["conflicts"]] == ["Song"]
    assert j["conflicts"][0]["resolved"] is False


def test_new_destination_uses_the_requested_description_and_visibility(monkeypatch, tmp_path):
    created = []

    async def scenario():
        src, dst = _service(monkeypatch, tmp_path)
        src.playlist_description = lambda _playlist: "From the source"
        dst.create = lambda spec: created.append(spec) or {"id": "new", "name": spec["name"]}
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc = TransferService(SettingsStore(dir=tmp_path), bus, SyncService(SettingsStore(dir=tmp_path), bus))
        base = {"source_provider": "apple", "source_playlist_id": "p1",
                "dest_provider": "ytmusic", "dest_playlist_id": None}
        for extra in (
            {"dest_name": "Road trip", "dest_description": "Made for the drive", "dest_public": True},
            {"dest_description": ""},  # cleared on purpose: no description at all
            {},  # left untouched: the source's own description
        ):
            job = svc.submit({**base, **extra})
            assert (await _await_job(svc, job["id"]))["status"] == "done"

    asyncio.run(scenario())

    assert created == [
        {"name": "Road trip", "description": "Made for the drive", "_create_public": True},
        {"name": "X", "description": "", "_create_public": False},
        {"name": "X", "description": "From the source", "_create_public": False},
    ]


def test_created_destination_is_recorded_and_reused_after_a_pause(monkeypatch, tmp_path):
    created, added = {}, []
    out = {}

    async def scenario():
        src, dst = _service(monkeypatch, tmp_path)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc = TransferService(SettingsStore(dir=tmp_path), bus, SyncService(SettingsStore(dir=tmp_path), bus))

        def create(spec):
            playlist = {"id": f"new-{len(created) + 1}", "name": spec["name"]}
            created[playlist["id"]] = playlist
            svc._jobs[out["id"]]["_control"] = "pause"  # paused right after creation
            return playlist

        dst.create = create
        dst.find_playlist = created.get
        dst.resolve = lambda _norm, _cache: ("dest-track", "isrc")
        dst.add = lambda playlist, ids: added.append((playlist["id"], list(ids)))
        job = svc.submit({"source_provider": "apple", "source_playlist_id": "p1",
                          "dest_provider": "ytmusic", "dest_playlist_id": None})
        out["id"] = job["id"]
        for _ in range(100):
            if svc.get(job["id"])["status"] == "paused":
                break
            await asyncio.sleep(0.02)
        out["paused"] = dict(svc.get(job["id"])["dest"])
        assert svc.resume(job["id"]) is True
        out["done"] = await _await_job(svc, job["id"])

    asyncio.run(scenario())

    assert out["paused"]["playlist_id"] == "new-1"
    assert out["done"]["status"] == "done"
    assert list(created) == ["new-1"]  # resuming must not create a second playlist
    assert added == [("new-1", ["dest-track"])]


def test_service_tracks_confirmed_writes_and_resumes_without_double_counting(monkeypatch, tmp_path):
    async def scenario():
        src, dst = _service(monkeypatch, tmp_path)
        src._tracks = [{**src._tracks[0], "id": f"s{i}", "name": f"Song {i}"} for i in range(3)]
        dst.transfer_batch_size = 1
        dst.resolve = lambda track, _cache: ("dest-" + track["name"], "search")
        written = []
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        settings = SettingsStore(dir=tmp_path)
        service = TransferService(settings, bus, SyncService(settings, bus))

        def add(_playlist, ids):
            # Before the write, the job counts only previous acknowledgements.
            assert job["added"] == len(written)
            assert job["phase"] == "copying"
            written.extend(ids)
            dst._tracks.append({"id": ids[0], "videoId": ids[0], "name": ids[0].removeprefix("dest-"),
                                "artists": ["A"]})
            if len(written) == 1:
                service.pause(job["id"])

        dst.add = add
        job = service.submit({"source_provider": "apple", "source_playlist_id": "p1",
                              "dest_provider": "ytmusic", "dest_playlist_id": "p1"})
        for _ in range(100):
            if job["status"] == "paused":
                break
            await asyncio.sleep(0.01)
        assert job["status"] == "paused"
        assert job["added"] == job["written"] == 1
        assert job["write_total"] == 3
        paused = service.history.get(job["id"])
        assert paused["status"] == "paused" and paused["added"] == 1
        assert paused["finished_at"] is None
        assert service.resume(job["id"])
        await _await_job(service, job["id"])
        assert job["status"] == "done", job["error"]
        assert job["added"] == 3
        assert job["written"] == job["write_total"] == 2
        assert written == ["dest-Song 0", "dest-Song 1", "dest-Song 2"]
        saved = service.history.get(job["id"])
        assert saved["added"] == 3 and saved["status"] == "done"
        assert saved["finished_at"]
        assert saved["source"]["playlist_name"] == "X"
        assert saved["dest"]["playlist_id"] == "p1"
        assert any(event["kind"] == "resumed" for event in saved["events"])
        resumed = next(i for i, event in enumerate(saved["events"]) if event["kind"] == "resumed")
        assert saved["events"][resumed + 1]["phase"] == "reading"
        assert saved["events"][-1]["status"] == "done"

    asyncio.run(scenario())


def test_transfer_service_resolve_writes_cache(monkeypatch, tmp_path):
    from songmirror.engine.runner import load_cache

    out = {}

    async def scenario():
        _, dst = _service(monkeypatch, tmp_path)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        sync = SyncService(SettingsStore(dir=tmp_path), bus)
        svc = TransferService(SettingsStore(dir=tmp_path), bus, sync)
        job = svc.submit({"source_provider": "apple", "source_playlist_id": "p1",
                          "dest_provider": "ytmusic", "dest_playlist_id": "p1"})
        j = await _await_job(svc, job["id"])
        svc.resolve(job["id"], j["conflicts"][0]["key"], "chosen-id")
        out["cache"] = load_cache(dst.cache_file)
        out["job"] = svc.get(job["id"])

    asyncio.run(scenario())
    assert "chosen-id" in out["cache"]["search"].values()  # accepted match cached for next run
    assert out["job"]["conflicts"][0]["resolved"] is True


def test_transfer_service_normalizes_manual_id_before_writing_cache(monkeypatch, tmp_path):
    from songmirror.engine.targets.deezer import DeezerTarget
    from songmirror.engine.runner import load_cache

    out = {}

    async def scenario():
        _, dst = _service(monkeypatch, tmp_path)
        dst.normalize_manual_track_id = DeezerTarget.normalize_manual_track_id
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        sync = SyncService(SettingsStore(dir=tmp_path), bus)
        svc = TransferService(SettingsStore(dir=tmp_path), bus, sync)
        job = svc.submit({"source_provider": "apple", "source_playlist_id": "p1",
                          "dest_provider": "deezer", "dest_playlist_id": "p1"})
        j = await _await_job(svc, job["id"])
        svc.resolve(
            job["id"],
            j["conflicts"][0]["key"],
            "https://www.deezer.com/tr/track/4160591112",
        )
        out["cache"] = load_cache(dst.cache_file)

    asyncio.run(scenario())

    assert "4160591112" in out["cache"]["search"].values()


def test_restored_transfer_validates_before_saving_manual_choice(monkeypatch, tmp_path):
    async def scenario():
        _service(monkeypatch, tmp_path)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc = TransferService(SettingsStore(dir=tmp_path), bus, SyncService(SettingsStore(dir=tmp_path), bus))
        job = svc.submit({"source_provider": "apple", "source_playlist_id": "p1",
                          "dest_provider": "ytmusic", "dest_playlist_id": "p1"})
        await _await_job(svc, job["id"])
        job.pop("_dest_id_normalizer")  # Runtime callbacks are absent after restart.
        key = job["conflicts"][0]["key"]
        with pytest.raises(ValueError, match="YouTube Music track"):
            svc.resolve(job["id"], key, "https://music.youtube.com/playlist?list=PLwrong")
        assert not job["conflicts"][0]["resolved"]
        assert svc.resolve(job["id"], key, "https://music.youtube.com/watch?v=c8i1Qpcnsa8&list=PLtest")
        assert job["conflicts"][0]["dest_id"] == "c8i1Qpcnsa8"
    asyncio.run(scenario())


def test_apply_resolved_uses_saved_destination_without_reopening_source(monkeypatch, tmp_path):
    async def scenario():
        src, dst = _service(monkeypatch, tmp_path)
        src._tracks.append({"id": "other", "name": "Other", "artists": ["B"], "added_at": "2"})
        written, created = [], []
        dst.create = lambda spec: created.append(spec) or {"id": "new", "name": "Copy"}
        dst.add = lambda playlist, ids: written.append((playlist["id"], list(ids)))
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc = TransferService(SettingsStore(dir=tmp_path), bus, SyncService(SettingsStore(dir=tmp_path), bus))
        job = svc.submit({"source_provider": "apple", "source_playlist_id": "p1",
                          "dest_provider": "ytmusic", "dest_playlist_id": None})
        await _await_job(svc, job["id"])
        assert svc.apply_resolved(job["id"]) is False
        assert svc.resolve(job["id"], job["conflicts"][0]["key"], "chosen-id")

        def destination_only(account, _opts):
            assert account == "ytmusic", "Applying saved matches must not reconnect the source"
            return dst

        monkeypatch.setattr(svc, "_build", destination_only)
        assert svc.apply_resolved(job["id"]) is True
        assert svc.apply_resolved(job["id"]) is False  # double click while queued
        await _await_job(svc, job["id"])
        assert job["status"] == "done", job["error"]
        assert written == [("new", ["chosen-id"])]
        assert len(created) == 1
        assert job["added"] == 1
        assert job["conflicts"][0]["applied"] is True
        assert job["conflicts"][1]["resolved"] is False
        assert svc.apply_resolved(job["id"]) is False

    asyncio.run(scenario())


def test_apply_resolved_preserves_choices_on_failure_and_retries(monkeypatch, tmp_path):
    async def scenario():
        _src, dst = _service(monkeypatch, tmp_path)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc = TransferService(SettingsStore(dir=tmp_path), bus, SyncService(SettingsStore(dir=tmp_path), bus))
        job = svc.submit({"source_provider": "apple", "source_playlist_id": "p1",
                          "dest_provider": "ytmusic", "dest_playlist_id": "p1"})
        await _await_job(svc, job["id"])
        key = job["conflicts"][0]["key"]
        svc.resolve(job["id"], key, "chosen-id")

        def fail(*_args):
            raise RuntimeError("destination unavailable")

        dst.add = fail
        assert svc.apply_resolved(job["id"])
        await _await_job(svc, job["id"])
        assert job["status"] == "error"
        assert job["conflicts"][0]["resolved"] is True
        assert not job["conflicts"][0].get("applied")
        written = []
        dst.add = lambda playlist, ids: written.extend(ids)
        assert svc.apply_resolved(job["id"])
        await _await_job(svc, job["id"])
        assert job["status"] == "done", job["error"]
        assert job["error"] is None
        assert written == ["chosen-id"]

    asyncio.run(scenario())


@pytest.mark.parametrize("rejected", [False, True])
def test_apply_shared_manual_id_writes_once_and_reports_each_conflict(rejected):
    from types import SimpleNamespace

    source = SimpleNamespace(source="spotify", playlist_tracks=lambda _: [
        {"id": "a", "name": "A", "artists": ["Artist"]},
        {"id": "b", "name": "B", "artists": ["Artist"]},
    ])
    written = []
    destination = _Prov(None, [], source="deezer")

    def add(_playlist, ids):
        written.extend(ids)
        return [] if rejected else None

    destination.add = add
    cache = {"search": {"a|artist": "123", "b|artist": "123"},
             "manual": {"a|artist", "b|artist"}, "isrc": {}, "dirty": False}
    result = transfer(source, destination, {}, {}, cache, execute=True, max_adds=100,
                      only_keys={"a|artist", "b|artist"})
    assert written == ["123"]
    assert result["added"] == (0 if rejected else 1)
    assert result["applied_keys"] == (set() if rejected else {"a|artist", "b|artist"})
    assert {c["key"] for c in result["not_found"]} == ({"a|artist", "b|artist"} if rejected else set())


def test_retransfer_uses_manual_deezer_conflicts_for_the_selected_profile(monkeypatch, tmp_path):
    from songmirror.engine.runner import load_cache
    from songmirror.engine.targets import AccountBoundTarget, deezer
    from songmirror.services.resolve_cache import ResolveCacheStore

    rows = [
        ("Firarim Ben (Album Version)", ["Sibel Alas"], "70711820"),
        ("Dr. (feat. Kenan Dogulu)", ["İskender Paydaş", "Kenan Doğulu"], "82035362"),
        ("Ebru Gündeş'ten 2018 Sueno Show 🎉", ["Ebru Gündeş"], "1642285212"),
        ("Yeni Biri (feat. Turac Berkay)", ["Berksan", "Turac Berkay"], "680917412"),
        ("Rakkas (Lyrics I Şarkı Sözleri)", ["Sezen Aksu"], "3518914451"),
        ("Seden Gürel Çalkala Remix", ["Rutkay Çarpıcı"], "66370321"),
        ("Ara - Zeynep Bastık (Paro Official ZB Version)", ["Zeynep Bastık"], "1830441417"),
        ("En Gerçeği (feat. Mirkelam)", ["Emre Altuğ"], "3407006311"),
    ]
    existing = {"id": "existing", "name": "Already copied", "artists": ["Artist"]}
    source_tracks = [existing, *[
        {"id": f"video-{i}", "name": name, "artist": ", ".join(artists), "artists": artists}
        for i, (name, artists, _target_id) in enumerate(rows)
    ]]
    settings = SettingsStore(dir=tmp_path)
    profiles = AccountProfileStore(settings)
    profile = profiles.create("deezer", "Destination")
    source = _Prov(str(tmp_path / "source.json"), source_tracks, source="ytmusic")
    destination = deezer.DeezerTarget.__new__(deezer.DeezerTarget)
    with profiles.activate(profile.id):
        destination.cache_file = destination.resolve_cache_path()
    destination.find_playlist = lambda _playlist_id: {"id": "p1", "title": "Destination"}
    destination_tracks = [existing.copy()]
    destination.playlist_tracks = lambda _playlist: destination_tracks
    searches, added = [], []

    def catalog_get(path, **kwargs):
        searches.append((path, kwargs))
        return {"data": []}

    def add(_playlist, ids):
        added.extend(ids)
        destination_tracks.extend(
            {"id": target_id, "name": f"Catalog title {target_id}", "artists": ["Catalog artist"]}
            for target_id in ids
        )

    destination._catalog_get = catalog_get
    destination.add = add
    bound_destination = AccountBoundTarget(destination, profile, profiles)
    monkeypatch.setattr(deezer, "polite_sleep", lambda _seconds: None)
    monkeypatch.setattr(
        TransferService, "_build",
        lambda _self, account_id, _opts: (
            bound_destination if account_id == profile.id else source
        ),
    )

    async def scenario():
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        sync = SyncService(settings, bus, profiles=profiles)
        service = TransferService(settings, bus, sync, profiles=profiles)
        spec = {"source_account": profiles.default_id("ytmusic"), "source_playlist_id": "p1",
                "dest_account": profile.id, "dest_playlist_id": "p1"}
        initial = await _await_job(service, service.submit(spec)["id"])
        assert initial["status"] == "done"
        assert initial["added"] == 0
        assert len(initial["conflicts"]) == len(rows)
        for conflict, (_name, _artists, target_id) in zip(initial["conflicts"], rows):
            assert service.resolve(initial["id"], conflict["key"], f"https://www.deezer.com/tr/track/{target_id}")
        mappings = ResolveCacheStore(settings, sync, profiles=profiles).entries(profile.id, kind="manual")
        assert mappings["total"] == len(rows)
        assert {row["target_id"] for row in mappings["entries"]} == {row[2] for row in rows}
        assert load_cache(destination.cache_file)["manual"] == {c["key"] for c in initial["conflicts"]}
        searches.clear()
        repeated = await _await_job(service, service.submit(spec)["id"])
        assert repeated["status"] == "done"
        assert repeated["conflicts"] == []
        assert repeated["added"] == len(rows)
        assert added == [row[2] for row in rows]
        assert searches == []
        deduplicated = await _await_job(service, service.submit(spec)["id"])
        assert deduplicated["status"] == "done"
        assert deduplicated["conflicts"] == []
        assert deduplicated["added"] == 0
        assert added == [row[2] for row in rows]

    asyncio.run(scenario())


# -- pasted-link transfer sources --------------------------------------------
def test_find_prefers_the_library_over_a_public_read(tmp_path):
    # A library hit keeps its own dict, which carries the `_owned` / `_editable`
    # flags a bare public read cannot supply.
    svc = TransferService(SettingsStore(dir=tmp_path), EventBus(), None)
    found = svc._find(_Prov(str(tmp_path / "c.json"), []), "p1")
    assert found == {"id": "p1", "name": "X"}


def test_find_falls_back_to_a_public_read_for_an_id_not_in_the_library(tmp_path):
    svc = TransferService(SettingsStore(dir=tmp_path), EventBus(), None)
    found = svc._find(_Prov(str(tmp_path / "c.json"), []), "not-in-library")
    assert found == {"id": "not-in-library", "name": "Public not-in-library", "_public": True}


def _preview_service(monkeypatch, tmp_path, target):
    svc = TransferService(SettingsStore(dir=tmp_path), EventBus(), None)
    monkeypatch.setattr(TransferService, "_build", lambda self, pid, opts: target)
    return svc


def test_preview_resolves_a_public_link_into_a_startable_source(monkeypatch, tmp_path):
    svc = _preview_service(monkeypatch, tmp_path, _Prov(str(tmp_path / "c.json"), []))
    preview = svc.preview("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M")
    assert preview["provider"] == "spotify"
    assert preview["playlist_id"] == "37i9dQZF1DXcBWIGoYBM5M"
    assert preview["name"] == "Public 37i9dQZF1DXcBWIGoYBM5M"
    assert preview["count"] == 7
    assert preview["external_url"] == (
        "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M")


def test_catalog_only_apple_link_previews_and_transfers_without_library_access(
    monkeypatch, tmp_path,
):
    from songmirror.engine.targets.apple import AppleMusicTarget

    class Response:
        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    calls = []

    def request(method, url, params=None, json_body=None, ok404=False):
        calls.append((method, url))
        if url.endswith("/tracks"):
            return Response({"data": [{
                "id": "relationship-1",
                "attributes": {
                    "name": "Public song",
                    "artistName": "Public artist",
                    "durationInMillis": 180000,
                    "isrc": "USAAA2600001",
                    "playParams": {"id": "apple-catalog-track"},
                },
            }]})
        return Response({"data": [{
            "id": "pl.u-public",
            "attributes": {"name": "Public mix", "description": {"standard": "Open"}},
            "relationships": {"tracks": {"data": [{"id": "relationship-1"}]}},
        }]})

    source = AppleMusicTarget.__new__(AppleMusicTarget)
    source.storefront = "tr"
    source.cache_file = str(tmp_path / "apple.json")
    source._request = request

    added = []
    destination = _Prov(str(tmp_path / "dest.json"), [], source="deezer")
    destination.resolve = lambda _track, _cache: ("deezer-track", "isrc")
    destination.add = lambda _playlist, ids: added.extend(ids)

    monkeypatch.setattr(
        TransferService,
        "_build",
        lambda _self, provider_id, _opts: (
            source if provider_id == "apple" else destination
        ),
    )
    result = {}

    async def scenario():
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        sync = SyncService(SettingsStore(dir=tmp_path), bus)
        service = TransferService(SettingsStore(dir=tmp_path), bus, sync)
        result["preview"] = service.preview(
            "https://music.apple.com/tr/playlist/public-mix/pl.u-public"
        )
        job = service.submit({
            "source_provider": "apple",
            "source_playlist_id": "pl.u-public",
            "dest_provider": "deezer",
            "dest_playlist_id": "p1",
        })
        result["job"] = await _await_job(service, job["id"])

    asyncio.run(scenario())

    assert result["preview"]["name"] == "Public mix"
    assert result["preview"]["count"] == 1
    assert result["job"]["status"] == "done"
    assert result["job"]["added"] == 1
    assert added == ["deezer-track"]
    assert calls
    assert all("/me/library/" not in url for _method, url in calls)


def test_preview_rejects_text_that_is_not_a_playlist_link(tmp_path):
    svc = TransferService(SettingsStore(dir=tmp_path), EventBus(), None)
    with pytest.raises(TransferPreviewError):
        svc.preview("just some words")


def test_preview_names_the_service_when_the_link_is_not_a_playlist(tmp_path):
    svc = TransferService(SettingsStore(dir=tmp_path), EventBus(), None)
    with pytest.raises(TransferPreviewError, match="Spotify"):
        svc.preview("https://open.spotify.com/album/1DFixLWuPkv3KT3TnV35m3")


def test_preview_says_so_when_the_source_service_is_not_connected(monkeypatch, tmp_path):
    svc = _preview_service(monkeypatch, tmp_path, None)
    with pytest.raises(TransferPreviewError, match="not connected"):
        svc.preview("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M")


def test_preview_says_so_when_the_provider_cannot_read_a_link(monkeypatch, tmp_path):
    class _LibraryOnly(_Prov):
        def fetch_playlist(self, playlist_id):
            return None   # e.g. a provider with no public playlist read

    svc = _preview_service(monkeypatch, tmp_path, _LibraryOnly(str(tmp_path / "c.json"), []))
    with pytest.raises(TransferPreviewError, match="Save it to your library"):
        svc.preview("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M")


def test_preview_surfaces_a_provider_failure_as_readable_copy(monkeypatch, tmp_path):
    class _Broken(_Prov):
        def find_playlist(self, playlist_id):
            raise RuntimeError("boom")

    svc = _preview_service(monkeypatch, tmp_path, _Broken(str(tmp_path / "c.json"), []))
    with pytest.raises(TransferPreviewError, match="could not open that playlist"):
        svc.preview("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M")


def test_resolving_a_conflict_records_the_choice_as_hand_set(monkeypatch, tmp_path):
    from songmirror.engine.runner import load_cache

    out = {}

    async def scenario():
        _, dst = _service(monkeypatch, tmp_path)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        sync = SyncService(SettingsStore(dir=tmp_path), bus)
        svc = TransferService(SettingsStore(dir=tmp_path), bus, sync)
        job = svc.submit({"source_provider": "apple", "source_playlist_id": "p1",
                          "dest_provider": "ytmusic", "dest_playlist_id": "p1"})
        j = await _await_job(svc, job["id"])
        out["key"] = j["conflicts"][0]["key"]
        svc.resolve(job["id"], out["key"], "chosen-id")
        out["cache"] = load_cache(dst.cache_file)

    asyncio.run(scenario())
    # The resolve-mappings view can tell this apart from a match the matcher guessed.
    assert out["cache"]["manual"] == {out["key"]}


def test_transfer_to_deezer_reports_skipped_invalid_track_as_not_found(monkeypatch):
    """When DeezerTarget skips an unaddable/invalid ID, the transfer must report it
    as not_found and not treat it as a successful addition.
    """
    from songmirror.engine.targets import deezer
    from songmirror.engine.targets.deezer import DeezerTarget

    target = DeezerTarget.__new__(DeezerTarget)
    target.tag = "deezer"
    target.source = "deezer"
    target.name = "Deezer"

    added_calls = []

    def add(playlist_id, track_ids):
        added_calls.append((playlist_id, track_ids))
        return set(track_ids), set()

    target._web = SimpleNamespace(add=add)
    monkeypatch.setattr(deezer, "polite_sleep", lambda _: None)

    source_tracks = [
        {"id": "sp1", "name": "Valid Track", "artist": "Artist 1", "artists": ["Artist 1"],
         "isrc": "VALID1", "duration_ms": 1000, "added_at": "2020"},
        {"id": "sp2", "name": "Broken Track", "artist": "Artist 2", "artists": ["Artist 2"],
         "isrc": "BROKEN2", "duration_ms": 1000, "added_at": "2021"},
    ]

    class _MockSource:
        tag = "source"
        source = "spotify"

        def playlist_tracks(self, playlist):
            return source_tracks

    target.playlist_tracks = lambda playlist: []

    # Real Deezer resolve reads cached ISRC candidates
    cache = {
        "search": {},
        "isrc": {
            "VALID1": [{"id": "123456", "duration": 1}],
            "BROKEN2": [{"id": "invalid_token_123", "duration": 1}],
        },
        "dirty": False,
    }
    result = transfer(
        _MockSource(), target, {"id": "src-p"}, {"id": "dst-p"},
        cache, execute=True, max_adds=10,
    )

    # Only the valid track was added to Deezer
    assert added_calls == [("dst-p", ["123456"])]
    # Transfer must report only 1 track added, and Broken Track must be in not_found
    assert result["added"] == 1
    assert [conflict["name"] for conflict in result["not_found"]] == ["Broken Track"]

