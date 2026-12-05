"""Unit tests for strict original-song fallback matching rules."""

from __future__ import annotations

import time

import pytest

from songmirror.engine.original_match import (
    find_original,
    original_queries,
    parse_title,
    pick_original,
    same_artist,
)
from songmirror.engine.targets.base import MirrorTarget


class FakeSearchTarget(MirrorTarget):
    name = "Fake"
    tag = "fake"
    source = "apple"
    provider = "apple"
    cache_file = None

    def __init__(self, candidates=None, *, responder=None):
        self._candidates = list(candidates or [])
        self._responder = responder
        self.queries: list[tuple[str, int]] = []

    def search_candidates(self, query, *, limit=5):
        self.queries.append((query, limit))
        if self._responder is not None:
            return list(self._responder(query))[:limit]
        return list(self._candidates)[:limit]


def _cand(name: str, artist: str, cid: str = "1", *, album: str | None = None) -> dict:
    item = {"id": cid, "name": name, "artist": artist}
    if album is not None:
        item["album"] = album
    return item


def _match(title: str, artist: str, candidates: list[dict]) -> str | None:
    target = FakeSearchTarget(candidates)
    return find_original(target, {"name": title, "artists": [artist]})


def test_slowed_reverb_upload_maps_to_original():
    cands = [
        _cand("Bad Karma (Slowed)", "Axel Thesleff", "slow"),
        _cand("Bad Karma", "Axel Thesleff", "orig"),
    ]
    assert _match("bad karma (slowed + reverb)", "axel thesleff", cands) == "orig"
    assert _match("bad karma slowed + reverb", "axel thesleff", cands) == "orig"
    assert (
        _match(
            "axel thesleff - bad karma (slow + reverb + bass boosted)",
            "SomeFanChannel",
            [_cand("Bad Karma", "Axel Thesleff", "orig")],
        )
        == "orig"
    )
    assert (
        _match(
            "axel thesleff - bad karma (slow + reverb + bass boosted)",
            "SomeFanChannel",
            [_cand("Bad Karma (Slowed)", "SomeFanChannel", "bad")],
        )
        is None
    )
    assert (
        _match(
            "Without Me (Illenium Remix)",
            "Halsey",
            [_cand("Without Me", "Halsey", "orig")],
        )
        == "orig"
    )
    assert (
        _match(
            "X Gon' Give It to Ya (slowed)",
            "DMX",
            [_cand("X Gon' Give It to Ya", "DMX", "orig")],
        )
        == "orig"
    )


@pytest.mark.parametrize(
    "variant_name",
    [
        "Bad Karma (Bass Boosted)",
        "Bad Karma - Boosted",
        "Bad Karma (Reverbed)",
        "Bad Karma (Remixed)",
        "Bad Karma (Piano Version)",
        "Bad Karma (Orchestral Version)",
        "Bad Karma (Club Mix)",
        "Bad Karma (Live)",
        "Bad Karma - Sped Up",
        "Bad Karma (Acoustic)",
        "Bad Karma (Nightcore)",
        "Bad Karma (Piyano Versiyon)",
        "Bad Karma (Versión Acústica)",
        "Bad Karma (Reprise)",
        "Bad Karma (Reimagined)",
        "Bad Karma (Jersey Club)",
        "Bad Karma - Senfonik",
        "Bad Karma (Slowed)",
    ],
)
def test_other_recordings_are_rejected(variant_name):
    assert (
        _match(
            "bad karma (slowed + reverb)",
            "axel thesleff",
            [_cand(variant_name, "Axel Thesleff", "v1")],
        )
        is None
    )


def test_other_recordings_hidden_in_ok_tag_are_rejected():
    assert (
        _match(
            "Queen - Bohemian Rhapsody",
            "FanChannel",
            [_cand('Bohemian Rhapsody (From "Live Aid")', "Queen", "v1")],
        )
        is None
    )
    assert (
        _match(
            "If I Can Dream",
            "Elvis Presley",
            [_cand("If I Can Dream (with the Royal Philharmonic Orchestra)", "Elvis Presley", "v1")],
        )
        is None
    )
    assert (
        _match(
            "Yellow",
            "Coldplay",
            [_cand("Yellow (From The Spotify Sessions)", "Coldplay", "v1")],
        )
        is None
    )
    assert (
        _match(
            "Nine Inch Nails - Hurt",
            "FanChannel",
            [_cand("Hurt (with Johnny Cash) [Live]", "Nine Inch Nails", "v1")],
        )
        is None
    )
    assert (
        _match(
            "Song (Illenium Remix)",
            "Adele",
            [_cand("Song (Remix)", "Adele", "v1")],
        )
        is None
    )
    assert (
        _match(
            "Song (Live at Wembley 1986)",
            "Queen",
            [_cand("Song (Live)", "Queen", "v1")],
        )
        is None
    )
    assert (
        _match(
            "Song (Live at Wembley 1986)",
            "Queen",
            [_cand("Song (Live at Wembley 1986)", "Queen", "exact-live")],
        )
        == "exact-live"
    )


