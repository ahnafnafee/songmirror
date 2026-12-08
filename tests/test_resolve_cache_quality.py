"""Quality of the edition a cached match points at, as the Mappings page shows it."""

import json

import pytest

from songmirror.engine.runner import MATCHING_CACHE_VERSION
from songmirror.services.resolve_cache import KINDS, ResolveCacheStore
from songmirror.services.settings import SettingsStore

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

_HIRES = {"id": "111", "bit_depth": 24, "sampling_rate": 96, "hires": True}
_CD = {"id": "112", "bit_depth": 16, "sampling_rate": 44.1, "hires": False}
_PLAIN = {"id": "113"}


def _store(tmp_path, monkeypatch, search, isrc=None):
    for name, env_key in _CACHE_ENV.items():
        monkeypatch.setenv(env_key, str(tmp_path / f"{name}_cache.json"))
    path = tmp_path / "qobuz_cache.json"
    path.write_text(json.dumps({
        "matching_version": MATCHING_CACHE_VERSION,
        "isrc": isrc or {},
        "search": search,
        "manual": [],
    }), encoding="utf-8")
    return ResolveCacheStore(SettingsStore(dir=tmp_path)), str(path)


def _candidates(*rows):
    return {row["id"]: [row] for row in rows}


def test_a_matched_row_reports_the_edition_it_points_at(tmp_path, monkeypatch):
    store, _ = _store(
        tmp_path, monkeypatch,
        {"midnight|aurora": "111"},
        {"US1": [_HIRES, _CD]},
    )
    page = store.entries("qobuz")
    assert page["entries"][0]["quality"] == {
        "bit_depth": 24, "sampling_rate": 96, "hires": True,
    }


def test_a_row_without_quality_metadata_has_no_quality_key(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"plain|artist": "113"}, _candidates(_PLAIN))
    assert "quality" not in store.entries("qobuz")["entries"][0]


def test_the_cd_filter_keeps_only_resolved_non_hires_rows(tmp_path, monkeypatch):
    store, _ = _store(
        tmp_path, monkeypatch,
        {"cd|artist": "112", "hi|artist": "111", "unknown|artist": "113"},
        {"US1": [_HIRES], "US2": [_CD], "US3": [_PLAIN]},
    )
    rows = store.entries("qobuz", kind="cd")["entries"]
    assert [row["target_id"] for row in rows] == ["112"]


def test_cd_is_a_known_filter(tmp_path, monkeypatch):
    assert "cd" in KINDS
    store, _ = _store(tmp_path, monkeypatch, {"plain|artist": "113"})
    assert store.entries("qobuz", kind="cd")["total"] == 0


def test_the_summary_tally_separates_hires_cd_and_unknown(tmp_path, monkeypatch):
    store, _ = _store(
        tmp_path, monkeypatch,
        {"cd|artist": "112", "hi|artist": "111", "unknown|artist": "113", "lost|artist": None},
        {"US1": [_HIRES], "US2": [_CD], "US3": [_PLAIN]},
    )
    row = store.providers()[0]
    assert row["quality"] == {"hires": 1, "cd": 1, "unknown": 1}
    assert row["unmatched"] == 1


def test_quality_is_unknown_not_cd_when_the_candidate_carried_nothing(tmp_path, monkeypatch):
    """Unknown must not be counted as CD: the report would then blame the catalog."""
    store, _ = _store(tmp_path, monkeypatch, {"a|b": "113"}, _candidates(_PLAIN))
    assert store.providers()[0]["quality"]["cd"] == 0
