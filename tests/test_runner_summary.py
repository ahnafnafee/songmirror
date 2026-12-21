"""run_pass returns a per-pass summary dict (consumed by the web layer)."""

import threading

import pytest

from songmirror.engine import archive
import songmirror.engine.runner as runner
from songmirror.engine.config import Options


def _opts(**kw):
    base = dict(execute=False, loop=False, interval_s=900, playlists="",
                max_removals=25, max_adds=200, download_dir="", storefront="us",
                cache_file="x", song_cache_file=":memory:")
    base.update(kw)
    return Options(**base)


class _FakeSongs:
    def close(self):
        pass


class _FakeSource:
    """Minimal Spotify-shaped source of truth for run_target."""

    source, name = "spotify", "Spotify"

    def playlist_name(self, pl):
        return pl.get("name", "")

    def playlist_id(self, pl):
        return pl.get("id")


def test_oneway_returns_summary_shape(monkeypatch):
    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner.spotify, "playlists_by_name", lambda sp: {})
    monkeypatch.setattr(runner, "build_targets", lambda opts, sp=None: [])
    s = runner.run_pass(_opts())
    assert s["mode"] == "oneway"
    assert s["ok"] is True
    assert s["per_target"] == []
    assert isinstance(s["duration_s"], float)


@pytest.mark.parametrize(
    ("mode", "authorities", "remaining_mode", "remaining_order", "remaining_authorities"),
    [
        ("nway", "", "nway", "spotify", ""),
        ("group", "spotify,tidal,deezer", "group", "tidal", "tidal,deezer"),
        ("group", "spotify,tidal", "oneway", "tidal", "tidal"),
    ],
)
def test_removed_contributors_pause_removals_without_losing_surviving_authorities(
    tmp_path, mode, authorities, remaining_mode, remaining_order, remaining_authorities,
):
    from songmirror.services.account_profiles import AccountProfileStore
    from songmirror.services.settings import SettingsStore

    profiles = AccountProfileStore(SettingsStore(dir=tmp_path))
    profiles.set_accounts_visibility(profiles.resolve("spotify"), False)
    opts = _opts(sync_mode=mode, sync_source="spotify", authorities=authorities,
                 providers="spotify,tidal,deezer", apply_large_removals=True)
    opts.account_profiles = profiles

    runner._keep_available_authorities(opts)

    assert (opts.sync_mode, opts.sync_source, opts.authorities) == (remaining_mode, remaining_order, remaining_authorities)
    assert opts.max_removals == 0 and opts.apply_large_removals is False


def test_non_spotify_oneway_does_not_require_an_unselected_spotify_account(monkeypatch):
    class Source:
        source, name = "tidal", "TIDAL"

        @staticmethod
        def list_playlists():
            return {}

    def unexpected_spotify(*args, **kwargs):
        raise AssertionError("Spotify should not be initialized when it is not participating")

    monkeypatch.setattr(runner.spotify, "client", unexpected_spotify)
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "build_targets", lambda opts, sp=None: [])

    summary = runner.run_pass(_opts(sync_source="tidal", providers="tidal,deezer"))

    assert summary["ok"] is True
    assert summary["per_target"] == []


def test_non_spotify_oneway_skips_unconfigured_spotify_when_providers_are_auto(monkeypatch):
    class Source:
        source, name = "tidal", "TIDAL"

        @staticmethod
        def list_playlists():
            return {}

    def unavailable_spotify(**kwargs):
        raise RuntimeError("Missing required environment variable: SPOTIFY_CLIENT_ID")

    monkeypatch.setattr(runner.spotify, "client", unavailable_spotify)
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "build_targets", lambda opts, sp=None: [])

    summary = runner.run_pass(_opts(sync_source="tidal", providers=""))

    assert summary["ok"] is True
    assert summary["per_target"] == []


def test_nway_does_not_require_an_unselected_spotify_account(monkeypatch):
    """N-way pinned its playlist source to Spotify, so a Deezer/YT Music sync
    still built a Spotify client and died on its missing credentials."""

    class Source:
        source, name = "deezer", "Deezer"

        @staticmethod
        def list_playlists():
            return {}

    def unexpected_spotify(*args, **kwargs):
        raise AssertionError("Spotify should not be initialized when it is not participating")

    monkeypatch.setattr(runner.spotify, "client", unexpected_spotify)
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "_run_nway", lambda *args, **kwargs: [])

    summary = runner.run_pass(_opts(sync_mode="nway", providers="deezer,ytmusic"))

    assert summary["ok"] is True
    assert summary["per_target"] == []


def test_nway_keeps_spotify_as_source_when_it_participates(monkeypatch):
    """The default must not shift for existing syncs that do include Spotify."""
    seen = []

    class Source:
        source, name = "spotify", "Spotify"

        @staticmethod
        def list_playlists():
            return {}

    def record(provider, *args, **kwargs):
        seen.append(provider)
        return Source()

    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner, "build_one", record)
    monkeypatch.setattr(runner, "_run_nway", lambda *args, **kwargs: [])

    runner.run_pass(_opts(sync_mode="nway", providers="spotify,deezer"))

    assert seen == ["spotify"]


def test_nway_order_authority_falls_back_when_spotify_is_absent(monkeypatch):
    """N-way also pinned its order authority to Spotify, so a Deezer/YT Music
    sync failed the configuration check with an unconnected order provider.
    """

    class Peer:
        def __init__(self, source, name):
            self.source, self.name, self.tag = source, name, source
            self.cache_file = "no-such-cache.json"

        @staticmethod
        def list_playlists():
            return {}

    monkeypatch.setattr(runner, "build_peers",
                        lambda *args, **kwargs: [Peer("deezer", "Deezer"),
                                                 Peer("ytmusic", "YouTube Music")])
    monkeypatch.setattr(runner, "save_cache", lambda *args, **kwargs: None)

    entries = runner._run_peer_reconcile(
        _opts(sync_mode="nway", providers="deezer,ytmusic"), None, [], None,
        label="N-way", authority_sources=None)

    errors = [f["error"] for entry in entries for f in entry.get("failures", [])]
    assert not any("order provider" in e for e in errors), errors


@pytest.mark.parametrize(
    ("providers", "sync_source"),
    [
        pytest.param("", "deezer", id="automatic-providers"),
        pytest.param("tidal,deezer,ytmusic", "spotify", id="unavailable-first-candidate"),
    ],
)
def test_nway_uses_a_configured_order_authority(monkeypatch, providers, sync_source):
    """Playlist names and ordering come from a provider participating this pass."""

    class Source:
        source, name = "deezer", "Deezer"

        @staticmethod
        def list_playlists():
            return {}

    class Peer:
        def __init__(self, source):
            self.source, self.name, self.tag = source, source.title(), source
            self.cache_file = "no-such-cache.json"

        @staticmethod
        def list_playlists():
            return {}

    def unavailable_spotify(**kwargs):
        raise RuntimeError("Spotify is not configured")

    monkeypatch.setattr(runner, "spotify_write_backend", lambda: "oauth")
    monkeypatch.setattr(runner.spotify_cookie, "configured", lambda: False)
    monkeypatch.setattr(runner.spotify, "client", unavailable_spotify)
    monkeypatch.setattr(
        runner, "build_one",
        lambda provider, *args, **kwargs: Source() if provider == "deezer" else None,
    )
    monkeypatch.setattr(
        runner, "build_peers",
        lambda *args, **kwargs: [Peer("deezer"), Peer("ytmusic")],
    )

    summary = runner.run_pass(_opts(
        sync_mode="nway",
        providers=providers,
        sync_source=sync_source,
    ))

    assert [(entry["name"], entry["failed"]) for entry in summary["per_target"]] == [
        ("N-way", 0)
    ]


def test_oneway_target_workers_have_independent_archive_connections(monkeypatch, tmp_path):
    """Parallel providers must not operate on one sqlite3.Connection.

    CPython's connection object permits cross-thread use when check_same_thread
    is disabled, but concurrent commits race its internal transaction state
    and raise ``InterfaceError: bad parameter or other API misuse``.
    """
    from songmirror.engine import archive

    class Source:
        source, name = "tidal", "TIDAL"

        @staticmethod
        def list_playlists():
            return {"drive": {"id": "source-drive", "name": "Drive"}}

        @staticmethod
        def playlist_name(playlist):
            return playlist["name"]

        @staticmethod
        def playlist_id(playlist):
            return playlist["id"]

        @staticmethod
        def playlist_tracks(_playlist):
            return [{"id": "source-track", "name": "Track", "artist": "Artist"}]

        @staticmethod
        def track_id(track):
            return track["id"]

    class Target:
        def __init__(self, source):
            self.source = self.tag = source
            self.name = source.title()
            self.cache_file = str(tmp_path / f"{source}.json")

        @staticmethod
        def list_playlists():
            return {"drive": {"id": "target-drive", "name": "Drive"}}

        @staticmethod
        def playlist_id(playlist):
            return playlist["id"]

        @staticmethod
        def playlist_count(_playlist):
            return 0

        @staticmethod
        def is_editable(_playlist):
            return True

    targets = [Target("apple"), Target("qobuz")]
    start = threading.Barrier(len(targets))
    connection_ids = set()
    connection_ids_lock = threading.Lock()

    def archive_race(target, _source_tracks, _source_playlist, _target_playlist,
                     _cache, songs, **_kwargs):
        with connection_ids_lock:
            connection_ids.add(id(songs))
        tracks = [{"id": f"{target.source}-{i}", "name": f"Track {i}"}
                  for i in range(10)]
        start.wait(timeout=5)
        for _ in range(10):
            archive.upsert_many(songs, target.source, tracks)
        return {"clean": True, "added": 0, "removed": 0, "missing": 0,
                "held": 0, "deferred": 0, "removals_skipped": 0,
                "held_removals": [], "target_count": 10}

    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "build_targets", lambda *args, **kwargs: targets)
    monkeypatch.setattr(runner, "mirror_pair", archive_race)
    monkeypatch.setattr(runner, "_load_links", lambda: [])
    monkeypatch.setattr(runner, "_post_sync", lambda *args, **kwargs: None)

    summary = runner.run_pass(_opts(
        execute=True,
        sync_source="tidal",
        providers="tidal,apple,qobuz",
        playlists="Drive",
        song_cache_file=str(tmp_path / "songs.db"),
    ))

    assert len(connection_ids) == len(targets)
    assert all(result["failed"] == 0 for result in summary["per_target"])


def test_oneway_liked_tracks_use_each_destinations_selected_resource(monkeypatch, tmp_path):
    """A single liked source can target a native collection and a normal playlist."""

    liked_reads = []
    playlist_list_reads = []

    class Source:
        source, name = "spotify", "Spotify"

        @staticmethod
        def list_playlists():
            raise AssertionError("a liked-only source must not list regular playlists")

        @staticmethod
        def favorite_tracks_resource():
            return {"id": "liked-tracks", "name": "Liked Songs", "_kind": "liked_tracks"}

        @staticmethod
        def resource_tracks(_resource):
            liked_reads.append("read")
            return [{"id": "sp-one", "name": "One", "artist": "Artist", "artists": ["Artist"]}]

        @staticmethod
        def enrich_isrcs(tracks, **kwargs):
            liked_reads.append("enrich")
            tracks[0]["isrc"] = "USAAA2600001"

        @staticmethod
        def track_id(track):
            return track["id"]

    class Target:
        def __init__(self, source, playlists):
            self.source = self.tag = source
            self.name = source.title()
            self.cache_file = str(tmp_path / f"{source}.json")
            self._playlists = playlists

        def list_playlists(self):
            playlist_list_reads.append(self.source)
            return self._playlists

        @staticmethod
        def playlist_id(playlist):
            return playlist["id"]

        @staticmethod
        def favorite_tracks_resource():
            return {"id": "liked-tracks", "name": "Favorite Tracks", "_kind": "liked_tracks"}

        @staticmethod
        def resource_id(resource):
            return resource["id"]

        @staticmethod
        def resource_count(_resource):
            return 0

        @staticmethod
        def resource_is_editable(_resource):
            return True

    targets = [
        Target("tidal", {}),
        Target("apple", {"spotify liked songs": {"id": "apple-playlist", "name": "Spotify Liked Songs"}}),
    ]
    seen = {}

    def capture(target, source_tracks, source_resource, target_resource, *_args, **_kwargs):
        assert source_tracks[0]["isrc"] == "USAAA2600001"
        seen[target.source] = {
            "source_kind": source_resource["_kind"],
            "target_kind": target_resource.get("_kind", "playlist"),
            "target_name": target_resource["name"],
            "tracks": [track["id"] for track in source_tracks],
        }
        return {
            "clean": True, "added": 0, "removed": 0, "missing": 0,
            "held": 0, "deferred": 0, "removals_skipped": 0,
            "held_removals": [], "change_diagnostics": [], "target_count": 0,
        }

    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "build_targets", lambda *args, **kwargs: targets)
    monkeypatch.setattr(runner, "mirror_pair", capture)
    monkeypatch.setattr(runner, "_load_links", lambda: [])
    monkeypatch.setattr(runner, "_post_sync", lambda *args, **kwargs: None)

    summary = runner.run_pass(_opts(
        sync_source="spotify",
        providers="spotify,tidal,apple",
        sync_playlists=False,
        liked_tracks=True,
        liked_routes={
            "tidal": {"kind": "native"},
            "apple": {"kind": "playlist", "name": "Spotify Liked Songs"},
        },
        song_cache_file=str(tmp_path / "songs.db"),
    ))

    assert summary["ok"] is True
    assert liked_reads == ["read", "enrich"]
    assert playlist_list_reads == ["apple"]
    assert seen == {
        "tidal": {
            "source_kind": "liked_tracks", "target_kind": "liked_tracks",
            "target_name": "Favorite Tracks", "tracks": ["sp-one"],
        },
        "apple": {
            "source_kind": "liked_tracks", "target_kind": "playlist",
            "target_name": "Spotify Liked Songs", "tracks": ["sp-one"],
        },
    }