def test_fan_channel_without_artist_in_title_stays_missing():
    assert (
        _match(
            "Bad Karma (slowed + reverb)",
            "RandomFanUploads",
            [_cand("Bad Karma", "Axel Thesleff", "orig")],
        )
        is None
    )
    assert (
        _match(
            "Video Games (slowed)",
            "7clouds",
            [_cand("Video Games", "Lana Del Rey", "orig")],
        )
        is None
    )


def test_cover_maps_only_when_title_names_original_artist():
    # Cover upload without original artist in title stays missing
    assert (
        _match(
            "B.Y.O.B. (cover)",
            "AcousticCoverGuy",
            [_cand("B.Y.O.B.", "System Of A Down", "orig")],
        )
        is None
    )
    # Cover upload naming original artist maps to the original
    assert (
        _match(
            "System of a Down - B.Y.O.B. (Cello Cover)",
            "CelloCoverChannel",
            [_cand("B.Y.O.B.", "System Of A Down", "orig")],
        )
        == "orig"
    )
    assert (
        _match(
            "Adele - Hello (cover)",
            "Jane Doe",
            [_cand("Hello", "Adele", "orig")],
        )
        == "orig"
    )


@pytest.mark.parametrize(
    ("yt_title", "artist", "cand_title", "expected"),
    [
        ("Another Brick in the Wall Part 1", "Pink Floyd", "Another Brick in the Wall Part 2", None),
        ("Another Brick in the Wall (Part 1)", "Pink Floyd", "Another Brick in the Wall (Part 2)", None),
        ("Another Brick in the Wall Part 1", "Pink Floyd", "Another Brick In the Wall, Pt. 1", "1"),
        ("Kara Sevda Part I", "X Band", "Kara Sevda Part II", None),
        ("Seni Seviyorum (slowed)", "Tarkan", "Seni Sevmiyorum", None),
        ("Seni Ben Sevmedim (sped up)", "Tarkan", "Ben Seni Sevmedim", None),
        ("Faded", "Alan Walker", "Fade", None),
        ("Hello", "Adele", "Hell", None),
        ("Song (Pervane)", "Tarlan", "Song (Başka)", None),
        ("Superstar (Live Your Life)", "T.I.", "Superstar", None),
        ("Song (We Love Music)", "Queen", "Song", None),
        ("Song (We Love Music)", "Queen", "Song (We Love Music)", "1"),
        ("Song - Part 2", "Queen", "Song", None),
        ("Song - Part 2", "Queen", "Song - Part 2", "1"),
        ("Queen - Song - Part 2", "Queen", "Song - Part 2", "1"),
    ],
)
def test_different_part_or_near_title_is_rejected(yt_title, artist, cand_title, expected):
    assert _match(yt_title, artist, [_cand(cand_title, artist, "1")]) == expected


@pytest.mark.parametrize(
    ("yt_title", "artist", "candidates", "expected"),
    [
        ("Live Forever", "Oasis", [_cand("Live Forever (Live)", "Oasis", "live"), _cand("Live Forever", "Oasis", "orig")], "orig"),
        ("Live Forever", "Oasis", [_cand("Live Forever (Live)", "Oasis", "live")], None),
        ("Let Me Live", "Queen", [_cand("Let Me Live", "Queen", "orig")], "orig"),
        ("Video Games", "Lana Del Rey", [_cand("Video Games", "Lana Del Rey", "orig")], "orig"),
        ("Lana Del Rey - Video Games (slowed)", "FanChannel", [_cand("Video Games", "Lana Del Rey", "orig")], "orig"),
        ("Take It Slow", "Band X", [_cand("Take It", "Band X", "wrong")], None),
        ("Axel Thesleff - Love Me Slow (lyrics)", "FanChannel", [_cand("Love Me", "Axel Thesleff", "wrong")], None),
        ("Sweet Music", "Band X", [_cand("Sweet", "Band X", "wrong"), _cand("Sweet Music", "Band X", "orig")], "orig"),
        ("Sweet Music", "Band X", [_cand("Sweet", "Band X", "wrong")], None),
        ("Relax", "Frankie Goes to Hollywood", [_cand("Relax (Come Fighting)", "Frankie Goes to Hollywood", "wrong")], None),
        ("Matrix", "Some Artist", [_cand("Matrix", "Some Artist", "orig")], "orig"),
    ],
)
def test_title_words_that_look_like_versions_stay(yt_title, artist, candidates, expected):
    assert _match(yt_title, artist, candidates) == expected


