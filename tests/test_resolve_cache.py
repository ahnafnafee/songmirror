"""Resolve-cache provenance, the editable store, and its HTTP surface."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from songmirror.engine.runner import MATCHING_CACHE_VERSION, load_cache, save_cache
from songmirror.engine.targets.tidal import TidalTarget
from songmirror.services.resolve_cache import (
    ResolveCacheBusy, ResolveCacheError, ResolveCacheStore,
)
from songmirror.services.settings import SettingsStore
from songmirror.web import create_app


# -- provenance round-trip ---------------------------------------------------
def test_explicit_cli_paths_skip_default_cache_migration(monkeypatch):
    from songmirror.engine import config

    monkeypatch.setattr(config, "cache_file_path", lambda *_: pytest.fail("unexpected default lookup"))
    opts = config.parse_args(["--cache-file", "chosen.json", "--spotify-cache-file", "other.json"])
    assert (opts.cache_file, opts.spotify_cache_file) == ("chosen.json", "other.json")


def test_snapshot_write_creates_missing_parent(tmp_path):
    from songmirror.engine import runner

    path = tmp_path / "nested" / "data" / "snapshot.json"
    runner._save_json(path, {"playlist": {"snapshot": "revision"}})
    assert runner._load_json(path) == {"playlist": {"snapshot": "revision"}}


@pytest.mark.parametrize("layout", ["legacy", "both", "explicit-relative", "explicit-absolute", "no-data-dir"])
def test_existing_tidal_mapping_survives_cache_path_upgrade(tmp_path, monkeypatch, layout):
    app = tmp_path / "app"
    app.mkdir()
    monkeypatch.chdir(app)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("SONGMIRROR_DATA_DIR", str(data))
    monkeypatch.delenv("TIDAL_CACHE_FILE", raising=False)
    filename = "tidal_resolve_cache.json"
    legacy = app / filename
    key = "song|artist"

    def seed(path, target_id):
        payload = {"matching_version": MATCHING_CACHE_VERSION, "isrc": {},
                   "search": {key: target_id}, "manual": [key]}
        path.write_text(json.dumps(payload), encoding="utf-8")

    seed(legacy, "11")
    original = legacy.read_bytes()
    expected_file, expected_id = data / filename, "11"
    if layout == "both":
        seed(expected_file, "22")
        expected_id = "22"
    elif layout.startswith("explicit"):
        expected_file = app / "custom.json"
        seed(expected_file, "33")
        expected_id = "33"
        override = expected_file.name if layout == "explicit-relative" else str(expected_file)
        monkeypatch.setenv("TIDAL_CACHE_FILE", override)
    elif layout == "no-data-dir":
        monkeypatch.delenv("SONGMIRROR_DATA_DIR")
        expected_file = legacy

    assert Path(TidalTarget.resolve_cache_path()).resolve() == expected_file
    store = ResolveCacheStore(SettingsStore(dir=data))
    row, = store.entries("tidal", kind="manual")["entries"]
    assert row["target_id"] == expected_id
    store.set("tidal", key, "44")
    assert load_cache(TidalTarget.resolve_cache_path())["search"][key] == "44"
    if expected_file != legacy:
        assert legacy.read_bytes() == original


def test_legacy_automatic_matches_are_invalidated(tmp_path):
    path = tmp_path / "cache.json"
    path.write_text(json.dumps({"isrc": {}, "search": {"a|b": "1"}}), encoding="utf-8")
    cache = load_cache(str(path))
    assert cache["manual"] == set()
    assert cache["search"] == {}
    assert cache["dirty"] is True


def test_recording_match_upgrade_invalidates_previous_automatic_ids(tmp_path):
    path = tmp_path / "cache.json"
    path.write_text(json.dumps({
        "matching_version": 1,
        "isrc": {"ISRC": [{"id": "wrong-performer"}]},
        "search": {"song|artist": "old-automatic", "chosen|artist": "user-choice"},
        "manual": ["chosen|artist"],
    }), encoding="utf-8")
    cache = load_cache(path)
    assert cache["isrc"] == {}
    assert cache["search"] == {"chosen|artist": "user-choice"}
    assert cache["manual"] == {"chosen|artist"}
    save_cache(path, cache)
    assert json.loads(path.read_text("utf-8"))["matching_version"] > 1


def test_matching_cache_version_bump_discards_automatic_mappings(tmp_path):
    """Bumping MATCHING_CACHE_VERSION drops stale automatic search ids, keeps manuals."""
    path = tmp_path / "cache.json"
    previous = MATCHING_CACHE_VERSION - 1
    path.write_text(json.dumps({
        "matching_version": previous,
        "isrc": {"ISRC": [{"id": "stale-isrc"}]},
        "search": {
            "auto|artist": "old-automatic",
            "chosen|artist": "user-choice",
        },
        "manual": ["chosen|artist"],
    }), encoding="utf-8")
    cache = load_cache(path)
    assert cache["isrc"] == {}
    assert cache["search"] == {"chosen|artist": "user-choice"}
    assert cache["manual"] == {"chosen|artist"}
    assert cache["dirty"] is True
    save_cache(path, cache)
    written = json.loads(path.read_text("utf-8"))
    assert written["matching_version"] == MATCHING_CACHE_VERSION
    assert written["search"] == {"chosen|artist": "user-choice"}


def test_legacy_migration_preserves_manual_choices_and_refreshes_isrc_metadata(tmp_path):
    path = tmp_path / "cache.json"
    path.write_text(json.dumps({
        "isrc": {"ISRC": [{"id": "version-was-omitted"}]},
        "search": {"a|b": "automatic", "c|d": "chosen", "e|f": None},
        "manual": ["c|d"],
    }), encoding="utf-8")
    cache = load_cache(path)
    assert cache["isrc"] == {}
    assert cache["search"] == {"c|d": "chosen"}
    assert cache["manual"] == {"c|d"}
    save_cache(path, cache)
    reloaded = load_cache(path)
    assert reloaded["search"] == {"c|d": "chosen"}
    assert reloaded["dirty"] is False


def test_manual_keys_round_trip_through_save_and_load(tmp_path):
    path = str(tmp_path / "cache.json")
    cache = load_cache(path)
    cache["search"]["song|artist"] = "trk1"
    cache["manual"].add("song|artist")
    cache["dirty"] = True
    save_cache(path, cache)

    # Serialized as a sorted list so the file stays diffable, and still carries
    # the two keys every existing reader expects.
    written = json.loads(open(path, encoding="utf-8").read())
    assert written == {"matching_version": MATCHING_CACHE_VERSION, "isrc": {}, "search": {"song|artist": "trk1"}, "manual": ["song|artist"]}
    assert load_cache(path)["manual"] == {"song|artist"}


def test_a_clean_cache_is_not_rewritten(tmp_path):
    path = str(tmp_path / "cache.json")
    save_cache(path, load_cache(path))
    with pytest.raises(FileNotFoundError):
        open(path, encoding="utf-8")


def test_stale_worker_preserves_manual_resolution_and_unrelated_entries(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, {"lost|artist": None, "history|artist": "11"})
    worker = load_cache(path)
    store.set("deezer", "lost|artist", "123")
    other = load_cache(path)
    other["search"]["another|artist"] = "22"
    other["dirty"] = True
    save_cache(path, other)

    worker["search"]["new|artist"] = "33"
    worker["dirty"] = True
    save_cache(path, worker)

    written = load_cache(path)
    assert written["search"] == {
        "lost|artist": "123", "history|artist": "11",
        "another|artist": "22", "new|artist": "33",
    }
    assert written["manual"] == {"lost|artist"}


def test_stale_worker_does_not_resurrect_deleted_manual_mapping(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, {"chosen|artist": "123"}, manual=["chosen|artist"])
    worker = load_cache(path)
    store.delete("deezer", "chosen|artist")
    worker["search"]["new|artist"] = "456"
    worker["dirty"] = True
    save_cache(path, worker)
    written = load_cache(path)
    assert written["search"] == {"new|artist": "456"}
    assert written["manual"] == set()


def test_saving_a_partial_cache_preserves_existing_history(tmp_path, monkeypatch):
    _store_obj, path = _store(tmp_path, monkeypatch, {"chosen|artist": "123", "old|artist": "456"}, manual=["chosen|artist"])
    save_cache(path, {"search": {"new|artist": "789"}, "isrc": {}, "dirty": True})
    written = load_cache(path)
    assert written["search"] == {"chosen|artist": "123", "old|artist": "456", "new|artist": "789"}
    assert written["manual"] == {"chosen|artist"}


def test_stale_manual_value_does_not_overwrite_a_newer_choice(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, {"chosen|artist": "123"}, manual=["chosen|artist"])
    worker = load_cache(path)
    store.set("deezer", "chosen|artist", "456")
    worker["search"]["new|artist"] = "789"
    worker["dirty"] = True
    save_cache(path, worker)
    assert load_cache(path)["search"]["chosen|artist"] == "456"


@pytest.mark.parametrize("delete", [False, True])
def test_stale_manual_url_normalization_preserves_newer_edit(tmp_path, monkeypatch, delete):
    from songmirror.engine.targets.deezer import DeezerTarget

    key = "chosen|artist"
    store, path = _store(tmp_path, monkeypatch, {key: "https://www.deezer.com/track/123"}, manual=[key])
    worker = load_cache(path)
    worker["search"][key] = DeezerTarget.normalize_manual_track_id(worker["search"][key])
    worker["dirty"] = True
    if delete:
        store.delete("deezer", key)
    else:
        store.set("deezer", key, "456")
    save_cache(path, worker)
    assert load_cache(path)["search"] == ({} if delete else {key: "456"})


@pytest.mark.parametrize("chosen", ["123", "789"])
def test_explicit_manual_edit_wins_over_concurrent_match(tmp_path, monkeypatch, chosen):
    store, path = _store(tmp_path, monkeypatch, {"chosen|artist": "123"}, manual=["chosen|artist"])
    editing = load_cache(path)
    store.set("deezer", "chosen|artist", "456")
    # The user can also explicitly reaffirm the original choice.
    editing["search"]["chosen|artist"] = chosen
    editing["dirty"] = True
    save_cache(path, editing, manual_keys={"chosen|artist"})
    assert load_cache(path)["search"]["chosen|artist"] == chosen


def test_failed_atomic_replace_preserves_cache_and_pending_changes(tmp_path, monkeypatch):
    from songmirror.engine import resolve_cache

    _store_obj, path = _store(tmp_path, monkeypatch, {"chosen|artist": "123"}, manual=["chosen|artist"])
    original = open(path, "rb").read()
    worker = load_cache(path)
    worker["search"]["new|artist"] = "456"
    worker["dirty"] = True

    def fail_replace(*_args):
        raise OSError("disk unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(resolve_cache.os, "replace", fail_replace)
        with pytest.raises(OSError, match="disk unavailable"):
            save_cache(path, worker)
    assert open(path, "rb").read() == original
    assert worker["dirty"] is True
    assert not list(tmp_path.glob("*.tmp"))
    save_cache(path, worker)
    assert load_cache(path)["search"]["new|artist"] == "456"


def test_corrupt_cache_is_not_replaced_with_a_partial_snapshot(tmp_path):
    path = tmp_path / "cache.json"
    path.write_text('{"search": {"chosen|artist":', encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(json.JSONDecodeError):
        save_cache(path, {"search": {"new|artist": "123"}, "isrc": {}, "dirty": True})
    assert path.read_bytes() == before


def test_concurrent_cache_writers_keep_every_update(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    path = tmp_path / "cache.json"
    ready = Barrier(8)

    def write(index):
        worker = load_cache(path)
        ready.wait(timeout=5)
        key = f"song{index}|artist"
        worker["search"][key] = str(index)
        worker["manual"].add(key)
        worker["dirty"] = True
        save_cache(path, worker)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(8)))
    written = load_cache(path)
    assert written["search"] == {f"song{index}|artist": str(index) for index in range(8)}
    assert written["manual"] == set(written["search"])


# -- the store ---------------------------------------------------------------
class _Sync:
    def __init__(self, running=False):
        self._running = running

    def status(self):
        return {"running": self._running}


# Every provider's cache path, so a test sees only the files it wrote and never
# the repository's own caches through a relative default.
_CACHE_ENV = {
    "spotify": "SPOTIFY_CACHE_FILE",
    "tidal": "TIDAL_CACHE_FILE",
    "qobuz": "QOBUZ_CACHE_FILE",
    "deezer": "DEEZER_CACHE_FILE",
    "amazon": "AMAZON_MUSIC_CACHE_FILE",
    "apple": "APPLE_CACHE_FILE",
    "ytmusic": "YTMUSIC_CACHE_FILE",
    "lastfm": "LASTFM_CACHE_FILE",
    "listenbrainz": "LISTENBRAINZ_CACHE_FILE",
    "subsonic": "SUBSONIC_CACHE_FILE",
}


def _store(tmp_path, monkeypatch, rows, *, manual=(), provider="deezer", sync=None):
    for name, env_key in _CACHE_ENV.items():
        monkeypatch.setenv(env_key, str(tmp_path / f"{name}_cache.json"))
    path = str(tmp_path / f"{provider}_cache.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"matching_version": MATCHING_CACHE_VERSION, "isrc": {}, "search": rows, "manual": list(manual)}, f)
    return ResolveCacheStore(SettingsStore(dir=tmp_path), sync), path


_ROWS = {
    "midnight|aurora": "111",
    "sunrise|beacon": "222",
    "lost track|cinder": None,     # searched, found nothing
    "another lost|delta": None,
}


def test_providers_lists_only_services_with_a_cache_on_disk(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, _ROWS, manual=["sunrise|beacon"])
    rows = {row["id"]: row for row in store.providers()}
    assert set(rows) == {"deezer"}    # the other seven have no file
    assert rows["deezer"] == {
        "id": "deezer", "name": "Deezer", "total": 4, "manual": 1, "unmatched": 2, "original": 0,
        # None of these candidates carried quality metadata, so the edition is
        # unknown rather than CD — only a catalog that reported it can be counted.
        "quality": {"hires": 0, "cd": 0, "unknown": 2},
    }


def test_entries_splits_the_key_and_links_the_resolved_id(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, {"midnight|aurora": "111"})
    row = store.entries("deezer")["entries"][0]
    assert row == {
        "key": "midnight|aurora", "name": "midnight", "artist": "aurora",
        "target_id": "111", "manual": False, "original": False,
        "url": "https://www.deezer.com/track/111",
    }


def test_an_unmatched_entry_has_no_link(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, {"lost track|cinder": None})
    assert store.entries("deezer")["entries"][0]["url"] == ""


@pytest.mark.parametrize("kind, expected", [
    ("all", {"another lost", "lost track", "midnight", "sunrise"}),
    ("manual", {"sunrise"}),
    ("unmatched", {"another lost", "lost track"}),
])
def test_entries_filters_by_kind(tmp_path, monkeypatch, kind, expected):
    store, _path = _store(tmp_path, monkeypatch, _ROWS, manual=["sunrise|beacon"])
    page = store.entries("deezer", kind=kind)
    assert {row["name"] for row in page["entries"]} == expected
    assert page["total"] == len(expected)


def test_entries_searches_both_the_key_and_the_resolved_id(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, _ROWS)
    assert {r["name"] for r in store.entries("deezer", query="aurora")["entries"]} == {"midnight"}
    assert {r["name"] for r in store.entries("deezer", query="222")["entries"]} == {"sunrise"}


def test_entries_pages_and_reports_the_unpaged_total(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, _ROWS)
    page = store.entries("deezer", offset=1, limit=2)
    assert page["total"] == 4
    # Sorted by name, so offset 1 skips "another lost".
    assert [row["name"] for row in page["entries"]] == ["lost track", "midnight"]


def test_an_unknown_filter_is_rejected(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, _ROWS)
    with pytest.raises(ResolveCacheError):
        store.entries("deezer", kind="everything")


def test_set_normalizes_a_pasted_url_and_marks_the_entry_manual(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, {"lost track|cinder": None})
    row = store.set("deezer", "lost track|cinder", "https://www.deezer.com/en/track/98765")
    assert row["target_id"] == "98765"    # the numeric id, not the pasted URL
    assert row["manual"] is True
    cache = load_cache(path)
    assert cache["search"]["lost track|cinder"] == "98765"
    assert cache["manual"] == {"lost track|cinder"}


def test_set_rejects_an_id_the_provider_cannot_parse(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, {"lost track|cinder": None})
    with pytest.raises(ResolveCacheError):
        store.set("deezer", "lost track|cinder", "definitely not a deezer track")


@pytest.mark.parametrize("reference", [
    "6pHtgTMzsmP6ccN2ocv7XN",
    "spotify:track:6pHtgTMzsmP6ccN2ocv7XN",
    "https://open.spotify.com/track/6pHtgTMzsmP6ccN2ocv7XN?si=shared",
    "https://open.spotify.com/intl-de/track/6pHtgTMzsmP6ccN2ocv7XN",
    "https://open.spotify.com/embed/track/6pHtgTMzsmP6ccN2ocv7XN",
])
def test_spotify_manual_mapping_stores_a_catalog_id(tmp_path, monkeypatch, reference):
    store, path = _store(tmp_path, monkeypatch, {"lost|artist": None}, provider="spotify")
    row = store.set("spotify", "lost|artist", reference)
    assert row["target_id"] == "6pHtgTMzsmP6ccN2ocv7XN"
    assert row["url"] == "https://open.spotify.com/track/6pHtgTMzsmP6ccN2ocv7XN"
    assert load_cache(path)["search"] == {"lost|artist": "6pHtgTMzsmP6ccN2ocv7XN"}
    assert load_cache(path)["manual"] == {"lost|artist"}


@pytest.mark.parametrize("reference", [
    "https://open.spotify.com/playlist/6pHtgTMzsmP6ccN2ocv7XN",
    "spotify:album:6pHtgTMzsmP6ccN2ocv7XN",
    "https://example.com/track/6pHtgTMzsmP6ccN2ocv7XN",
    "https://open.spotify.com/track/",
    "not a track",
])
def test_spotify_manual_mapping_rejects_invalid_references(tmp_path, monkeypatch, reference):
    store, path = _store(tmp_path, monkeypatch, {"lost|artist": None}, provider="spotify")
    with pytest.raises(ResolveCacheError, match="Spotify track"):
        store.set("spotify", "lost|artist", reference)
    assert load_cache(path)["search"] == {"lost|artist": None}


def test_set_refuses_a_key_that_is_no_longer_cached(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, {"midnight|aurora": "111"})
    with pytest.raises(ResolveCacheError):
        store.set("deezer", "gone|missing", "98765")


@pytest.mark.parametrize("provider", list(_CACHE_ENV))
def test_invalid_manual_input_returns_422_and_preserves_previous_choice(tmp_path, monkeypatch, provider):
    previous = {"spotify": "6pHtgTMzsmP6ccN2ocv7XN", "ytmusic": "c8i1Qpcnsa8",
                "amazon": "B08G9TMYCZ", "lastfm": "Black\u241fAmar Prithibi"}.get(provider, "123456")
    store, path = _store(tmp_path, monkeypatch, {"song|artist": previous}, manual=["song|artist"], provider=provider)
    before = open(path, "rb").read()
    app = create_app(settings=SettingsStore(dir=tmp_path), resolve_cache=store)
    with TestClient(app) as client:
        response = client.put(f"/api/resolve-cache/{provider}", json={"key": "song|artist", "target_id": "not a track"})
    assert response.status_code == 422
    assert "Paste" in response.json()["detail"]
    assert open(path, "rb").read() == before


def test_legacy_invalid_manual_reference_is_visible_with_no_broken_link(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, {"song|artist": "https://music.youtube.com/playlist?list=PLtest"},
                          provider="ytmusic", manual=["song|artist"])
    row = store.entries("ytmusic")["entries"][0]
    assert "YouTube Music track" in row["validation_error"]
    assert row["url"] == ""


def test_delete_forgets_the_mapping_and_its_provenance(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, _ROWS, manual=["sunrise|beacon"])
    assert store.delete("deezer", "sunrise|beacon") == {"ok": True}
    cache = load_cache(path)
    assert "sunrise|beacon" not in cache["search"]
    assert cache["manual"] == set()


def test_deleting_a_missing_key_is_not_an_error(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, _ROWS)
    assert store.delete("deezer", "never|existed") == {"ok": False}


def test_clear_unmatched_drops_only_the_negative_entries(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, _ROWS, manual=["sunrise|beacon"])
    assert store.clear_unmatched("deezer") == {"removed": 2, "removed_isrc": 0}
    cache = load_cache(path)
    assert set(cache["search"]) == {"midnight|aurora", "sunrise|beacon"}
    assert cache["manual"] == {"sunrise|beacon"}


def test_clear_unmatched_also_drops_empty_isrc_lookups(tmp_path, monkeypatch):
    # An ISRC that resolved to no candidates is just as sticky as a search miss,
    # and it blocks the more accurate ISRC path from ever being retried.
    store, path = _store(tmp_path, monkeypatch, {"midnight|aurora": "111"})
    cache = load_cache(path)
    cache["isrc"] = {"GBAAA0000001": [], "GBAAA0000002": [{"id": "222"}]}
    cache["dirty"] = True
    save_cache(path, cache)

    assert store.clear_unmatched("deezer") == {"removed": 0, "removed_isrc": 1}
    after = load_cache(path)
    assert set(after["isrc"]) == {"GBAAA0000002"}    # the productive lookup stays
    assert set(after["search"]) == {"midnight|aurora"}


@pytest.mark.parametrize("call", [
    lambda store: store.set("deezer", "midnight|aurora", "98765"),
    lambda store: store.delete("deezer", "midnight|aurora"),
    lambda store: store.clear_unmatched("deezer"),
])
def test_writes_are_refused_while_a_sync_owns_the_caches(tmp_path, monkeypatch, call):
    # A pass holds the cache in memory for its whole duration and writes it back
    # at the end, so an edit made in between would be silently overwritten.
    store, _path = _store(tmp_path, monkeypatch, _ROWS, sync=_Sync(running=True))
    with pytest.raises(ResolveCacheBusy):
        call(store)


def test_reads_still_work_while_a_sync_is_running(tmp_path, monkeypatch):
    store, _path = _store(tmp_path, monkeypatch, _ROWS, sync=_Sync(running=True))
    assert store.entries("deezer")["total"] == 4


# -- HTTP surface ------------------------------------------------------------
def _client(tmp_path, monkeypatch, rows, *, manual=(), sync=None):
    store, path = _store(tmp_path, monkeypatch, rows, manual=manual, sync=sync)
    app = create_app(settings=SettingsStore(dir=tmp_path), resolve_cache=store)
    return TestClient(app), path


def test_api_lists_providers_and_pages_entries(tmp_path, monkeypatch):
    client, _path = _client(tmp_path, monkeypatch, _ROWS, manual=["sunrise|beacon"])
    with client:
        assert [row["id"] for row in client.get("/api/resolve-cache").json()] == ["deezer"]
        page = client.get("/api/resolve-cache/deezer", params={"kind": "unmatched"}).json()
    assert page["total"] == 2


def test_api_sets_and_deletes_an_entry_by_key_in_the_body(tmp_path, monkeypatch):
    # The key is "<name>|<artist>" and routinely contains slashes, so it cannot
    # ride in the path.
    client, path = _client(tmp_path, monkeypatch, {"lost track|cinder": None})
    with client:
        set_response = client.put(
            "/api/resolve-cache/deezer",
            json={"key": "lost track|cinder", "target_id": "98765"},
        )
        assert set_response.status_code == 200
        assert set_response.json()["target_id"] == "98765"

        delete_response = client.request(
            "DELETE", "/api/resolve-cache/deezer", json={"key": "lost track|cinder"})
    assert delete_response.json() == {"ok": True}
    assert load_cache(path)["search"] == {}


def test_api_clear_unmatched_reports_how_many_it_removed(tmp_path, monkeypatch):
    client, _path = _client(tmp_path, monkeypatch, _ROWS)
    with client:
        response = client.post("/api/resolve-cache/deezer/clear-unmatched")
    assert response.json() == {"removed": 2, "removed_isrc": 0}


def test_api_returns_409_while_a_sync_is_running(tmp_path, monkeypatch):
    client, _path = _client(tmp_path, monkeypatch, _ROWS, sync=_Sync(running=True))
    with client:
        response = client.put(
            "/api/resolve-cache/deezer", json={"key": "midnight|aurora", "target_id": "1"})
    assert response.status_code == 409
    assert "sync is running" in response.json()["detail"]


def test_api_rejects_a_bad_id_with_the_providers_own_message(tmp_path, monkeypatch):
    client, _path = _client(tmp_path, monkeypatch, {"lost track|cinder": None})
    with client:
        response = client.put(
            "/api/resolve-cache/deezer",
            json={"key": "lost track|cinder", "target_id": "nonsense"},
        )
    assert response.status_code == 422
    assert "Deezer" in response.json()["detail"]


# -- original-song fallback section ------------------------------------------
def test_original_section_round_trips(tmp_path):
    import datetime

    from songmirror.engine.resolve_cache import (
        original_lookup,
        reject_original,
        remember_original,
    )

    path = tmp_path / "cache.json"
    cache = load_cache(path)
    today = datetime.date(2026, 12, 5)
    remember_original(cache, "bad karma slowed|axel thesleff", "1001", today)
    remember_original(cache, "missing edit|unknown", None, today)
    reject_original(cache, "rejected edit|artist", today)
    assert cache["dirty"] is True
    save_cache(path, cache)

    reloaded = load_cache(path)
    assert reloaded["dirty"] is False
    assert original_lookup(reloaded, "bad karma slowed|axel thesleff", today) == ("hit", "1001")
    assert original_lookup(reloaded, "missing edit|unknown", today) == ("fresh-miss", None)
    assert original_lookup(reloaded, "rejected edit|artist", today) == ("rejected", None)
    assert original_lookup(reloaded, "unseen|artist", today) == ("search", None)


def test_legacy_file_loads_empty_original_section(tmp_path):
    path = tmp_path / "cache.json"
    path.write_text(
        json.dumps(
            {
                "matching_version": MATCHING_CACHE_VERSION,
                "isrc": {},
                "search": {"song|artist": "123"},
                "manual": [],
            }
        ),
        encoding="utf-8",
    )
    cache = load_cache(path)
    assert cache["original"] == {}
    assert cache["dirty"] is False


def test_original_entries_merge_under_concurrent_save(tmp_path):
    import datetime

    from songmirror.engine.resolve_cache import remember_original

    path = tmp_path / "cache.json"
    save_cache(
        path,
        {
            "isrc": {},
            "search": {},
            "manual": set(),
            "original": {
                "existing|artist": {"id": "10", "checked": "2026-12-01", "rejected": False},
            },
            "dirty": True,
        },
    )

    worker_a = load_cache(path)
    worker_b = load_cache(path)

    remember_original(worker_a, "song a|artist", "11", datetime.date(2026, 12, 5))
    remember_original(worker_a, "shared|artist", "older", datetime.date(2026, 12, 2))
    remember_original(worker_b, "song b|artist", "22", datetime.date(2026, 12, 5))
    remember_original(worker_b, "shared|artist", "newer", datetime.date(2026, 12, 4))

    save_cache(path, worker_b)
    save_cache(path, worker_a)

    merged = load_cache(path)["original"]
    assert merged["existing|artist"]["id"] == "10"
    assert merged["song a|artist"]["id"] == "11"
    assert merged["song b|artist"]["id"] == "22"
    assert merged["shared|artist"] == {"id": "newer", "checked": "2026-12-04", "rejected": False}


def test_rejection_wins_merge(tmp_path):
    import datetime

    from songmirror.engine.resolve_cache import reject_original, remember_original

    path = tmp_path / "cache.json"
    # Case 1: disk already has rejection; stale worker saves a newer non-rejected hit.
    writer1 = load_cache(path)
    writer2 = load_cache(path)
    reject_original(writer1, "track|artist", datetime.date(2026, 12, 1))
    save_cache(path, writer1)

    remember_original(writer2, "track|artist", "999", datetime.date(2026, 12, 5))
    save_cache(path, writer2)
    assert load_cache(path)["original"]["track|artist"]["rejected"] is True

    # Case 2: disk has a newer hit; concurrent worker saves a rejection.
    writer3 = load_cache(path)
    writer4 = load_cache(path)
    remember_original(writer3, "track2|artist", "888", datetime.date(2026, 12, 6))
    save_cache(path, writer3)

    reject_original(writer4, "track2|artist", datetime.date(2026, 12, 5))
    save_cache(path, writer4)
    assert load_cache(path)["original"]["track2|artist"]["rejected"] is True


def test_version_bump_keeps_original_hits_and_rejections(tmp_path):
    path = tmp_path / "cache.json"
    path.write_text(
        json.dumps(
            {
                "matching_version": MATCHING_CACHE_VERSION - 1,
                "isrc": {},
                "search": {},
                "manual": [],
                "original": {
                    "hit|artist": {"id": "111", "checked": "2026-12-01", "rejected": False},
                    "miss|artist": {"id": None, "checked": "2026-12-01", "rejected": False},
                    "rej|artist": {"id": None, "checked": "2026-12-01", "rejected": True},
                },
            }
        ),
        encoding="utf-8",
    )
    cache = load_cache(path)
    assert cache["dirty"] is True
    expected = {
        "hit|artist": {"id": "111", "checked": "2026-12-01", "rejected": False},
        "rej|artist": {"id": None, "checked": "2026-12-01", "rejected": True},
    }
    assert cache["original"] == expected
    save_cache(path, cache)
    reloaded = load_cache(path)
    assert reloaded["dirty"] is False
    assert reloaded["original"] == expected


def test_originals_are_not_inherited_from_siblings(tmp_path):
    import datetime

    from songmirror.engine.resolve_cache import original_lookup, remember_original

    donor = tmp_path / "donor.json"
    donor_cache = load_cache(donor)
    donor_cache["search"]["normal|artist"] = "111"
    remember_original(donor_cache, "slowed|artist", "222", datetime.date(2026, 12, 5))
    donor_cache["dirty"] = True
    save_cache(donor, donor_cache)

    target = tmp_path / "target.json"
    loaded = load_cache(target, fallbacks=(donor,), provider="deezer")
    assert loaded["search"].get("normal|artist") == "111"
    assert loaded["original"] == {}
    assert original_lookup(loaded, "slowed|artist", datetime.date(2026, 12, 5)) == ("search", None)


def test_original_lookup_retries_after_30_days(tmp_path):
    import datetime

    from songmirror.engine.resolve_cache import (
        ORIGINAL_RETRY_DAYS,
        original_lookup,
        remember_original,
    )

    assert ORIGINAL_RETRY_DAYS == 30
    cache = load_cache(tmp_path / "cache.json")
    day0 = datetime.date(2026, 11, 1)
    remember_original(cache, "missing|artist", None, day0)

    assert original_lookup(cache, "missing|artist", day0 + datetime.timedelta(days=29)) == ("fresh-miss", None)
    assert original_lookup(cache, "missing|artist", day0 + datetime.timedelta(days=30)) == ("search", None)


def _store_with_originals(tmp_path, monkeypatch):
    import datetime

    from songmirror.engine.resolve_cache import reject_original, remember_original

    rows = {
        "midnight|aurora": "111",
        "sunrise|beacon": "222",
        "bad karma slowed|fanchannel": None,
        "missing edit|unknown": None,
        "rejected edit|artist": None,
        "plain miss|delta": None,
    }
    store, path = _store(tmp_path, monkeypatch, rows, manual=["sunrise|beacon"])
    cache = load_cache(path)
    today = datetime.date(2026, 12, 5)
    remember_original(cache, "bad karma slowed|fanchannel", "777", today)
    remember_original(cache, "missing edit|unknown", None, today)
    reject_original(cache, "rejected edit|artist", today)
    save_cache(path, cache)
    app = create_app(settings=SettingsStore(dir=tmp_path), resolve_cache=store)
    return store, TestClient(app), path


def test_original_rows_listed_and_filtered(tmp_path, monkeypatch):
    _store_obj, client, _path = _store_with_originals(tmp_path, monkeypatch)
    with client:
        orig_page = client.get("/api/resolve-cache/deezer", params={"kind": "original"}).json()
        unmatched_page = client.get("/api/resolve-cache/deezer", params={"kind": "unmatched"}).json()
        all_page = client.get("/api/resolve-cache/deezer", params={"kind": "all"}).json()

    assert orig_page["total"] == 1
    assert orig_page["entries"] == [
        {
            "key": "bad karma slowed|fanchannel",
            "name": "bad karma slowed",
            "artist": "fanchannel",
            "target_id": "777",
            "manual": False,
            "original": True,
            "url": "https://www.deezer.com/track/777",
        }
    ]
    # Original hit is NOT counted as unmatched; misses and rejections stay unmatched
    assert {row["key"] for row in unmatched_page["entries"]} == {
        "missing edit|unknown",
        "rejected edit|artist",
        "plain miss|delta",
    }
    assert all(row["original"] is False for row in unmatched_page["entries"])
    by_key = {row["key"]: row for row in all_page["entries"]}
    assert by_key["bad karma slowed|fanchannel"]["original"] is True
    assert by_key["bad karma slowed|fanchannel"]["target_id"] == "777"
    assert by_key["midnight|aurora"]["original"] is False


def test_delete_original_rejects_it(tmp_path, monkeypatch):
    import datetime

    from songmirror.engine.resolve_cache import original_lookup

    _store_obj, client, path = _store_with_originals(tmp_path, monkeypatch)
    with client:
        res = client.request(
            "DELETE",
            "/api/resolve-cache/deezer",
            json={"key": "bad karma slowed|fanchannel"},
        )
        assert res.status_code == 200
        assert res.json() == {"ok": True}
        orig_page = client.get("/api/resolve-cache/deezer", params={"kind": "original"}).json()

    assert orig_page["total"] == 0
    cache = load_cache(path)
    assert original_lookup(cache, "bad karma slowed|fanchannel", datetime.date(2026, 12, 5)) == ("rejected", None)


def test_put_over_original_makes_it_manual(tmp_path, monkeypatch):
    _store_obj, client, path = _store_with_originals(tmp_path, monkeypatch)
    with client:
        res = client.put(
            "/api/resolve-cache/deezer",
            json={"key": "bad karma slowed|fanchannel", "target_id": "88888"},
        )
        assert res.status_code == 200
        row = res.json()
        assert row["target_id"] == "88888"
        assert row["manual"] is True
        assert row["original"] is False
        orig_page = client.get("/api/resolve-cache/deezer", params={"kind": "original"}).json()

    assert orig_page["total"] == 0
    cache = load_cache(path)
    assert cache["search"]["bad karma slowed|fanchannel"] == "88888"
    assert "bad karma slowed|fanchannel" in cache["manual"]
    assert "bad karma slowed|fanchannel" not in cache["original"]


def test_clear_unmatched_drops_original_misses_keeps_rejections(tmp_path, monkeypatch):
    _store_obj, client, path = _store_with_originals(tmp_path, monkeypatch)
    with client:
        res = client.post("/api/resolve-cache/deezer/clear-unmatched")
        assert res.status_code == 200

    cache = load_cache(path)
    # Non-rejected original miss was dropped; hit and rejection remain
    assert "missing edit|unknown" not in cache["original"]
    assert cache["original"]["bad karma slowed|fanchannel"]["id"] == "777"
    assert cache["original"]["rejected edit|artist"]["rejected"] is True
    # Normal unmatched search keys were dropped too
    assert "plain miss|delta" not in cache["search"]


def test_provider_counts_include_originals(tmp_path, monkeypatch):
    _store_obj, client, _path = _store_with_originals(tmp_path, monkeypatch)
    with client:
        providers = client.get("/api/resolve-cache").json()

    assert providers == [
        {
            "id": "deezer",
            "name": "Deezer",
            "total": 6,
            "manual": 1,
            "unmatched": 3,
            "original": 1,
            "quality": {"hires": 0, "cd": 0, "unknown": 3},
        }
    ]



# -- original entries: merge edge cases and malformed data --------------------
def _write_raw(path, payload):
    path.write_text(json.dumps({"matching_version": MATCHING_CACHE_VERSION, "isrc": {}, "search": {},
                                "manual": [], **payload}))


def test_snapshot_defaults_keep_dict_and_set_shapes():
    from songmirror.engine.resolve_cache import _snapshot

    snap = _snapshot({"manual": {"a"}})
    assert snap["isrc"] == {} and snap["search"] == {} and snap["original"] == {}
    assert snap["shared_exclusions"] == set()


def test_corrupt_checked_date_never_blocks_a_newer_entry(tmp_path):
    import datetime

    from songmirror.engine.resolve_cache import remember_original

    path = tmp_path / "cache.json"
    _write_raw(path, {"original": {"song|artist": {"id": None, "checked": "invalid", "rejected": False}}})
    worker = load_cache(path)
    stale = load_cache(path)
    stale["original"]["song|artist"] = {"id": None, "checked": "zzz", "rejected": False}
    stale["dirty"] = True
    save_cache(path, stale)

    remember_original(worker, "song|artist", "42", datetime.date(2026, 12, 5))
    save_cache(path, worker)

    assert load_cache(path)["original"]["song|artist"]["id"] == "42"


def test_same_day_hit_beats_same_day_miss(tmp_path):
    import datetime

    from songmirror.engine.resolve_cache import remember_original

    path = tmp_path / "cache.json"
    found = load_cache(path)
    missed = load_cache(path)
    today = datetime.date(2026, 12, 5)
    remember_original(found, "song|artist", "42", today)
    save_cache(path, found)
    remember_original(missed, "song|artist", None, today)
    save_cache(path, missed)

    assert load_cache(path)["original"]["song|artist"]["id"] == "42"


def test_original_never_overwrites_a_concurrent_manual_match(tmp_path):
    import datetime

    from songmirror.engine.resolve_cache import remember_original

    path = tmp_path / "cache.json"
    _write_raw(path, {"search": {"song|artist": None}})
    engine = load_cache(path)
    person = load_cache(path)
    person["search"]["song|artist"] = "manual-1"
    person["manual"].add("song|artist")
    person["dirty"] = True
    save_cache(path, person, manual_keys={"song|artist"})

    remember_original(engine, "song|artist", "orig-1", datetime.date(2026, 12, 5))
    save_cache(path, engine)

    saved = load_cache(path)
    assert saved["search"]["song|artist"] == "manual-1"
    assert "song|artist" not in saved["original"]


@pytest.mark.parametrize(("entry", "state"), [
    ({"id": None, "checked": "2027-06-01", "rejected": False}, "search"),   # future date
    ({"id": "", "checked": "2026-12-01", "rejected": False}, "fresh-miss"),  # empty id
    ({"id": ["x"], "checked": "2026-12-01", "rejected": False}, "fresh-miss"),
    ({"id": True, "checked": "2026-12-01", "rejected": False}, "fresh-miss"),
    ({"id": "7", "rejected": "yes"}, "hit"),  # only a real True rejects
    ("not-a-dict", "search"),
])
def test_original_lookup_tolerates_malformed_entries(entry, state):
    import datetime

    from songmirror.engine.resolve_cache import original_lookup

    got, _ = original_lookup({"original": {"k": entry}}, "k", datetime.date(2026, 12, 5))
    assert got == state


def test_clear_unmatched_purges_malformed_original_entries(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, {"plain miss|delta": None})
    from pathlib import Path

    path = Path(path)
    raw = json.loads(path.read_text())
    raw["original"] = {
        "junk|one": "not-a-dict",
        "kept|two": {"id": "5", "checked": "2026-12-05", "rejected": False},
        "no|three": {"id": None, "checked": "2026-12-05", "rejected": True},
    }
    path.write_text(json.dumps(raw))

    store.clear_unmatched("deezer")

    assert set(load_cache(path)["original"]) == {"kept|two", "no|three"}


def test_deleting_a_mapping_drops_a_hidden_stale_original(tmp_path, monkeypatch):
    import datetime

    from songmirror.engine.resolve_cache import reject_original, remember_original

    store, path = _store(tmp_path, monkeypatch, {"song|artist": "100", "other|artist": "200"})
    cache = load_cache(path)
    today = datetime.date(2026, 12, 5)
    remember_original(cache, "song|artist", "999", today)
    reject_original(cache, "other|artist", today)
    save_cache(path, cache)

    store.delete("deezer", "song|artist")
    store.delete("deezer", "other|artist")

    original = load_cache(path)["original"]
    assert "song|artist" not in original
    assert original["other|artist"]["rejected"] is True


def test_hand_set_match_then_delete_keeps_the_rejection(tmp_path, monkeypatch):
    import datetime

    from songmirror.engine.resolve_cache import original_lookup

    _store_obj, client, path = _store_with_originals(tmp_path, monkeypatch)
    with client:
        assert client.put("/api/resolve-cache/deezer",
                          json={"key": "rejected edit|artist", "target_id": "3135556"}).status_code == 200
        assert client.request("DELETE", "/api/resolve-cache/deezer",
                              json={"key": "rejected edit|artist"}).status_code == 200

    cache = load_cache(path)
    assert original_lookup(cache, "rejected edit|artist", datetime.date(2026, 12, 5)) == ("rejected", None)


def test_clear_unmatched_counts_original_misses(tmp_path, monkeypatch):
    store, _client, _path = _store_with_originals(tmp_path, monkeypatch)
    # search misses: three keys (one is also an original miss); counted once each
    assert store.clear_unmatched("deezer")["removed"] == 3


def test_same_day_refusal_survives_save_and_reload(tmp_path):
    """A hit refused later the same day must stay a miss after saving."""
    import datetime

    from songmirror.engine.resolve_cache import original_lookup, remember_original

    path = tmp_path / "cache.json"
    today = datetime.date(2026, 12, 5)
    cache = load_cache(path)
    remember_original(cache, "song|artist", "42", today)
    save_cache(path, cache)

    cache = load_cache(path)
    remember_original(cache, "song|artist", None, today)
    save_cache(path, cache)

    assert original_lookup(cache, "song|artist", today) == ("fresh-miss", None)
    assert original_lookup(load_cache(path), "song|artist", today) == ("fresh-miss", None)


def test_original_only_miss_lists_as_no_match_and_can_be_cleared(tmp_path, monkeypatch):
    """After a throttled exact search there is no search entry, only an original miss."""
    import datetime

    from songmirror.engine.resolve_cache import remember_original

    store, path = _store(tmp_path, monkeypatch, {"plain|artist": "100"})
    cache = load_cache(path)
    remember_original(cache, "orphan miss|artist", None, datetime.date(2026, 12, 5))
    save_cache(path, cache)

    assert store.providers()[0]["unmatched"] == 1
    rows = store.entries("deezer", kind="unmatched")["entries"]
    assert [row["key"] for row in rows] == ["orphan miss|artist"]
    assert store.clear_unmatched("deezer")["removed"] == 1
    assert "orphan miss|artist" not in load_cache(path)["original"]


def test_deleting_an_original_only_miss_searches_again(tmp_path, monkeypatch):
    import datetime

    from songmirror.engine.resolve_cache import remember_original

    store, path = _store(tmp_path, monkeypatch, {"plain|artist": "100"})
    cache = load_cache(path)
    remember_original(cache, "orphan miss|artist", None, datetime.date(2026, 12, 5))
    save_cache(path, cache)

    assert store.delete("deezer", "orphan miss|artist") == {"ok": True}
    assert "orphan miss|artist" not in load_cache(path)["original"]


def test_rejecting_an_original_without_a_search_entry_keeps_a_no_match_row(tmp_path, monkeypatch):
    import datetime

    from songmirror.engine.resolve_cache import original_lookup, remember_original

    store, path = _store(tmp_path, monkeypatch, {"plain|artist": "100"})
    cache = load_cache(path)
    remember_original(cache, "upload only|artist", "777", datetime.date(2026, 12, 5))
    save_cache(path, cache)

    store.delete("deezer", "upload only|artist")

    rows = store.entries("deezer", kind="unmatched")["entries"]
    assert [row["key"] for row in rows] == ["upload only|artist"]
    assert original_lookup(load_cache(path), "upload only|artist", datetime.date(2026, 12, 5))[0] == "rejected"
    store.clear_unmatched("deezer")
    assert original_lookup(load_cache(path), "upload only|artist", datetime.date(2026, 12, 5))[0] == "rejected"