def test_oneway_native_likes_preflight_before_reading_the_source(tmp_path):
    from songmirror.engine.targets.base import TargetAuthError

    events = []

    class Source:
        source, name = "spotify", "Spotify"

        @staticmethod
        def validate_favorite_tracks(*, write, remove):
            events.append(("source-preflight", write, remove))

        @staticmethod
        def favorite_tracks_resource():
            return {"id": "liked-tracks", "name": "Liked Songs", "_kind": "liked_tracks"}

    class Target:
        source, tag, name = "tidal", "tidal", "TIDAL"
        cache_file = str(tmp_path / "tidal.json")

        @staticmethod
        def list_playlists():
            raise AssertionError("a liked-only job must not list playlists")

        @staticmethod
        def validate_favorite_tracks(*, write, remove):
            events.append(("target-preflight", write, remove))
            raise TargetAuthError("missing collection.write")

    def source_tracks(_resource):
        raise AssertionError("source tracks must not be read after a failed target preflight")

    songs = archive.connect(str(tmp_path / "songs.db"))
    try:
        with pytest.raises(TargetAuthError, match="collection.write"):
            runner.run_target(
                Target(),
                [],
                source_tracks,
                songs,
                _opts(
                    execute=True,
                    max_removals=0,
                    apply_large_removals=True,
                    sync_playlists=False,
                    liked_tracks=True,
                    liked_routes={"tidal": {"kind": "native"}},
                ),
                links=[],
                source=Source(),
            )
    finally:
        songs.close()

    assert events == [
        ("source-preflight", False, False),
        ("target-preflight", True, False),
    ]


def test_liked_only_job_does_not_select_regular_playlists(monkeypatch):
    class Source:
        source, name = "spotify", "Spotify"

        @staticmethod
        def list_playlists():
            return {"ordinary": {"id": "ordinary", "name": "Ordinary"}}

    selected_names = []

    def capture(_opts, _sp, selected, _songs, _control):
        selected_names.extend(playlist["name"] for playlist in selected)
        return []

    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "_run_nway", capture)

    summary = runner.run_pass(_opts(
        sync_mode="nway",
        providers="spotify,tidal",
        sync_playlists=False,
        liked_tracks=True,
        liked_routes={"tidal": {"kind": "native"}},
    ))

    assert summary["ok"] is True
    assert selected_names == []


def test_mirror_pair_writes_through_the_native_liked_resource_boundary(tmp_path):
    from songmirror.engine.targets.base import MirrorTarget, mirror_pair

    songs = archive.connect(str(tmp_path / "liked-resource.db"))

    class Target(MirrorTarget):
        name, tag, source = "TIDAL", "tidal", "tidal"

        def playlist_tracks(self, _playlist):
            raise AssertionError("native liked tracks must not use playlist reads")

        def favorite_tracks(self):
            return []

        @staticmethod
        def track_id(track):
            return track["id"]

        @staticmethod
        def expected_ids(_tracks, _links, _cache):
            return {}

        @staticmethod
        def prefetch(_tracks, _cache):
            pass

        @staticmethod
        def resolve(_track, _cache):
            return "tidal-one", "isrc"

        def add_favorite_tracks(self, target_ids):
            self.added = list(target_ids)

        def add(self, _playlist, _target_ids):
            raise AssertionError("native liked tracks must not use playlist writes")

        def remove(self, _playlist, _track):
            raise AssertionError("native liked tracks must not use playlist writes")

    target = Target()
    resource = target.favorite_tracks_resource()
    stats = mirror_pair(
        target,
        [{
            "id": "spotify-one", "isrc": "USAAA2600001", "name": "One",
            "artist": "Artist", "artists": ["Artist"], "duration_ms": 180_000,
        }],
        {"name": "Liked Songs"},
        resource,
        {"isrc": {}, "search": {}, "dirty": False},
        songs,
        execute=True,
        max_removals=25,
        max_adds=200,
    )

    assert target.added == ["tidal-one"]
    assert stats["added"] == 1
    songs.close()


def test_oneway_tidal_uses_archived_details_for_a_delisted_playlist_entry(monkeypatch, tmp_path):
    from songmirror.engine.targets.tidal import TidalTarget

    song_cache = tmp_path / "songs.db"
    seed = archive.connect(str(song_cache))
    archived = {
        "id": "156738999",
        "name": "Rome",
        "artist": "Dojo Cuts",
        "artists": ["Dojo Cuts"],
        "album": "Rome",
        "duration_ms": 227_000,
        "isrc": "QZDMQ1918901",
    }
    archive.upsert_many(seed, "tidal", [archived])
    seed.close()

    class Source:
        source, name = "spotify", "Spotify"

        @staticmethod
        def list_playlists():
            return {"drive": {"id": "spotify-drive", "name": "Drive"}}

        @staticmethod
        def playlist_name(playlist):
            return playlist["name"]

        @staticmethod
        def playlist_id(playlist):
            return playlist["id"]

        @staticmethod
        def playlist_tracks(_playlist):
            return [{**archived, "id": "spotify-rome"}]

    class Response:
        @staticmethod
        def json():
            return {"data": [], "included": []}

    class DelistedTidal(TidalTarget):
        def __init__(self):
            self.cache_file = str(tmp_path / "tidal.json")
            self.country = "US"
            self._songs = None

        @staticmethod
        def list_playlists():
            return {
                "drive": {
                    "id": "tidal-drive",
                    "attributes": {"name": "Drive", "numberOfItems": 1},
                }
            }

        @staticmethod
        def _pages(path, params=None):
            assert path == "playlists/tidal-drive/relationships/items"
            yield {
                "data": [{
                    "type": "tracks",
                    "id": "156738999",
                    "meta": {"itemId": "relationship-rome"},
                }],
                "included": [],
                "links": {},
            }

        @staticmethod
        def _request(method, path, **kwargs):
            assert (method, path) == ("GET", "tracks")
            return Response()

        @staticmethod
        def prefetch(source_tracks, cache):
            pass

        @staticmethod
        def expected_ids(source_tracks, links, cache):
            return {"spotify-rome": {"156738999"}}

        @staticmethod
        def resolve(track, cache):
            raise AssertionError("the archived TIDAL relationship is already present")

        @staticmethod
        def add(playlist, target_ids):
            raise AssertionError("the archived TIDAL relationship is already present")

        @staticmethod
        def remove(playlist, track):
            raise AssertionError("the archived TIDAL relationship must be retained")

    target = DelistedTidal()
    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "build_targets", lambda *args, **kwargs: [target])
    monkeypatch.setattr(runner, "_load_links", lambda: [])
    monkeypatch.setattr(runner, "_post_sync", lambda *args, **kwargs: None)

    summary = runner.run_pass(_opts(
        execute=True,
        sync_source="spotify",
        providers="spotify,tidal",
        playlists="Drive",
        song_cache_file=str(song_cache),
    ))

    assert summary["per_target"][0]["failed"] == 0
    assert target._songs is not None


def test_oneway_isolates_a_target_auth_error_and_keeps_sibling_results(monkeypatch, tmp_path):
    from songmirror.engine.targets.base import TargetAuthError

    class Source:
        source, name = "spotify", "Spotify"

        @staticmethod
        def list_playlists():
            return {"drive": {"id": "source-drive", "name": "Drive"}}

        @staticmethod
        def playlist_name(playlist):
            return playlist["name"]

        @staticmethod
        def playlist_id(playlist):
            return playlist["id"]

        @staticmethod
        def playlist_tracks(_playlist):
            return [{"id": "source-track", "name": "Track", "artist": "Artist"}]

    class Target:
        def __init__(self, source, name):
            self.source = self.tag = source
            self.name = name
            self.cache_file = str(tmp_path / f"{source}.json")

        def list_playlists(self):
            if self.tag == "amazon":
                return {}
            return {"drive": {"id": "apple-drive", "name": "Drive"}}

        @staticmethod
        def playlist_id(playlist):
            return playlist["id"]

        @staticmethod
        def playlist_count(_playlist):
            return 0

        @staticmethod
        def is_editable(_playlist):
            return True

        def create(self, _playlist):
            raise TargetAuthError(
                "Amazon Music /pandaToken did not return an access token; reconnect after signing in."
            )

    targets = [Target("apple", "Apple Music"), Target("amazon", "Amazon Music")]
    post_sync_calls = []

    def fake_mirror_pair(target, *args, **kwargs):
        assert target.tag == "apple"
        return {
            "clean": True,
            "added": 2,
            "removed": 0,
            "missing": 0,
            "held": 0,
            "deferred": 0,
            "removals_skipped": 0,
            "held_removals": [],
            "target_count": 2,
        }

    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "build_targets", lambda *args, **kwargs: targets)
    monkeypatch.setattr(runner.archive, "connect", lambda path: _FakeSongs())
    monkeypatch.setattr(runner, "_load_links", lambda: [])
    monkeypatch.setattr(runner, "mirror_pair", fake_mirror_pair)
    monkeypatch.setattr(runner, "_post_sync", lambda *args, **kwargs: post_sync_calls.append(True))

    summary = runner.run_pass(
        _opts(
            execute=True,
            sync_source="spotify",
            providers="spotify,apple,amazon",
            playlists="Drive",
        )
    )

    assert summary["ok"] is True
    assert summary["error"] is None
    by_name = {entry["name"]: entry for entry in summary["per_target"]}
    assert by_name["Apple Music"]["added"] == 2
    assert by_name["Apple Music"].get("error") is None
    assert by_name["Amazon Music"]["auth_error"] is True
    assert by_name["Amazon Music"]["error"] == (
        "Amazon Music /pandaToken did not return an access token; reconnect after signing in."
    )
    assert post_sync_calls == [True]


def test_oneway_reports_an_incomplete_target_directory_without_an_auth_error(monkeypatch, tmp_path):
    from songmirror.engine.targets.base import TargetDirectoryIncompleteError

    class Source:
        source, name = "apple", "Apple Music"

        @staticmethod
        def list_playlists():
            return {"drive": {"id": "source-drive", "name": "Drive"}}

        @staticmethod
        def playlist_name(playlist):
            return playlist["name"]

        @staticmethod
        def playlist_id(playlist):
            return playlist["id"]

    class Target:
        source = tag = "spotify"
        name = "Spotify"
        cache_file = str(tmp_path / "spotify.json")

        @staticmethod
        def list_playlists():
            raise TargetDirectoryIncompleteError(
                "Spotify library read is incomplete - refusing to sync."
            )

    post_sync_calls = []
    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "build_targets", lambda *args, **kwargs: [Target()])
    monkeypatch.setattr(runner.archive, "connect", lambda path: _FakeSongs())
    monkeypatch.setattr(runner, "_load_links", lambda: [])
    monkeypatch.setattr(runner, "_post_sync", lambda *args, **kwargs: post_sync_calls.append(True))

    summary = runner.run_pass(_opts(
        execute=True,
        sync_source="apple",
        providers="apple,spotify",
        playlists="Drive",
    ))

    assert summary["ok"] is True
    target = summary["per_target"][0]
    assert target["directory_incomplete"] is True
    assert "auth_error" not in target
    assert target["error"] == "Spotify library read is incomplete - refusing to sync."
    assert post_sync_calls == [True]


