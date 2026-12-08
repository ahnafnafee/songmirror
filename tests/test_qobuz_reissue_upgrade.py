"""A remaster or reissue of the same recording is preferred over a CD edition."""

import datetime
import json

import pytest

from songmirror.engine.matching import track_key
from songmirror.engine.resolve_cache import MATCHING_CACHE_VERSION, load_cache, save_cache
from songmirror.engine.targets import qobuz
from songmirror.engine.targets.base import TargetAuthError, TargetTransientError
from songmirror.engine.targets.qobuz import QobuzTarget

TODAY = datetime.date(2026, 12, 8)
CD = {"bit_depth": 16, "sampling_rate": 44.1, "hires": False}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch):
    monkeypatch.setattr(qobuz, "polite_sleep", lambda *_: None)
    monkeypatch.setattr(qobuz, "_today", lambda: TODAY)


def row(cid, name, artist, album, isrc, duration, quality=CD):
    return {"id": cid, "name": name, "artist": artist, "artists": [artist], "album": album,
            "isrc": isrc, "duration_ms": duration, **quality}


def make_target(rows):
    target = QobuzTarget.__new__(QobuzTarget)
    target.calls = []

    def search(query, limit=20):
        target.calls.append(query)
        return list(rows)

    target._search = search
    return target


def source_of(cd, **extra):
    return {"id": "sp-" + cd["id"], "name": cd["name"], "artists": [cd["artist"]],
            "duration_ms": cd["duration_ms"], "isrc": cd["isrc"], **extra}


def cache_for(cd):
    return {"isrc": {cd["isrc"]: [cd]}, "search": {}, "manual": set()}


def key_of(cd):
    return track_key(cd["name"], cd["artist"])


HI = {"bit_depth": 24, "sampling_rate": 48, "hires": True}

# (name, artist, cd album, cd isrc, cd ms, upgrade album, upgrade isrc, upgrade ms, upgrade quality, accepted)
EXAMPLES = [
    ("New Slang", "The Shins", "Oh, Inverted World", "USSUB0311671", 231_000,
     "Oh, Inverted World", "USSUB2141506", 232_500, HI, True),
    ("Soul Meets Body", "Death Cab for Cutie", "Plans", "USAT20504676", 229_000,
     "Plans", "USAT21500056", 230_000,
     {"bit_depth": 24, "sampling_rate": 44.1, "hires": True}, True),
    ("Heartbeats", "José González", "Veneer", "SEVVX0300201", 160_000,
     "Veneer ", "SENAA2300104", 161_000,
     {"bit_depth": 24, "sampling_rate": 44.1, "hires": True}, True),
    ("Get Along", "Kenny Chesney", "Get Along", "USWB11800676", 195_000,
     "Get Along", "USWB11800677", 196_000, HI, True),
    ("Song for Someone", "U2", "Songs of Innocence", "GBUM71404682", 227_000,
     "Songs Of Surrender", "GBUM72204148", 225_000, HI, False),
]


@pytest.mark.parametrize("case", EXAMPLES, ids=[case[0] for case in EXAMPLES])
def test_the_brief_examples(case):
    name, artist, cd_album, cd_isrc, cd_ms, up_album, up_isrc, up_ms, quality, accepted = case
    cd = row("1001", name, artist, cd_album, cd_isrc, cd_ms)
    up = row("2002", name, artist, up_album, up_isrc, up_ms, quality)
    target = make_target([cd, up])
    cache = cache_for(cd)

    result = target.resolve(source_of(cd), cache)

    assert len(target.calls) == 1
    assert target.calls[0] == f"{name} {artist}"
    if accepted:
        assert result == ("2002", "isrc")
        record = cache["quality"][key_of(cd)]
        assert record["via"] == "reissue"
        assert record["id"] == "2002" and record["superseded_id"] == "1001"
        assert record["album"] == up_album
        assert record["isrc"] == up_isrc and record["bit_depth"] == 24
        assert cache["upgrade"][key_of(cd)] == {
            "checked": "2026-12-08", "id": "2002", "base": "1001", "duration_ms": cd_ms}
        assert cache["dirty"] is True
    else:
        assert result == ("1001", "isrc")
        assert cache["quality"][key_of(cd)]["via"] == "isrc"
        assert cache["upgrade"][key_of(cd)] == {
            "checked": "2026-12-08", "id": None, "base": "1001", "duration_ms": cd_ms}


