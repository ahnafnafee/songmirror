"""Quality of the edition a cached match points at, as the Mappings page shows it."""

import json

import pytest

from songmirror.engine.runner import MATCHING_CACHE_VERSION, load_cache, save_cache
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


def _store(tmp_path, monkeypatch, search, isrc=None, quality=None, provider="qobuz"):
    for name, env_key in _CACHE_ENV.items():
        monkeypatch.setenv(env_key, str(tmp_path / f"{name}_cache.json"))
    path = tmp_path / f"{provider}_cache.json"
    data = {
        "matching_version": MATCHING_CACHE_VERSION,
        "isrc": isrc or {},
        "search": search,
        "manual": [],
    }
    if quality:
        data["quality"] = quality
    path.write_text(json.dumps(data), encoding="utf-8")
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
        "bit_depth": 24, "sampling_rate": 96, "hires": True, "tier": "hires",
    }


def test_a_row_without_quality_metadata_has_no_quality_key(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"plain|artist": "113"}, _candidates(_PLAIN))
    assert "quality" not in store.entries("qobuz")["entries"][0]


def test_the_cd_filter_keeps_only_cd_rows(tmp_path, monkeypatch):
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


def _rows(store, provider="qobuz", **kwargs):
    return {row["key"]: row for row in store.entries(provider, **kwargs)["entries"]}


def test_a_depth_only_candidate_is_hires_and_not_cd(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"deep|a": "1"}, {"US1": [{"id": "1", "bit_depth": 24}]})
    assert _rows(store)["deep|a"]["quality"] == {
        "bit_depth": 24, "sampling_rate": None, "hires": None, "tier": "hires",
    }
    assert store.providers()[0]["quality"] == {"hires": 1, "cd": 0, "unknown": 0}
    assert store.entries("qobuz", kind="cd")["total"] == 0


def test_a_rate_only_candidate_is_unknown_and_not_cd(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"wide|a": "1"}, {"US1": [{"id": "1", "sampling_rate": 96}]})
    assert _rows(store)["wide|a"]["quality"]["tier"] == "unknown"
    assert store.providers()[0]["quality"] == {"hires": 0, "cd": 0, "unknown": 1}
    assert store.entries("qobuz", kind="cd")["total"] == 0


def test_an_explicit_flag_wins_over_depth(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"a|a": "1"},
                      {"US1": [{"id": "1", "bit_depth": 24, "hires": False}]})
    assert _rows(store)["a|a"]["quality"]["tier"] == "cd"


_ISRC_QUALITY = {"id": "111", "bit_depth": 24, "sampling_rate": 96, "hires": True, "isrc": "US1"}


def test_an_isrc_resolved_key_is_a_row_with_its_edition(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"other|a": "112"}, quality={"viaisrc|a": _ISRC_QUALITY})
    row = _rows(store)["viaisrc|a"]
    assert row["target_id"] == "111"
    assert row["manual"] is False and row["original"] is False
    assert row["isrc"] is True
    assert row["quality"]["tier"] == "hires"
    assert row["url"]
    assert "isrc" not in _rows(store)["other|a"]
    summary = store.providers()[0]
    assert summary["total"] == 2
    assert summary["unmatched"] == 0
    assert summary["quality"] == {"hires": 1, "cd": 0, "unknown": 1}


def test_an_isrc_match_is_not_hidden_by_an_earlier_search_miss(tmp_path, monkeypatch):
    """resolve() tries ISRC before the search cache, so a stale miss is not the answer."""
    store, _ = _store(tmp_path, monkeypatch, {"viaisrc|a": None}, quality={"viaisrc|a": _ISRC_QUALITY})
    row = _rows(store)["viaisrc|a"]
    assert row["target_id"] == "111" and row["isrc"] is True
    assert store.providers()[0]["unmatched"] == 0
    assert _rows(store, kind="unmatched") == {}


def test_a_search_row_reads_quality_without_any_isrc_entry(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"found|a": "111"}, quality={"found|a": _ISRC_QUALITY})
    row = _rows(store)["found|a"]
    assert row["quality"]["tier"] == "hires"
    assert "isrc" not in row
    assert store.providers()[0]["quality"]["hires"] == 1


def test_a_record_for_another_id_falls_back_to_the_id_join(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"moved|a": "112"}, {"US2": [_CD]},
                      quality={"moved|a": _ISRC_QUALITY})
    assert _rows(store)["moved|a"]["quality"]["tier"] == "cd"


def test_a_deezer_cache_without_quality_tallies_only_unknown(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"a|a": "1", "b|b": "2", "c|c": None}, provider="deezer")
    tally = store.providers()[0]["quality"]
    assert tally["hires"] + tally["cd"] == 0
    assert tally["unknown"] == 2