def test_oneway_source_auth_error_remains_fatal(monkeypatch, tmp_path):
    from songmirror.engine.targets.base import TargetAuthError

    class Source:
        source, name = "spotify", "Spotify"

        @staticmethod
        def list_playlists():
            return {"drive": {"id": "source-drive", "name": "Drive"}}

        @staticmethod
        def playlist_name(playlist):
            return playlist["name"]

        @staticmethod
        def playlist_id(playlist):
            return playlist["id"]

        @staticmethod
        def playlist_tracks(_playlist):
            raise TargetAuthError("Spotify source session expired")

    class Target:
        source, tag, name = "apple", "apple", "Apple Music"
        cache_file = str(tmp_path / "apple.json")

        @staticmethod
        def list_playlists():
            return {"drive": {"id": "apple-drive", "name": "Drive"}}

        @staticmethod
        def playlist_id(playlist):
            return playlist["id"]

        @staticmethod
        def is_editable(_playlist):
            return True

    post_sync_calls = []
    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "build_targets", lambda *args, **kwargs: [Target()])
    monkeypatch.setattr(runner.archive, "connect", lambda path: _FakeSongs())
    monkeypatch.setattr(runner, "_load_links", lambda: [])
    monkeypatch.setattr(runner, "_post_sync", lambda *args, **kwargs: post_sync_calls.append(True))

    with pytest.raises(TargetAuthError, match="Spotify source session expired"):
        runner.run_pass(
            _opts(
                execute=True,
                sync_source="spotify",
                providers="spotify,apple",
                playlists="Drive",
            )
        )

    assert post_sync_calls == []


def test_nway_wraps_accumulated_summary(monkeypatch):
    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner.spotify, "playlists_by_name", lambda sp: {})
    monkeypatch.setattr(runner.archive, "connect", lambda f: _FakeSongs())
    monkeypatch.setattr(runner, "_post_sync", lambda *a, **k: None)
    monkeypatch.setattr(
        runner, "_run_nway",
        lambda opts, sp, selected, songs, should_continue=None: [runner._summary_entry("N-way", {"added": 3, "removed": 1})],
    )
    s = runner.run_pass(_opts(sync_mode="nway"))
    assert s["mode"] == "nway"
    assert s["per_target"][0]["added"] == 3
    assert s["per_target"][0]["removed"] == 1
    assert s["per_target"][0]["skipped"] == 0  # defaulted keys always present


def test_authoritative_group_routes_with_writable_spotify(monkeypatch):
    writable_requests = []
    monkeypatch.setattr(
        runner.spotify, "client",
        lambda writable=False: writable_requests.append(writable) or object(),
    )
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: type("Source", (), {
        "source": "spotify", "name": "Spotify", "list_playlists": lambda self: {},
    })())
    monkeypatch.setattr(runner.archive, "connect", lambda f: _FakeSongs())
    monkeypatch.setattr(runner, "_post_sync", lambda *a, **k: None)
    monkeypatch.setattr(
        runner, "_run_authoritative_group",
        lambda opts, sp, selected, songs, should_continue=None: [
            runner._summary_entry("Authoritative group", {"added": 2})
        ],
    )

    summary = runner.run_pass(_opts(
        execute=True,
        sync_mode="group",
        authorities="spotify,apple",
        providers="spotify,apple,ytmusic",
    ))

    assert writable_requests == [True]
    assert summary["mode"] == "group"
    assert summary["per_target"][0]["name"] == "Authoritative group"
    assert summary["per_target"][0]["added"] == 2


@pytest.mark.parametrize(("direction", "source", "enabled"), [
    ("oneway", "spotify", True), ("oneway", "apple", True),
    ("nway", None, True), ("oneway", "spotify", False),
])
def test_run_target_honors_explicit_pairing_and_collects_diagnostics(
    monkeypatch, tmp_path, direction, source, enabled,
):
    from songmirror.engine import archive
    from songmirror.services.playlists import PlaylistLink

    songs = archive.connect(str(tmp_path / "s.db"))

    class FakeTarget:
        name, tag, source = "Apple Music", "apple", "apple"

        def __init__(self, cache_file):
            self.cache_file = cache_file

        def list_playlists(self):  # a target playlist named differently from the source
            return {"gym music": {"id": "t99", "attributes": {"name": "Gym Music"}}}

        def playlist_id(self, pl):
            return pl.get("id")

        def playlist_count(self, pl):
            return None

        def is_editable(self, pl):
            return True

        def create(self, sp):
            raise AssertionError("must not create; the paired target already exists")

    captured = {}
    diagnostic = {
        "category": "uncertain_match",
        "playlist": "Workout",
        "provider": "Apple Music",
        "count": 1,
        "evidence": "kept existing; unresolved source track replacement",
    }

    def fake_mirror_pair(target, sp_tracks, sp_playlist, tgt_playlist, cache, songs_, *,
                         execute, max_removals, max_adds, drain_removals=False, should_continue=None,
                         source_key="spotify", source_name="Spotify", name=None,
                         catalog_peers=None, check_key=None, release_days=None):
        captured["release_days"] = release_days
        captured["tgt_id"] = tgt_playlist["id"]
        return {"clean": True, "added": 1, "removed": 0, "missing": 0, "held": 1,
                "deferred": 2, "removals_skipped": 0, "target_count": 1,
                "uncertain_matches": 1,
                "change_diagnostics": [diagnostic]}

    monkeypatch.setattr(runner, "mirror_pair", fake_mirror_pair)

    selected = [{"id": "sp1", "name": "Workout", "snapshot_id": "snap1"}]
    link = PlaylistLink(
        name="Pair", members={"spotify": "sp1", "apple": "t99"}, id="LINK1",
        direction=direction, source=source, enabled=enabled,
    )
    agg = runner.run_target(FakeTarget(str(tmp_path / "c.json")), selected, lambda pl: [],
                            songs, _opts(execute=True), links=[link], source=_FakeSource())

    try:
        if direction == "oneway" and source == "spotify" and enabled:
            assert captured["tgt_id"] == "t99"
            assert agg["added"] == 1
            assert agg["held"] == 1
            assert agg["deferred"] == 2
            assert agg["uncertain_matches"] == 1
            assert agg["change_diagnostics"] == [diagnostic]
            assert archive.get_state(songs, "LINK1", "apple") is not None
            # The same snapshot must be revisited both when enabling the
            # date filter and when restoring the unfiltered job.
            for days in (14, 14, None):
                captured.clear()
                runner.run_target(FakeTarget(str(tmp_path / "c.json")), selected, lambda pl: [],
                                  songs, _opts(execute=True, release_days=days),
                                  links=[link], source=_FakeSource())
                assert captured["release_days"] == days
        else:
            assert captured == {}
            assert agg["added"] == 0
            assert archive.get_state(songs, "LINK1", "apple") is None
    finally:
        songs.close()


def test_run_target_stops_between_playlists_on_control(tmp_path):
    # The Stop/Pause hook: run_target checks should_continue at each playlist
    # boundary and halts, leaving the rest for a re-run.
    from songmirror.engine import archive
    from songmirror.engine.runner import run_target

    songs = archive.connect(str(tmp_path / "s.db"))
    names = []

    class Source:
        source, name = "spotify", "Spotify"

        def playlist_name(self, pl):
            names.append(pl["name"])  # counts playlists whose iteration actually starts
            return pl["name"]

        def playlist_id(self, pl):
            return pl.get("id")

    class Target:
        name, tag, source = "Apple Music", "apple", "apple"
        cache_file = str(tmp_path / "c.json")

        def list_playlists(self):
            return {}  # nothing exists -> dry-run "would create" path, no writes

        def playlist_id(self, pl):
            return pl.get("id")

    control = iter(["run", "stop"])  # process the 1st playlist, stop before the 2nd
    selected = [{"id": "p1", "name": "One"}, {"id": "p2", "name": "Two"}]
    run_target(Target(), selected, lambda pl: [], songs, _opts(),
               source=Source(), should_continue=lambda: next(control, "stop"))
    songs.close()
    assert names == ["One"]  # halted at the playlist boundary, never reached "Two"


def test_mirror_pair_non_spotify_source_never_writes_links(tmp_path):
    # Safety: the archive `links` table is Spotify-anchored and load-bearing for
    # N-way identity, so a non-Spotify one-way source must never write to it —
    # it falls back to track-key matching instead.
    from songmirror.engine import archive
    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "s.db"))

    class FakeTarget:
        name, tag, source = "YouTube Music", "yt", "ytmusic"
        cache_file = str(tmp_path / "c.json")

        def playlist_tracks(self, pl):
            return []

        def track_id(self, t):
            return t.get("videoId")

        def expected_ids(self, tracks, links, cache):
            return {}

        def prefetch(self, tracks, cache):
            pass

        def resolve(self, track, cache):
            return f"vid_{track['name']}", "search"

        def add(self, pl, ids):
            pass

        def remove(self, pl, t):
            pass

    src = [{"id": "ap1", "name": "Song A", "artists": ["Artist"], "isrc": "US123", "added_at": "2020"}]
    res = mirror_pair(FakeTarget(), src, {"name": "Mix"}, {"id": "p1"}, {}, songs,
                      execute=True, max_removals=25, max_adds=200,
                      source_key="apple", source_name="Apple Music", name="Mix")
    assert res["added"] == 1
    assert songs.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 0  # never Spotify-polluted
    songs.close()


def test_one_way_mirror_defers_the_ordered_suffix_after_a_transient_resolve(tmp_path):
    from songmirror.engine.targets.base import TargetTransientError, mirror_pair

    songs = archive.connect(str(tmp_path / "ordered-one-way.db"))

    class Target:
        name, tag, source = "Apple Music", "apple", "apple"

        def playlist_tracks(self, playlist):
            return []

        def track_id(self, track):
            return track.get("catalog_id")

        def expected_ids(self, tracks, links, cache):
            return {}

        def prefetch(self, tracks, cache):
            pass

        def resolve(self, track, cache):
            if track["name"] == "Middle":
                raise TargetTransientError("HTTP 429", retry_after=10)
            return track["name"].casefold(), "search"

        def add(self, playlist, ids):
            self.added = list(ids)

        def remove(self, playlist, track):
            pass

    target = Target()
    source_tracks = [
        {"id": "a", "name": "Oldest", "artists": ["Artist"], "duration_ms": 1},
        {"id": "b", "name": "Middle", "artists": ["Artist"], "duration_ms": 1},
        {"id": "c", "name": "Newest", "artists": ["Artist"], "duration_ms": 1},
    ]

    stats = mirror_pair(
        target,
        source_tracks,
        {"name": "Aurora"},
        {"id": "apple-aurora"},
        {"isrc": {}, "search": {}, "dirty": False},
        songs,
        execute=True,
        max_removals=200,
        max_adds=200,
    )

    assert target.added == ["oldest"]
    assert stats["deferred"] == 2
    assert stats["clean"] is False
    songs.close()


def test_spotify_recovery_appends_once_without_retiring_newer_entries(tmp_path):
    from songmirror.engine.targets.base import mirror_pair
    from songmirror.engine.targets.spotify_target import SpotifyTarget

    tracks = [
        {"id": name, "name": name, "artists": ["Artist"], "duration_ms": 1000,
         "added_at": f"2020-01-0{day}T00:00:00Z"}
        for day, name in enumerate(("Old", "Recovered", "Newer", "Newest"), 1)
    ]
    rows = [tracks[0], *tracks[2:]]
    target = SpotifyTarget(None, None)
    target.playlist_tracks = lambda playlist: list(rows)
    target.resolve = lambda track, cache: (track["id"], "search")

    def add(playlist, ids):
        for tid in ids:
            rows.append(next(track for track in tracks if track["id"] == tid))

    def fail_delete(playlist, positioned):
        raise AssertionError("a recovered match must not require a Spotify delete")

    target.add = add
    target.remove_occurrences = fail_delete
    songs = archive.connect(str(tmp_path / "spotify-recovery.db"))
    try:
        for expected_adds in (1, 0):
            result = mirror_pair(
                target, tracks, {"name": "Mix"}, {"id": "destination"},
                {"isrc": {}, "search": {}, "dirty": False}, songs,
                source_key="ytmusic", source_name="YouTube Music", execute=True,
                max_adds=200, max_removals=0,
            )
            assert result["added"] == expected_adds
            assert result["chronology_replayed"] == 0
            assert [row["id"] for row in rows] == ["Old", "Newer", "Newest", "Recovered"]
    finally:
        songs.close()