def _scenario(**overrides):
    cd = row("1001", "New Slang", "The Shins", "Oh, Inverted World", "USSUB0311671", 231_000)
    fields = dict(name="New Slang", artist="The Shins", album="Oh, Inverted World",
                  isrc="USSUB2141506", duration=232_000, quality=HI)
    fields.update(overrides)
    up = row("2002", fields["name"], fields["artist"], fields["album"], fields["isrc"],
             fields["duration"], fields["quality"])
    return cd, up


def _resolved(up_overrides=None, source_extra=None):
    cd, up = _scenario(**(up_overrides or {}))
    target = make_target([cd, up])
    cache = cache_for(cd)
    return target.resolve(source_of(cd, **(source_extra or {})), cache), cache


@pytest.mark.parametrize("overrides", [
    {"artist": "The Shin Tribute Band", "quality": {"bit_depth": 24, "sampling_rate": 192, "hires": True}},
    {"artist": "Some Other Artist", "quality": {"bit_depth": 24, "sampling_rate": 192, "hires": True}},
    {"name": "New Slang (Live)", "quality": {"bit_depth": 24, "sampling_rate": 96, "hires": True}},
    {"album": "Live at the Roxy", "quality": {"bit_depth": 24, "sampling_rate": 96, "hires": True}},
    {"album": "Oh, Inverted World (Acoustic Sessions)"},
    {"album": "Songs (Taylor's Version)"},
    {"album": "Re-recording"},
    {"album": "Oh, Inverted World (Re-recording)"},
    {"name": "New Slang (Mono Mix)"},
    {"name": "New Slang (Stereo Mix)"},
    {"name": "New Slang (Remix)"},
    {"duration": 236_000},
    {"duration": 226_000},
    {"duration": None},
    {"name": "Old Slang"},
])
def test_ineligible_candidates_keep_the_cd(overrides):
    assert _resolved(overrides)[0] == ("1001", "isrc")


def test_a_source_album_with_the_same_marker_allows_the_candidate_album():
    result, _ = _resolved({"album": "Live at the Roxy"}, {"album": "Live at the Roxy"})
    assert result == ("2002", "isrc")


@pytest.mark.parametrize("duration, expected", [(236_000, "1001"), (233_000, "2002"), (235_000, "2002")])
def test_duration_gap_boundaries(duration, expected):
    assert _resolved({"duration": duration})[0][0] == expected


@pytest.mark.parametrize("title", [
    "New Slang (Remastered 2021)", "New Slang - 2021 Remaster", "New Slang [Deluxe Edition]",
    "New Slang (25th Anniversary)", "New Slang (Expanded Edition)", "New Slang (Reissue)",
])
def test_remaster_noise_in_the_title_is_allowed(title):
    assert _resolved({"name": title})[0] == ("2002", "isrc")


@pytest.mark.parametrize("overrides", [
    {"album": "Oh, Inverted World (Remastered)"},
    {"name": "New Slang (Deluxe Version)"},
])
def test_remaster_albums_and_deluxe_version_titles_are_eligible(overrides):
    assert _resolved(overrides)[0] == ("2002", "isrc")


def test_an_equal_resolution_is_not_an_upgrade():
    assert _resolved({"quality": CD})[0] == ("1001", "isrc")


def test_the_best_resolution_wins_then_the_score():
    cd, up = _scenario()
    better = dict(up, id="3003", bit_depth=24, sampling_rate=96, name="New Slang (Remastered)")
    target = make_target([cd, up, better])
    assert target.resolve(source_of(cd), cache_for(cd)) == ("3003", "isrc")


def _days_ago(days):
    return (TODAY - datetime.timedelta(days=days)).isoformat()


# The recording binding every cached upgrade entry carries (the CD pick and its duration).
BOUND = {"base": "1001", "duration_ms": 231_000}