def test_deleting_an_isrc_row_forgets_its_record(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, {}, quality={"viaisrc|a": _ISRC_QUALITY})
    assert store.delete("qobuz", "viaisrc|a") == {"ok": True}
    assert "quality" not in json.loads(open(path, encoding="utf-8").read())
    assert store.entries("qobuz")["total"] == 0


def test_setting_an_isrc_row_makes_it_a_manual_search_row(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, {}, quality={"viaisrc|a": _ISRC_QUALITY})
    store.set("qobuz", "viaisrc|a", "999")
    saved = json.loads(open(path, encoding="utf-8").read())
    assert saved["search"] == {"viaisrc|a": "999"}
    assert saved["manual"] == ["viaisrc|a"]
    assert "quality" not in saved
    row = _rows(store)["viaisrc|a"]
    assert row["manual"] is True and "isrc" not in row


def test_deleting_a_search_row_drops_its_quality_record(tmp_path, monkeypatch):
    store, path = _store(tmp_path, monkeypatch, {"found|a": "111"}, quality={"found|a": _ISRC_QUALITY})
    assert store.delete("qobuz", "found|a") == {"ok": True}
    assert "quality" not in json.loads(open(path, encoding="utf-8").read())


# --- reissue rows ---

_CD_ISRC = {"id": "112", "bit_depth": 16, "sampling_rate": 44.1, "hires": False, "isrc": "US1", "via": "isrc"}
_REISSUE = {
    "id": "111", "bit_depth": 24, "sampling_rate": 96, "hires": True, "isrc": "US1",
    "via": "reissue", "superseded_id": "112", "album": "Midnight (Deluxe)",
}
_UPGRADE = {"checked": "2026-12-01", "id": "111"}


def _upgrade_store(tmp_path, monkeypatch, upgrade, quality, search=None, manual=()):
    store, path = _store(tmp_path, monkeypatch, search or {}, quality=quality)
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    data["upgrade"] = upgrade
    data["manual"] = list(manual)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    return store, path


def test_an_isrc_key_with_an_upgrade_shows_the_upgrade_id_as_hires(tmp_path, monkeypatch):
    store, _ = _upgrade_store(tmp_path, monkeypatch, {"a|b": _UPGRADE}, {"a|b": _REISSUE})
    row = _rows(store)["a|b"]
    assert row["target_id"] == "111"
    assert row["quality"]["tier"] == "hires"
    assert row["quality"]["via"] == "reissue"
    assert row["quality"]["superseded_id"] == "112"
    assert row["quality"]["album"] == "Midnight (Deluxe)"


def test_a_search_row_with_an_upgrade_shows_the_upgrade_id(tmp_path, monkeypatch):
    store, _ = _upgrade_store(
        tmp_path, monkeypatch, {"a|b": _UPGRADE}, {"a|b": _REISSUE}, search={"a|b": "112"},
    )
    row = _rows(store)["a|b"]
    assert row["target_id"] == "111" and row["quality"]["tier"] == "hires"


def test_an_upgraded_key_is_tallied_as_hires_and_leaves_the_cd_filter(tmp_path, monkeypatch):
    store, _ = _upgrade_store(tmp_path, monkeypatch, {"a|b": _UPGRADE}, {"a|b": _REISSUE})
    assert store.providers()[0]["quality"] == {"hires": 1, "cd": 0, "unknown": 0}
    assert _rows(store, kind="cd") == {}


def test_a_negative_upgrade_leaves_the_row_as_the_cd(tmp_path, monkeypatch):
    store, _ = _upgrade_store(
        tmp_path, monkeypatch, {"a|b": {"checked": "2026-12-01", "id": None}}, {"a|b": _CD_ISRC},
    )
    row = _rows(store)["a|b"]
    assert row["target_id"] == "112"
    assert row["quality"]["tier"] == "cd"
    assert row["quality"]["via"] == "isrc"
    assert "superseded_id" not in row["quality"]
    assert store.providers()[0]["quality"]["cd"] == 1
    assert list(_rows(store, kind="cd")) == ["a|b"]


def test_a_manual_row_ignores_an_upgrade(tmp_path, monkeypatch):
    store, _ = _upgrade_store(
        tmp_path, monkeypatch, {"a|b": _UPGRADE}, {}, search={"a|b": "999"}, manual=["a|b"],
    )
    row = _rows(store)["a|b"]
    assert row["manual"] is True and row["target_id"] == "999"


def test_deleting_a_row_drops_its_upgrade_entry(tmp_path, monkeypatch):
    store, path = _upgrade_store(
        tmp_path, monkeypatch,
        {"a|b": _UPGRADE, "c|d": {"checked": "2026-12-01", "id": None}},
        {"a|b": _REISSUE},
    )
    assert store.delete("qobuz", "a|b") == {"ok": True}
    with open(path, encoding="utf-8") as handle:
        saved = json.load(handle)
    assert "a|b" not in saved.get("upgrade", {})
    assert "c|d" in saved.get("upgrade", {})