def test_one_way_mirror_replays_newer_tracks_after_a_recovered_gap(tmp_path):
    from songmirror.engine.targets.base import MirrorTarget, mirror_pair

    songs = archive.connect(str(tmp_path / "recovered-gap.db"))
    catalog = {
        name.casefold(): {
            "catalog_id": name.casefold(),
            "name": name,
            "artist": "Artist",
            "artists": ["Artist"],
            "duration_ms": 1,
        }
        for name in ("Oldest", "Recovered", "Newer", "Newest")
    }

    class Target(MirrorTarget):
        name, tag, source = "Apple Music", "apple", "apple"

        def __init__(self):
            self.rows = [catalog["oldest"], catalog["newer"], catalog["newest"]]
            self.add_calls = []
            self.retired = []

        def playlist_tracks(self, playlist):
            return list(self.rows)

        def track_id(self, track):
            return track.get("catalog_id")

        def expected_ids(self, tracks, links, cache):
            return {}

        def prefetch(self, tracks, cache):
            pass

        def resolve(self, track, cache):
            return track["name"].casefold(), "search"

        def add(self, playlist, ids):
            self.add_calls.append(list(ids))
            self.rows.extend(dict(catalog[target_id]) for target_id in ids)

        def remove_occurrences(self, playlist, positioned):
            self.retired.append([(position, row["catalog_id"]) for position, row in positioned])
            for position, _row in sorted(positioned, reverse=True):
                self.rows.pop(position)

    target = Target()
    source_tracks = [
        {"id": "a", "name": "Oldest", "artists": ["Artist"], "duration_ms": 1,
         "added_at": "2020-01-01T00:00:00Z"},
        {"id": "b", "name": "Recovered", "artists": ["Artist"], "duration_ms": 1,
         "added_at": "2021-01-01T00:00:00Z"},
        {"id": "c", "name": "Newer", "artists": ["Artist"], "duration_ms": 1,
         "added_at": "2022-01-01T00:00:00Z"},
        {"id": "d", "name": "Newest", "artists": ["Artist"], "duration_ms": 1,
         "added_at": "2023-01-01T00:00:00Z"},
    ]

    stats = mirror_pair(
        target, source_tracks, {"name": "Chronology"}, {"id": "apple-chronology"},
        {"isrc": {}, "search": {}, "dirty": False}, songs,
        execute=True, max_removals=200, max_adds=200,
    )

    assert target.add_calls == [["recovered", "newer", "newest"]]
    assert target.retired == [[(1, "newer"), (2, "newest")]]
    assert [row["catalog_id"] for row in target.rows] == [
        "oldest", "recovered", "newer", "newest"
    ]
    assert stats["added"] == 1
    assert stats["chronology_replayed"] == 2
    songs.close()


def test_one_way_replay_keeps_a_newly_resolved_existing_row_in_the_suffix(tmp_path):
    from songmirror.engine.targets.base import MirrorTarget, mirror_pair

    songs = archive.connect(str(tmp_path / "resolved-existing-gap.db"))
    catalog = {
        "a": {"catalog_id": "a", "name": "A", "artist": "Artist", "duration_ms": 1},
        "b": {"catalog_id": "b", "name": "B", "artist": "Artist", "duration_ms": 1},
        "c": {"catalog_id": "c", "name": "Middle", "artist": "Artist", "duration_ms": 1},
        "d": {"catalog_id": "d", "name": "D", "artist": "Artist", "duration_ms": 1},
    }

    class Target(MirrorTarget):
        name, tag, source = "Apple Music", "apple", "apple"

        def __init__(self):
            self.rows = [dict(catalog[key]) for key in ("a", "c", "d")]
            self.add_calls = []
            self.retired = []

        def playlist_tracks(self, playlist):
            return list(self.rows)

        def track_id(self, track):
            return track.get("catalog_id")

        def expected_ids(self, tracks, links, cache):
            return {}

        def prefetch(self, tracks, cache):
            pass

        def resolve(self, track, cache):
            return {"B": "b", "The Middle": "c"}.get(track["name"]), "search"

        def add(self, playlist, ids):
            self.add_calls.append(list(ids))
            self.rows.extend(dict(catalog[target_id]) for target_id in ids)

        def remove_occurrences(self, playlist, positioned):
            self.retired.append([(position, row["catalog_id"]) for position, row in positioned])
            for position, _row in sorted(positioned, reverse=True):
                self.rows.pop(position)

    target = Target()
    source_tracks = [
        {"id": key, "name": name, "artists": ["Artist"], "duration_ms": 1,
         "added_at": f"202{index}-01-01T00:00:00Z"}
        for index, (key, name) in enumerate((
            ("a", "A"), ("b", "B"), ("c", "The Middle"), ("d", "D")
        ))
    ]

    stats = mirror_pair(
        target, source_tracks, {"name": "Chronology"}, {"id": "apple-chronology"},
        {"isrc": {}, "search": {}, "dirty": False}, songs,
        execute=True, max_removals=200, max_adds=200,
    )

    assert target.add_calls == [["b", "c", "d"]]
    assert target.retired == [[(1, "c"), (2, "d")]]
    assert [row["catalog_id"] for row in target.rows] == ["a", "b", "c", "d"]
    assert stats["added"] == 1
    assert stats["removed"] == 0
    assert stats["chronology_replayed"] == 2
    songs.close()


def test_one_way_mirror_defers_a_chronology_repair_over_the_add_cap(tmp_path):
    from songmirror.engine.targets.base import MirrorTarget, mirror_pair

    songs = archive.connect(str(tmp_path / "recovered-gap-cap.db"))

    class Target(MirrorTarget):
        name, tag, source = "Apple Music", "apple", "apple"

        def playlist_tracks(self, playlist):
            return [
                {"catalog_id": "a", "name": "A", "artist": "Artist", "duration_ms": 1},
                {"catalog_id": "c", "name": "C", "artist": "Artist", "duration_ms": 1},
                {"catalog_id": "d", "name": "D", "artist": "Artist", "duration_ms": 1},
            ]

        def track_id(self, track):
            return track.get("catalog_id")

        def expected_ids(self, tracks, links, cache):
            return {}

        def prefetch(self, tracks, cache):
            pass

        def resolve(self, track, cache):
            return track["name"].casefold(), "search"

        def add(self, playlist, ids):
            raise AssertionError("an over-cap chronology repair must not write")

        def remove(self, playlist, track):
            raise AssertionError("an over-cap chronology repair must not remove")

    stats = mirror_pair(
        Target(),
        [
            {"id": value.lower(), "name": value, "artists": ["Artist"],
             "duration_ms": 1, "added_at": f"202{index}-01-01T00:00:00Z"}
            for index, value in enumerate(("A", "B", "C", "D"))
        ],
        {"name": "Chronology"}, {"id": "apple-chronology"},
        {"isrc": {}, "search": {}, "dirty": False}, songs,
        execute=True, max_removals=200, max_adds=2,
    )

    assert stats["added"] == 0
    assert stats["deferred"] == 1
    assert stats["clean"] is False
    songs.close()


def test_chronology_replay_rolls_back_a_partially_staged_suffix():
    from songmirror.engine.targets.base import MirrorTarget

    class Target(MirrorTarget):
        name, tag, source = "Test Music", "test", "test"
        stable_occurrence_ids = True

        def __init__(self):
            self.rows = [
                {"id": "a", "relationship_id": "old-a"},
                {"id": "c", "relationship_id": "old-c"},
            ]
            self.removed = []

        def playlist_tracks(self, playlist):
            return list(self.rows)

        def track_id(self, track):
            return track["id"]

        def add_chronology_copies(self, playlist, ids):
            self.rows.extend([
                {"id": "b", "relationship_id": "new-b"},
                {"id": "c", "relationship_id": "new-c"},
            ])
            return ["b"]

        def remove_occurrences(self, playlist, positioned):
            self.removed.append([
                (position, row["relationship_id"]) for position, row in positioned
            ])
            removed = {row["relationship_id"] for _position, row in positioned}
            self.rows = [row for row in self.rows if row["relationship_id"] not in removed]

    target = Target()
    with pytest.raises(RuntimeError, match="rejected part"):
        target.replay_chronology(
            {"id": "playlist"},
            [("b", None), ("c", (1, target.rows[1]))],
        )

    assert target.removed == [[(2, "new-b"), (3, "new-c")]]
    assert [row["relationship_id"] for row in target.rows] == ["old-a", "old-c"]


def test_one_way_mirror_counts_only_provider_confirmed_adds(tmp_path):
    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "provider-rejection-one-way.db"))
    archive.set_links(songs, "apple", {
        "source-blocked": "blocked",
        "source-blocked-alias": "blocked",
    })

    class Target:
        name, tag, source = "Apple Music", "apple", "apple"

        def playlist_tracks(self, playlist):
            return [{
                "catalog_id": "obsolete",
                "name": "Obsolete",
                "artist": "Other Artist",
                "duration_ms": 1,
            }]

        def track_id(self, track):
            return track.get("catalog_id")

        def expected_ids(self, tracks, links, cache):
            return {}

        def prefetch(self, tracks, cache):
            pass

        def resolve(self, track, cache):
            return track["name"].casefold(), "search"

        def add(self, playlist, ids):
            self.requested = list(ids)
            return ["later"]

        def remove(self, playlist, track):
            self.removed.append(track["catalog_id"])

    target = Target()
    target.removed = []
    source_tracks = [
        {"id": "source-blocked", "name": "Blocked", "artists": ["Artist"], "duration_ms": 1},
        {"id": "source-blocked-alias", "name": "Blocked Alias", "artists": ["Artist"], "duration_ms": 1},
        {"id": "source-later", "name": "Later", "artists": ["Artist"], "duration_ms": 1},
    ]

    stats = mirror_pair(
        target,
        source_tracks,
        {"name": "Aurora"},
        {"id": "apple-aurora"},
        {"isrc": {}, "search": {}, "dirty": False},
        songs,
        execute=True,
        max_removals=200,
        max_adds=200,
    )

    assert target.requested == ["blocked", "later"]
    assert stats["added"] == 1
    assert stats["missing"] == 2
    assert stats["held"] == 1
    assert stats["clean"] is False
    assert target.removed == []
    assert archive.get_links(
        songs, "apple", ["source-blocked", "source-blocked-alias", "source-later"]
    ) == {"source-later": "later"}
    songs.close()


def test_one_way_unresolved_track_keeps_snapshot_retryable(tmp_path):
    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "unresolved-one-way.db"))

    class Target:
        name, tag, source = "Apple Music", "apple", "apple"

        def playlist_tracks(self, playlist):
            return []

        def track_id(self, track):
            return track.get("catalog_id")

        def expected_ids(self, tracks, links, cache):
            return {}

        def prefetch(self, tracks, cache):
            pass

        def resolve(self, track, cache):
            return None, None

        def add(self, playlist, ids):
            raise AssertionError("an unresolved track cannot be added")

        def remove(self, playlist, track):
            pass

    stats = mirror_pair(
        Target(),
        [{"id": "missing", "name": "Missing", "artists": ["Artist"]}],
        {"name": "Drive"},
        {"id": "apple-drive"},
        {"isrc": {}, "search": {}, "dirty": False},
        songs,
        execute=True,
        max_removals=200,
        max_adds=200,
    )

    assert stats["missing"] == 1
    assert stats["clean"] is False
    songs.close()


