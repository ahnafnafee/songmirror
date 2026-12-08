"""Qobuz editions of one recording are chosen by resolution, not catalog order."""

import pytest

from songmirror.engine.resolve_cache import load_cache, save_cache
from songmirror.engine.targets.provider_utils import best_candidate
from songmirror.engine.targets.qobuz import QobuzTarget, _normalized_track

SOURCE = {"name": "Creep", "artists": ["Radiohead"], "duration_ms": 180_000}
ISRC = "GBAYE9200070"


def candidate(cid, bit_depth=None, sampling_rate=None, hires=None, **overrides):
    row = {"id": cid, "name": "Creep", "artist": "Radiohead", "duration_ms": 180_000}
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


@pytest.mark.parametrize("reverse", [False, True])
def test_hires_edition_wins_an_equal_score(reverse):
    cd = candidate("cd", 16, 44.1, False)
    hires = candidate("hires", 24, 96.0, True)
    rows = [cd, hires] if reverse else [hires, cd]

    assert best_candidate(SOURCE, rows) == "hires"


def test_bit_depth_outranks_sample_rate_and_hires_flag():
    deep = candidate("deep", 24, 44.1, False)
    wide = candidate("wide", 16, 192.0, True)

    assert best_candidate(SOURCE, [wide, deep]) == "deep"
    assert best_candidate(SOURCE, [deep, wide]) == "deep"


def test_only_cd_edition_is_chosen_when_it_is_the_only_candidate():
    assert best_candidate(SOURCE, [candidate("cd", 16, 44.1, False)]) == "cd"


def test_hires_candidate_failing_the_match_threshold_is_rejected():
    wrong_recording = candidate("hires-wrong", 24, 192.0, True, name="Creep (Live)")
    correct_cd = candidate("cd", 16, 44.1, False)

    assert best_candidate(SOURCE, [wrong_recording, correct_cd]) == "cd"
    assert best_candidate(SOURCE, [wrong_recording]) is None


def test_score_still_outranks_quality():
    exact_cd = candidate("cd", 16, 44.1, False)
    shorter_hires = candidate("hires", 24, 192.0, True, duration_ms=181_000)

    assert best_candidate(SOURCE, [shorter_hires, exact_cd]) == "cd"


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


def test_qobuz_resolve_prefers_the_hires_edition():
    source = {**SOURCE, "isrc": ISRC}
    cd = _normalized_track(qobuz_track(101, 16, 44.1, False))
    hires = _normalized_track(qobuz_track(102, 24, 96.0, True))
    cache = {"isrc": {ISRC: [cd, hires]}, "search": {}, "manual": set()}
    target = QobuzTarget.__new__(QobuzTarget)

    assert target.resolve(source, cache) == (str(hires["id"]), "isrc")


def test_quality_survives_the_resolve_cache_round_trip(tmp_path):
    path = tmp_path / "qobuz_resolve_cache.json"
    cache = load_cache(str(path))
    cache["isrc"][ISRC] = [_normalized_track(qobuz_track(101, 16, 44.1, False)),
                           _normalized_track(qobuz_track(102, 24, 96.0, True))]
    cache["dirty"] = True

    save_cache(str(path), cache)
    reloaded = load_cache(str(path))

    assert [(row["bit_depth"], row["sampling_rate"], row["hires"])
            for row in reloaded["isrc"][ISRC]] == [(16, 44.1, False), (24, 96.0, True)]