@pytest.mark.parametrize("days, searches", [(0, 0), (29, 0), (31, 1)])
def test_cache_freshness(days, searches):
    cd, up = _scenario()
    target = make_target([cd, up])
    cache = cache_for(cd)
    cache["upgrade"] = {key_of(cd): {"checked": _days_ago(days), "id": "2002", **BOUND}}

    result = target.resolve(source_of(cd), cache)

    assert len(target.calls) == searches
    assert result == ("2002", "isrc")
    assert cache["upgrade"][key_of(cd)]["checked"] == (_days_ago(0) if searches else _days_ago(days))


def test_a_fresh_cached_upgrade_keeps_the_existing_quality_record():
    cd, up = _scenario()
    cache = cache_for(cd)
    record = {"id": "2002", "via": "reissue", "superseded_id": "1001", "album": "x"}
    cache["quality"] = {key_of(cd): dict(record)}
    cache["upgrade"] = {key_of(cd): {"checked": _days_ago(3), "id": "2002", **BOUND}}
    make_target([cd, up]).resolve(source_of(cd), cache)
    assert cache["quality"][key_of(cd)] == record


@pytest.mark.parametrize("days, searches", [(29, 0), (31, 1)])
def test_a_negative_result_is_cached_too(days, searches):
    cd, up = _scenario(quality=CD)
    target = make_target([cd, up])
    cache = cache_for(cd)
    source = source_of(cd)
    target.resolve(source, cache)
    assert cache["upgrade"][key_of(cd)] == {"checked": "2026-12-08", "id": None, **BOUND}
    assert len(target.calls) == 1

    cache["upgrade"][key_of(cd)]["checked"] = _days_ago(days)
    assert target.resolve(source, cache) == ("1001", "isrc")
    assert len(target.calls) == 1 + searches


def test_a_hires_pick_triggers_no_search_and_no_cache_entry():
    cd, up = _scenario()
    hires_cd = dict(cd, **HI)
    target = make_target([up])
    cache = cache_for(hires_cd)

    assert target.resolve(source_of(cd), cache) == ("1001", "isrc")
    target.prefetch([source_of(cd)], cache)

    assert target.calls == []
    assert "upgrade" not in cache or cache["upgrade"] == {}


def test_a_depth_only_hires_pick_is_not_upgraded():
    cd, up = _scenario()
    target = make_target([up])
    cache = cache_for(dict(cd, bit_depth=24, hires=None))
    target.resolve(source_of(cd), cache)
    assert target.calls == []


def test_a_manual_track_is_never_upgraded():
    cd, up = _scenario()
    target = make_target([cd, up])
    cache = cache_for(cd)
    cache["search"][key_of(cd)] = "9999"
    cache["manual"] = {key_of(cd)}
    assert target.resolve(source_of(cd), cache) == ("9999", "search")
    target.prefetch([source_of(cd)], cache)
    assert target.calls == []


def test_the_search_path_reuses_its_own_results():
    cd, up = _scenario()
    source = {"name": cd["name"], "artists": [cd["artist"]], "duration_ms": cd["duration_ms"]}
    target = make_target([cd, up])
    cache = {"isrc": {}, "search": {}, "manual": set()}

    assert target.resolve(source, cache) == ("2002", "search")

    assert len(target.calls) == 1
    assert cache["search"][key_of(cd)] == "1001"
    record = cache["quality"][key_of(cd)]
    assert record["via"] == "reissue" and record["superseded_id"] == "1001"
    assert cache["upgrade"][key_of(cd)]["id"] == "2002"
    # Served again from the caches without another search.
    assert target.resolve(source, cache) == ("2002", "search")
    assert len(target.calls) == 1


def test_a_search_pick_without_upgrade_is_recorded_via_search():
    cd, _ = _scenario()
    source = {"name": cd["name"], "artists": [cd["artist"]], "duration_ms": cd["duration_ms"]}
    cache = {"isrc": {}, "search": {}, "manual": set()}
    make_target([cd]).resolve(source, cache)
    assert cache["quality"][key_of(cd)]["via"] == "search"