def test_one_way_reuses_cross_provider_identity_for_a_recreated_playlist(tmp_path):
    """A deleted destination playlist must not force known songs through search."""
    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "identity-crosswalk.db"))
    archive.set_identities(songs, "spotify", {"sp-a": "i:ISRC-A"})
    archive.set_identities(songs, "apple", {"apple-stale": "i:ISRC-A"})

    class Target:
        name, tag, source = "Apple Music", "apple", "apple"

        def playlist_tracks(self, playlist):
            return []

        def track_id(self, track):
            return track.get("catalog_id")

        def expected_ids(self, tracks, links, cache):
            return {track["id"]: {links[track["id"]]} for track in tracks if track["id"] in links}

        def prefetch(self, tracks, cache):
            assert tracks[0]["isrc"] == "ISRCA"
            cache["isrc"]["ISRCA"] = [{
                "id": "apple-current", "name": "Known",
                "artist": "Artist", "duration_ms": 1000,
            }]

        def validate_link(self, track, target_id, cache):
            assert target_id == "apple-stale"
            return cache["isrc"][track["isrc"]][0]["id"], "isrc"

        def resolve(self, track, cache):
            raise AssertionError("a durable hard-identity crosswalk should avoid catalog search")

        def add(self, playlist, ids):
            self.added = list(ids)

        def remove(self, playlist, track):
            pass

    target = Target()
    source_tracks = [
        {"id": "sp-a", "name": "Known", "artists": ["Artist"], "duration_ms": 1000},
    ]
    stats = mirror_pair(
        target, source_tracks, {"name": "Aurora"}, {"id": "new-apple-aurora"},
        {"isrc": {}, "search": {}, "dirty": False}, songs,
        execute=True, max_removals=200, max_adds=200,
    )

    assert target.added == ["apple-current"]
    assert stats["added"] == 1
    assert archive.get_links(songs, "apple", ["sp-a"]) == {"sp-a": "apple-current"}
    songs.close()


def test_one_way_records_the_catalog_id_that_the_target_actually_added(tmp_path):
    """A provider may repair an obsolete resolved id during the write itself."""
    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "write-time-repair.db"))

    class Target:
        name, tag, source = "Apple Music", "apple", "apple"

        def playlist_tracks(self, playlist):
            return []

        def track_id(self, track):
            return track.get("catalog_id")

        def expected_ids(self, tracks, links, cache):
            return {}

        def prefetch(self, tracks, cache):
            pass

        def resolve(self, track, cache):
            return "obsolete", "isrc"

        def add(self, playlist, ids):
            assert ids == ["obsolete"]

        def added_id(self, target_id):
            return "current" if target_id == "obsolete" else target_id

        def remove(self, playlist, track):
            pass

    stats = mirror_pair(
        Target(),
        [{
            "id": "spotify-id",
            "isrc": "ISRC",
            "name": "Song",
            "artists": ["Artist"],
            "duration_ms": 1000,
        }],
        {"name": "Aurora"},
        {"id": "apple-aurora"},
        {"isrc": {}, "search": {}, "dirty": False},
        songs,
        execute=True,
        max_removals=200,
        max_adds=200,
    )

    assert stats["added"] == 1
    assert archive.get_links(songs, "apple", ["spotify-id"]) == {
        "spotify-id": "current"
    }
    songs.close()


def test_one_way_reuses_a_conservative_archived_recording_match(tmp_path):
    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "recording-history.db"))
    archive.upsert_many(songs, "apple", [{
        "catalog_id": "apple-drowning",
        "name": "Drowning (feat. Kodak Black)",
        "artist": "A Boogie wit da Hoodie",
        "duration_ms": 209_269,
    }])
    archive.set_links(songs, "apple", {"sp-drowning": "apple-stale"})

    class Target:
        name, tag, source = "Apple Music", "apple", "apple"

        def playlist_tracks(self, playlist):
            return []

        def track_id(self, track):
            return track.get("catalog_id")

        def expected_ids(self, tracks, links, cache):
            return {track["id"]: {links[track["id"]]} for track in tracks if track["id"] in links}

        def prefetch(self, tracks, cache):
            pass

        def resolve(self, track, cache):
            raise AssertionError("the conservative archive match should avoid throttled search")

        def add(self, playlist, ids):
            self.added = list(ids)

        def remove(self, playlist, track):
            pass

    target = Target()
    source_tracks = [{
        "id": "sp-drowning",
        "name": "Drowning (feat. Kodak Black)",
        "artists": ["A Boogie Wit da Hoodie", "Kodak Black"],
        "duration_ms": 209_269,
    }]
    stats = mirror_pair(
        target, source_tracks, {"name": "Aurora"}, {"id": "new-apple-aurora"},
        {"isrc": {}, "search": {}, "dirty": False}, songs,
        execute=True, max_removals=200, max_adds=200,
    )

    assert target.added == ["apple-drowning"]
    assert stats["added"] == 1
    songs.close()


def test_one_way_uncertain_hold_names_existing_and_unresolved_tracks(tmp_path):
    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "uncertain-hold.db"))

    class Target:
        name, tag, source = "YouTube Music", "yt", "ytmusic"

        @staticmethod
        def playlist_tracks(playlist):
            return [{
                "id": "youtube-silence",
                "name": "Sound of Silence Original",
                "artist": "Disturbed",
                "artists": ["Disturbed"],
                "duration_ms": 200_000,
            }]

        @staticmethod
        def track_id(track):
            return track["id"]

        @staticmethod
        def expected_ids(tracks, links, cache):
            return {}

        @staticmethod
        def prefetch(tracks, cache):
            pass

        @staticmethod
        def resolve(track, cache):
            return None, None

        @staticmethod
        def remove(playlist, track):
            raise AssertionError("an unresolved equivalent must remain protected")

    stats = mirror_pair(
        Target(),
        [{
            "id": "spotify-silence",
            "name": "The Sound of Silence",
            "artist": "Disturbed",
            "artists": ["Disturbed"],
            "duration_ms": 200_000,
        }],
        {"name": "Drive"},
        {"id": "youtube-drive"},
        {"isrc": {}, "search": {}, "dirty": False},
        songs,
        execute=True,
        max_removals=200,
        max_adds=200,
    )

    assert stats["held"] == 1
    assert stats["uncertain_matches"] == 1
    assert stats["change_diagnostics"] == [{
        "category": "uncertain_match",
        "playlist": "Drive",
        "provider": "YouTube Music",
        "count": 1,
        "evidence": (
            'kept "Sound of Silence Original" — Disturbed; unresolved source track '
            '"The Sound of Silence" — Disturbed'
        ),
    }]
    songs.close()


def test_held_removals_name_the_track_playlist_service_and_reason():
    from songmirror.engine.targets.base import held_removals

    tracks = [{"name": "Guzarish", "artist": "Sonu Nigam"}]
    over_cap = held_removals("YouTube Music", "Aurora", tracks, 25)
    assert over_cap == [{"target": "YouTube Music", "playlist": "Aurora", "track": "Guzarish",
                         "artist": "Sonu Nigam",
                         "reason": "the batch was larger than this sync's cap of 25"}]
    # A cap of zero is a different situation with a different fix, so it reads differently.
    assert "mirroring is off" in held_removals("Apple Music", "Sleep", tracks, 0)[0]["reason"]


def test_summary_detail_is_bounded_but_counts_are_not():
    dest = []
    runner._collect_held(dest, [{"track": str(i)} for i in range(runner.HELD_REMOVAL_DETAIL + 20)])
    runner._collect_held(dest, [{"track": "overflow"}])
    assert len(dest) == runner.HELD_REMOVAL_DETAIL
    # The count travels separately, so truncating the listing never understates the total.
    assert runner._summary_entry("N-way", {"removals_skipped": 999, "held_removals": dest})["removals_skipped"] == 999


def test_summary_entry_carries_detail_and_defaults_it_empty():
    assert runner._summary_entry("N-way", {})["held_removals"] == []
    assert runner._summary_entry("N-way", {})["change_diagnostics"] == []
    assert runner._summary_entry("N-way", {})["uncertain_matches"] == 0
    entry = runner._summary_entry("N-way", {"held_removals": [{"track": "x"}]})
    assert entry["held_removals"] == [{"track": "x"}]


def test_cookie_only_spotify_source_does_not_initialize_oauth(monkeypatch):
    from songmirror.engine import spotify_cookie

    monkeypatch.setenv("SPOTIFY_WRITE_BACKEND", "cookie")
    monkeypatch.setattr(spotify_cookie, "configured", lambda: True)
    monkeypatch.setattr(
        runner.spotify,
        "client",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("developer OAuth was initialized")),
    )
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: type("CookieSource", (), {
        "source": "spotify", "name": "Spotify", "list_playlists": lambda self: {},
    })())
    monkeypatch.setattr(runner, "build_targets", lambda opts, sp=None: [])

    summary = runner.run_pass(_opts(sync_source="spotify", providers="spotify"))
    assert summary["ok"] is True


class _Peer:
    """Minimal N-way peer: every playlist exists, is editable, and needs no create."""

    def __init__(self, source):
        self.source, self.name, self.tag = source, source.title(), source
        self.cache_file = ""

    def list_playlists(self):
        return {"aurora": {"id": f"{self.source}-aurora"}}

    def is_editable(self, pl):
        return True


class _RecreatedPeer(_Peer):
    """N-way peer whose membership reflects writes to a newly created playlist."""

    def __init__(self, source, isrcs, *, missing=False):
        super().__init__(source)
        self._isrcs = list(isrcs)
        self._missing = missing
        self.added = []

    def list_playlists(self):
        if self._missing:
            return {}
        return {"aurora": {"id": f"{self.source}-aurora", "name": "Aurora"}}

    def create(self, playlist):
        self._missing = False
        return {"id": f"{self.source}-replacement", "name": playlist["name"]}

    def playlist_tracks(self, playlist):
        return [
            {
                "id": f"{self.source}-{isrc}",
                "name": f"Song {isrc}",
                "artists": ["Artist"],
                "artist": "Artist",
                "duration_ms": 180_000,
                "isrc": isrc,
                "added_at": "2026-01-01",
            }
            for isrc in self._isrcs
        ]

    def track_id(self, track):
        return track["id"]

    def prefetch(self, tracks, cache):
        pass

    def native_isrc_map(self, cache):
        return {}

    def resolve(self, track, cache):
        return f"{self.source}-{track['isrc']}", "isrc"

    def add(self, playlist, ids):
        for track_id in ids:
            isrc = track_id.removeprefix(f"{self.source}-")
            self.added.append(isrc)
            if isrc not in self._isrcs:
                self._isrcs.append(isrc)

    def remove(self, playlist, track):
        self._isrcs.remove(track["isrc"])