# --- ISRC hits behind an older search pick, and deleting them ---

def test_an_isrc_record_after_an_automatic_search_pick_is_the_row(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"a|b": "112"},
                      quality={"a|b": {**_ISRC_QUALITY, "via": "isrc"}})
    row = _rows(store)["a|b"]
    assert row["target_id"] == "111" and row["isrc"] is True
    assert row["quality"]["tier"] == "hires"
    assert _rows(store, kind="cd") == {}
    assert store.providers()[0]["quality"] == {"hires": 1, "cd": 0, "unknown": 0}
    assert store.providers()[0]["unmatched"] == 0


def test_a_manual_search_id_beats_an_isrc_record(tmp_path, monkeypatch):
    store, _ = _upgrade_store(tmp_path, monkeypatch, {}, {"a|b": {**_ISRC_QUALITY, "via": "isrc"}},
                              search={"a|b": "999"}, manual=["a|b"])
    row = _rows(store)["a|b"]
    assert row["target_id"] == "999" and row["manual"] is True and "isrc" not in row


def test_a_reissue_of_the_search_pick_is_not_an_isrc_hit(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch, {"a|b": "112"}, quality={"a|b": _REISSUE})
    assert "isrc" not in _rows(store)["a|b"]
    store, _ = _store(tmp_path, monkeypatch, {"a|b": "555"}, quality={"a|b": _REISSUE})
    assert _rows(store)["a|b"]["isrc"] is True


def test_deleting_an_isrc_row_forgets_its_candidates_and_search_pick(tmp_path, monkeypatch):
    other = {"id": "777", "isrc": "US9"}
    store, path = _store(
        tmp_path, monkeypatch, {"a|b": "112", "keep|k": "777"},
        isrc={"US1": [_HIRES, _CD], "US9": [other]},
        quality={"a|b": {**_ISRC_QUALITY, "via": "isrc"}},
    )
    assert store.delete("qobuz", "a|b") == {"ok": True}
    with open(path, encoding="utf-8") as handle:
        saved = json.load(handle)
    assert "US1" not in saved["isrc"] and "US9" in saved["isrc"]
    assert "quality" not in saved and "a|b" not in saved["search"]
    assert "keep|k" in saved["search"]
    assert "a|b" not in _rows(store)


# --- quality travels with its upgrade verdict ---

_NEGATIVE = {"checked": "2026-12-01", "id": None}


def _worker(path, upgrade=None, quality=None):
    cache = load_cache(path)
    cache.setdefault("upgrade", {}).update(upgrade or {})
    cache.setdefault("quality", {}).update(quality or {})
    cache["dirty"] = True
    return cache


def _empty_cache(tmp_path):
    path = str(tmp_path / "race_cache.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"matching_version": MATCHING_CACHE_VERSION, "isrc": {}, "search": {}, "manual": []}, handle)
    return path


def _disk(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def test_a_rejected_upgrade_does_not_leave_its_reissue_quality(tmp_path):
    path = _empty_cache(tmp_path)
    negative = _worker(path, {"a|b": _NEGATIVE}, {"a|b": _CD_ISRC})
    positive = _worker(path, {"a|b": _UPGRADE}, {"a|b": _REISSUE})
    save_cache(path, negative)
    save_cache(path, positive)
    saved = _disk(path)
    assert saved["upgrade"]["a|b"] == _NEGATIVE
    assert saved["quality"]["a|b"] == _CD_ISRC


def test_an_applied_upgrade_brings_its_reissue_quality(tmp_path):
    path = _empty_cache(tmp_path)
    negative = _worker(path, {"a|b": _NEGATIVE}, {"a|b": _CD_ISRC})
    positive = _worker(path, {"a|b": _UPGRADE}, {"a|b": _REISSUE})
    save_cache(path, positive)
    save_cache(path, negative)
    saved = _disk(path)
    assert saved["upgrade"]["a|b"] == _UPGRADE
    assert saved["quality"]["a|b"] == _REISSUE


def test_a_quality_change_without_an_upgrade_change_still_merges(tmp_path):
    path = _empty_cache(tmp_path)
    loser = _worker(path, {"a|b": _UPGRADE}, {"a|b": _REISSUE, "c|d": _CD_ISRC})
    save_cache(path, _worker(path, {"a|b": _NEGATIVE}))
    save_cache(path, loser)
    saved = _disk(path)
    assert saved["upgrade"]["a|b"] == _NEGATIVE and "a|b" not in saved.get("quality", {})
    assert saved["quality"]["c|d"] == _CD_ISRC