@pytest.mark.parametrize(
    ("yt_title", "yt_artist", "cand_title", "cand_artist", "expected"),
    [
        ("God's Plan", "Drake", "God's Plan", "Drake Bell", None),
        ("God's Plan", "Drake", "God's Plan", "Drake", "1"),
        ("Bohemian Rhapsody", "Queen", "Bohemian Rhapsody", "Queen Latifah", None),
        ("Old Town Road", "Lil Nas", "Old Town Road", "Lil Nas X", None),
        ("Dark Light", "Night Lovell", "Dark Light", "Ganja White Night & Truth", None),
        ("Better Together", "Jack Johnson", "Better Together", "Jack Johnston", None),
        ("Song", "Sibel Can", "Song", "Sibel Cam", None),
        ("Song", "Her", "Song", "Feather", None),
        ("Song", "Feather", "Song", "Her", None),
        ("Song", "The Artists", "Song", "The Artists feat. Guest", "1"),
        ("Song", "The Artists", "Song", "The Artists featuring Guest", "1"),
        ("Song", "Mehmet Erdem", "Song", "Mehmet Ertem", None),
        ("Song", "Ali Riza Binboga", "Song", "Ali Rıza", None),
        ("Gidiyorum (slowed + reverb)", "Sezen Aksu", "Gidiyorum", "Sezen Aksu Tribute Band", None),
        ("Gidiyorum (slowed + reverb)", "Sezen Aksu - Topic", "Gidiyorum", "Sezen Aksu", "1"),
        ("Kum Gibi", "Ahmet Kaya", "Kum Gibi", "Ahmet Kaya Şarkıları", None),
        ("Kum Gibi", "Ahmet Kaya", "Kum Gibi", "Ahmet Kaya Hits Orkestrası", None),
        ("Big Brother", "The Stephane Wrembel Trio", "Big Brother", "Stephane Wrembel", "1"),
        ("Burası Agora Meyhanesi", "İsmet Nedim", "Burası Agora Meyhanesi", "İsmet Nedim Saatçi", "1"),
        ("Bana Ellerini Ver (Pervane)", "Tarlan Gazenferoğlu", "Bana Ellerini Ver (Pervane)", "Tarlan Gazanferoğlu", "1"),
        ("Song (Pervane)", "Tarlan", "Song (Pervane)", "Tarlan Gazanferoğlu", None),
    ],
)
def test_lookalike_and_tribute_artists_are_rejected(yt_title, yt_artist, cand_title, cand_artist, expected):
    assert _match(yt_title, yt_artist, [_cand(cand_title, cand_artist, "1")]) == expected


def test_band_names_with_and_or_ve_are_one_artist():
    assert _match("September", "Earth, Wind & Fire", [_cand("September", "Arcade Fire", "1")]) is None
    assert _match("September", "Earth, Wind & Fire", [_cand("September", "Fire", "1")]) is None
    assert _match("September", "Earth, Wind & Fire", [_cand("September", "Earth, Wind & Fire", "1")]) == "1"
    assert _match("Earth, Wind & Fire - September", "FanChannel", [_cand("September", "Fire", "1")]) is None
    assert _match("The Boxer", "Simon & Garfunkel", [_cand("The Boxer", "Paul Simon", "1")]) is None
    assert _match("The Boxer", "Simon & Garfunkel", [_cand("The Boxer", "Simon & Garfunkel", "1")]) == "1"
    assert _match("The Sound of Silence", "Simon & Garfunkel", [_cand("The Sound of Silence", "Simon", "1")]) is None
    assert _match("Bir Derdim Var", "Mor ve Ötesi", [_cand("Bir Derdim Var", "Mor", "1")]) is None
    assert _match("Bir Derdim Var", "Mor ve Ötesi", [_cand("Bir Derdim Var", "maNga & Mor ve Ötesi", "1")]) == "1"
    assert _match("Florence + The Machine - Dog Days Are Over", "FanChannel", [_cand("Dog Days Are Over", "Florence", "1")]) is None
    assert (
        _match(
            "Florence + The Machine - Dog Days Are Over",
            "FanChannel",
            [_cand("Dog Days Are Over", "Florence + The Machine", "1")],
        )
        == "1"
    )
    assert same_artist("Mor ve Ötesi", "Ötesi") is False