@pytest.mark.parametrize("tidal_playlist_id", ["tidal-paired", None], ids=["existing", "create-by-name"])
def test_nway_syncs_changes_in_both_directions_for_an_explicit_pairing(monkeypatch, tmp_path, tidal_playlist_id):
    from songmirror.services.account_profiles import AccountProfileStore
    from songmirror.services.playlists import LinkStore, PlaylistLink
    from songmirror.services.settings import SettingsStore

    class PairedPeer(_RecreatedPeer):
        playlist_id = staticmethod(lambda playlist: playlist["id"])
        playlist_name = staticmethod(lambda playlist: playlist["name"])
        playlist_description = staticmethod(lambda playlist: "")

        def __init__(self, source, provider, name):
            super().__init__(source, ["A", "B"])
            self.provider = provider
            self.name = provider.title()
            self.playlist = {"id": f"{provider}-paired", "name": name}
            self.available = True
            self.extra_playlists = []

        def list_playlists(self):
            playlists = {"road trip": {"id": "same-name-decoy", "name": "Road Trip"}}
            if self.available:
                playlists[self.playlist["name"].casefold()] = self.playlist
            return playlists

        def browse_playlists(self):
            return [*self.list_playlists().values(), *self.extra_playlists]

        def playlist_tracks(self, playlist):
            assert playlist == self.playlist
            return super().playlist_tracks(playlist)

        def create(self, playlist):
            assert self.provider == "tidal" and tidal_playlist_id is None and not self.available
            assert playlist["name"] == self.playlist["name"] == "Driving"
            self.available = True
            return self.playlist

    profiles = AccountProfileStore(SettingsStore(dir=tmp_path))
    spotify = PairedPeer(profiles.default_id("spotify"), "spotify", "Road Trip")
    tidal = PairedPeer(profiles.default_id("tidal"), "tidal", "Driving Music" if tidal_playlist_id else "Driving")
    if tidal_playlist_id is None:
        tidal.available = False
        tidal._isrcs.clear()
    store = LinkStore(dir=tmp_path)
    link = store.upsert(PlaylistLink(
        name="Driving", direction="nway", source=None,
        members={"spotify": "spotify-paired", "tidal": tidal_playlist_id},
    ))
    monkeypatch.setattr(runner, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: spotify)
    monkeypatch.setattr(runner, "build_peers", lambda *args, **kwargs: [spotify, tidal])
    opts = _opts(
        sync_mode="nway", sync_source="spotify", providers="spotify,tidal",
        playlists="Road Trip", song_cache_file=str(tmp_path / "songs.db"),
    )
    opts.account_profiles = profiles

    assert runner.run_pass(opts)["per_target"][0]["added"] == 0
    assert tidal.available is bool(tidal_playlist_id)
    opts.execute = True
    if tidal_playlist_id is None:
        tidal.extra_playlists = [{"id": f"decoy-{i}", "name": "Driving"} for i in range(2)]
        entry = runner.run_pass(opts)["per_target"][0]
        assert entry["failed"] == 1 and "multiple Tidal playlists" in entry["failures"][0]["error"]
        assert not tidal.available
        tidal.extra_playlists.clear()
    assert runner.run_pass(opts)["per_target"][0]["added"] == (0 if tidal_playlist_id else 2)
    if tidal_playlist_id is None:
        assert tidal.added == ["A", "B"]
        tidal.added.clear()
        assert LinkStore(dir=tmp_path, profiles=profiles).list()[0].members[tidal.source] == "tidal-paired"
        tidal.playlist["name"] = "Renamed after creation"
    tidal._isrcs.append("C")
    assert runner.run_pass(opts)["per_target"][0]["added"] == 1
    assert spotify.added == ["C"]
    spotify._isrcs.append("D")
    assert runner.run_pass(opts)["per_target"][0]["added"] == 1
    assert tidal.added == ["D"]
    assert runner.run_pass(opts)["per_target"][0]["added"] == 0

    tidal._isrcs.remove("C")
    assert runner.run_pass(opts)["per_target"][0]["removed"] == 0
    assert "C" in spotify._isrcs
    assert runner.run_pass(opts)["per_target"][0]["removed"] == 1
    assert "C" not in spotify._isrcs

    if tidal_playlist_id:
        tidal.available = False
        entry = runner.run_pass(opts)["per_target"][0]
        assert entry["failed"] == 1
        assert entry["failures"] == [{"playlist": "Driving", "error": "paired Tidal playlist was not found"}]
        assert spotify.added == ["C"]
        assert tidal.added == ["D"]

    songs = archive.connect(opts.song_cache_file)
    try:
        link_key = f"pairing:{link.id}:{spotify.source},{tidal.source}"
        for source in (spotify.source, tidal.source):
            assert archive.get_playlist_state(songs, link_key, source) == {"i:A", "i:B", "i:D"}
            assert not archive.has_playlist_state(songs, "road trip", source)
    finally:
        songs.close()


@pytest.mark.parametrize(
    ("left_provider", "right_provider", "with_spotify", "filter_name"),
    [
        ("tidal", "apple", True, "Paired mix"),
        ("qobuz", "ytmusic", True, "Right library"),
        ("deezer", "amazon", False, "Left library"),
    ],
)
def test_nway_pairs_exact_ids_even_when_order_account_has_no_selected_playlist(
    monkeypatch, tmp_path, left_provider, right_provider, with_spotify, filter_name,
):
    from songmirror.services.playlists import LinkStore, PlaylistLink

    class Peer(_RecreatedPeer):
        def __init__(self, source, title, isrcs):
            super().__init__(source, isrcs)
            self.playlist = {"id": f"{source}-paired", "name": title}
            self.decoy = {"id": f"{source}-decoy", "name": title}

        def browse_playlists(self):
            return [self.decoy, self.playlist]

        def list_playlists(self):
            return {self.decoy["name"].casefold(): self.decoy}

        def playlist_id(self, playlist):
            return playlist["id"]

        def playlist_name(self, playlist):
            return playlist["name"]

        def playlist_description(self, playlist):
            return ""

        def playlist_tracks(self, playlist):
            assert playlist is self.playlist
            return super().playlist_tracks(playlist)

        def create(self, playlist):
            pytest.fail("a saved playlist ID must not cause implicit creation")

    left = Peer(left_provider, "Left library", ["A", "B"])
    right = Peer(right_provider, "Right library", ["A", "C"])
    peers = [left, right]
    if with_spotify:
        peers.insert(0, Peer("spotify", "Unselected library", ["X"]))
    store = LinkStore(dir=tmp_path)
    link = store.upsert(PlaylistLink(
        name="Paired mix", direction="nway", source=None,
        members={peer.source: peer.playlist["id"] for peer in (left, right)},
    ))
    monkeypatch.setattr(runner, "_playlist_link_store", lambda opts: store)
    monkeypatch.setattr(runner, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner.spotify, "client", lambda **kwargs: object())
    monkeypatch.setattr(runner, "build_one", lambda provider, *args, **kwargs:
                        next(peer for peer in peers if peer.source == provider))
    monkeypatch.setattr(runner, "build_peers", lambda *args, **kwargs: peers.copy())
    opts = _opts(
        sync_mode="nway", sync_source=left_provider, execute=True,
        providers=",".join(peer.source for peer in peers), playlists=filter_name,
        song_cache_file=str(tmp_path / "songs.db"),
    )
    entry = runner.run_pass(opts)["per_target"][0]

    assert entry["failed"] == 0
    assert left.added == ["C"] and right.added == ["B"]
    if with_spotify:
        assert peers[0].added == []

    link.enabled = False
    store.upsert(link)
    left._isrcs.append("D")
    entry = runner.run_pass(opts)["per_target"][0]
    assert entry["added"] == entry["failed"] == 0
    assert right.added == ["B"]

    link.enabled = True
    store.upsert(link)
    store.upsert(PlaylistLink(
        name="Conflicting pair", direction="nway", source=None, members=link.members.copy(),
    ))
    entry = runner.run_pass(opts)["per_target"][0]
    assert entry["added"] == 0 and entry["failed"] >= 1
    assert "multiple enabled bidirectional pairings" in entry["failures"][0]["error"]
    assert right.added == ["B"]


class _OneWayPairingPeer:
    cache_file = None

    def __init__(self, source, playlists):
        self.source = self.tag = source
        self.name = source.title()
        self.playlists = playlists
        self.created = []

    def browse_playlists(self):
        return list(self.playlists)

    def list_playlists(self):
        directory = {}
        for playlist in self.playlists:
            directory.setdefault(playlist["name"].strip().casefold(), playlist)
        return directory

    def playlist_id(self, playlist):
        return playlist["id"]

    def playlist_name(self, playlist):
        return playlist["name"]

    def playlist_description(self, playlist):
        return ""

    def playlist_tracks(self, playlist):
        return []

    def track_id(self, track):
        return track["id"]

    def playlist_count(self, playlist):
        return None

    def is_editable(self, playlist):
        return True

    def create(self, playlist):
        made = {"id": f"{self.source}-created-{len(self.created)}", "name": playlist["name"]}
        self.created.append(made)
        self.playlists.append(made)
        return made


def _run_one_way_pairing(monkeypatch, tmp_path, source_playlists, target_playlists, *,
                         playlists="", providers="tidal,apple"):
    from songmirror.services.playlists import LinkStore, PlaylistLink

    source = _OneWayPairingPeer("tidal", source_playlists)
    target = _OneWayPairingPeer("apple", target_playlists)
    store = LinkStore(dir=tmp_path)
    store.upsert(PlaylistLink(
        name="Road Trip", direction="oneway", source="tidal",
        members={"tidal": "tidal-paired", "apple": "apple-paired"},
    ))
    mirrored = []

    def record(target, source_tracks, source_playlist, target_playlist, *args, **kwargs):
        mirrored.append((source_playlist["id"], target_playlist["id"]))
        return {"clean": True, "target_count": 0}

    monkeypatch.setattr(runner, "_playlist_link_store", lambda opts=None: store)
    monkeypatch.setattr(runner, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: source)
    monkeypatch.setattr(runner, "build_targets", lambda *args, **kwargs: [target])
    monkeypatch.setattr(runner, "load_target_cache", lambda target: {})
    monkeypatch.setattr(runner, "save_cache", lambda path, cache: None)
    monkeypatch.setattr(runner, "mirror_pair", record)
    opts = _opts(sync_mode="oneway", sync_source="tidal", providers=providers, playlists=playlists,
                 execute=True, song_cache_file=str(tmp_path / "songs.db"))
    runner.run_pass(opts)
    return mirrored, target


def test_one_way_pairing_selects_its_source_playlist_over_a_same_name_playlist(monkeypatch, tmp_path):
    mirrored, target = _run_one_way_pairing(
        monkeypatch, tmp_path,
        [{"id": "tidal-decoy", "name": "Road Trip"}, {"id": "tidal-paired", "name": "Road Trip"}],
        [{"id": "apple-paired", "name": "Roadtrip (Apple)"}],
    )

    assert mirrored == [("tidal-paired", "apple-paired")]
    assert target.created == []


@pytest.mark.parametrize("job_filter", ["Road Trip", "Roadtrip 2"], ids=["pairing-name", "current-name"])
def test_one_way_pairing_survives_a_renamed_source_in_a_filtered_job(monkeypatch, tmp_path, job_filter):
    mirrored, target = _run_one_way_pairing(
        monkeypatch, tmp_path,
        [{"id": "tidal-paired", "name": "Roadtrip 2"}, {"id": "tidal-other", "name": "Drive"}],
        [{"id": "apple-paired", "name": "Road Trip"}],
        playlists=job_filter,
    )

    assert mirrored == [("tidal-paired", "apple-paired")]
    assert target.created == []


def test_one_way_pairings_apply_only_to_their_own_destination(monkeypatch, tmp_path):
    from songmirror.services.playlists import LinkStore, PlaylistLink

    source = _OneWayPairingPeer("tidal", [
        {"id": "tidal-1", "name": "Road Trip"}, {"id": "tidal-2", "name": "Road Trip"},
    ])
    apple = _OneWayPairingPeer("apple", [{"id": "apple-1", "name": "One"}, {"id": "apple-2", "name": "Two"}])
    deezer = _OneWayPairingPeer("deezer", [{"id": "deezer-1", "name": "Road Trip"}])
    store = LinkStore(dir=tmp_path)
    for index in ("1", "2"):
        store.upsert(PlaylistLink(
            name=f"Pair {index}", direction="oneway", source="tidal",
            members={"tidal": f"tidal-{index}", "apple": f"apple-{index}"},
        ))
    mirrored = []

    def record(target, source_tracks, source_playlist, target_playlist, *args, **kwargs):
        mirrored.append((target.source, source_playlist["id"], target_playlist["id"]))
        return {"clean": True, "target_count": 0}

    monkeypatch.setattr(runner, "_playlist_link_store", lambda opts=None: store)
    monkeypatch.setattr(runner, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: source)
    monkeypatch.setattr(runner, "build_targets", lambda *args, **kwargs: [apple, deezer])
    monkeypatch.setattr(runner, "load_target_cache", lambda target: {})
    monkeypatch.setattr(runner, "save_cache", lambda path, cache: None)
    monkeypatch.setattr(runner, "mirror_pair", record)
    post_sync = []
    monkeypatch.setattr(runner, "_post_sync", lambda opts, sp, selected, **kwargs: post_sync.append(
        [playlist["id"] for playlist in selected]))
    runner.run_pass(_opts(sync_mode="oneway", sync_source="tidal", providers="tidal,apple,deezer",
                          execute=True, song_cache_file=str(tmp_path / "songs.db")))

    assert sorted(mirrored) == [
        ("apple", "tidal-1", "apple-1"), ("apple", "tidal-2", "apple-2"), ("deezer", "tidal-1", "deezer-1"),
    ]
    assert apple.created == deezer.created == []
    assert post_sync == [["tidal-1"]]


def test_one_way_job_ignores_pairings_for_destinations_it_does_not_sync(monkeypatch, tmp_path):
    mirrored, target = _run_one_way_pairing(
        monkeypatch, tmp_path,
        [{"id": "tidal-paired", "name": "Roadtrip 2"}],
        [{"id": "apple-paired", "name": "Road Trip"}],
        playlists="Road Trip", providers="tidal,deezer",
    )

    assert mirrored == []
    assert target.created == []