def _upgraded():
    cd, up = _scenario()
    cache = cache_for(cd)
    cache["upgrade"] = {key_of(cd): {"checked": _days_ago(1), "id": "2002", **BOUND}}
    return cd, cache, source_of(cd)


def test_expected_ids_for_an_upgraded_track_is_only_the_upgrade():
    cd, cache, source = _upgraded()
    target = make_target([])
    assert target.expected_ids([source], {source["id"]: "1001"}, cache) == {source["id"]: {"2002"}}


def test_expected_ids_for_a_manual_upgraded_track_keeps_current_behaviour():
    cd, cache, source = _upgraded()
    cache["search"][key_of(cd)] = "9999"
    cache["manual"] = {key_of(cd)}
    out = make_target([]).expected_ids([source], {source["id"]: "9999"}, cache)
    assert out == {source["id"]: {"1001", "9999"}}


def test_expected_ids_for_a_non_upgraded_track_is_the_full_compatible_set_and_link():
    cd, cache, source = _upgraded()
    cache["upgrade"][key_of(cd)]["id"] = None
    out = make_target([]).expected_ids([source], {source["id"]: "7777"}, cache)
    assert out == {source["id"]: {"1001", "7777"}}
    cache["upgrade"].clear()
    assert make_target([]).expected_ids([source], {}, cache) == {source["id"]: {"1001"}}


def test_validate_link_redirects_to_the_upgrade():
    cd, cache, source = _upgraded()
    target = make_target([])
    assert target.validate_link(source, "1001", cache) == ("2002", "link")
    cache["upgrade"][key_of(cd)]["id"] = None
    assert target.validate_link(source, "1001", cache) == ("1001", "link")
    cache["upgrade"].clear()
    assert target.validate_link(source, "1001", cache) == ("1001", "link")


def test_validate_link_leaves_a_manual_track_alone():
    cd, cache, source = _upgraded()
    cache["search"][key_of(cd)] = "9999"
    cache["manual"] = {key_of(cd)}
    assert make_target([]).validate_link(source, "9999", cache) == ("9999", "link")


def test_superseded_ids_maps_the_source_to_the_cd_id():
    cd, cache, source = _upgraded()
    target = make_target([])
    assert target.superseded_ids([source], cache) == {source["id"]: {"1001"}}
    cache["manual"] = {key_of(cd)}
    cache["search"][key_of(cd)] = "9999"
    assert target.superseded_ids([source], cache) == {}


def test_superseded_ids_falls_back_to_a_search_hit_then_the_quality_record():
    cd, cache, source = _upgraded()
    cache["isrc"] = {}
    cache["search"][key_of(cd)] = "1001"
    cache["quality"] = {key_of(cd): {"id": "1001", **CD, "via": "search"}}
    target = make_target([])
    assert target.superseded_ids([source], cache) == {source["id"]: {"1001"}}
    cache["quality"] = {key_of(cd): {"id": "2002", "via": "reissue", "superseded_id": "1001"}}
    assert target.superseded_ids([source], cache) == {source["id"]: {"1001"}}
    # Without any base pick the cached entry cannot be tied to a recording.
    cache["search"] = {}
    assert target.superseded_ids([source], cache) == {}
    cache["quality"] = {}
    assert target.superseded_ids([source], cache) == {}


def test_superseded_ids_ignores_tracks_without_an_upgrade():
    cd, cache, source = _upgraded()
    cache["upgrade"][key_of(cd)]["id"] = None
    assert make_target([]).superseded_ids([source], cache) == {}


def test_prefetch_checks_an_already_synced_track():
    cd, up = _scenario()
    target = make_target([cd, up])
    cache = cache_for(cd)

    target.prefetch([source_of(cd)], cache)

    assert target.calls == ["New Slang The Shins"]
    assert cache["upgrade"][key_of(cd)] == {"checked": "2026-12-08", "id": "2002", **BOUND}
    record = cache["quality"][key_of(cd)]
    assert record["via"] == "reissue" and record["superseded_id"] == "1001"
    assert record["album"] == "Oh, Inverted World" and cache["dirty"] is True
    # A second pass inside the freshness window does not search again.
    target.prefetch([source_of(cd)], cache)
    assert len(target.calls) == 1


