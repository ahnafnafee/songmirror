"""A target may deliberately replace an entry with a better edition.

``superseded`` entries must not satisfy their source track by title key, and
are only removed once the replacement is already on the destination (a swap is
two passes: add the new edition, then remove the old one).
"""

from songmirror.engine import archive
from songmirror.engine.matching import compute_diff
from songmirror.engine.targets.base import _ordered_current_matches, mirror_pair


def _src(sid, name="New Slang", artist="The Shins", added="2020"):
    return {"id": sid, "name": name, "artists": [artist], "artist": artist,
            "duration_ms": 1000, "added_at": added}


def _tgt(tid, name="New Slang", artist="The Shins"):
    return {"id": tid, "name": name, "artists": [artist], "artist": artist, "duration_ms": 1000}


def _id(track):
    return track["id"]


def _diff(sources, targets, expected, **kw):
    to_add, to_remove = compute_diff(sources, targets, expected, _id, **kw)
    return [t["id"] for t in to_add], [t["id"] for t in to_remove]


def test_none_superseded_matches_omitting_it():
    sources = [_src("s1"), _src("s2", "Caring Is Creepy"), _src("s3", "Phantom Limb"),
               _src("s4", "Sleeping Lessons")]
    targets = [_tgt("keyed"), _tgt("c2", "Caring Is Creepy"),  # key fallback
               _tgt("fz", "Phantom Limbs"),  # fuzzy protection
               _tgt("tr", "Sleeping Lessons (Live)"),  # trusted pair
               _tgt("stray", "Unrelated Song", "Other")]
    expected = {"s4": {"tr"}}
    kw = {"trusted": {("s4", "tr")}}
    base = _diff(sources, targets, expected, **kw)
    assert _diff(sources, targets, expected, superseded=None, **kw) == base
    assert _diff(sources, targets, expected, superseded={}, **kw) == base
    assert _diff(sources, targets, expected, superseded={"other": {"keyed"}}, **kw) == base
    assert base == (["s3"], ["stray"])


def test_superseded_entry_does_not_block_the_add_or_get_removed_early():
    sources = [_src("s1")]
    targets = [_tgt("cd")]
    to_add, to_remove = _diff(sources, targets, {"s1": {"hr"}}, superseded={"s1": {"cd"}},
                              replacements={"s1": {"hr"}})
    assert to_add == ["s1"] and to_remove == []


def test_replacement_present_adds_nothing_and_removes_the_superseded_entry():
    sources = [_src("s1")]
    targets = [_tgt("cd"), _tgt("hr")]
    to_add, to_remove = _diff(sources, targets, {"s1": {"hr"}}, superseded={"s1": {"cd"}},
                              replacements={"s1": {"hr"}})
    assert to_add == [] and to_remove == ["cd"]


def test_superseded_ids_are_compared_as_strings():
    targets = [_tgt(111), _tgt(222)]
    to_add, to_remove = _diff([_src("s1")], targets, {"s1": {222}}, superseded={"s1": {"111"}},
                              replacements={"s1": {"222"}})
    assert to_add == [] and to_remove == [111]


def test_an_original_song_match_does_not_retire_the_superseded_entry_or_the_add():
    sources = [_src("s1")]
    targets = [_tgt("cd"), _tgt("orig", "New Slang (Original Demo)")]
    kw = {"superseded": {"s1": {"cd"}}, "replacements": {"s1": {"up"}},
          "trusted": {("s1", "orig")}}
    to_add, to_remove = _diff(sources, targets, {"s1": {"orig"}}, **kw)
    assert to_add == ["s1"] and to_remove == []
    # Once the replacement is present too, the old edition is retired as before.
    targets.append(_tgt("up"))
    to_add, to_remove = _diff(sources, targets, {"s1": {"orig", "up"}}, **kw)
    assert to_add == [] and to_remove == ["cd"]


def test_another_source_with_the_same_key_still_protects_the_superseded_entry():
    sources = [_src("s1"), _src("s2")]
    targets = [_tgt("cd"), _tgt("hr")]
    to_add, to_remove = _diff(sources, targets, {"s1": {"hr"}}, superseded={"s1": {"cd"}},
                              replacements={"s1": {"hr"}})
    assert to_add == [] and to_remove == []