def test_nway_uses_a_playlist_capable_order_account_for_mixed_jobs():
    opts = _opts(sync_mode="nway", sync_source="lastfm", providers="lastfm,tidal", liked_tracks=True)
    assert runner.nway_order_candidates(opts) == ("tidal",)
    opts.sync_playlists = False
    assert runner.nway_order_candidates(opts) == ("lastfm", "tidal")


def test_authoritative_group_forwards_only_its_authority_sources(monkeypatch):
    peers = [_Peer("spotify"), _Peer("apple"), _Peer("ytmusic")]
    seen = []
    monkeypatch.setattr(runner, "build_peers", lambda opts, sp, songs=None: peers)
    monkeypatch.setattr(runner, "load_cache", lambda path: {})
    monkeypatch.setattr(runner, "save_cache", lambda path, cache: None)

    def capture(*args, **kwargs):
        seen.append((args[0][0].source, kwargs["authority_sources"]))
        return {}

    monkeypatch.setattr(runner, "reconcile", capture)

    entry = runner._run_authoritative_group(
        _opts(
            sync_mode="group", sync_source="spotify",
            authorities="spotify,apple", providers="spotify,apple,ytmusic",
        ),
        object(), [{"name": "Aurora"}], _FakeSongs(),
    )[0]

    assert seen == [("spotify", {"spotify", "apple"})]
    assert entry["name"] == "Authoritative group"


@pytest.mark.parametrize("favorites_source", ["spotify", "tidal"])
def test_nway_liked_tracks_pair_by_logical_key_and_destination_routes(monkeypatch, favorites_source):
    class Peer(_Peer):
        def __init__(self, source, playlists=None):
            super().__init__(source)
            self._playlists = playlists or {}

        def list_playlists(self):
            return self._playlists

        def favorite_tracks_resource(self):
            return {
                "id": "liked-tracks", "name": f"{self.name} favorites",
                "_kind": "liked_tracks",
            }

        @staticmethod
        def resource_is_editable(_resource):
            return True

    peers = [
        Peer("spotify", {"tidal favorites": {"id": "spotify-favorites", "name": "TIDAL Favorites"}}),
        Peer("tidal"),
        Peer("apple", {
            "spotify liked songs": {"id": "apple-liked-playlist", "name": "Spotify Liked Songs"},
        }),
    ]
    calls = []
    monkeypatch.setattr(runner, "build_peers", lambda opts, sp, songs=None: peers)
    monkeypatch.setattr(runner, "load_cache", lambda path: {})
    monkeypatch.setattr(runner, "save_cache", lambda path, cache: None)

    def capture(active, name, resources, caches, songs, **kwargs):
        calls.append({
            "active": [peer.source for peer in active],
            "name": name,
            "kinds": {
                source: resource.get("_kind", "playlist")
                for source, resource in resources.items()
            },
            "link_key": kwargs.get("link_key"),
        })
        return {}

    monkeypatch.setattr(runner, "reconcile", capture)

    other_source = "tidal" if favorites_source == "spotify" else "spotify"
    other_route = {"kind": "native"} if favorites_source == "spotify" else {
        "kind": "playlist", "name": "TIDAL Favorites",
    }
    runner._run_nway(
        _opts(
            sync_mode="nway",
            sync_source=favorites_source,
            providers="spotify,tidal,apple",
            liked_tracks=True,
            liked_routes={
                other_source: other_route,
                "apple": {"kind": "playlist", "name": "Spotify Liked Songs"},
            },
        ),
        object(),
        [],
        _FakeSongs(),
    )

    assert calls == [{
        "active": [favorites_source, other_source, "apple"],
        "name": f"{favorites_source.title()} favorites",
        "kinds": {favorites_source: "liked_tracks", other_source: "liked_tracks" if other_route["kind"] == "native" else "playlist", "apple": "playlist"},
        "link_key": "collection:liked-tracks",
    }]


def test_authoritative_group_preserves_a_skipped_mirror_read_failure(monkeypatch):
    peers = [_Peer("spotify"), _Peer("apple"), _Peer("tidal")]
    monkeypatch.setattr(runner, "build_peers", lambda opts, sp, songs=None: peers)
    monkeypatch.setattr(runner, "load_cache", lambda path: {})
    monkeypatch.setattr(runner, "save_cache", lambda path, cache: None)
    failure = {
        "playlist": "Aurora",
        "error": "TIDAL mirror read failed: incomplete relationship 305553517",
    }
    monkeypatch.setattr(
        runner,
        "reconcile",
        lambda *args, **kwargs: {"failed": 1, "failures": [failure]},
    )

    entry = runner._run_authoritative_group(
        _opts(
            sync_mode="group", sync_source="spotify",
            authorities="spotify,apple", providers="spotify,apple,tidal",
        ),
        object(), [{"name": "Aurora"}], _FakeSongs(),
    )[0]

    assert entry["failed"] == 1
    assert entry["failures"] == [failure]


@pytest.mark.parametrize("step", ["list_playlists", "playlist_tracks", "add"])
def test_authoritative_group_keeps_other_destinations_running_during_mirror_verification(
    monkeypatch, tmp_path, step,
):
    from songmirror.engine.targets.base import TargetAuthError

    spotify = _RecreatedPeer("spotify", ["A", "B"])
    apple = _RecreatedPeer("apple", ["A"])
    soundcloud = _RecreatedPeer("soundcloud", ["A"])
    soundcloud.name = "SoundCloud"
    tidal = _RecreatedPeer("tidal", ["A"])
    monkeypatch.setattr(runner, "build_peers", lambda *args, **kwargs: [spotify, apple, soundcloud, tidal])
    monkeypatch.setattr(runner, "load_cache", lambda path: {})
    monkeypatch.setattr(runner, "save_cache", lambda path, cache: None)

    def require_verification(*_args):
        raise TargetAuthError("SoundCloud requested browser verification.")

    monkeypatch.setattr(soundcloud, step, require_verification)
    with archive.connect(str(tmp_path / "mirror-verification.db")) as songs:
        key = "group:apple,spotify:aurora"
        archive.set_playlist_state(songs, key, "soundcloud", {"i:A"})
        entry = runner._run_authoritative_group(
            _opts(
                execute=True, sync_mode="group", sync_source="spotify",
                authorities="spotify,apple", providers="spotify,apple,soundcloud,tidal",
            ),
            object(), [{"name": "Aurora"}], songs,
        )[0]
        assert archive.get_playlist_state(songs, key, "soundcloud") == {"i:A"}

    assert entry["failed"] == 1
    assert "SoundCloud requested browser verification." in entry["failures"][0]["error"]
    assert tidal.added == ["B"]
    assert soundcloud.added == []


def test_authoritative_group_reports_a_disconnected_authority(monkeypatch):
    monkeypatch.setattr(
        runner, "build_peers", lambda opts, sp, songs=None: [_Peer("spotify")],
    )

    entry = runner._run_authoritative_group(
        _opts(
            sync_mode="group", sync_source="spotify",
            authorities="spotify,apple", providers="spotify,apple",
        ),
        object(), [], _FakeSongs(),
    )[0]

    assert entry["failed"] == 1
    assert entry["failures"] == [{
        "playlist": "Configuration",
        "error": "authoritative providers are not connected: apple",
    }]


def test_nway_created_replacement_discards_the_deleted_playlists_baseline(monkeypatch, tmp_path):
    songs = archive.connect(str(tmp_path / "songs.db"))
    for source in ("spotify", "apple"):
        archive.set_playlist_state(songs, "aurora", source, {"i:A", "i:B"})

    spotify = _RecreatedPeer("spotify", ["A", "B"])
    apple = _RecreatedPeer("apple", [], missing=True)
    monkeypatch.setattr(runner, "build_peers", lambda opts, sp, songs=None: [spotify, apple])
    monkeypatch.setattr(runner, "load_cache", lambda path: {"isrc": {}, "search": {}, "dirty": False})
    monkeypatch.setattr(runner, "save_cache", lambda path, cache: None)

    runner._run_nway(
        _opts(sync_mode="nway", execute=True),
        object(),
        [{"id": "spotify-aurora", "name": "Aurora"}],
        songs,
    )

    assert apple.added == ["A", "B"]
    # Additions enter the baseline on the next read, after the provider proves
    # they landed; this pass still marks the replacement as initialized-empty.
    assert archive.has_playlist_state(songs, "aurora", "apple")
    assert archive.get_playlist_state(songs, "aurora", "apple") == set()
    songs.close()


def test_nway_counts_and_names_a_playlist_it_could_not_sync(monkeypatch):
    # A reconcile that raises is caught so the remaining playlists still run, which
    # leaves the pass ok=True. The count and the reason are what stop that from
    # reading as a clean pass in the dashboard.
    monkeypatch.setattr(runner, "build_peers", lambda opts, sp, songs=None: [_Peer("spotify"), _Peer("apple")])
    monkeypatch.setattr(runner, "load_cache", lambda f: {})
    monkeypatch.setattr(runner, "save_cache", lambda f, c: None)

    def boom(*a, **kw):
        raise RuntimeError("403 Client Error: Forbidden for url: .../v1/tracks?ids=7HFA")

    monkeypatch.setattr(runner, "reconcile", boom)
    entry = runner._run_nway(_opts(sync_mode="nway", execute=True), object(),
                             [{"name": "Aurora"}], _FakeSongs())[0]

    assert entry["failed"] == 1
    assert entry["failures"] == [{"playlist": "Aurora",
                                  "error": "403 Client Error: Forbidden for url: .../v1/tracks?ids=7HFA"}]
    assert entry["added"] == 0 and entry["removed"] == 0


def test_spotify_target_partial_directory_never_reaches_create(monkeypatch, tmp_path):
    """A partial library_directory() read must abort before create() is ever
    reached, so it can't be mistaken for "this playlist doesn't exist"."""
    from songmirror.engine.targets.base import TargetDirectoryIncompleteError
    from songmirror.engine.targets.spotify_target import SpotifyTarget
    from songmirror.engine.spotify_cookie import LibraryDirectory

    monkeypatch.setenv("SPOTIFY_WRITE_BACKEND", "cookie")

    def boom_create(*a, **k):
        raise AssertionError("a partial directory must never reach target.create()")

    target = SpotifyTarget(None, str(tmp_path / "c.json"), sync_peer=True)
    monkeypatch.setattr(target, "create", boom_create)
    monkeypatch.setattr(
        "songmirror.engine.spotify_cookie.library_directory",
        lambda: LibraryDirectory(
            [{"id": "p1", "name": "Mix", "_owned": True, "_editable": True}], True,
        ),
    )

    songs = archive.connect(str(tmp_path / "songs.db"))
    try:
        with pytest.raises(TargetDirectoryIncompleteError, match="incomplete"):
            runner.run_target(
                target,
                [{"id": "sp1", "name": "Mix"}],  # same name as the one real row we do have
                lambda pl: [],
                songs,
                _opts(execute=True),
                links=[],
                source=_FakeSource(),
            )
    finally:
        songs.close()


def test_failure_detail_is_bounded_but_the_count_is_not():
    counts, dest = {"failed": 0}, []
    for i in range(runner.FAILURE_DETAIL + 5):
        runner._collect_failure(counts, dest, f"p{i}", RuntimeError("nope"))
    assert counts["failed"] == runner.FAILURE_DETAIL + 5   # total is never truncated
    assert len(dest) == runner.FAILURE_DETAIL