def test_prefetch_with_no_eligible_upgrade_caches_the_negative():
    cd, up = _scenario(artist="Somebody Else")
    target = make_target([cd, up])
    cache = cache_for(cd)
    target.prefetch([source_of(cd)], cache)
    assert cache["upgrade"][key_of(cd)] == {"checked": "2026-12-08", "id": None, **BOUND}


def test_prefetch_skips_tracks_without_a_pick():
    cd, up = _scenario()
    target = make_target([up])
    cache = {"isrc": {cd["isrc"]: []}, "search": {}, "manual": set()}
    target.prefetch([source_of(cd)], cache)
    assert target.calls == []


def test_prefetch_respects_should_continue():
    cd, up = _scenario()
    target = make_target([cd, up])
    cache = cache_for(cd)
    target.prefetch([source_of(cd)], cache, should_continue=lambda: "stop")
    assert target.calls == []


def test_prefetch_uses_a_cached_search_pick_when_there_is_no_isrc():
    cd, up = _scenario()
    source = {"id": "sp-1", "name": cd["name"], "artists": [cd["artist"]], "duration_ms": cd["duration_ms"]}
    target = make_target([cd, up])
    cache = {"isrc": {}, "search": {key_of(cd): "1001"}, "manual": set(),
             "quality": {key_of(cd): {"id": "1001", **CD, "via": "search"}}}
    target.prefetch([source], cache)
    assert cache["upgrade"][key_of(cd)]["id"] == "2002"


def test_prefetch_leaves_a_hires_search_pick_alone():
    cd, up = _scenario()
    source = {"id": "sp-1", "name": cd["name"], "artists": [cd["artist"]], "duration_ms": cd["duration_ms"]}
    target = make_target([cd, up])
    cache = {"isrc": {}, "search": {key_of(cd): "1001"}, "manual": set(),
             "quality": {key_of(cd): {"id": "1001", **HI, "via": "search"}}}
    target.prefetch([source], cache)
    assert target.calls == []


def test_the_upgrade_section_round_trips(tmp_path):
    path = tmp_path / "qobuz_resolve_cache.json"
    cache = load_cache(str(path))
    entry = {"checked": "2026-12-08", "id": "2002"}
    cache["upgrade"]["a|b"] = entry
    cache["upgrade"]["c|d"] = {"checked": "2026-12-08", "id": None}
    cache["dirty"] = True

    save_cache(str(path), cache)

    assert json.loads(path.read_text(encoding="utf-8"))["upgrade"]["a|b"] == entry
    assert load_cache(str(path))["upgrade"] == {"a|b": entry, "c|d": {"checked": "2026-12-08", "id": None}}


def test_a_cache_without_upgrades_writes_no_upgrade_key(tmp_path):
    path = tmp_path / "qobuz_resolve_cache.json"
    cache = load_cache(str(path))
    cache["search"]["a|b"] = "1"
    cache["dirty"] = True
    save_cache(str(path), cache)
    assert "upgrade" not in json.loads(path.read_text(encoding="utf-8"))


def test_a_matching_version_migration_drops_upgrade(tmp_path):
    path = tmp_path / "qobuz_resolve_cache.json"
    path.write_text(json.dumps({
        "matching_version": 0, "isrc": {}, "search": {}, "manual": [],
        "upgrade": {"a|b": {"checked": "2026-12-08", "id": "1"}},
    }), encoding="utf-8")
    assert load_cache(str(path))["upgrade"] == {}


def test_a_malformed_upgrade_section_is_ignored(tmp_path):
    path = tmp_path / "qobuz_resolve_cache.json"
    base = {"matching_version": MATCHING_CACHE_VERSION, "isrc": {}, "search": {}, "manual": []}
    path.write_text(json.dumps({**base, "upgrade": ["bad"]}), encoding="utf-8")
    assert load_cache(str(path))["upgrade"] == {}
    good = {"checked": "2026-12-08", "id": None}
    path.write_text(json.dumps({**base, "upgrade": {
        "ok|a": good, "bad|a": "x", "bad|b": {"id": 5, "checked": "2026-12-08"}, "bad|c": {"id": "1"},
    }}), encoding="utf-8")
    assert load_cache(str(path))["upgrade"] == {"ok|a": good}


