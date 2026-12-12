"""Qobuz editions of one recording are chosen by resolution, not catalog order."""

import json

import pytest

from songmirror.engine.matching import score_candidate, track_key
from songmirror.engine.resolve_cache import MATCHING_CACHE_VERSION, load_cache, save_cache
from songmirror.engine.targets import qobuz
from songmirror.engine.targets.provider_utils import best_candidate, compatible_isrc_candidates
from songmirror.engine.targets.qobuz import QobuzTarget, _normalized_track

ISRC = "GBAYE9200070"
SOURCE = {"name": "Creep", "artists": ["Radiohead"], "duration_ms": 180_000, "isrc": ISRC}
KEY = track_key("Creep", "Radiohead")


@pytest.fixture(autouse=True)
def _no_upgrade_catalog_search(monkeypatch):
    """A non-hi-res ISRC pick now triggers one reissue search; these tests have no catalog."""
    monkeypatch.setattr(qobuz, "polite_sleep", lambda *_: None)
    monkeypatch.setattr(QobuzTarget, "_search", lambda self, query, limit=20: [])


def candidate(cid, bit_depth=None, sampling_rate=None, hires=None, **overrides):
    row = {"id": cid, "name": "Creep", "artist": "Radiohead", "duration_ms": 180_000, "isrc": ISRC}
    if bit_depth is not None:
        row["bit_depth"] = bit_depth
    if sampling_rate is not None:
        row["sampling_rate"] = sampling_rate
    if hires is not None:
        row["hires"] = hires
    row.update(overrides)
    return row


def qobuz_track(cid, bit_depth, sampling_rate, hires):
    """The web-API shape `_normalized_track` receives for one catalog entry."""
    return {
        "id": cid,
        "title": "Creep",
        "duration": 180.0,
        "isrc": ISRC,
        "performer": {"name": "Radiohead"},
        "album": {
            "title": "Pablo Honey",
            "maximum_bit_depth": bit_depth,
            "maximum_sampling_rate": sampling_rate,
            "hires": hires,
        },
    }


def resolve(rows, source=SOURCE):
    cache = {"isrc": {ISRC: list(rows)}, "search": {}, "manual": set()}
    return QobuzTarget.__new__(QobuzTarget).resolve(source, cache), cache


def both_orders(first, second):
    return [[first, second], [second, first]]


@pytest.mark.parametrize("rows", both_orders(candidate("cd", 16, 44.1, False), candidate("hires", 24, 96.0, True)))
def test_hires_edition_wins_the_same_isrc(rows):
    result, _ = resolve(rows)

    assert result == ("hires", "isrc")


@pytest.mark.parametrize("rows", both_orders(candidate("deep", 24, 44.1, False), candidate("wide", 16, 192.0, True)))
def test_bit_depth_outranks_sample_rate_and_hires_flag(rows):
    result, _ = resolve(rows)

    assert result == ("deep", "isrc")


@pytest.mark.parametrize("hires_overrides", [
    {"duration_ms": 181_000},
    {"duration_ms": 181_000, "name": "Creep (Remastered)"},
])
@pytest.mark.parametrize("hires_first", [False, True])
def test_hires_edition_with_duration_drift_still_wins(hires_overrides, hires_first):
    """Regression: a 1 s drift or a remaster label must not hand the pick to the CD."""
    exact_cd = candidate("cd", 16, 44.1, False)
    hires = candidate("hires", 24, 96.0, True, **hires_overrides)
    rows = [hires, exact_cd] if hires_first else [exact_cd, hires]

    result, _ = resolve(rows)

    assert result == ("hires", "isrc")


@pytest.mark.parametrize("hires_first", [False, True])
def test_a_different_recording_loses_to_the_correct_cd_even_at_24_192(hires_first):
    exact_cd = candidate("cd", 16, 44.1, False)
    wrong = candidate("hires-live", 24, 192.0, True, name="Creep (Live)")
    rows = [wrong, exact_cd] if hires_first else [exact_cd, wrong]

    result, _ = resolve(rows)

    assert result == ("cd", "isrc")


def test_a_different_recording_alone_yields_no_isrc_match(monkeypatch):
    monkeypatch.setattr(qobuz, "polite_sleep", lambda *_: None)
    target = QobuzTarget.__new__(QobuzTarget)
    target._search = lambda query: []
    wrong = candidate("hires-live", 24, 192.0, True, name="Creep (Live)")
    cache = {"isrc": {ISRC: [wrong]}, "search": {}, "manual": set()}

    assert compatible_isrc_candidates(SOURCE, cache) == []
    assert target.resolve(SOURCE, cache) == (None, "search")


@pytest.mark.parametrize("cd_first", [True, False])
def test_unacceptable_but_compatible_candidates_fall_back_to_quality(cd_first):
    cd = candidate("cd", 16, 44.1, False, artist="レディオヘッド")
    hires = candidate("hires", 24, 96.0, True, artist="レディオヘッド")
    rows = [cd, hires] if cd_first else [hires, cd]
    cache = {"isrc": {ISRC: rows}, "search": {}, "manual": set()}
    # The fixture must reach the fallback: compatible by ISRC, never acceptable by score.
    assert len(compatible_isrc_candidates(SOURCE, cache)) == 2
    for row in rows:
        _, acceptable = score_candidate(
            SOURCE["name"], SOURCE["artists"], SOURCE["duration_ms"],
            row["name"], row["artist"], row["duration_ms"],
        )
        assert not acceptable

    assert QobuzTarget.__new__(QobuzTarget).resolve(SOURCE, cache) == ("hires", "isrc")