@pytest.mark.parametrize(
    ("yt_title", "artist", "cands", "expected"),
    [
        ("Song (Instrumental)", "Artist", [("Song", "Artist")], None),
        ("Song (Instrumental)", "Artist", [("Song", "Artist"), ("Song (Instrumental)", "Artist")], "Song (Instrumental)"),
        ("Song (Instrumental)", "Artist", [("Song (Instrumental Version)", "Artist")], "Song (Instrumental Version)"),
        ("Song (Instrumental)", "Artist", [("Song - Instrumental", "Artist")], "Song - Instrumental"),
        ("Song (Instrumental)", "Artist", [("Song (Instrumental)", "Other Band")], None),
        ("Song (Instrumental)", "Artist", [("Song (Instrumental) [Live]", "Artist")], None),
        ("Song (Instrumental)", "Artist", [("Song (Karaoke Version)", "Karaoke Hits Band")], None),
        ("Song (Instrumental)", "Artist", [("Song (Karaoke Version)", "Artist")], None),
        ("Song (Karaoke)", "Artist", [("Song (Instrumental Version)", "Artist")], None),
        ("Song (Instrumental)", "Artist", [("Song (Enstrümantal)", "Artist")], "Song (Enstrümantal)"),
        ("Song (Instrumental)", "Artist", [("Other Song (Instrumental)", "Artist")], None),
        ("Artist - Song (Karaoke)", "Some Channel", [("Song (Karaoke Version)", "Artist")], "Song (Karaoke Version)"),
        ("Artist - Song (Karaoke)", "Some Channel", [("Song", "Artist")], None),
        ("Song (Slowed)", "Artist", [("Song (Instrumental)", "Artist")], None),
        ("Song (Slowed)", "Artist", [("Song (Instrumental)", "Artist"), ("Song", "Artist")], "Song"),
        ("Beat It", "Michael Jackson", [("Beat It", "Michael Jackson")], "Beat It"),
    ],
)
def test_instrumental_matches_only_same_artist_instrumental(yt_title, artist, cands, expected):
    cand_dicts = [_cand(name, art, f"id-{i}", album="") for i, (name, art) in enumerate(cands)]
    by_id = {c["id"]: c["name"] for c in cand_dicts}
    got_id = _match(yt_title, artist, cand_dicts)
    assert (by_id[got_id] if got_id else None) == expected


def test_remaster_and_feat_suffixes_are_accepted():
    # Plain original beats remaster when both are present
    assert (
        _match(
            "Bad Karma (slowed + reverb)",
            "Axel Thesleff",
            [
                _cand("Bad Karma (2019 Remaster)", "Axel Thesleff", "remaster"),
                _cand("Bad Karma", "Axel Thesleff", "plain"),
            ],
        )
        == "plain"
    )
    # Remaster accepted when it is the only original
    assert (
        _match(
            "Queen - Bohemian Rhapsody",
            "FanChannel",
            [_cand("Bohemian Rhapsody - Remastered 2011", "Queen", "remaster")],
        )
        == "remaster"
    )
    assert (
        _match(
            "Song",
            "Adele",
            [_cand("Song (Remastered Version)", "Adele", "remaster")],
        )
        == "remaster"
    )
    # Feat and film source suffixes accepted
    assert (
        _match(
            "ily (i love you baby)",
            "Surf Mesa",
            [_cand("ily (i love you baby) [feat. Emilee]", "Surf Mesa", "feat")],
        )
        == "feat"
    )
    assert (
        _match(
            "Mirage Theme (From Assassin's Creed Mirage)",
            "Brendan Angelides",
            [_cand("Mirage Theme (feat. Layth Sidiq) [From Assassin's Creed Mirage]", "Brendan Angelides", "ost")],
        )
        == "ost"
    )
    assert (
        _match(
            'Mombasa (From "Inception")',
            "2CELLOS (Sulic & Hauser)",
            [_cand('Mombasa (From "Inception")', "HAUSER & Luka Sulic", "ost")],
        )
        == "ost"
    )
    # Exact artist beats multi-artist credit when both match
    assert (
        _match(
            "If I Can Dream",
            "Elvis Presley",
            [
                _cand("If I Can Dream", "Elvis Presley & The Royal Philharmonic Orchestra", "orch"),
                _cand("If I Can Dream", "Elvis Presley", "exact"),
            ],
        )
        == "exact"
    )
    # Multi-artist credit list from title
    assert (
        _match(
            "Kleo x Segah - A La Carte ft. Motive (slowed & reverb)",
            "FanChannel",
            [_cand("A La Carte", "Kleo, Segah & Motive", "orig")],
        )
        == "orig"
    )