def test_concurrent_upgrade_entries_merge_per_key(tmp_path):
    path = tmp_path / "qobuz_resolve_cache.json"
    first, second = load_cache(str(path)), load_cache(str(path))
    first["upgrade"]["a|a"] = {"checked": "2026-12-08", "id": "1"}
    first["dirty"] = True
    second["upgrade"]["b|b"] = {"checked": "2026-12-08", "id": None}
    second["dirty"] = True
    save_cache(str(path), first)
    save_cache(str(path), second)
    assert set(load_cache(str(path))["upgrade"]) == {"a|a", "b|b"}


def test_upgrade_is_not_inherited_from_a_sibling(tmp_path):
    sibling = tmp_path / "other.json"
    sibling.write_text(json.dumps({
        "matching_version": MATCHING_CACHE_VERSION, "isrc": {}, "search": {}, "manual": [],
        "upgrade": {"a|b": {"checked": "2026-12-08", "id": "1"}},
    }), encoding="utf-8")
    cache = load_cache(str(tmp_path / "mine.json"), fallbacks=[str(sibling)], provider="qobuz")
    assert cache["upgrade"] == {}


def _hires_pick_with_stale_upgrade():
    """The ISRC data was refreshed and now points at a hi-res edition."""
    cd, up = _scenario()
    hires_cd = dict(cd, **HI)
    cache = cache_for(hires_cd)
    cache["upgrade"] = {key_of(cd): {"checked": _days_ago(1), "id": "2002"}}
    cache["quality"] = {key_of(cd): {"id": "2002", "via": "reissue", "superseded_id": "1001", "album": "x"}}
    return hires_cd, cache, source_of(cd)


def test_a_hires_isrc_pick_voids_a_cached_upgrade_for_expected_ids_and_links():
    cd, cache, source = _hires_pick_with_stale_upgrade()
    target = make_target([])
    assert target.expected_ids([source], {source["id"]: "7777"}, cache) == {source["id"]: {"1001", "7777"}}
    assert target.validate_link(source, "1001", cache) == ("1001", "link")
    assert target.superseded_ids([source], cache) == {}


def test_resolve_drops_a_stale_upgrade_when_the_pick_is_hires():
    cd, cache, source = _hires_pick_with_stale_upgrade()
    target = make_target([])
    cache["dirty"] = False

    assert target.resolve(source, cache) == ("1001", "isrc")

    assert key_of(cd) not in cache["upgrade"]
    assert cache["dirty"] is True
    assert cache["quality"][key_of(cd)]["id"] == "1001" and cache["quality"][key_of(cd)]["via"] == "isrc"
    assert target.calls == []


def test_prefetch_drops_a_stale_upgrade_when_the_pick_is_hires():
    cd, cache, source = _hires_pick_with_stale_upgrade()
    target = make_target([])
    cache["dirty"] = False

    target.prefetch([source], cache)

    assert key_of(cd) not in cache["upgrade"]
    assert cache["dirty"] is True
    assert cache["quality"][key_of(cd)]["id"] == "1001"
    assert target.calls == []


def test_superseded_ids_skips_a_track_whose_pick_is_the_upgrade_itself():
    cd, cache, source = _upgraded()
    cache["isrc"] = {cd["isrc"]: [dict(cd, id="2002", **HI)]}
    assert make_target([]).superseded_ids([source], cache) == {}


def _raising_target(rows):
    target = make_target(rows)
    good = target._search

    def search(query, limit=20):
        if target.broken:
            target.calls.append(query)
            raise TargetTransientError("qobuz hiccup")
        return good(query, limit)

    target.broken = True
    target._search = search
    return target