@pytest.mark.parametrize("rows", both_orders(candidate("one"), candidate("two")))
def test_candidates_without_quality_data_keep_catalog_order(rows):
    result, _ = resolve(rows)

    assert result == (rows[0]["id"], "isrc")


@pytest.mark.parametrize("rows", both_orders(candidate("cd", 16, 44.1, False), candidate("hires", 24, 96.0, True)))
def test_best_candidate_ignores_quality(rows):
    """Search and every other provider keep the v0.5.1 chooser: score only."""
    plain = [dict(row, isrc=None) for row in rows]

    assert best_candidate(SOURCE, plain) == plain[0]["id"]


def test_best_candidate_cd_first_equal_score_is_cd():
    assert best_candidate(SOURCE, [candidate("cd", 16, 44.1, False), candidate("hires", 24, 96.0, True)]) == "cd"


@pytest.mark.parametrize("reverse", [False, True])
def test_quality_less_candidates_keep_the_original_winner(reverse):
    """Other providers carry no quality data, so the first equal score still wins."""
    first = {"id": "amazon-1", "name": "Creep", "artist": "Radiohead", "duration_ms": 180_000}
    second = dict(first, id="amazon-2")
    rows = [second, first] if reverse else [first, second]

    assert best_candidate(SOURCE, rows) == rows[0]["id"]


def test_normalized_track_reads_quality_from_the_album():
    normalized = _normalized_track(qobuz_track(1, 24, 96.0, True))

    assert (normalized["bit_depth"], normalized["sampling_rate"], normalized["hires"]) == (24, 96.0, True)


def test_normalized_track_falls_back_to_track_level_quality():
    track = qobuz_track(1, None, None, None)
    track.update(maximum_bit_depth=16, maximum_sampling_rate=44.1, hires=False)

    normalized = _normalized_track(track)

    assert (normalized["bit_depth"], normalized["sampling_rate"], normalized["hires"]) == (16, 44.1, False)


def test_resolve_with_normalized_catalog_tracks_prefers_the_hires_edition():
    cd = _normalized_track(qobuz_track(101, 16, 44.1, False))
    hires = _normalized_track(qobuz_track(102, 24, 96.0, True))

    result, _ = resolve([cd, hires])

    assert result == (str(hires["id"]), "isrc")


def test_isrc_resolve_records_the_chosen_edition_once():
    rows = [candidate("cd", 16, 44.1, False), candidate("hires", 24, 96.0, True)]
    cache = {"isrc": {ISRC: rows}, "search": {}, "manual": set()}
    target = QobuzTarget.__new__(QobuzTarget)

    target.resolve(SOURCE, cache)

    assert cache["quality"][KEY] == {
        "id": "hires", "bit_depth": 24, "sampling_rate": 96.0, "hires": True, "isrc": ISRC,
        "via": "isrc",
    }
    assert cache["dirty"] is True
    cache["dirty"] = False
    target.resolve(SOURCE, cache)
    assert not cache["dirty"]


def test_search_resolve_records_the_chosen_edition_without_an_isrc_entry(monkeypatch):
    monkeypatch.setattr(qobuz, "polite_sleep", lambda *_: None)
    source = {"name": "Creep", "artists": ["Radiohead"], "duration_ms": 180_000}
    found = candidate("hires", 24, 96.0, True, isrc=None)
    target = QobuzTarget.__new__(QobuzTarget)
    target._search = lambda query: [found]
    cache = {"isrc": {}, "search": {}, "manual": set()}

    assert target.resolve(source, cache) == ("hires", "search")

    assert cache["quality"][KEY]["id"] == "hires"
    assert cache["quality"][KEY]["bit_depth"] == 24
    assert cache["isrc"] == {}
    assert cache["search"][KEY] == "hires"
    # The cached search answer is served without touching the record or the flag.
    cache["dirty"] = False
    assert target.resolve(source, cache) == ("hires", "search")
    assert not cache["dirty"]


def test_quality_survives_the_resolve_cache_round_trip(tmp_path):
    path = tmp_path / "qobuz_resolve_cache.json"
    cache = load_cache(str(path))
    record = {"id": "102", "bit_depth": 24, "sampling_rate": 96.0, "hires": True, "isrc": ISRC}
    cache["quality"][KEY] = record
    cache["dirty"] = True

    save_cache(str(path), cache)

    assert json.loads(path.read_text(encoding="utf-8"))["quality"] == {KEY: record}
    assert load_cache(str(path))["quality"] == {KEY: record}


def test_a_cache_without_quality_writes_no_quality_key(tmp_path):
    path = tmp_path / "deezer_resolve_cache.json"
    cache = load_cache(str(path))
    cache["search"]["a|b"] = "1"
    cache["dirty"] = True

    save_cache(str(path), cache)

    assert "quality" not in json.loads(path.read_text(encoding="utf-8"))


def test_a_matching_version_migration_drops_quality(tmp_path):
    path = tmp_path / "qobuz_resolve_cache.json"
    path.write_text(json.dumps({
        "matching_version": 0, "isrc": {}, "search": {}, "manual": [],
        "quality": {KEY: {"id": "102"}},
    }), encoding="utf-8")

    assert load_cache(str(path))["quality"] == {}


def test_a_malformed_quality_section_is_ignored(tmp_path):
    path = tmp_path / "qobuz_resolve_cache.json"
    path.write_text(json.dumps({"matching_version": MATCHING_CACHE_VERSION, "isrc": {}, "search": {}, "manual": [],
                                "quality": ["bad"]}), encoding="utf-8")

    assert load_cache(str(path))["quality"] == {}