def test_live_album_rejected_unless_upload_is_live():
    live_cand = _cand("Bohemian Rhapsody", "Queen", "live-alb", album="Live at Wembley '86")
    studio_cand = _cand("Bohemian Rhapsody", "Queen", "studio", album="A Night at the Opera")

    # Studio/slowed upload rejects live album
    assert _match("Bohemian Rhapsody (slowed + reverb)", "Queen", [live_cand]) is None
    assert _match("Bohemian Rhapsody (slowed + reverb)", "Queen", [live_cand, studio_cand]) == "studio"

    # Live upload allows live album when YT tags carry a live-album keyword
    assert _match("Bohemian Rhapsody (Live at Wembley)", "Queen", [live_cand]) == "live-alb"

    # Direct pick_original check with Unplugged album
    unplugged = _cand("About a Girl", "Nirvana", "unp", album="MTV Unplugged in New York")
    assert pick_original("About a Girl", "About a Girl", "Nirvana", [unplugged], yt_name="About a Girl (slowed)") is None
    assert (
        pick_original("About a Girl", "About a Girl", "Nirvana", [unplugged], yt_name="About a Girl (Unplugged)")
        == unplugged
    )


def test_query_plan_order():
    # Non-dash title: "<core> <artist>" then "<core>"
    target = FakeSearchTarget([])
    assert find_original(target, {"name": "Bad Karma (slowed + reverb)", "artists": ["Axel Thesleff"]}) is None
    assert target.queries == [
        ("Bad Karma Axel Thesleff", 10),
        ("Bad Karma", 10),
    ]

    # Dash title ("A - T"): "<core> <channel>", then "<T> <A>", then "<T>", then "<A> <T>" (no "<A>" alone)
    target2 = FakeSearchTarget([])
    assert (
        find_original(
            target2,
            {"name": "Axel Thesleff - Bad Karma (slowed + reverb)", "artists": ["FanChannel"]},
        )
        is None
    )
    assert [q for q, _ in target2.queries] == [
        "Axel Thesleff - Bad Karma FanChannel",
        "Bad Karma Axel Thesleff",
        "Bad Karma",
        "Axel Thesleff Bad Karma",
    ]

    # Stops immediately when an earlier query matches
    def responder(query):
        if query == "Bad Karma Axel Thesleff":
            return [_cand("Bad Karma", "Axel Thesleff", "hit")]
        return []

    target3 = FakeSearchTarget(responder=responder)
    assert (
        find_original(
            target3,
            {"name": "Axel Thesleff - Bad Karma (slowed + reverb)", "artists": ["FanChannel"]},
        )
        == "hit"
    )
    assert [q for q, _ in target3.queries] == [
        "Axel Thesleff - Bad Karma FanChannel",
        "Bad Karma Axel Thesleff",
    ]

    # Eponymous artist/song in dash title: channel matches whole or split parts first
    target4 = FakeSearchTarget(
        [
            _cand("Black Sabbath", "Black Sabbath", "epon"),
            _cand("Paranoid", "Black Sabbath", "paranoid"),
        ]
    )
    assert (
        find_original(
            target4,
            {
                "name": "Black Sabbath feat. Ozzy Osbourne - Paranoid (Official Video)",
                "artists": ["Black Sabbath"],
            },
        )
        == "paranoid"
    )

    # original_queries returns OriginalQuery objects directly
    plan = original_queries("Artist - Title (slowed)", "Channel")
    assert [oq.query for oq in plan] == [
        "Artist - Title Channel",
        "Title Artist",
        "Title",
        "Artist Title",
    ]