def test_a_transient_upgrade_search_error_does_not_fail_the_pass_and_is_retried():
    cd, up = _scenario()
    target = _raising_target([cd, up])
    cache = cache_for(cd)
    source = source_of(cd)

    target.prefetch([source], cache)

    assert not cache.get("upgrade")
    assert not cache.get("dirty")
    assert target.resolve(source, cache) == ("1001", "isrc")
    assert len(target.calls) == 2  # prefetch and resolve each tried
    target.broken = False
    target.prefetch([source], cache)
    assert cache["upgrade"][key_of(cd)]["id"] == "2002"


def test_a_transient_upgrade_error_keeps_the_previous_answer():
    cd, up = _scenario()
    target = _raising_target([cd, up])
    cache = cache_for(cd)
    cache["upgrade"] = {key_of(cd): {"checked": _days_ago(40), "id": "2002", **BOUND}}
    assert target.resolve(source_of(cd), cache) == ("2002", "isrc")
    assert cache["upgrade"][key_of(cd)]["checked"] == _days_ago(40)


def test_a_transient_upgrade_error_ignores_an_entry_for_another_recording():
    cd, up = _scenario()
    target = _raising_target([cd, up])
    cache = cache_for(cd)
    cache["upgrade"] = {key_of(cd): {"checked": _days_ago(40), "id": "2002",
                                     "base": "7777", "duration_ms": 231_000}}
    assert target.resolve(source_of(cd), cache) == ("1001", "isrc")
    assert cache["upgrade"][key_of(cd)]["base"] == "7777"


def test_an_auth_error_in_the_upgrade_search_still_propagates():
    cd, up = _scenario()
    target = make_target([cd, up])

    def search(query, limit=20):
        raise TargetAuthError("denied")

    target._search = search
    with pytest.raises(TargetAuthError):
        target.prefetch([source_of(cd)], cache_for(cd))


def test_a_cached_upgrade_is_reused_for_the_same_recording_without_searching():
    cd, up = _scenario()
    target = make_target([cd, up])
    cache = cache_for(cd)
    cache["upgrade"] = {key_of(cd): {"checked": _days_ago(1), "id": "2002", "base": "1001",
                                     "duration_ms": 233_000}}
    assert target.resolve(source_of(cd), cache) == ("2002", "isrc")
    assert target.calls == []


def test_a_legacy_entry_without_a_base_is_rechecked_once():
    cd, up = _scenario()
    target = make_target([cd, up])
    cache = cache_for(cd)
    cache["upgrade"] = {key_of(cd): {"checked": _days_ago(1), "id": "2002"}}
    source = source_of(cd)
    assert target._upgrade_id(source, cache) is None
    target.prefetch([source], cache)
    assert len(target.calls) == 1
    assert cache["upgrade"][key_of(cd)] == {"checked": "2026-12-08", "id": "2002", **BOUND}
    target.prefetch([source], cache)
    assert len(target.calls) == 1


def test_a_different_recording_with_the_same_key_does_not_inherit_the_upgrade():
    cd, cache, source = _upgraded()
    other = row("1003", cd["name"], cd["artist"], "Oh, Inverted World (Live)", "USXXX0000001", 261_000)
    cache["isrc"][other["isrc"]] = [other]
    second = source_of(other)
    target = make_target([])

    assert target._upgrade_id(source, cache) == "2002"
    assert target._upgrade_id(second, cache) is None
    assert target.expected_ids([second], {}, cache) == {second["id"]: {"1003"}}
    assert target.validate_link(second, "1003", cache) == ("1003", "link")
    assert target.superseded_ids([second], cache) == {}
    assert target.resolve(second, cache) == ("1003", "isrc")
    assert target.calls == [f"{cd['name']} {cd['artist']}"]  # rechecked, not reused


@pytest.mark.parametrize("entry_ms, track_ms, fits", [
    (231_000, 235_000, True), (231_000, 236_000, False), (None, None, True),
    (None, 231_000, False), (231_000, None, False), (0, None, True),
])
def test_entry_fits_compares_the_binding_durations(entry_ms, track_ms, fits):
    entry = {"checked": "2026-12-08", "id": "2002", "base": "1001", "duration_ms": entry_ms}
    assert QobuzTarget._entry_fits(entry, {"duration_ms": track_ms}, {"id": "1001"}) is fits
    assert QobuzTarget._entry_fits(entry, {"duration_ms": track_ms}, {"id": "1002"}) is False
    assert QobuzTarget._entry_fits(entry, {"duration_ms": track_ms}, None) is False