def _apple_playlist_with_failing_delete():
    """A real Apple adapter whose I/O models the library-song semantics.

    Copies of one song share a library relationship id, so Apple's DELETE takes
    every copy. Here that DELETE keeps failing, as Apple's tracks-DELETE does
    with HTTP 500 and dropped connections. Apple accepts the recovered track,
    but its release is delisted: the entry reads back without playParams and
    with the full credit line, so it has no catalog id to match.
    """
    from songmirror.engine.targets.apple import AppleMusicTarget, _normalized_playlist_track
    from songmirror.engine.targets.base import TargetTransientError

    def entry(catalog_id):
        return {"id": f"i.{catalog_id}", "type": "library-songs", "attributes": {
            "name": catalog_id.title(), "artistName": "Artist", "durationInMillis": 1,
            "playParams": {"id": f"i.{catalog_id}", "catalogId": catalog_id, "isLibrary": True},
        }}

    delisted = {"id": "i.recovered", "type": "library-songs", "attributes": {
        "name": "Recovered", "artistName": "Artist, Second & Third", "durationInMillis": 199661,
    }}
    target = AppleMusicTarget.__new__(AppleMusicTarget)
    rows = [entry(name) for name in ("oldest", "newer", "newest")]
    calls = {"adds": [], "deletes": 0}

    def add(_playlist, ids):
        calls["adds"].append(list(ids))
        rows.extend(
            delisted if target_id in ("recovered", "i.recovered") else entry(target_id)
            for target_id in ids
        )

    def remove(_playlist, _track):
        calls["deletes"] += 1
        raise TargetTransientError("Apple Music kept returning HTTP 500 for DELETE")

    # Only Apple's I/O is modelled. The resolver and the link check are the
    # real ones, because they decide whether the entry is recognised.
    target.playlist_tracks = lambda _playlist: [_normalized_playlist_track(row) for row in rows]
    target.prefetch = lambda _tracks, _cache: None
    target._search = lambda name, _artists, _duration, _cache: name.casefold()
    target.add = add
    target.remove = remove
    return target, rows, calls


@pytest.mark.parametrize("max_removals", [0, 25])
@pytest.mark.parametrize("isrc_cached", [False, True])
def test_apple_delisted_recovery_neither_strands_nor_repeats(tmp_path, isrc_cached, max_removals):
    """A recovered track whose Apple release is delisted is added exactly once.

    Its entry has no catalog id, so it used to read as missing on every pass.
    Each pass then staged a replay of every newer song, failed to retire the
    old entries, and left one more copy of each of them and of the track.
    A source with ISRCs (Spotify) reaches the link check with a cached catalog
    candidate; a source without them (YouTube Music) reaches it with none.
    """
    from collections import Counter

    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "apple-delisted-recovery.db"))
    target, rows, calls = _apple_playlist_with_failing_delete()
    source_tracks = [
        {"id": name, "name": name.title(), "artists": ["Artist"],
         "duration_ms": 1, "added_at": f"202{index}-01-01T00:00:00Z"}
        for index, name in enumerate(("oldest", "recovered", "newer", "newest"))
    ]
    cache = {"isrc": {}, "search": {}, "dirty": False}
    if isrc_cached:
        source_tracks[1].update(isrc="USAAA0000001", duration_ms=199661)
        cache["isrc"]["USAAA0000001"] = [{
            "id": "recovered", "name": "Recovered", "artist": "Artist", "artists": ["Artist"],
            "duration_ms": 199661, "isrc": "USAAA0000001",
        }]
    else:
        source_tracks[1]["duration_ms"] = None

    for _ in range(3):
        mirror_pair(
            target, source_tracks, {"name": "Chronology"}, {"id": "apple-playlist"},
            cache, songs, execute=True, max_removals=max_removals, max_adds=200,
        )

    copies = Counter(row["attributes"]["name"] for row in rows)
    assert copies == {"Oldest": 1, "Newer": 1, "Newest": 1, "Recovered": 1}
    assert calls["adds"] == [["recovered"]]         # appended once, never a staged suffix
    assert calls["deletes"] == 0
    songs.close()


@pytest.mark.parametrize("case", ["second_playlist", "row_deleted"])
def test_apple_library_id_is_never_added_or_linked(tmp_path, case):
    """A delisted entry is remembered by its library id, which only proves that
    entry is present. Where the entry is absent, the song is resolved to a
    catalog id; the library id is never sent to Apple or stored as a link."""
    from songmirror.engine.targets.apple import AppleMusicTarget, _normalized_playlist_track
    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "apple-library-id.db"))
    delisted = {"id": "i.recovered", "type": "library-songs", "attributes": {
        "name": "Recovered", "artistName": "Artist, Second & Third", "durationInMillis": 199661}}
    playlists = {"one": [], "two": []}
    adds = []

    def add(playlist, ids):
        adds.append((playlist["id"], list(ids)))
        playlists[playlist["id"]].extend(delisted for _ in ids)
        return list(ids)

    target = AppleMusicTarget.__new__(AppleMusicTarget)
    target.playlist_tracks = lambda playlist: [
        _normalized_playlist_track(row) for row in playlists[playlist["id"]]]
    target.prefetch = lambda _tracks, _cache: None
    target._search = lambda name, _artists, _duration, _cache: name.casefold()
    target.add = add
    source = [{"id": "recovered", "name": "Recovered", "artists": ["Artist"], "duration_ms": 199661,
               "isrc": "USAAA0000001", "added_at": "2020-01-01T00:00:00Z"}]
    cache = {"isrc": {"USAAA0000001": [{
        "id": "recovered", "name": "Recovered", "artist": "Artist", "artists": ["Artist"],
        "duration_ms": 199661, "isrc": "USAAA0000001",
    }]}, "search": {}, "dirty": False}

    def sync(playlist_id):
        mirror_pair(target, source, {"name": playlist_id}, {"id": playlist_id}, cache, songs,
                    execute=True, max_removals=0, max_adds=50)

    sync("one")
    sync("one")
    assert archive.get_links(songs, "apple", ["recovered"]) == {"recovered": "recovered"}
    if case == "row_deleted":
        playlists["one"].clear()
        sync("one")
    else:
        sync("two")

    added_ids = [target_id for _playlist, ids in adds for target_id in ids]
    assert added_ids == ["recovered", "recovered"]
    assert archive.get_links(songs, "apple", ["recovered"]) == {"recovered": "recovered"}
    songs.close()


def test_apple_manual_mapping_recognizes_delisted_row_until_remapped(tmp_path):
    from songmirror.engine.targets.base import mirror_pair

    songs = archive.connect(str(tmp_path / "apple-manual.db"))
    target, rows, _calls = _apple_playlist_with_failing_delete()
    rows.clear()
    source = {"id": "original", "name": "Recovered", "artists": ["Artist"],
              "duration_ms": 199661, "isrc": "USAAA0000001"}
    key = target.search_cache_key(source["name"], source["artists"])
    cache = {"isrc": {source["isrc"]: [{**source, "id": "123", "artist": "Artist"}]},
             "search": {key: "123"}, "manual": {key}, "dirty": False}
    adds = []

    def add(_playlist, ids):
        adds.extend(ids)
        for catalog_id in ids:
            attrs = {"name": "Recovered", "artistName": "Artist, Second & Third",
                     "durationInMillis": 199661}
            if catalog_id != "123":
                attrs["playParams"] = {"catalogId": catalog_id}
            rows.append({"id": f"i.{catalog_id}", "type": "library-songs", "attributes": attrs})
        return ids

    target.add = add
    for selected in ("123", "123", "123", "456", "456"):
        cache["search"][key] = selected
        mirror_pair(target, [source], {"name": "Manual"}, {"id": "playlist"}, cache, songs,
                    execute=True, max_removals=0, max_adds=50)

    assert adds == ["123", "456"]
    assert archive.get_links(songs, "apple", ["original"]) == {"original": "456"}
    songs.close()



# -- match_originals reaches every engine call site ---------------------------
def _capturing_pair(seen):
    def capture(*_args, **kwargs):
        seen.append(kwargs.get("match_originals", False))
        return {
            "clean": True, "added": 0, "removed": 0, "missing": 0,
            "held": 0, "deferred": 0, "removals_skipped": 0,
            "held_removals": [], "change_diagnostics": [], "target_count": 0,
        }
    return capture


@pytest.mark.parametrize("enabled", [False, True])
def test_oneway_playlists_forward_match_originals(monkeypatch, tmp_path, enabled):
    from songmirror.engine import archive
    from songmirror.services.playlists import PlaylistLink

    class FakeTarget:
        name, tag, source = "Apple Music", "apple", "apple"
        cache_file = str(tmp_path / "c.json")

        def list_playlists(self):
            return {"workout": {"id": "t99", "attributes": {"name": "Workout"}}}

        def playlist_id(self, pl):
            return pl.get("id")

        def playlist_count(self, pl):
            return None

        def is_editable(self, pl):
            return True

    seen = []
    monkeypatch.setattr(runner, "mirror_pair", _capturing_pair(seen))
    songs = archive.connect(str(tmp_path / "s.db"))
    link = PlaylistLink(name="Pair", members={"spotify": "sp1", "apple": "t99"}, id="LINK1",
                        direction="oneway", source="spotify", enabled=True)
    try:
        runner.run_target(FakeTarget(), [{"id": "sp1", "name": "Workout", "snapshot_id": "s"}],
                          lambda pl: [], songs, _opts(execute=True, match_originals=enabled),
                          links=[link], source=_FakeSource())
    finally:
        songs.close()

    assert seen == [enabled]


@pytest.mark.parametrize("enabled", [False, True])
def test_oneway_liked_tracks_forward_match_originals(monkeypatch, tmp_path, enabled):
    class Source:
        source, name = "spotify", "Spotify"

        @staticmethod
        def favorite_tracks_resource():
            return {"id": "liked-tracks", "name": "Liked Songs", "_kind": "liked_tracks"}

        @staticmethod
        def resource_tracks(_resource):
            return [{"id": "sp-one", "name": "One", "artist": "Artist", "artists": ["Artist"]}]

        @staticmethod
        def enrich_isrcs(tracks, **kwargs):
            pass

        @staticmethod
        def track_id(track):
            return track["id"]

    class Target:
        source = tag = "tidal"
        name = "Tidal"
        cache_file = str(tmp_path / "tidal.json")

        @staticmethod
        def list_playlists():
            return {}

        @staticmethod
        def favorite_tracks_resource():
            return {"id": "liked-tracks", "name": "Favorite Tracks", "_kind": "liked_tracks"}

        @staticmethod
        def resource_id(resource):
            return resource["id"]

        @staticmethod
        def resource_count(_resource):
            return 0

        @staticmethod
        def resource_is_editable(_resource):
            return True

    seen = []
    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner, "build_one", lambda *args, **kwargs: Source())
    monkeypatch.setattr(runner, "build_targets", lambda *args, **kwargs: [Target()])
    monkeypatch.setattr(runner, "mirror_pair", _capturing_pair(seen))
    monkeypatch.setattr(runner, "_load_links", lambda: [])
    monkeypatch.setattr(runner, "_post_sync", lambda *args, **kwargs: None)

    summary = runner.run_pass(_opts(
        sync_source="spotify", providers="spotify,tidal", sync_playlists=False,
        liked_tracks=True, liked_routes={"tidal": {"kind": "native"}},
        song_cache_file=str(tmp_path / "songs.db"), match_originals=enabled,
    ))

    assert summary["ok"] is True
    assert seen == [enabled]


@pytest.mark.parametrize("enabled", [False, True])
def test_authoritative_group_forwards_match_originals(monkeypatch, enabled):
    peers = [_Peer("spotify"), _Peer("apple"), _Peer("ytmusic")]
    seen = []
    monkeypatch.setattr(runner, "build_peers", lambda opts, sp, songs=None: peers)
    monkeypatch.setattr(runner, "load_cache", lambda path: {})
    monkeypatch.setattr(runner, "save_cache", lambda path, cache: None)

    def capture(*args, **kwargs):
        seen.append(kwargs.get("match_originals", False))
        return {}

    monkeypatch.setattr(runner, "reconcile", capture)
    runner._run_authoritative_group(
        _opts(sync_mode="group", sync_source="spotify", authorities="spotify,apple",
              providers="spotify,apple,ytmusic", match_originals=enabled),
        object(), [{"name": "Aurora"}], _FakeSongs(),
    )

    assert seen == [enabled]


def test_nway_warns_that_match_originals_is_ignored(monkeypatch, capsys):
    monkeypatch.setattr(runner.spotify, "client", lambda writable=False: object())
    monkeypatch.setattr(runner.spotify, "playlists_by_name", lambda sp: {})
    monkeypatch.setattr(runner.archive, "connect", lambda f: _FakeSongs())
    monkeypatch.setattr(runner, "_post_sync", lambda *a, **k: None)
    monkeypatch.setattr(runner, "_run_nway", lambda opts, sp, selected, songs, should_continue=None: [])

    runner.run_pass(_opts(sync_mode="nway", match_originals=True))

    assert "ignored for this N-way sync" in capsys.readouterr().out