def test_regex_has_no_catastrophic_backtracking():
    start = time.monotonic()
    parse_title("Song (" + "1" * 24 + "a)")
    for length in (16, 20, 24, 28):
        parse_title("Song - " + "1" * length + " a")
    elapsed = time.monotonic() - start
    assert elapsed < 0.5


# -- review follow-ups (PR #165) -----------------------------------------------
@pytest.mark.parametrize(("album", "expected"), [
    ("Live", None),
    ("Back in Black (Live)", None),
    ("Highway to Hell - Live", None),
    ("Live @ Wembley", None),
    ("The Razors Edge", "studio"),
    ("Live Through This", "studio"),  # a studio album whose title starts with "Live"
])
def test_bare_live_album_labels_are_live(album, expected):
    got = _match("Thunderstruck (slowed)", "AC/DC", [_cand("Thunderstruck", "AC/DC", "studio", album=album)])
    assert got == expected


def test_live_upload_matches_only_the_same_show():
    upload = "Bohemian Rhapsody (Live at Wembley)"
    assert _match(upload, "Queen", [_cand("Bohemian Rhapsody", "Queen", "mk", album="Live at Milton Keynes")]) is None
    assert _match(upload, "Queen", [_cand("Bohemian Rhapsody", "Queen", "wb", album="Live at Wembley Stadium")]) == "wb"
    assert _match(upload, "Queen", [_cand("Bohemian Rhapsody", "Queen", "wb", album="Live @ Wembley")]) == "wb"
    assert _match("Bohemian Rhapsody (Live @ Wembley)", "Queen",
                  [_cand("Bohemian Rhapsody", "Queen", "wb", album="Live at Wembley")]) == "wb"
    assert _match(upload, "Queen", [_cand("Bohemian Rhapsody", "Queen", "st", album="A Night at the Opera")]) == "st"


@pytest.mark.parametrize(("cand_title", "expected"), [
    ("Song (Live Instrumental)", None),
    ("Song (Instrumental Remix)", None),
    ("Song (Instrumental Version)", "1"),
    ("Song - Instrumental", "1"),
])
def test_instrumental_tag_carries_no_other_recording(cand_title, expected):
    assert _match("Song (Instrumental)", "Artist Name", [_cand(cand_title, "Artist Name")]) == expected


def test_artist_side_of_a_dash_title_is_never_the_song():
    """On the band's own channel, "Black Sabbath - Paranoid" is "Paranoid"."""
    self_titled = _cand("Black Sabbath", "Black Sabbath", "self")
    assert _match("Black Sabbath - Paranoid", "Black Sabbath", [self_titled]) is None
    assert _match("Black Sabbath - Paranoid", "Black Sabbath", [_cand("Black Sabbath", "Paranoid")]) is None
    assert _match("Black Sabbath - Paranoid", "Black Sabbath", [self_titled, _cand("Paranoid", "Black Sabbath", "p")]) == "p"
    assert _match("Paranoid - Black Sabbath", "Black Sabbath", [_cand("Paranoid", "Black Sabbath", "p")]) == "p"


def test_unplayable_candidates_are_skipped():
    blocked = {**_cand("Bad Karma", "Axel Thesleff", "blocked"), "is_playable": False}
    playable = {**_cand("Bad Karma", "Axel Thesleff", "ok"), "is_playable": True}
    unknown = _cand("Bad Karma", "Axel Thesleff", "unknown")
    assert _match("Bad Karma (slowed)", "Axel Thesleff", [blocked, playable]) == "ok"
    assert _match("Bad Karma (slowed)", "Axel Thesleff", [blocked]) is None
    assert _match("Bad Karma (slowed)", "Axel Thesleff", [unknown]) == "unknown"


def test_bare_live_upload_never_vouches_for_a_named_live_album():
    upload = "Bohemian Rhapsody (Live)"
    assert _match(upload, "Queen", [_cand("Bohemian Rhapsody", "Queen", "mk", album="Live at Milton Keynes")]) is None
    assert _match("Song (Live in London)", "Band Name",
                  [_cand("Song", "Band Name", "ld", album="Live in Londonderry")]) is None


def test_instrumental_ver_abbreviation_is_accepted():
    assert _match("Song (Instrumental)", "Artist Name", [_cand("Song (Instrumental Ver.)", "Artist Name")]) == "1"