def test_forget_rejected_upgrade_turns_the_entry_negative_and_restores_the_base():
    cd, up = _scenario()
    target = make_target([cd, up])
    cache = cache_for(cd)
    source = source_of(cd)
    target.prefetch([source], cache)
    assert target._upgrade_id(source, cache) == "2002"
    cache["dirty"] = False

    target.forget_rejected_upgrade(source, "9999", cache)  # not the cached id: no-op
    assert target._upgrade_id(source, cache) == "2002" and cache["dirty"] is False

    target.forget_rejected_upgrade(source, "2002", cache)

    assert cache["upgrade"][key_of(cd)] == {"checked": "2026-12-08", "id": None, **BOUND}
    assert cache["dirty"] is True
    assert target._upgrade_id(source, cache) is None
    assert target.expected_ids([source], {}, cache) == {source["id"]: {"1001"}}
    assert cache["quality"][key_of(cd)]["via"] == "isrc" and cache["quality"][key_of(cd)]["id"] == "1001"
    target.prefetch([source], cache)  # not retried inside the recheck window
    assert len(target.calls) == 1


SEARCH_BASE = {"id": "1001", "bit_depth": 16, "sampling_rate": 44.1, "hires": False, "isrc": None,
               "via": "search"}


def test_a_lapsed_upgrade_of_a_text_search_pick_restores_the_base_record():
    cd, up = _scenario()
    source = {"id": "sp-1", "name": cd["name"], "artists": [cd["artist"]], "duration_ms": cd["duration_ms"]}
    target = make_target([cd, up])
    cache = {"isrc": {}, "search": {key_of(cd): "1001"}, "manual": set(),
             "quality": {key_of(cd): dict(SEARCH_BASE)}}
    target.prefetch([source], cache)
    assert cache["quality"][key_of(cd)]["via"] == "reissue"
    assert cache["quality"][key_of(cd)]["base"] == SEARCH_BASE

    lapsed = make_target([cd])
    cache["upgrade"][key_of(cd)]["checked"] = _days_ago(31)
    lapsed.prefetch([source], cache)

    assert cache["quality"][key_of(cd)] == SEARCH_BASE
    assert len(lapsed.calls) == 1
    assert QobuzTarget._search_pick(cache, key_of(cd)) == SEARCH_BASE
    cache["upgrade"][key_of(cd)]["checked"] = _days_ago(31)
    lapsed.prefetch([source], cache)
    assert len(lapsed.calls) == 2


def test_a_lapsed_legacy_reissue_record_without_a_base_is_not_deleted():
    cd, _ = _scenario()
    source = {"id": "sp-1", "name": cd["name"], "artists": [cd["artist"]], "duration_ms": cd["duration_ms"]}
    cache = {"isrc": {}, "search": {key_of(cd): "1001"}, "manual": set(),
             "quality": {key_of(cd): {"id": "2002", "via": "reissue", "superseded_id": "1001"}},
             "upgrade": {key_of(cd): {"checked": _days_ago(31), "id": "2002"}}}
    make_target([cd]).prefetch([source], cache)
    assert QobuzTarget._search_pick(cache, key_of(cd)) == {
        "id": "1001", "bit_depth": None, "sampling_rate": None, "hires": None, "isrc": None, "via": "search"}


def test_a_higher_sampling_rate_at_cd_depth_is_an_upgrade():
    """16/48 outranks 16/44.1 even though Qobuz does not flag it hi-res (owner ruling)."""
    result, cache = _resolved({"quality": {"bit_depth": 16, "sampling_rate": 48, "hires": False}})
    assert result == ("2002", "isrc")
    assert cache["quality"][next(iter(cache["quality"]))]["via"] == "reissue"


def test_an_equal_resolution_candidate_is_not_an_upgrade():
    result, _ = _resolved({"quality": {"bit_depth": 16, "sampling_rate": 44.1, "hires": False}})
    assert result == ("1001", "isrc")