def test_ordered_current_matches_skips_the_superseded_entry():
    source = _src("s1")
    targets = [_tgt("cd"), _tgt("hr")]
    plain = _ordered_current_matches([source], targets, {"s1": {"hr"}}, _id)
    assert plain[id(source)][1][0] == 0  # the key fallback picks the first entry
    skipped = _ordered_current_matches([source], targets, {"s1": {"hr"}}, _id,
                                       superseded={"s1": {"cd"}})
    assert skipped[id(source)][0] == "hr"
    only_cd = _ordered_current_matches([source], [_tgt("cd")], {"s1": {"hr"}}, _id,
                                       superseded={"s1": {"cd"}})
    assert only_cd == {}


class SwapTarget:
    source = tag = name = "qobuz"

    def __init__(self, ids):
        self.ids = list(ids)
        self.added, self.removed = [], []

    def playlist_tracks(self, _playlist):
        return [_tgt(i) for i in self.ids]

    def track_id(self, track):
        return track["id"]

    def expected_ids(self, tracks, _links, _cache):
        return {t["id"]: {"hr"} for t in tracks}

    def superseded_ids(self, tracks, _cache):
        return {t["id"]: {"cd"} for t in tracks}

    def prefetch(self, _tracks, _cache):
        pass

    def native_isrc_map(self, _cache):
        return {}

    def resolve(self, _track, _cache):
        return "hr", "search"

    def add(self, _playlist, ids):
        self.added.extend(ids)
        self.ids.extend(ids)

    def remove(self, _playlist, raw):
        self.removed.append(raw["id"])
        self.ids.remove(raw["id"])


def _pass(conn, target):
    return mirror_pair(
        target, [_src("s1")], {"name": "Mix"}, {"id": "mix"},
        {"isrc": {}, "search": {}, "dirty": False}, conn, execute=True,
        max_removals=25, max_adds=200, source_key="tidal", source_name="Tidal")


def test_mirror_pair_swaps_the_edition_over_two_passes(tmp_path):
    conn = archive.connect(str(tmp_path / "s.db"))
    target = SwapTarget(["cd"])
    _pass(conn, target)
    assert target.added == ["hr"] and target.removed == [], "the CD stays until hi-res exists"
    assert target.ids == ["cd", "hr"]
    _pass(conn, target)
    assert target.removed == ["cd"] and target.ids == ["hr"]
    _pass(conn, target)
    assert target.added == ["hr"] and target.removed == ["cd"], "steady state"
    conn.close()


def test_a_rejected_upgrade_is_forgotten_so_the_base_edition_is_added_next(tmp_path, monkeypatch):
    import datetime

    from songmirror.engine.matching import track_key
    from songmirror.engine.targets import qobuz
    from songmirror.engine.targets.qobuz import QobuzTarget

    monkeypatch.setattr(qobuz, "polite_sleep", lambda *_: None)
    monkeypatch.setattr(qobuz, "_today", lambda: datetime.date(2026, 12, 8))
    cd = {"id": "1001", "name": "New Slang", "artist": "The Shins", "artists": ["The Shins"],
          "album": "Oh, Inverted World", "isrc": "USSUB0311671", "duration_ms": 1000,
          "bit_depth": 16, "sampling_rate": 44.1, "hires": False}
    key = track_key("New Slang", "The Shins")
    cache = {"isrc": {cd["isrc"]: [cd]}, "search": {}, "manual": set(), "dirty": False,
             "upgrade": {key: {"checked": "2026-12-05", "id": "2002", "base": "1001", "duration_ms": 1000}}}
    source = dict(_src("s1"), isrc=cd["isrc"])

    class RejectingQobuz(QobuzTarget):
        def __init__(self):
            self.added, self.accept = [], False

        def playlist_tracks(self, _playlist):
            return []

        def prefetch(self, _tracks, _cache, **_kw):
            pass

        def add(self, _playlist, ids):
            self.added.append(list(ids))
            return list(ids) if self.accept else []

    target = RejectingQobuz()
    conn = archive.connect(str(tmp_path / "s.db"))

    def run():
        return mirror_pair(
            target, [source], {"name": "Mix"}, {"id": "mix"}, cache, conn, execute=True,
            max_removals=25, max_adds=200, source_key="tidal", source_name="Tidal")

    run()
    assert target.added == [["2002"]]
    assert cache["upgrade"][key]["id"] is None
    target.accept = True
    run()
    assert target.added == [["2002"], ["1001"]]
    conn.close()
