"""Offline self-check for the local download mirror: `uv run python test_downloads.py`."""

import json
import os
import tempfile
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

from songmirror.engine import downloads as lm
from songmirror.engine.targets.base import MirrorTarget


class FakeSp:
    def __init__(self, items):
        self._items = items

    def playlist_items(self, playlist_id, additional_types=("track",), limit=100):
        return {"items": self._items, "next": None, "offset": 0, "total": len(self._items)}

    def next(self, page):
        raise AssertionError("no pagination expected")


def fake_item(name, artists, isrc, added_at, shape="track"):
    track = {"name": name, "type": "track", "is_local": False,
             "external_ids": {"isrc": isrc} if isrc else {},
             "artists": [{"name": a} for a in artists]}
    return {"added_at": added_at, shape: track}


def test_norm_and_sanitize():
    assert lm._norm(" The-Track  Name! ") == "the track name"
    assert not (set('<>:"/\\|?*') & set(lm.sanitize_folder('A/B: C*?')))
    assert lm.sanitize_folder("...") == "playlist" and lm.sanitize_folder(None) == "playlist"


def test_read_tracks_and_indexes():
    a, b = "2024-01-05T10:00:00Z", "2024-03-09T20:30:00Z"
    sp = FakeSp([
        fake_item("Song One", ["Alpha", "Beta"], "USUM71900001", a),
        fake_item("Song Two", ["Gamma"], None, b),
        {"added_at": None, "track": {"name": "skip"}},
        fake_item("Song Three", ["Delta"], None, "2024-05-01T00:00:00Z", shape="item"),  # current Web API shape
    ])
    tracks = lm.read_tracks(sp, "pl1")
    assert [t["name"] for t in tracks] == ["Song One", "Song Two", "Song Three"]  # playlist order preserved
    by_isrc, by_key = lm.added_at_indexes(tracks)
    assert by_isrc["USUM71900001"] == datetime(2024, 1, 5, 10, 0, tzinfo=timezone.utc)
    assert "delta|song three" in by_key and "alpha beta|song one" in by_key
    assert lm.match_added_at(["usum71900001 "], "?", [], by_isrc, by_key) == by_isrc["USUM71900001"]
    assert lm.match_added_at([], "Song One", ["Alpha, Beta"], by_isrc, by_key) == by_isrc["USUM71900001"]
    assert lm.match_added_at([], "nope", ["nobody"], by_isrc, by_key) is None


def test_build_m3u_newest_first():
    def tk(name, isrc, when, dur=180000):
        return {"when": datetime.fromisoformat(when), "isrc": isrc, "keys": {f"artist|{name.lower()}"},
                "name": name, "artist": "Artist", "duration_ms": dur}
    tracks = [tk("Old", "I1", "2023-01-01T00:00:00+00:00"),
              tk("New", "I2", "2026-07-01T00:00:00+00:00"),
              tk("Mid", None, "2024-06-01T00:00:00+00:00")]  # no ISRC -> matched by key
    files = {"I1": "A/Old.mp3", "I2": "A/New.mp3"}
    keys = {"artist|mid": "A/Mid.mp3"}
    lines = lm.build_m3u(tracks, files, keys, ["A/Old.mp3", "A/New.mp3", "A/Mid.mp3", "A/Stray.mp3"], newest_first=True)
    order = [ln for ln in lines if ln.endswith(".mp3")]
    assert order == ["A/New.mp3", "A/Mid.mp3", "A/Old.mp3", "A/Stray.mp3"]  # newest first, stray kept last
    assert lines[0] == "#EXTM3U" and any(ln.startswith("#EXTINF:180,Artist - New") for ln in lines)
    # oldest-first flips the tracks (stray still trails)
    order = [ln for ln in lm.build_m3u(tracks, files, keys, [], newest_first=False) if ln.endswith(".mp3")]
    assert order == ["A/Old.mp3", "A/Mid.mp3", "A/New.mp3"]


def test_build_download_cmd():
    cmd = lm.build_download_cmd(["https://open.spotify.com/track/abc"])
    assert cmd[1:4] == ["-m", "spotdl", "download"] and "sync" not in cmd
    assert "https://open.spotify.com/track/abc" in cmd
    assert cmd[cmd.index("--output") + 1] == "{album-artist}/{album}/{artists} - {title}.{output-ext}"
    assert cmd[cmd.index("--overwrite") + 1] == "skip" and "--m3u" not in cmd
    ai = cmd.index("--audio")
    assert cmd[ai + 1:ai + 3] == ["youtube-music", "youtube"]  # YT fallback for OST/instrumentals
    os.environ.update({"LOCAL_MIRROR_FORMAT": "flac", "LOCAL_MIRROR_BITRATE": "320k",
                       "LOCAL_MIRROR_COOKIE_FILE": "/c.txt"})
    try:
        cmd = lm.build_download_cmd(["x", "y"])
    finally:
        for k in ("LOCAL_MIRROR_FORMAT", "LOCAL_MIRROR_BITRATE", "LOCAL_MIRROR_COOKIE_FILE"):
            del os.environ[k]
    assert "x" in cmd and "y" in cmd and cmd[cmd.index("--format") + 1] == "flac"
    assert cmd[cmd.index("--bitrate") + 1] == "320k"
    assert cmd[cmd.index("--cookie-file") + 1] == "/c.txt"


def test_stream_parsing():
    lines = [
        "Processing query: abc\n",
        'Downloaded "Artist - Title": https://youtu.be/x\n',
        "Skipping Artist - Old (file already exists)\n",
        "LookupError: No results found for song: Weird Track\n",
        "\n",
    ]
    proc = types.SimpleNamespace(stdout=iter(lines), returncode=0, wait=lambda: None,
                                 poll=lambda: 0, kill=lambda: None)
    real = lm.subprocess.Popen
    lm.subprocess.Popen = lambda *a, **k: proc
    try:
        with tempfile.TemporaryDirectory() as tmp:
            downloaded, skipped, misses, code = lm._stream_spotdl(["x"], Path(tmp), 5)
    finally:
        lm.subprocess.Popen = real
    assert (downloaded, skipped, misses, code) == (1, 1, 1, 0)


def test_run_retries_track_after_spotdl_permission_error(monkeypatch, tmp_path):
    stream = lm._stream_spotdl
    _, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    state = tmp_path / "state.json"
    set_tracks("Song")
    results = iter([
        ["PermissionError: [Errno 13] Permission denied: 'Artist/Album'\n"],
        ['Downloaded "Artist - Song"\n'],
    ])

    def popen(*args, **kwargs):
        lines = next(results)
        if lines[0].startswith("Downloaded"):
            _synthetic_mp3(Path(kwargs["cwd"]) / "Artist - Song.mp3", "Song", "Artist")
        return types.SimpleNamespace(stdout=iter(lines), returncode=0, wait=lambda: None, poll=lambda: 0)

    monkeypatch.setattr(lm, "_stream_spotdl", stream)
    monkeypatch.setattr(lm.subprocess, "Popen", popen)
    run()
    assert not state.exists()

    run()
    assert _scoped_state(state, tmp_path / "media", "p")["files"] == {"Song": "Artist - Song.mp3"}


def test_fill_missing_tags():
    track = {"name": "T", "artist": "A, B", "album": "Alb", "isrc": "US1"}
    audio = {}
    assert lm._fill_missing(audio, track) is True
    assert audio["title"] == ["T"] and audio["artist"] == ["A, B"] and audio["album"] == ["Alb"]
    assert audio["albumartist"] == ["A"] and audio["isrc"] == ["US1"]  # albumartist = primary artist
    existing = {"title": ["Keep"], "isrc": ["OLD"]}
    lm._fill_missing(existing, track)
    assert existing["title"] == ["Keep"] and existing["isrc"] == ["OLD"]  # never overwritten
    full = {k: ["x"] for k in ("title", "artist", "album", "albumartist", "isrc")}
    assert lm._fill_missing(full, track) is False  # nothing to add


def test_match_track():
    def tk(name, artist, isrc):
        keys = set()
        title = lm._norm(name)
        for a in {lm._norm(artist.split(",")[0]), lm._norm(artist)}:
            if a:
                keys.add(f"{a}|{title}")
        return {"name": name, "artist": artist, "isrc": isrc, "keys": keys}

    t1, t2 = tk("Song One", "Alpha", "US1"), tk("Song Two", "Beta, Gamma", None)
    by_isrc, by_key, by_stem = lm._track_lookups([t1, t2])
    assert lm._match_track(["us1 "], "", [], "", by_isrc, by_key, by_stem) is t1  # ISRC
    assert lm._match_track([], "Song Two", ["Beta"], "", by_isrc, by_key, by_stem) is t2  # artist|title
    assert lm._match_track([], "", [], "Alpha - Song One", by_isrc, by_key, by_stem) is t1  # filename stem
    assert lm._match_track([], "Nope", ["X"], "x - y", by_isrc, by_key, by_stem) is None


def test_diff_ids():
    assert lm._diff_ids(["a", "b"], {}, []) == (["a", "b"], [])  # first run: all new
    assert lm._diff_ids(["a", "b"], {"a": "a.mp3"}, ["b"]) == ([], [])  # only known-unavailable "missing"
    assert lm._diff_ids(["a", "b", "c"], {"a": "a.mp3"}, ["b"]) == (["c"], [])  # a genuinely new track
    assert lm._diff_ids(["a"], {"a": "a.mp3", "b": "b.mp3"}, []) == ([], ["b"])  # a removed (downloaded) track
    assert lm._diff_ids(["a"], {"a": "a.mp3"}, ["z"]) == ([], ["z"])  # a removed unavailable track


def test_delete_removed():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "Artist" / "Album").mkdir(parents=True)
        f = folder / "Artist" / "Album" / "song.mp3"
        f.write_bytes(b"x")
        deleted = lm._delete_removed(folder, ["id1", "id2"], {"id1": "Artist/Album/song.mp3"})
        assert deleted == 1 and not f.exists()
        assert not (folder / "Artist").exists()  # emptied album/artist dirs pruned


def test_finalize_returns_id_to_file():
    def tk(name, artist, tid):
        keys = set()
        title = lm._norm(name)
        for a in {lm._norm(artist), lm._norm(artist.split(",")[0])}:
            if a:
                keys.add(f"{a}|{title}")
        return {"id": tid, "name": name, "artist": artist, "isrc": None, "keys": keys,
                "when": datetime(2024, 1, 1, tzinfo=timezone.utc), "duration_ms": 1000}

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "PL"
        (folder / "A").mkdir(parents=True)
        (folder / "A" / "Alpha - Song One.mp3").write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * 4)
        *_, id_to_file, missing = lm.finalize_folder(folder, [tk("Song One", "Alpha", "id1"), tk("Song Two", "Beta", "id2")])
        assert id_to_file == {"id1": "A/Alpha - Song One.mp3"} and missing == ["id2"]


def test_fetch_image_cache():
    calls, real = [], lm.media.fetch_image
    lm.media.fetch_image = lambda *a, **k: (calls.append(1), b"IMG")[1]
    try:
        cache = {}
        assert lm._fetch_image("http://x/a.jpg", cache) == b"IMG"
        assert lm._fetch_image("http://x/a.jpg", cache) == b"IMG"  # served from cache
    finally:
        lm.media.fetch_image = real
    assert len(calls) == 1


def test_save_cover():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        real = lm.media.fetch_image
        lm.media.fetch_image = lambda *a, **k: b"JPEGDATA"
        try:
            lm.save_cover({"images": [{"url": "http://x/big.jpg"}]}, folder)
            first = (folder / "cover.jpg").read_bytes()
            lm.media.fetch_image = lambda *a, **k: (_ for _ in ()).throw(AssertionError("should be cached"))
            lm.save_cover({"images": [{"url": "http://x/big.jpg"}]}, folder)  # unchanged URL -> no refetch
        finally:
            lm.media.fetch_image = real
        assert first == b"JPEGDATA"
        assert (folder / "folder.jpg").read_bytes() == b"JPEGDATA"


def test_run_skips_without_spotdl():
    real = lm.importlib.util.find_spec
    lm.importlib.util.find_spec = lambda name: None
    try:
        lm.run(None, [{"id": "x", "name": "X"}], tempfile.mkdtemp())  # must not raise
    finally:
        lm.importlib.util.find_spec = real


def test_run_name_collision():
    calls, real = [], (lm.importlib.util.find_spec, lm.ffmpeg_available, lm._download_one, lm.read_tracks)
    lm.importlib.util.find_spec = lambda name: object()
    lm.ffmpeg_available = lambda: True
    lm.read_tracks = lambda sp, pid, **kwargs: []
    lm._download_one = lambda sp, pl, folder, t, tracks, rem, prev: (calls.append(folder.name), (True, {}, set(), {}, {}, {}))[1]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["DOWNLOAD_STATE_FILE"] = os.path.join(tmp, "state.json")  # don't pollute cwd
            try:
                lm.run(None, [{"id": "id111111a", "name": "Mix"}, {"id": "id222222b", "name": "Mix"},
                              {"id": "id333333c", "name": "Chill"}], tmp)
            finally:
                del os.environ["DOWNLOAD_STATE_FILE"]
    finally:
        lm.importlib.util.find_spec, lm.ffmpeg_available, lm._download_one, lm.read_tracks = real
    assert calls == ["Mix", "Mix [id222222]", "Chill"]


def test_jellyfin_push_covers():
    import base64

    from songmirror.engine import jellyfin

    calls = {"post": []}

    def fake_get(u, headers=None, params=None, timeout=None):
        if "/Items" in u:
            return types.SimpleNamespace(json=lambda: {"Items": [{"Id": "p1", "Name": "Aurora"}]},
                                         raise_for_status=lambda: None)
        return types.SimpleNamespace(content=b"IMG", raise_for_status=lambda: None)  # image download

    def fake_post(u, headers=None, data=None, timeout=None):
        calls["post"].append((u, headers, data))
        return types.SimpleNamespace(ok=True, status_code=200)

    real = (jellyfin.requests.get, jellyfin.requests.post, jellyfin.fetch_image)
    jellyfin.requests.get, jellyfin.requests.post = fake_get, fake_post
    jellyfin.fetch_image = lambda url: b"IMG"
    os.environ["JELLYFIN_URL"], os.environ["JELLYFIN_API_KEY"] = "http://jf:8096", "k"
    try:
        jellyfin.push_covers([
            {"name": "Aurora", "images": [{"url": "http://img/a.jpg"}]},
            {"name": "NotInJellyfin", "images": [{"url": "http://img/b.jpg"}]},  # skipped, not found
        ])
    finally:
        jellyfin.requests.get, jellyfin.requests.post, jellyfin.fetch_image = real
        del os.environ["JELLYFIN_URL"], os.environ["JELLYFIN_API_KEY"]

    assert len(calls["post"]) == 1  # only the matched playlist
    u, headers, data = calls["post"][0]
    assert u.endswith("/Items/p1/Images/Primary")
    assert headers.get("Content-Type") == "image/jpeg"
    assert data == base64.b64encode(b"IMG")  # base64 body


def test_jellyfin_skips_without_env():
    from songmirror.engine import jellyfin

    for k in ("JELLYFIN_URL", "JELLYFIN_API_KEY"):
        os.environ.pop(k, None)
    jellyfin.push_covers([{"name": "X", "images": [{"url": "u"}]}])  # no env -> no-op, no network


if __name__ == "__main__":
    for name in sorted(k for k in dict(globals()) if k.startswith("test_")):
        globals()[name]()
        print(f"ok {name}")
    print("all download checks passed")


# -- mirror sources ----------------------------------------------------------


class _FakeTarget(MirrorTarget):
    """Stand-in MirrorTarget with non-Spotify track ids."""

    source = "lastfm"

    def __init__(self, tracks):
        self._tracks = tracks
        self.read_for = []

    def playlist_tracks(self, playlist):
        self.read_for.append(playlist.get("id"))
        return list(self._tracks)

    def track_id(self, track):
        return track.get("id")

    def playlist_count(self, playlist):
        return len(self._tracks)


def test_as_source_accepts_a_bare_spotify_client_or_none():
    assert isinstance(lm._as_source(None), lm._SpotifySource)
    assert isinstance(lm._as_source(FakeSp([])), lm._SpotifySource)
    target = lm.TargetSource(_FakeTarget([]))
    assert lm._as_source(target) is target


def test_spotify_source_keeps_addressing_tracks_by_url():
    source = lm._SpotifySource(None)
    playlist = {"id": "pl1", "external_urls": {"spotify": "https://open.spotify.com/playlist/pl1"}}

    assert source.playlist_query(playlist).endswith("/playlist/pl1")
    assert source.track_queries(["t1"], []) == ["https://open.spotify.com/track/t1"]


def test_target_source_searches_by_artist_and_title():
    target = _FakeTarget([{"id": "a", "name": "Song", "artist": "X"},
                          {"id": "b", "name": "Solo", "artist": ""}])
    source = lm.TargetSource(target)
    tracks = source.read({"id": "loved"})

    assert target.read_for == ["loved"]
    # No playlist URL exists for a virtual collection, so downloads go per track.
    assert source.playlist_query({"id": "loved"}) is None
    assert source.track_queries(["a", "b"], tracks) == ["X - Song", "Solo"]


def test_target_source_skips_unknown_ids_and_leading_dashes():
    tracks = [{"id": "a", "name": "Song", "artist": "-X"}]
    source = lm.TargetSource(_FakeTarget(tracks))

    assert source.track_queries(["a", "ghost"], tracks) == ["X - Song"]


def test_post_sync_reaches_the_mirror_for_a_non_spotify_source(monkeypatch, tmp_path):
    """The mirror used to be skipped outright unless Spotify was the source."""
    from songmirror.engine import runner

    seen = {}
    monkeypatch.setattr(lm, "run",
                        lambda source, playlists, download_dir, should_continue=None:
                        seen.update(source=source, playlists=playlists))
    opts = types.SimpleNamespace(download_dir=str(tmp_path), execute=True)
    target = _FakeTarget([])
    monkeypatch.setattr(runner, "target_provider", lambda src, default=None: "lastfm")
    monkeypatch.delenv("JELLYFIN_URL", raising=False)

    runner._post_sync(opts, None, [{"id": "loved"}], source_is_spotify=False,
                      source=target)

    assert isinstance(seen["source"], lm.TargetSource)
    assert seen["playlists"] == [{"id": "loved"}]


def test_post_sync_without_a_source_target_skips_rather_than_crashing(monkeypatch, tmp_path):
    from songmirror.engine import runner

    called = []
    monkeypatch.setattr(lm, "run", lambda *a, **k: called.append(1))
    opts = types.SimpleNamespace(download_dir=str(tmp_path), execute=True)

    runner._post_sync(opts, None, [{"id": "x"}], source_is_spotify=False, source=None)

    assert called == []


def test_youtube_music_local_mirror_reads_native_playlist(monkeypatch, tmp_path, capsys):
    from songmirror.engine.targets.ytmusic import YTMusicBrowserTarget

    reads, queries = [], []

    def get_playlist(playlist_id, *, limit):
        reads.append(playlist_id)
        return {"tracks": [
            {"videoId": "video1", "title": "First Song", "artists": [{"name": "Example Artist"}],
             "videoType": "MUSIC_VIDEO_TYPE_ATV", "duration_seconds": 120},
        ]}

    target = object.__new__(YTMusicBrowserTarget)
    target._api = types.SimpleNamespace(get_playlist=get_playlist)
    monkeypatch.setattr(lm, "_spotdl_cmd", lambda: ["mock-spotdl"])
    monkeypatch.setattr(lm, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(lm, "_stream_spotdl", lambda cmd, *_: (queries.append(cmd[2]) or 0, 0, 1, 0))
    monkeypatch.setenv("DOWNLOAD_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.delenv("LOCAL_LIBRARY_DIR", raising=False)

    lm.run(lm.TargetSource(target), [{"playlistId": "PL1", "title": "Road Trip"}], tmp_path / "downloads")

    assert reads == ["PL1"]
    assert queries == ["Example Artist - First Song"], capsys.readouterr().out
    assert len(list((tmp_path / "downloads").rglob("*.m3u8"))) == 1


def test_apple_music_mirror_uses_catalog_id_and_playlist_artwork(monkeypatch, tmp_path):
    from songmirror.engine.targets.apple import AppleMusicTarget

    target = object.__new__(AppleMusicTarget)
    native = {"id": "p.apple", "attributes": {"name": "Apple Mix",
              "artwork": {"url": "https://example.test/{w}x{h}.jpg"}}}
    apple_track = {"id": "i.library", "attributes": {
        "name": "Song", "artistName": "Artist", "albumName": "Album",
        "durationInMillis": 123000, "isrc": "GB-SMU-26-29433",
        "playParams": {"catalogId": "1234"},
    }}
    images, queries = [], []
    target._tracks_url = lambda playlist: "/tracks" if playlist is native else None

    def request(method, url, **kwargs):
        assert url == "/tracks"
        return types.SimpleNamespace(json=lambda: {"data": [apple_track]})

    target._request = request
    monkeypatch.setenv("DOWNLOAD_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.delenv("LOCAL_LIBRARY_DIR", raising=False)
    monkeypatch.setattr(lm, "_spotdl_cmd", lambda: ["mock-spotdl"])
    monkeypatch.setattr(lm, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(lm, "_stream_spotdl", lambda cmd, *_: (queries.append(cmd[2]) or 0, 0, 1, 0))
    monkeypatch.setattr(lm.media, "fetch_image", lambda url: images.append(url) or b"synthetic cover")
    source = lm.TargetSource(target)

    lm.run(source, [native], tmp_path / "downloads")

    assert queries == ["Artist - Song"]
    assert images == ["https://example.test/300x300.jpg"]
    assert next((tmp_path / "downloads").rglob("*.m3u8")).name.startswith("Apple Mix")
    assert source.read(native)[0]["id"] == "1234"
    assert source.read(native)[0]["isrc"] == "GBSMU2629433"


def test_removed_files_cannot_escape_the_playlist_folder(tmp_path):
    folder = tmp_path / "playlist"
    folder.mkdir()
    outside = tmp_path / "other"
    outside.mkdir()
    audio = outside / "keep.mp3"
    audio.write_bytes(b"synthetic audio")
    (folder / "alias").symlink_to(outside, target_is_directory=True)

    assert lm._delete_removed(folder, ["a", "b", "c"], {
        "a": "../other/keep.mp3", "b": str(audio), "c": "alias/keep.mp3",
    }) == 0
    assert audio.read_bytes() == b"synthetic audio"


def _synthetic_mp3(path, title, artist="Example Artist", *, seconds=0, isrc=None):
    from mutagen.easyid3 import EasyID3

    path.parent.mkdir(parents=True, exist_ok=True)
    frames = max(4, round(seconds * 44100 / 1152))
    path.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * frames)
    tags = EasyID3()
    tags["title"] = [title]
    tags["artist"] = [artist]
    if isrc:
        tags["isrc"] = [isrc]
    tags.save(path)


def _mock_audio_downloads(monkeypatch, tmp_path):
    queries = []
    monkeypatch.setenv("DOWNLOAD_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.delenv("LOCAL_LIBRARY_DIR", raising=False)
    monkeypatch.setattr(lm, "_spotdl_cmd", lambda: ["mock-spotdl"])
    monkeypatch.setattr(lm, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(lm, "_decode_audio", lambda path, _: lm._read_audio(path) is not None)

    def download(cmd, folder, timeout):
        batch = cmd[2:cmd.index("--output")]
        for query in batch:
            artist, title = query.split(" - ", 1)
            _synthetic_mp3(folder / f"{query}.mp3", title, artist)
        queries.extend(batch)
        return len(batch), 0, 0, 0

    monkeypatch.setattr(lm, "_stream_spotdl", download)
    return queries


def test_youtube_music_mirror_copies_library_tracks_and_reuses_state(monkeypatch, tmp_path):
    from songmirror.engine.targets.ytmusic import YTMusicBrowserTarget

    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    library = tmp_path / "library"
    original = library / "original.mp3"
    _synthetic_mp3(original, "Zebra")
    original_bytes, original_mtime = original.read_bytes(), original.stat().st_mtime_ns
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(library))
    monkeypatch.setenv("LOCAL_MIRROR_ORDER", "newest")
    images = []
    cover = "https://example.test/cover.jpg"
    monkeypatch.setattr(lm.media, "fetch_image", lambda url: images.append(url) or b"synthetic cover")

    def row(video_id, title, date):
        return {"videoId": video_id, "title": title, "artists": [{"name": "Example Artist"}],
                "videoType": "MUSIC_VIDEO_TYPE_ATV", "dateAdded": date}

    rows = {
        "PL1": [row("v1", "Zebra", "2025-01-01"), row("v2", "Alpha", "2026-01-01")],
        "PL2": [row("v3", "Another", "")],
    }
    target = object.__new__(YTMusicBrowserTarget)
    target._api = types.SimpleNamespace(get_playlist=lambda pid, *, limit: {"tracks": rows[pid]})
    source = lm.TargetSource(target)
    first = {"playlistId": "PL1", "title": "Road Trip", "thumbnails": [{"url": cover}]}
    second = {"playlistId": "PL2", "title": "Road Trip"}
    base = tmp_path / "downloads"
    state = tmp_path / "state.json"

    lm.run(source, [first, second], base)

    before = lm._load_json(state)
    entries = {json.loads(key)[-1]: value for key, value in before.items()}
    assert set(entries) == {"PL1", "PL2"}
    first_folder = Path(entries["PL1"]["folder"])
    assert first_folder.name.startswith("Road Trip")
    assert Path(entries["PL2"]["folder"]) != first_folder
    assert queries == ["Example Artist - Alpha", "Example Artist - Another"]
    assert original.read_bytes() == original_bytes
    assert original.stat().st_mtime_ns == original_mtime
    assert images == [cover]
    assert set(entries["PL1"]["files"]) == {"v1", "v2"}
    playlist_file = next(first_folder.glob("*.m3u8"))
    audio_order = [entries["PL1"]["files"][video_id] for video_id in ("v1", "v2")]
    assert [line for line in playlist_file.read_text().splitlines() if line.endswith(".mp3")] == audio_order

    lm.run(source, [second, first], base)
    assert lm._load_json(state) == before
    assert queries == ["Example Artist - Alpha", "Example Artist - Another"]

    rows["PL1"].reverse()
    playlist_file.unlink()
    lm.refresh(source, [first], base)
    assert [line for line in playlist_file.read_text().splitlines() if line.endswith(".mp3")] == audio_order[::-1]
    assert queries == ["Example Artist - Alpha", "Example Artist - Another"]
    assert images == [cover]


def test_mirror_isolates_accounts_providers_and_roots(monkeypatch, tmp_path):
    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    native = {"id": "same", "name": "Same Mix"}
    base = tmp_path / "downloads"

    def source(provider, account, name):
        target = _FakeTarget([{"id": "same-track", "name": name, "artist": "Artist"}])
        target.source = provider
        target.account_id = account
        return lm.TargetSource(target)

    for provider, account, name in [("lastfm", "first", "One"), ("lastfm", "second", "Two"),
                                    ("subsonic", "first", "Three")]:
        lm.run(source(provider, account, name), [native], base)
    lm.run(source("lastfm", "first", "One"), [native], tmp_path / "other-downloads")
    lm.run(source("lastfm", "first", "One"), [native], base)

    values = lm._load_json(tmp_path / "state.json").values()
    assert len({entry["folder"] for entry in values}) == 4
    assert queries == ["Artist - One", "Artist - Two", "Artist - Three", "Artist - One"]


def test_mirror_skips_missing_ids_and_never_removes_a_still_matched_file(monkeypatch, tmp_path):
    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    target = _FakeTarget([{"id": 10, "name": "Song", "artist": "Artist"}])
    source = lm.TargetSource(target)
    native = {"id": "valid", "name": "Mix"}
    base = tmp_path / "downloads"

    lm.run(source, [{"id": "   ", "name": "Invalid Mix"}, native], base)
    assert target.read_for == ["valid"]
    audio = next(base.rglob("*.mp3"))
    assert len(lm._load_json(tmp_path / "state.json")) == 1

    target._tracks = [{"id": None, "name": "Other Song", "artist": "Artist"}]
    lm.run(source, [native], base)
    assert audio.exists()
    assert queries == ["Artist - Song"]

    target._tracks = [{"id": "replacement", "name": "Song", "artist": "Artist"}]
    lm.run(source, [native], base)
    assert audio.exists()
    [entry] = lm._load_json(tmp_path / "state.json").values()
    assert entry["files"] == {"10": "Artist - Song.mp3", "replacement": "Artist - Song.mp3"}

    target._tracks.clear()
    lm.run(source, [native], base)
    assert audio.exists()


def test_download_diagnostics_do_not_echo_provider_or_subprocess_output(monkeypatch, tmp_path, capsys):
    class BrokenTarget(_FakeTarget):
        def playlist_tracks(self, playlist):
            raise RuntimeError("Authorization: Bearer SYNTHETIC_AUTH")

    with monkeypatch.context() as mocked:
        _mock_audio_downloads(mocked, tmp_path)
        lm.run(lm.TargetSource(BrokenTarget([])), [{"id": "p", "name": "Mix"}], tmp_path / "downloads")
    # Use the actual stream parser with a synthetic child process.
    monkeypatch.setenv("LOCAL_MIRROR_VERBOSE", "1")
    monkeypatch.setattr(lm.subprocess, "Popen", lambda *args, **kwargs: types.SimpleNamespace(
        stdout=iter(["Cookie: SYNTHETIC_COOKIE\n",
                     'Downloaded "SYNTHETIC_OUTPUT"\n',
                     "Error: --client-secret SYNTHETIC_SECRET\n"]),
        returncode=0, wait=lambda: None, poll=lambda: 0,
    ))
    assert lm._stream_spotdl(["mock-spotdl"], tmp_path, 5) == (1, 0, 0, 1)
    output = capsys.readouterr().out
    assert "local download failed (RuntimeError)" in output
    assert "spotDL reported a retryable error" in output
    assert "SYNTHETIC_" not in output


def test_youtube_music_mirror_holds_removals_when_adapter_drops_rows(monkeypatch, tmp_path):
    from songmirror.engine.targets.ytmusic import YTMusicBrowserTarget

    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    rows = [
        {"videoId": video_id, "title": title, "artists": [{"name": "Artist"}],
         "videoType": "MUSIC_VIDEO_TYPE_ATV"}
        for video_id, title in [("first", "First"), ("second", "Second")]
    ]
    data = {"tracks": rows, "trackCount": 2}
    target = object.__new__(YTMusicBrowserTarget)
    target._api = types.SimpleNamespace(get_playlist=lambda pid, *, limit: data)
    source = lm.TargetSource(target)
    playlist = {"playlistId": "valid", "title": "Mix"}
    base = tmp_path / "downloads"

    lm.run(source, [playlist], base)
    second = next(base.rglob("Artist - Second.mp3"))
    del rows[1]["videoId"]
    lm.run(source, [playlist], base)
    assert second.exists()
    rows.pop()  # The detail count still proves the remaining row is incomplete.
    lm.run(source, [playlist], base)
    assert second.exists()
    [entry] = lm._load_json(tmp_path / "state.json").values()
    assert entry["files"] == {"first": "Artist - First.mp3", "second": "Artist - Second.mp3"}
    assert queries == ["Artist - First", "Artist - Second"]

    data["trackCount"] = 1
    lm.run(source, [playlist], base)
    assert second.exists()  # Matching counts still do not establish a revision.

    rows.clear()
    data["trackCount"] = 0
    lm.run(source, [playlist], base)
    assert len(list(base.rglob("*.mp3"))) == 2


def test_youtube_data_api_mirror_rejects_rows_without_video_ids(monkeypatch, tmp_path):
    from songmirror.engine.targets.ytmusic import YTMusicTarget

    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    rows = [{"contentDetails": {"videoId": "valid"},
             "snippet": {"title": "Song", "videoOwnerChannelTitle": "Artist"}}]
    target = object.__new__(YTMusicTarget)
    target._paged = lambda *args: iter(rows)
    source = lm.TargetSource(target)
    playlist = {"playlistId": "valid", "title": "Mix"}
    base = tmp_path / "downloads"

    lm.run(source, [playlist], base)
    audio = next(base.rglob("*.mp3"))
    rows[0]["contentDetails"].clear()
    lm.run(source, [playlist], base)

    assert audio.is_file()
    assert queries == ["Artist - Song"]


def test_mirror_retries_after_a_downloaded_file_is_deleted(monkeypatch, tmp_path):
    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    source = lm.TargetSource(_FakeTarget([{"id": "track", "name": "Song", "artist": "Artist"}]))
    playlist = {"id": "valid", "name": "Mix"}
    base = tmp_path / "downloads"

    lm.run(source, [playlist], base)
    audio = next(base.rglob("*.mp3"))
    audio.unlink()
    lm.run(source, [playlist], base)

    assert audio.is_file()
    assert queries == ["Artist - Song", "Artist - Song"]


def test_spotify_legacy_state_holds_unbound_removals_then_prunes_verified_files(monkeypatch, tmp_path):
    state = tmp_path / "state.json"
    monkeypatch.setenv("DOWNLOAD_STATE_FILE", str(state))
    monkeypatch.delenv("LOCAL_LIBRARY_DIR", raising=False)
    monkeypatch.setattr(lm, "_spotdl_cmd", lambda: ["mock-spotdl"])
    monkeypatch.setattr(lm, "ffmpeg_available", lambda: True)

    base = tmp_path / "downloads"
    folder = base / "Mix"
    old, current = folder / "Artist - Old.mp3", folder / "Artist - Current.mp3"
    _synthetic_mp3(old, "Old", "Artist")
    _synthetic_mp3(current, "Current", "Artist")
    state.write_text(json.dumps({
        "valid": {"snapshot": "one", "files": {"old": old.name, "current": current.name}},
    }))
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path, directory=base)
    set_tracks("Current")
    run("valid")
    assert old.is_file() and current.is_file()
    [copy] = [path for path in base.rglob(current.name) if path != current]
    assert copy.parent != folder
    set_tracks()
    sp.snapshot = "three"
    run("valid")
    assert old.is_file() and current.is_file() and not copy.exists()


def test_review_lastfm_missing_page_without_count_preserves_audio(monkeypatch, tmp_path):
    from songmirror.lastfm import Lastfm
    from songmirror.engine.targets.lastfm import LastfmTarget

    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    api = Lastfm(api_key="fixture", user="fixture")
    page_calls = []
    partial = False
    rows = [{"name": name, "artist": {"name": "Artist"}} for name in ("A", "C")]

    def get(method, *, page, **kwargs):
        page_calls.append(page)
        if page == 1:
            return {"lovedtracks": {"track": rows[:1], "@attr": {"totalPages": 2}}}
        return {} if partial else {"lovedtracks": {"track": rows[1:], "@attr": {"totalPages": 2}}}

    api._get = get
    monkeypatch.setattr("songmirror.lastfm.polite_sleep", lambda _: None)
    source = lm.TargetSource(LastfmTarget(api))
    base = tmp_path / "media"
    playlist = {"id": "loved", "name": "Last.fm Loved"}
    lm.run(source, [playlist], base)
    [c_file] = base.rglob("Artist - C.mp3")
    partial = True
    lm.run(source, [playlist], base)

    assert page_calls == [1, 2, 1, 2]
    assert c_file.is_file()
    [entry] = lm._load_json(tmp_path / "state.json").values()
    assert len(entry["files"]) == 2
    assert queries == ["Artist - A", "Artist - C"]


def test_review_apple_same_count_mixed_offset_pages_do_not_remove_audio(monkeypatch, tmp_path):
    from songmirror.engine.targets.apple import AppleMusicTarget

    _mock_audio_downloads(monkeypatch, tmp_path)
    target = object.__new__(AppleMusicTarget)
    target._tracks_url = lambda _: "/tracks"
    playlist = {"id": "p.apple", "attributes": {"name": "Apple Mix", "trackCount": 3}}
    # Model a removal from the first page and an insertion at the end.
    # The surviving C shifts to offset 1, while the later total stays at 3.
    payloads = iter([
        (0, ["A", "B", "C"], False),
        (0, ["A", "B"], True),
        (2, ["D"], False),
    ])

    def request(method, url, *, params, ok404):
        offset, names, more = next(payloads)
        assert params["offset"] == offset
        rows = [{"id": f"i.{name}", "attributes": {"name": name, "artistName": "Artist"}}
                for name in names]
        return types.SimpleNamespace(json=lambda: {"data": rows, "meta": {"total": 3},
                                                   "next": "/tracks?offset=2" if more else None})

    target._request = request
    source = lm.TargetSource(target)
    base = tmp_path / "media"
    lm.run(source, [playlist], base)
    [c_file] = base.rglob("Artist - C.mp3")
    lm.run(source, [playlist], base)
    assert c_file.is_file()
    [entry] = lm._load_json(tmp_path / "state.json").values()
    assert entry["files"]["i.C"] == c_file.name


def test_review_native_occurrences_survive_in_source_order():
    tracks = [{"id": id_, "name": id_, "artist": "Artist", "keys": {id_}, "duration_ms": 1000}
              for id_ in ("A", "B", "A")]
    lines = lm.build_m3u(tracks, {}, {"A": "A.mp3", "B": "B.mp3"},
                         ["A.mp3", "B.mp3", "Stray.mp3"], newest_first=None)
    assert lines == ["#EXTM3U", "#EXTINF:1,Artist - A", "A.mp3", "#EXTINF:1,Artist - B", "B.mp3",
                     "#EXTINF:1,Artist - A", "A.mp3"]


@pytest.mark.parametrize("update", ["sync", "refresh"])
def test_native_export_lists_only_current_entries_and_keeps_retained_audio(monkeypatch, tmp_path, update):
    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    rows = {name: {"id": name, "name": name, "artist": "Artist"} for name in ("A", "B")}
    target = _FakeTarget([rows["A"], rows["B"]])
    source, playlist = lm.TargetSource(target), {"id": "p", "name": "Mix"}
    base, state = tmp_path / "media", tmp_path / "state.json"
    lm.run(source, [playlist], base)
    [manifest] = base.rglob("*.m3u8")
    audio = {path: path.read_bytes() for path in base.rglob("*.mp3")}
    [entry] = lm._load_json(state).values()
    assert len(audio) == 2

    def exported():
        return [line for line in manifest.read_text().splitlines() if not line.startswith("#")]

    assert exported() == ["Artist - A.mp3", "Artist - B.mp3"]
    for names in (["B"], [], ["B", "A", "B"]):
        target._tracks = [rows[name] for name in names]
        (lm.run if update == "sync" else lm.refresh)(source, [playlist], base)
        assert exported() == [f"Artist - {name}.mp3" for name in names]
        assert {path: path.read_bytes() for path in base.rglob("*.mp3")} == audio
        # Leaving the playlist does not give up the retained files' saved records.
        [saved] = lm._load_json(state).values()
        assert (saved["files"], saved["owned_audio"]) == (entry["files"], entry["owned_audio"])
    assert queries == ["Artist - A", "Artist - B"]


def _length_mirror(monkeypatch, tmp_path, *names):
    """A native playlist of 380-second tracks whose downloader yields the given lengths."""
    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    lengths = {}

    def download(cmd, stage, timeout):
        batch = cmd[2:cmd.index("--output")]
        queries.extend(batch)
        added = 0
        for query in batch:
            artist, title = query.split(" - ", 1)
            if lengths[title] is not None:
                _synthetic_mp3(stage / f"{query}.mp3", title, artist, seconds=lengths[title])
                added += 1
        return added, 0, len(batch) - added, 0

    monkeypatch.setattr(lm, "_stream_spotdl", download)
    source = lm.TargetSource(_FakeTarget(
        [{"id": name, "name": name, "artist": "Artist", "duration_ms": 380_000} for name in names]))
    base = tmp_path / "media"

    def run():
        lm.run(source, [{"id": "p", "name": "Mix"}], base)
        [manifest] = base.rglob("*.m3u8")
        return [line for line in manifest.read_text().splitlines() if not line.startswith("#")]

    return queries, lengths, base, run


def test_wrong_length_recording_is_not_published_and_is_retried(monkeypatch, tmp_path):
    queries, lengths, base, run = _length_mirror(monkeypatch, tmp_path, "Song")
    lengths["Song"] = 91
    for attempt in (1, 2):
        assert run() == []
        assert queries == ["Artist - Song"] * attempt
        assert not list(base.rglob("*.mp3"))
        assert not lm._load_json(tmp_path / "state.json")

    lengths["Song"] = 380
    assert run() == ["Artist - Song.mp3"]
    [entry] = lm._load_json(tmp_path / "state.json").values()
    assert entry["files"] == {"Song": "Artist - Song.mp3"} and entry["unavailable"] == []
    assert run() == ["Artist - Song.mp3"]
    assert len(queries) == 3


def test_existing_wrong_length_recording_is_kept_beside_its_replacement(monkeypatch, tmp_path):
    queries, lengths, base, run = _length_mirror(monkeypatch, tmp_path, "Song")
    lengths["Song"] = None
    run()
    (tmp_path / "state.json").unlink()  # Forget the miss so the track is attempted again.
    [manifest] = base.rglob("*.m3u8")
    wrong = manifest.parent / "Artist - Song.mp3"
    _synthetic_mp3(wrong, "Song", "Artist", seconds=91)
    original = wrong.read_bytes()

    lengths["Song"] = 91
    assert run() == []
    lengths["Song"] = 380
    for _ in range(2):
        assert run() == ["Recovered Audio/Artist - Song.mp3"]
    assert wrong.read_bytes() == original
    [entry] = lm._load_json(tmp_path / "state.json").values()
    assert entry["files"] == {"Song": "Recovered Audio/Artist - Song.mp3"}
    assert len(queries) == 3


def test_existing_right_length_recording_still_blocks_a_different_acquisition(monkeypatch, tmp_path):
    stage, folder = tmp_path / "stage", tmp_path / "Mix"
    _synthetic_mp3(stage / "Artist - Song.mp3", "Song", "Artist", seconds=381)
    _synthetic_mp3(folder / "Artist - Song.mp3", "Song", "Artist", seconds=380)
    monkeypatch.setattr(lm, "_decode_audio", lambda path, _: lm._read_audio(path) is not None)
    for duration in (380_000, None):
        with pytest.raises(ValueError, match="existing recording"):
            lm._place_audio(stage, folder, "Artist - Song.mp3", 5, duration_ms=duration)
    assert len(list(folder.rglob("*.mp3"))) == 1


def test_wrong_length_recording_does_not_hold_back_its_batch(monkeypatch, tmp_path):
    queries, lengths, base, run = _length_mirror(monkeypatch, tmp_path, "Good", "Missing", "Wrong")
    lengths.update(Good=380, Missing=None, Wrong=91)
    assert run() == ["Artist - Good.mp3"]
    assert [path.name for path in base.rglob("*.mp3")] == ["Artist - Good.mp3"]
    lengths["Wrong"] = 380
    queries.clear()
    assert run() == ["Artist - Good.mp3", "Artist - Wrong.mp3"]
    assert "Artist - Good" not in queries
    [entry] = lm._load_json(tmp_path / "state.json").values()
    assert set(entry["files"]) == {"Good", "Wrong"} and entry["unavailable"] == ["Missing"]


def test_other_version_in_batch_does_not_turn_a_miss_into_a_retry(monkeypatch, tmp_path):
    _mock_audio_downloads(monkeypatch, tmp_path)

    def download(cmd, stage, timeout):
        _synthetic_mp3(stage / "Artist - Song.mp3", "Song", "Artist", seconds=91)
        return 1, 0, 1, 0  # Only the short version was found.

    monkeypatch.setattr(lm, "_stream_spotdl", download)
    source = lm.TargetSource(_FakeTarget(
        [{"id": name, "name": "Song", "artist": "Artist", "duration_ms": length}
         for name, length in (("short", 91_000), ("long", 380_000))]))
    lm.run(source, [{"id": "p", "name": "Mix"}], tmp_path / "media")
    [entry] = lm._load_json(tmp_path / "state.json").values()
    assert entry["files"] == {"short": "Artist - Song.mp3"} and entry["unavailable"] == ["long"]


def test_wrong_length_library_copy_falls_through_to_a_download(monkeypatch, tmp_path):
    queries, lengths, base, run = _length_mirror(monkeypatch, tmp_path, "Song")
    library = tmp_path / "library"
    _synthetic_mp3(library / "short.mp3", "Song", "Artist", seconds=91)
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(library))
    original = (library / "short.mp3").read_bytes()
    lengths["Song"] = 380
    assert run() == ["Artist - Song.mp3"]
    assert queries == ["Artist - Song"]
    assert (library / "short.mp3").read_bytes() == original


def _case_sensitive(directory):
    probe = directory / "CaseProbe"
    probe.touch()
    try:
        alias = directory / "caseprobe"
        return not alias.exists() or not probe.samefile(alias)
    finally:
        probe.unlink()


def test_review_ntfs_case_only_rename_keeps_retained_audio(tmp_path):
    if os.name != "nt":
        import pytest
        pytest.skip("requires native Windows on a case-insensitive NTFS volume")
    if _case_sensitive(tmp_path):
        import pytest
        pytest.skip("temporary directory is case-sensitive")
    original = tmp_path / "Artist - Song.mp3"
    _synthetic_mp3(original, "Song", "Artist")
    temporary = original.rename(tmp_path / "temporary.mp3")
    retained = temporary.rename(tmp_path / "Artist - song.mp3")
    assert original.samefile(retained)

    lm._delete_removed(tmp_path, ["old"], {"old": original.name}, {retained.name})

    assert retained.is_file()


def test_review_posix_case_distinct_audio_can_be_removed(tmp_path):
    if not _case_sensitive(tmp_path):
        import pytest
        pytest.skip("temporary directory does not support distinct case-only names")
    for name in ("Song.mp3", "song.mp3"):
        _synthetic_mp3(tmp_path / name, "Song")
    assert not os.path.samefile(tmp_path / "Song.mp3", tmp_path / "song.mp3")
    lm._delete_removed(tmp_path, ["old"], {"old": "Song.mp3"}, {"song.mp3"})
    assert not (tmp_path / "Song.mp3").exists() and (tmp_path / "song.mp3").is_file()


def test_review_retained_hardlink_protects_file_identity(tmp_path):
    original = tmp_path / "old.mp3"
    _synthetic_mp3(original, "Song")
    retained = tmp_path / "retained.mp3"
    os.link(original, retained)
    lm._delete_removed(tmp_path, ["old"], {"old": original.name}, {retained.name})
    assert original.is_file() and original.samefile(retained)


def _scoped_state(state, base, playlist_id):
    key = json.dumps([str(base.resolve()), "spotify", "", playlist_id])
    return lm._load_json(state)[key]


def _review_spotify(monkeypatch, tmp_path, *, directory=None):
    _mock_audio_downloads(monkeypatch, tmp_path)
    sp = FakeSp([])
    sp.snapshot = "one"
    sp.playlist = lambda _id, *, fields: {"snapshot_id": sp.snapshot}
    source = lm._SpotifySource(sp)
    source.playlist_query = lambda _: None
    source.track_queries = lambda ids, tracks: [f"Artist - {track_id}" for track_id in ids]

    def set_tracks(*ids):
        sp._items = []
        for track_id in ids:
            item = fake_item(track_id, ["Artist"], None, "2026-01-01T00:00:00Z")
            item["track"]["id"] = track_id
            sp._items.append(item)

    def run(pid="p"):
        lm.run(source, [{"id": pid, "name": "Mix", "snapshot_id": sp.snapshot}], directory or tmp_path / "media")

    return sp, set_tracks, run


def test_review_failed_acquisition_cannot_remove_saved_audio(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    state_file = tmp_path / "state.json"
    saved = lm._load_json(state_file)
    [c_file] = (tmp_path / "media").rglob("Artist - C.mp3")
    acquire = lm._stream_spotdl

    def partial(*args):
        downloaded, skipped, misses, _ = acquire(*args)
        return downloaded, skipped, misses, 1

    set_tracks("A", "B")
    sp.snapshot = "two"
    with monkeypatch.context() as failed:
        failed.setattr(lm, "_stream_spotdl", partial)
        run()
    assert not list((tmp_path / "media").rglob("Artist - B.mp3"))
    assert c_file.is_file()
    assert lm._load_json(state_file) == saved

    run()
    assert len(list((tmp_path / "media").rglob("Artist - B.mp3"))) == 1
    assert not c_file.exists()


def test_review_transient_unlink_retries_on_unchanged_spotify_snapshot(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [c_file] = (tmp_path / "media").rglob("Artist - C.mp3")
    unlink = Path.unlink

    def fail_once(path, *args, **kwargs):
        if path == c_file:
            raise PermissionError("fixture")
        return unlink(path, *args, **kwargs)

    set_tracks("A")
    sp.snapshot = "two"
    with monkeypatch.context() as failed:
        failed.setattr(Path, "unlink", fail_once)
        run()
    assert c_file.is_file()
    run()
    assert not c_file.exists()


def test_review_failed_run_cannot_give_folder_to_same_named_playlist(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    acquire = lm._stream_spotdl

    def partial(*args):
        downloaded, skipped, misses, _ = acquire(*args)
        return downloaded, skipped, misses, 1

    set_tracks("A")
    with monkeypatch.context() as failed:
        failed.setattr(lm, "_stream_spotdl", partial)
        run("first")
    [reservation] = (tmp_path / "media").rglob(lm._FOLDER_OWNER)
    assert not list((tmp_path / "media").rglob("*.mp3"))
    set_tracks("B")
    run("second")
    [b_file] = (tmp_path / "media").rglob("Artist - B.mp3")
    assert reservation.parent != b_file.parent
    set_tracks("A")
    run("first")
    [a_file] = (tmp_path / "media").rglob("Artist - A.mp3")
    assert a_file.parent == reservation.parent
    assert _scoped_state(tmp_path / "state.json", tmp_path / "media", "first")["folder"] == str(a_file.parent)


def test_review_returning_track_cancels_pending_removal(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [c_file] = (tmp_path / "media").rglob("Artist - C.mp3")
    old = c_file.read_bytes()
    unlink = Path.unlink

    def inaccessible(path, *args, **kwargs):
        if path == c_file:
            raise PermissionError("fixture")
        return unlink(path, *args, **kwargs)

    set_tracks("A")
    sp.snapshot = "two"
    with monkeypatch.context() as failed:
        failed.setattr(Path, "unlink", inaccessible)
        run()
    assert _scoped_state(tmp_path / "state.json", tmp_path / "media", "p")["files"]["C"] == c_file.name

    set_tracks("A", "C")
    sp.snapshot = "three"
    run()
    assert c_file.read_bytes() == old
    assert _scoped_state(tmp_path / "state.json", tmp_path / "media", "p")["snapshot"] == "three"


def test_review_spotify_snapshot_must_survive_download_and_membership_read(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [c_file] = (tmp_path / "media").rglob("Artist - C.mp3")
    acquire = lm._stream_spotdl

    def download_then_change(*args):
        result = acquire(*args)
        sp.snapshot = "three"  # asynchronous upstream edit during acquisition
        return result

    set_tracks("A", "B")
    sp.snapshot = "two"
    with monkeypatch.context() as changed:
        changed.setattr(lm, "_stream_spotdl", download_then_change)
        run()
    assert c_file.is_file()
    assert _scoped_state(tmp_path / "state.json", tmp_path / "media", "p")["snapshot"] is None
    run()  # a complete read of the new revision confirms C is still absent
    assert not c_file.exists()


def test_review_spotify_missing_count_holds_removal_even_with_same_revision(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [c_file] = (tmp_path / "media").rglob("Artist - C.mp3")
    set_tracks("A")
    sp.snapshot = "two"
    with monkeypatch.context() as partial:
        partial.setattr(sp, "playlist_items", lambda *a, **kw: {"items": sp._items, "next": None, "offset": 0})
        run()
    assert c_file.is_file()
    run()
    assert not c_file.exists()


def test_review_stat_permission_error_preserves_pending_mapping(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [c_file] = (tmp_path / "media").rglob("Artist - C.mp3")
    existing_audio = lm._existing_audio

    def no_access(folder, relative, *, strict=False):
        if relative == c_file.name:
            if strict:
                raise PermissionError("fixture")
            return None
        return existing_audio(folder, relative, strict=strict)

    set_tracks("A")
    sp.snapshot = "two"
    with monkeypatch.context() as failed:
        failed.setattr(lm, "_existing_audio", no_access)
        run()
    assert _scoped_state(tmp_path / "state.json", tmp_path / "media", "p")["files"]["C"] == c_file.name
    run()
    assert not c_file.exists()


def test_review_folder_reservation_survives_process_exit_and_rename(monkeypatch, tmp_path):
    import subprocess
    import sys

    _mock_audio_downloads(monkeypatch, tmp_path)
    root = tmp_path / "media"
    script = """
import os
from pathlib import Path
from types import SimpleNamespace
from songmirror.engine import downloads as lm

lm._spotdl_cmd = lambda: ['mock']
lm.ffmpeg_available = lambda: True
tracks = [dict(id='A', name='A', artist='Artist', keys={'artist|a'}, when=None, duration_ms=1000)]
source = SimpleNamespace(read=lambda _: tracks, playlist_query=lambda _: None, track_queries=lambda ids, _: ids)
def acquire(cmd, folder, timeout):
    (folder / 'partial.mp3').write_bytes((bytes.fromhex('fffb9064') + bytes(413)) * 4)
    os._exit(77)
lm._stream_spotdl = acquire
lm.run(source, [{'id': 'crashed', 'name': 'Mix'}], Path(os.environ['REVIEW_MEDIA_ROOT']))
"""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    env = {**os.environ, "REVIEW_MEDIA_ROOT": str(root),
           "TMPDIR": str(scratch), "TEMP": str(scratch), "TMP": str(scratch)}
    child = subprocess.run([sys.executable, "-c", script], env=env, timeout=15, check=False)
    assert child.returncode == 77
    [partial] = scratch.rglob("partial.mp3")
    [reservation] = root.rglob(lm._FOLDER_OWNER)
    assert not list(root.rglob("*.mp3"))
    assert not (tmp_path / "state.json").exists()
    source = types.SimpleNamespace(
        read=lambda _: [], playlist_query=lambda _: None, track_queries=lambda *_: [],
    )

    lm.run(source, [{"id": "other", "name": "Mix"}, {"id": "crashed", "name": "Renamed"}], root)

    crashed = _scoped_state(tmp_path / "state.json", root, "crashed")
    other = _scoped_state(tmp_path / "state.json", root, "other")
    assert Path(crashed["folder"]) == reservation.parent
    assert Path(other["folder"]) != reservation.parent
    for entry in (crashed, other):
        assert partial.name not in next(Path(entry["folder"]).glob("*.m3u8")).read_text()


def test_review_concurrent_same_named_playlists_isolate_audio(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _mock_audio_downloads(monkeypatch, tmp_path)
    acquire = lm._stream_spotdl
    barrier = Barrier(2, timeout=5)
    base = tmp_path / "media"

    def collide(*args):
        barrier.wait()
        return acquire(*args)

    def sync(identity):
        track = dict(id=identity, name=identity, artist="Artist", isrc=None, keys={f"artist|{identity.lower()}"},
                     when=datetime.now(timezone.utc), duration_ms=1000)
        source = types.SimpleNamespace(
            read=lambda _: [track], playlist_query=lambda _: None,
            track_queries=lambda *_: [f"Artist - {identity}"],
        )
        lm.run(source, [{"id": identity, "name": "Same Mix"}], base)

    monkeypatch.setattr(lm, "_stream_spotdl", collide)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(sync, ("A", "B")))
    states = {track: _scoped_state(tmp_path / "state.json", base, track) for track in ("A", "B")}
    assert states["A"]["folder"] != states["B"]["folder"]
    for identity, entry in states.items():
        folder = Path(entry["folder"])
        assert [path.name for path in folder.glob("*.mp3")] == [f"Artist - {identity}.mp3"]


def test_review_retained_protection_does_not_allow_outside_paths(tmp_path):
    folder = tmp_path / "playlist"
    folder.mkdir()
    outside = tmp_path / "outside.mp3"
    _synthetic_mp3(outside, "Outside")
    original = outside.read_bytes()
    lm._delete_removed(folder, ["relative", "absolute"],
                       {"relative": "../outside.mp3", "absolute": str(outside)})
    assert outside.read_bytes() == original


def test_review_ntfs_rooted_path_cannot_escape_folder(tmp_path):
    if os.name != "nt":
        import pytest
        pytest.skip("requires native Windows rooted path semantics")
    folder = tmp_path / "playlist"
    folder.mkdir()
    outside = tmp_path / "outside.mp3"
    _synthetic_mp3(outside, "Outside")
    rooted = outside.root + str(outside.relative_to(outside.anchor))
    assert Path(rooted).anchor and not Path(rooted).is_absolute()
    assert (folder / rooted).samefile(outside)
    lm._delete_removed(folder, ["removed"], {"removed": rooted})
    assert outside.is_file()


def test_review_unreadable_legacy_subtree_prevents_folder_adoption(monkeypatch, tmp_path):
    import pytest

    if os.name == "nt":
        pytest.skip("requires POSIX permissions")
    _mock_audio_downloads(monkeypatch, tmp_path)
    base = tmp_path / "media"
    legacy = base / "Mix"
    mapped = legacy / "Artist - A.mp3"
    hidden = legacy / "inaccessible" / "unknown.mp3"
    _synthetic_mp3(mapped, "A", "Artist")
    _synthetic_mp3(hidden, "Unknown", "Artist")
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"p": {"folder": str(legacy), "files": {"A": mapped.name}}}))
    source = types.SimpleNamespace(read=lambda _: [], playlist_query=lambda _: None, track_queries=lambda *_: [])
    hidden.parent.chmod(0)
    try:
        if os.access(hidden.parent, os.R_OK):
            pytest.skip("process can read mode-000 directories")
        lm.run(source, [{"id": "p", "name": "Mix"}], base)
    finally:
        hidden.parent.chmod(0o700)
    assert _scoped_state(state, tmp_path / "media", "p")["folder"] != str(legacy)
    assert not (legacy / ".songmirror-owner").exists()
    assert hidden.is_file() and mapped.is_file()


def test_round2_zero_exit_write_error_retries_and_preserves_existing_audio(monkeypatch, tmp_path, capsys):
    stream = lm._stream_spotdl
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    state_file = tmp_path / "state.json"
    saved = lm._load_json(state_file)
    [old] = (tmp_path / "media").rglob("Artist - C.mp3")
    calls = []

    def popen(cmd, **kwargs):
        calls.append(cmd[2:cmd.index("--output")])
        if len(calls) == 2:
            _synthetic_mp3(Path(kwargs["cwd"]) / "Artist - B.mp3", "B", "Artist")
        lines = ['SONGMIRROR_SPOTDL ERROR could not write output file\n'] if len(calls) == 1 else [
            'SONGMIRROR_SPOTDL INFO Downloaded "B"\n',
        ]
        return types.SimpleNamespace(stdout=iter(lines), returncode=0, wait=lambda: None, poll=lambda: 0)

    set_tracks("A", "B")
    sp.snapshot = "two"
    with monkeypatch.context() as failing:
        failing.setattr(lm, "_stream_spotdl", stream)
        failing.setattr(lm.subprocess, "Popen", popen)
        run()
        assert old.is_file() and lm._load_json(state_file) == saved
        output = capsys.readouterr().out
        assert "1 retry pending" in output and "1 unavailable" not in output
        run()
    assert calls == [["Artist - B"], ["Artist - B"]]
    assert not old.exists()
    assert _scoped_state(state_file, tmp_path / "media", "p")["files"]["B"] == "Artist - B.mp3"


def test_round2_unreadable_marker_spares_other_folders(monkeypatch, tmp_path, capsys):
    _, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A")
    run("blocked")
    state_file = tmp_path / "state.json"
    blocked = _scoped_state(state_file, tmp_path / "media", "blocked")
    marker = Path(blocked["folder"]) / lm._FOLDER_OWNER
    original = Path.read_bytes

    def unreadable(path):
        if path == marker:
            raise PermissionError("private raw fixture detail")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", unreadable)
    run("blocked")
    set_tracks("B")
    run("healthy")
    assert _scoped_state(state_file, tmp_path / "media", "blocked") == blocked
    assert _scoped_state(state_file, tmp_path / "media", "healthy")["folder"] != blocked["folder"]
    message = capsys.readouterr().out
    assert "ownership marker" in message and "private raw fixture detail" not in message


def test_round2_interrupted_marker_creation_keeps_legacy_binding(monkeypatch, tmp_path):
    import pytest

    folder = tmp_path / "Mix"
    folder.mkdir()
    _synthetic_mp3(folder / "Artist - A.mp3", "A", "Artist")
    playlist = {"id": "one", "name": "Mix"}
    owner = lm._folder_identity(None, "one")
    marker = folder / lm._FOLDER_OWNER

    def interrupt(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as broken:
        broken.setattr(lm.os, "fsync", interrupt)
        with pytest.raises(KeyboardInterrupt):
            lm._reserve_folder(tmp_path, playlist, owner, "Mix", ["Artist - A.mp3"], create=True)
    assert not marker.exists()
    assert lm._reserve_folder(tmp_path, playlist, owner, "Mix", ["Artist - A.mp3"], create=True) == folder
    assert marker.read_bytes() == owner


def test_round2_pending_unlink_is_hidden_but_revalidated_on_refresh(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [old] = (tmp_path / "media").rglob("Artist - C.mp3")
    [manifest] = old.parent.glob("*.m3u8")
    unlink = Path.unlink

    def denied(path, *args, **kwargs):
        if path == old:
            raise PermissionError
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", denied)
    set_tracks("A")
    sp.snapshot = "two"
    run()
    assert old.is_file() and old.name not in manifest.read_text()
    assert _scoped_state(tmp_path / "state.json", tmp_path / "media", "p")["files"]["C"] == old.name
    lm.refresh(lm._SpotifySource(sp), [{"id": "p", "name": "Mix", "snapshot_id": "two"}], tmp_path / "media")
    assert old.name not in manifest.read_text()
    set_tracks("A", "C")
    sp.snapshot = "three"
    lm.refresh(lm._SpotifySource(sp), [{"id": "p", "name": "Mix", "snapshot_id": "three"}], tmp_path / "media")
    assert old.name in manifest.read_text()


def test_round2_spotify_local_rows_count_but_do_not_block_verified_catalog_removal(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [old] = (tmp_path / "media").rglob("Artist - C.mp3")
    set_tracks("A")
    catalog = sp._items[0]
    local = {"is_local": True, "item": {"type": "track", "id": None, "uri": "spotify:local:Artist:Release:Title:1"}}
    sp.playlist_items = lambda *a, **kw: {"total": 2, "offset": 0, "items": [local], "next": "second"}
    sp.next = lambda _: {"total": 2, "offset": 1, "items": [catalog], "next": None}
    sp.snapshot = "two"
    run()
    assert not old.exists()


def test_round2_pause_can_interrupt_ownership_lock_wait(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    _mock_audio_downloads(monkeypatch, tmp_path)
    base = tmp_path / "media"
    base.mkdir()
    entered = Event()
    paused = Event()
    lock_path = base / ".songmirror-folders"
    writer_lock = lm._writer_lock

    def notify(path, **kwargs):
        if path == lock_path:
            entered.set()
        return writer_lock(path, **kwargs)

    monkeypatch.setattr(lm, "_writer_lock", notify)
    with ThreadPoolExecutor(max_workers=1) as worker:
        with writer_lock(lock_path):
            future = worker.submit(lm.run, FakeSp([]), [{"id": "p", "name": "Mix"}], base,
                                   lambda: "pause" if paused.is_set() else "run")
            assert entered.wait(5)
            paused.set()
            # A canceled wait returns before the holder releases the lock.
            future.result(timeout=2)
    with writer_lock(lock_path):
        assert not (base / "Mix").exists()


def test_round2_spotdl_exhausted_search_stays_unavailable(monkeypatch, tmp_path):
    stream = lm._stream_spotdl
    _, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    calls = []

    def popen(*args, **kwargs):
        calls.append(1)
        return types.SimpleNamespace(stdout=iter([
            "SONGMIRROR_SPOTDL INFO Artist - A: Error\n",
            "SONGMIRROR_SPOTDL ERROR LookupError: No results found for fixture\n",
        ]), returncode=0,
                                     wait=lambda: None, poll=lambda: 0)

    monkeypatch.setattr(lm.subprocess, "Popen", popen)
    monkeypatch.setattr(lm, "_stream_spotdl", stream)
    set_tracks("A")
    run()
    run()
    assert calls == [1]
    assert _scoped_state(tmp_path / "state.json", tmp_path / "media", "p")["unavailable"] == ["A"]


def test_round2_corrupt_marker_is_not_claimed_by_legacy_state(tmp_path):
    folder = tmp_path / "Mix"
    folder.mkdir()
    _synthetic_mp3(folder / "Artist - A.mp3", "A", "Artist")
    marker = folder / lm._FOLDER_OWNER
    marker.write_bytes(b"")
    playlist = {"id": "one", "name": "Mix"}
    owner = lm._folder_identity(None, "one")

    assert lm._reserve_folder(tmp_path, playlist, owner, "Mix", ["Artist - A.mp3"], create=True) is None
    assert marker.read_bytes() == b""
    assert (folder / "Artist - A.mp3").is_file()


def test_round2_process_exit_leaves_no_partial_legacy_marker(tmp_path):
    import subprocess
    import sys

    folder = tmp_path / "Mix"
    folder.mkdir()
    _synthetic_mp3(folder / "Artist - A.mp3", "A", "Artist")
    script = """
import os
import sys
from pathlib import Path
from songmirror.engine import downloads
os.fsync = lambda fd: os._exit(24)
playlist = {"id": "one", "name": "Mix"}
downloads._reserve_folder(Path(sys.argv[1]), playlist, downloads._folder_identity(None, "one"),
                          "Mix", ["Artist - A.mp3"], create=True)
"""
    child = subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=False, timeout=15)
    assert child.returncode == 24
    marker = folder / lm._FOLDER_OWNER
    assert not marker.exists()
    playlist = {"id": "one", "name": "Mix"}
    owner = lm._folder_identity(None, "one")
    assert lm._reserve_folder(tmp_path, playlist, owner, "Mix", ["Artist - A.mp3"], create=True) == folder
    assert marker.read_bytes() == owner


def test_round2_spotify_malformed_local_row_cannot_authorize_removal(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [old] = (tmp_path / "media").rglob("Artist - C.mp3")
    set_tracks("A")
    sp._items.append({"is_local": True, "track": None})
    sp.snapshot = "two"
    run()
    assert old.is_file()
    assert _scoped_state(tmp_path / "state.json", tmp_path / "media", "p")["snapshot"] == "one"


def test_round2_stop_interrupts_playlist_lock_without_reading_source(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A")
    run()
    [audio] = (tmp_path / "media").rglob("*.mp3")
    entered = Event()
    stopped = Event()
    provider_reads = []
    lock_path = audio.parent / ".songmirror-run"
    writer_lock = lm._writer_lock

    def notify(path, **kwargs):
        if path == lock_path:
            entered.set()
        return writer_lock(path, **kwargs)

    def read(*args, **kwargs):
        provider_reads.append(True)
        raise AssertionError("Canceled wait accessed the provider")

    monkeypatch.setattr(lm, "_writer_lock", notify)
    monkeypatch.setattr(sp, "playlist_items", read)
    set_tracks("A", "B")
    sp.snapshot = "two"
    with ThreadPoolExecutor(max_workers=1) as worker:
        with writer_lock(lock_path, lock_threads=False):
            future = worker.submit(lm.run, lm._SpotifySource(sp), [
                {"id": "p", "name": "Mix", "snapshot_id": "two"},
            ], tmp_path / "media", lambda: "stop" if stopped.is_set() else "run")
            assert entered.wait(5)
            stopped.set()
            future.result(timeout=2)
    assert not provider_reads
    with writer_lock(lock_path, lock_threads=False):
        assert _scoped_state(tmp_path / "state.json", tmp_path / "media", "p")["snapshot"] == "one"


def test_round2_spotdl_progress_is_not_mistaken_for_a_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(lm.subprocess, "Popen", lambda *a, **kw: types.SimpleNamespace(
        stdout=iter([
            "Processing query: Michael Jackson - Man in the Mirror\n",
            "SONGMIRROR_SPOTDL INFO Processing query: Error: Example\n",
            'SONGMIRROR_SPOTDL INFO Downloaded "Man in the Mirror"\n',
        ]),
        returncode=0, wait=lambda: None, poll=lambda: 0,
    ))
    assert lm._stream_spotdl(["mock-spotdl"], tmp_path, 5) == (1, 0, 0, 0)


def test_round2_spotdl_initialization_and_missing_fields_are_retryable(monkeypatch, tmp_path):
    for failure in ("Error occurred while reinitializing song: fixture",
                    "Song is missing required fields: fixture", "DownloadError: fixture"):
        monkeypatch.setattr(lm.subprocess, "Popen", lambda *a, **kw: types.SimpleNamespace(
            stdout=iter([failure + "\n"]), returncode=0, wait=lambda: None, poll=lambda: 0,
        ))
        assert lm._stream_spotdl(["mock-spotdl"], tmp_path, 5) == (0, 0, 0, 1)


def test_round2_silent_spotdl_cannot_authorize_cleanup(monkeypatch, tmp_path):
    stream = lm._stream_spotdl
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    state = tmp_path / "state.json"
    before = state.read_bytes()
    [old] = (tmp_path / "media").rglob("Artist - C.mp3")
    monkeypatch.setattr(lm, "_stream_spotdl", stream)
    monkeypatch.setattr(lm.subprocess, "Popen", lambda *a, **kw: types.SimpleNamespace(
        stdout=iter(()), returncode=0, wait=lambda: None, poll=lambda: 0,
    ))
    set_tracks("A", "B")
    sp.snapshot = "two"
    run()
    assert state.read_bytes() == before
    assert old.is_file()


def test_catalog_miss_isolated_before_retrying_native_downloads(monkeypatch, tmp_path, capsys):
    stream = lm._stream_spotdl
    _mock_audio_downloads(monkeypatch, tmp_path)
    monkeypatch.setattr(lm, "_stream_spotdl", stream)
    calls = []

    def popen(cmd, **kwargs):
        queries = cmd[2:cmd.index("--output")]
        calls.append(queries)
        if "Band - Absent" in queries:
            # spotDL 4.6 resolves the whole query list before starting any download.
            lines = ["SONGMIRROR_SPOTDL ERROR An error occurred\n",
                     "SongError: No results found for: Band - Absent\n"]
            code = 1
        else:
            for query in queries:
                _synthetic_mp3(Path(kwargs["cwd"]) / f"{query}.mp3", query.split(" - ")[1], "Band")
            lines = [f'SONGMIRROR_SPOTDL INFO Downloaded "{query}"\n' for query in queries]
            code = 0
        return types.SimpleNamespace(stdout=iter(lines), returncode=code, wait=lambda: code, poll=lambda: code)

    monkeypatch.setattr(lm.subprocess, "Popen", popen)
    source = lm.TargetSource(_FakeTarget([{"id": title, "name": title, "artist": "Band"}
                                         for title in ("First", "Absent", "Last")]))
    playlist = {"id": "mix", "name": "Mix"}
    lm.run(source, [playlist], tmp_path / "media")
    [state] = lm._load_json(tmp_path / "state.json").values()
    assert set(state["files"]) == {"First", "Last"}
    assert state["unavailable"] == ["Absent"]
    assert calls[0] == ["Band - First", "Band - Absent", "Band - Last"]
    assert ["Band - Absent"] in calls
    count = len(calls)
    lm.run(source, [playlist], tmp_path / "media")
    assert len(calls) == count
    assert "Band - Absent" not in capsys.readouterr().out


def test_native_batch_transport_failure_is_not_split(monkeypatch, tmp_path):
    stream = lm._stream_spotdl
    _mock_audio_downloads(monkeypatch, tmp_path)
    monkeypatch.setattr(lm, "_stream_spotdl", stream)
    calls = []

    def popen(cmd, **kwargs):
        calls.append(cmd)
        return types.SimpleNamespace(stdout=iter(["SongError: Spotipy error, no response\n"]),
                                     returncode=1, wait=lambda: 1, poll=lambda: 1)

    monkeypatch.setattr(lm.subprocess, "Popen", popen)
    source = lm.TargetSource(_FakeTarget([{"id": title, "name": title, "artist": "Band"}
                                         for title in ("First", "Last")]))
    lm.run(source, [{"id": "mix", "name": "Mix"}], tmp_path / "media")
    assert len(calls) == 1
    assert not (tmp_path / "state.json").exists()


def test_missing_title_is_retried_when_metadata_recovers(monkeypatch, tmp_path):
    from songmirror.engine.targets.ytmusic import YTMusicBrowserTarget

    queries = _mock_audio_downloads(monkeypatch, tmp_path)
    rows = [{"videoId": vid, "title": title, "artists": [{"name": "Band"}],
             "videoType": "MUSIC_VIDEO_TYPE_ATV"} for vid, title in (("1", ""), ("2", "Other"))]
    target = object.__new__(YTMusicBrowserTarget)
    target._api = types.SimpleNamespace(get_playlist=lambda pid, *, limit: {"tracks": rows})
    source = lm.TargetSource(target)
    playlist = {"playlistId": "PL1", "title": "Mix"}
    lm.run(source, [playlist], tmp_path / "media")
    [state] = lm._load_json(tmp_path / "state.json").values()
    assert state["unavailable"] == []
    assert queries == ["Band - Other"]
    rows[0]["title"] = "Restored"
    lm.run(source, [playlist], tmp_path / "media")
    assert queries == ["Band - Other", "Band - Restored"]


def test_truncated_spotify_addition_cannot_advance_snapshot(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A")
    run()
    state = tmp_path / "state.json"
    before = state.read_bytes()
    set_tracks("A", "B")
    sp.snapshot = "two"
    with monkeypatch.context() as partial:
        partial.setattr(sp, "playlist_items", lambda *a, **kw: {
            "items": sp._items[:1], "total": 2, "offset": 0, "next": None})
        run()
    assert state.read_bytes() == before
    run()
    entry = _scoped_state(state, tmp_path / "media", "p")
    assert entry["snapshot"] == "two"
    assert set(entry["files"]) == {"A", "B"}


def test_jellyfin_upload_uses_reserved_filename_and_native_art(monkeypatch, tmp_path):
    from songmirror.engine import jellyfin, runner
    from songmirror.engine.targets.ytmusic import YTMusicBrowserTarget

    _mock_audio_downloads(monkeypatch, tmp_path)
    monkeypatch.setenv("JELLYFIN_URL", "http://jf.test")
    monkeypatch.setenv("JELLYFIN_API_KEY", "fixture")
    monkeypatch.setattr(lm.media, "fetch_image", lambda url: b"art")
    uploads, fetched = [], []
    monkeypatch.setattr(jellyfin, "fetch_image", lambda url: fetched.append(url) or b"art")
    monkeypatch.setattr(jellyfin.requests, "post",
                        lambda url, **kw: uploads.append(url) or types.SimpleNamespace(ok=True))
    base = tmp_path / "media"
    monkeypatch.setattr(jellyfin, "_playlist_items", lambda *args: [
        {"Id": "old", "Name": "Mix"}, {"Id": "new", "Name": next(base.rglob("*.m3u8")).stem}])
    target = object.__new__(YTMusicBrowserTarget)
    target._api = types.SimpleNamespace(get_playlist=lambda pid, *, limit: {"tracks": []})
    native = {"playlistId": "PL1", "title": "Mix", "thumbnails": [{"url": "https://example.test/art"}]}
    opts = types.SimpleNamespace(download_dir=base, execute=True)
    for title in ("Mix", "Renamed"):
        native["title"] = title
        runner._post_sync(opts, None, [native], source_is_spotify=False, source=target)
    assert uploads == ["http://jf.test/Items/new/Images/Primary"] * 2
    assert fetched == ["https://example.test/art"] * 2


def test_round3_mixed_wrapper_failure_and_silent_omission_keep_saved_audio(monkeypatch, tmp_path, capsys):
    stream = lm._stream_spotdl
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    state = tmp_path / "state.json"
    before = state.read_bytes()
    [old] = (tmp_path / "media").rglob("Artist - C.mp3")
    outcomes = iter(["wrapper error", "silent", "success"])
    requests = []

    def popen(cmd, **kwargs):
        mode = next(outcomes)
        requests.append(cmd[2:cmd.index("--output")])
        stage = Path(kwargs["cwd"])
        assert not stage.is_relative_to(tmp_path / "media")
        _synthetic_mp3(stage / "Artist - B.mp3", "B", "Artist")
        lines = ['Downloaded "B"\n']
        if mode == "wrapper error":
            lines.append("wrapper: PermissionError: [Errno 13] Permission denied: SYNTHETIC_PRIVATE\n")
        elif mode == "success":
            _synthetic_mp3(stage / "Artist - D.mp3", "D", "Artist")
            lines.append('Downloaded "D"\n')
        return types.SimpleNamespace(stdout=iter(lines), returncode=0, wait=lambda: None, poll=lambda: 0)

    monkeypatch.setattr(lm, "_stream_spotdl", stream)
    monkeypatch.setattr(lm.subprocess, "Popen", popen)
    set_tracks("A", "B", "D")
    sp.snapshot = "two"
    for _ in range(2):
        run()
        assert old.is_file() and state.read_bytes() == before
        assert not list((tmp_path / "media").rglob("Artist - B.mp3"))
    run()
    assert not old.exists()
    assert set(_scoped_state(state, tmp_path / "media", "p")["files"]) == {"A", "B", "D"}
    assert requests == [["Artist - B", "Artist - D"]] * 3
    assert "SYNTHETIC_PRIVATE" not in capsys.readouterr().out


def test_round3_confirmed_miss_cannot_mask_a_silent_omission(monkeypatch, tmp_path):
    stream = lm._stream_spotdl
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    state = tmp_path / "state.json"
    original = state.read_bytes()
    [old] = (tmp_path / "media").rglob("Artist - C.mp3")

    def popen(*args, **kwargs):
        _synthetic_mp3(Path(kwargs["cwd"]) / "Artist - B.mp3", "B", "Artist")
        return types.SimpleNamespace(stdout=iter([
            'Downloaded "B"\n', 'LookupError: No results found for song: D\n',
        ]), returncode=0, wait=lambda: None, poll=lambda: 0)

    monkeypatch.setattr(lm, "_stream_spotdl", stream)
    monkeypatch.setattr(lm.subprocess, "Popen", popen)
    set_tracks("A", "B", "D", "Silent")
    sp.snapshot = "two"
    run()
    assert old.is_file() and state.read_bytes() == original
    # Once every attempted query has an outcome, only the proven miss is saved.
    set_tracks("A", "B", "D")
    sp.snapshot = "three"
    run()
    assert not old.exists()
    assert _scoped_state(state, tmp_path / "media", "p")["unavailable"] == ["D"]


def test_round3_repair_does_not_let_failed_output_satisfy_the_saved_snapshot(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A")
    run()
    state = tmp_path / "state.json"
    [original] = (tmp_path / "media").rglob("Artist - A.mp3")
    before = state.read_bytes()
    original.write_bytes(b"invalid pre-existing audio")
    attempts = []

    def write_output(cmd, stage, timeout):
        attempts.append(cmd[2])
        assert not stage.is_relative_to(original.parent)
        audio = stage / original.name
        if len(attempts) == 1:
            audio.write_bytes(b"incomplete staged output from a failed write")
            return 0, 0, 0, 1
        if len(attempts) == 2:
            audio.write_bytes(b"incomplete staged output with a false success")
        else:
            _synthetic_mp3(audio, "A", "Artist")
        return 1, 0, 0, 0

    monkeypatch.setattr(lm, "_stream_spotdl", write_output)
    for _ in range(2):
        run()
        assert state.read_bytes() == before
        assert original.read_bytes() == b"invalid pre-existing audio"
        [manifest] = original.parent.glob("*.m3u8")
        assert original.name not in manifest.read_text()
    run()
    run()
    assert len(attempts) == 3
    assert sp.snapshot == "one"
    mapped = _scoped_state(state, tmp_path / "media", "p")["files"]["A"]
    assert mapped == "Recovered Audio/Artist - A.mp3"
    assert lm._read_audio(original.parent / mapped) is not None
    assert original.read_bytes() == b"invalid pre-existing audio"
    assert manifest.read_text().splitlines()[-1] == mapped


def test_round3_ffmpeg_rejects_truncated_audio_even_with_readable_header(tmp_path):
    import pytest
    import wave

    if not lm.ffmpeg_available():
        pytest.skip("FFmpeg is required to qualify truncated-audio decoding")
    good = tmp_path / "valid.wav"
    bad = tmp_path / "truncated.wav"
    with wave.open(str(good), "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(16000))
    bad.write_bytes(good.read_bytes()[:-1])
    assert lm._read_audio(bad) is not None
    assert lm._decode_audio(good, 5)
    assert not lm._decode_audio(bad, 5)


def test_round3_failed_acquisition_keeps_verified_pending_unlink_hidden(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [old] = (tmp_path / "media").rglob("Artist - C.mp3")
    [manifest] = old.parent.glob("*.m3u8")
    unlink = Path.unlink

    def denied(path, *args, **kwargs):
        if path == old:
            raise PermissionError
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", denied)
    set_tracks("A")
    sp.snapshot = "two"
    run()
    state = tmp_path / "state.json"
    saved = state.read_bytes()
    assert old.name not in manifest.read_text()
    monkeypatch.setattr(lm, "_stream_spotdl", lambda *args: (0, 0, 0, 1))
    set_tracks("A", "B")
    sp.snapshot = "three"
    run()
    assert old.name not in manifest.read_text()
    assert old.is_file() and state.read_bytes() == saved
    set_tracks("A", "B", "C")
    sp.snapshot = "four"
    run()
    assert any(line.endswith(",Artist - C") for line in manifest.read_text().splitlines())
    assert old.is_file() and state.read_bytes() == saved


def test_round3_two_root_first_runs_preserve_both_state_entries(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    sp, set_tracks, _ = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    source = lm._SpotifySource(sp)
    source.track_queries = lambda ids, tracks: [f"Artist - {tid}" for tid in ids]
    left, right = tmp_path / "left", tmp_path / "right"
    barrier = Barrier(2, timeout=5)
    acquire = lm._stream_spotdl

    def blocked(*args):
        barrier.wait()
        return acquire(*args)

    def run(root):
        lm.run(source, [{"id": "p", "name": "Mix", "snapshot_id": sp.snapshot}], root)

    with monkeypatch.context() as racing:
        racing.setattr(lm, "_stream_spotdl", blocked)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(run, (left, right)))
    state = tmp_path / "state.json"
    assert len(lm._load_json(state)) == 2 and "p" not in lm._load_json(state)
    assert set(_scoped_state(state, left, "p")["files"]) == {"A", "C"}
    assert set(_scoped_state(state, right, "p")["files"]) == {"A", "C"}
    set_tracks("A")
    sp.snapshot = "two"
    run(left)
    assert not list(left.rglob("Artist - C.mp3"))
    assert len(list(right.rglob("Artist - C.mp3"))) == 1
    assert _scoped_state(state, right, "p")["snapshot"] == "one"


def test_round3_relocated_or_copied_marker_does_not_import_removal_history(monkeypatch, tmp_path):
    import shutil

    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    state = tmp_path / "state.json"
    original = tmp_path / "media"
    before = _scoped_state(state, original, "p")
    copied = shutil.copytree(original, tmp_path / "copy")
    moved = original.rename(tmp_path / "moved")
    set_tracks("A")
    sp.snapshot = "two"
    source = lm._SpotifySource(sp)
    for root in (copied, moved):
        lm.run(source, [{"id": "p", "name": "Mix", "snapshot_id": "two"}], root)
        assert len(list(root.rglob("Artist - C.mp3"))) == 1
        assert set(_scoped_state(state, root, "p")["files"]) == {"A"}
    assert _scoped_state(state, original, "p") == before


def test_round3_unbound_legacy_state_is_never_overwritten(monkeypatch, tmp_path):
    _, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media = tmp_path / "media"
    old_folder = media / "Mix"
    unrelated = old_folder / "Artist - A.mp3"
    _synthetic_mp3(unrelated, "Unrelated", "Artist")
    state = tmp_path / "state.json"
    legacy = {"snapshot": "legacy", "files": {}, "unavailable": []}
    state.write_text(json.dumps({"p": legacy}))
    set_tracks("A")
    run()
    assert lm._load_json(state)["p"] == legacy
    entry = _scoped_state(state, media, "p")
    assert Path(entry["folder"]) != old_folder
    assert unrelated.is_file()


def test_round3_corrupt_state_is_preserved_and_cannot_authorize_work(monkeypatch, tmp_path):
    _, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    state = tmp_path / "state.json"
    state.write_bytes(b'{"truncated":')
    set_tracks("A")
    run()
    assert state.read_bytes() == b'{"truncated":'
    assert not list((tmp_path / "media").iterdir())


def test_round3_replaced_removal_path_is_kept_pending(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    media = tmp_path / "media"
    [old] = media.rglob("Artist - C.mp3")
    old.unlink()
    _synthetic_mp3(old, "Replacement recording", "Artist")
    new_audio = old.read_bytes()
    set_tracks("A")
    sp.snapshot = "two"
    run()
    entry = _scoped_state(tmp_path / "state.json", media, "p")
    assert old.read_bytes() == new_audio and entry["snapshot"] is None
    assert entry["files"]["C"] == old.name


def test_timestamp_drift_preserves_pending_removal_and_ownership(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media = tmp_path / "media"
    state = tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    [obsolete] = media.rglob("Artist - C.mp3")
    saved = _scoped_state(state, media, "p")
    relative = saved["files"]["C"]
    original_ownership = saved["owned_audio"][relative]
    original_audio = obsolete.read_bytes()

    info = obsolete.stat()
    os.utime(obsolete, ns=(info.st_atime_ns, info.st_mtime_ns + 5_000_000_000))
    drifted = lm._audio_stat(obsolete)
    assert drifted[:3] == original_ownership[:3]
    assert drifted[3] != original_ownership[3]

    warnings = []
    monkeypatch.setattr(lm, "log_warn", lambda message, **_: warnings.append(message))
    set_tracks("A")
    sp.snapshot = "two"
    for _ in range(2):
        warnings.clear()
        run()
        pending = _scoped_state(state, media, "p")
        assert obsolete.read_bytes() == original_audio
        assert lm._audio_stat(obsolete) == drifted
        assert pending["snapshot"] is None
        assert pending["files"]["C"] == relative
        assert pending["owned_audio"][relative] == original_ownership
        [warning] = [line for line in warnings if "saved ownership could not be verified" in line]
        assert "Skipped removal of 1" in warning
        assert relative not in warning and str(media) not in warning


def test_round3_legacy_obsolete_file_without_identity_is_kept(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    media = tmp_path / "media"
    state = tmp_path / "state.json"
    legacy = _scoped_state(state, media, "p")
    legacy.pop("audio_stats")
    legacy.pop("owned_audio")
    legacy.pop("version")
    state.write_text(json.dumps({"p": legacy}))
    [old] = media.rglob("Artist - C.mp3")
    saved = old.read_bytes()
    sp.snapshot = "two"
    set_tracks("A")
    run()
    migrated = _scoped_state(state, media, "p")
    assert "p" not in lm._load_json(state)
    assert migrated["snapshot"] is None and migrated["files"]["C"] == old.name
    assert old.read_bytes() == saved


def test_round3_declared_duration_detects_playable_truncated_mp3(tmp_path):
    import subprocess

    import pytest

    if not (ffmpeg := lm._ffmpeg_path()):
        pytest.skip("FFmpeg is required to qualify truncated MP3 decoding")
    good = tmp_path / "valid.mp3"
    bad = tmp_path / "truncated.mp3"
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                    "-c:a", "libmp3lame", "-b:a", "128k", str(good)], check=True, capture_output=True)
    data = good.read_bytes()
    bad.write_bytes(data[:len(data) // 2])
    assert lm._read_audio(bad).info.length > 3
    assert lm._decode_audio(good, 5)
    assert not lm._decode_audio(bad, 5)


def test_round3_existing_nested_mirror_audio_is_never_claimed_or_removed(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A")
    run()
    media = tmp_path / "media"
    state = tmp_path / "state.json"
    saved = _scoped_state(state, media, "p")
    folder = Path(saved["folder"])
    nested_root = folder / "nested-root"
    child = nested_root / "nested-playlist"
    child.mkdir(parents=True)
    marker = child / lm._FOLDER_OWNER
    marker.write_bytes(lm._folder_identity(None, "child"))
    foreign = child / "Artist - B.mp3"
    _synthetic_mp3(foreign, "B", "Artist")
    original = foreign.read_bytes()
    [manifest] = folder.glob("*.m3u8")
    set_tracks("A", "B")
    sp.snapshot = "two"
    run()
    qualified = _scoped_state(state, media, "p")
    assert qualified["files"]["B"] == "Artist - B.mp3"
    assert foreign.relative_to(folder).as_posix() not in manifest.read_text()

    # An entry written by a predecessor may already refer through the boundary.
    relative = foreign.relative_to(folder).as_posix()
    qualified["files"]["B"] = relative
    qualified["audio_stats"][relative] = lm._audio_stat(foreign)
    key = json.dumps([str(media), "spotify", "", "p"])
    state.write_text(json.dumps({key: qualified}))
    set_tracks("A")
    sp.snapshot = "three"
    run()
    assert foreign.read_bytes() == original
    pending = _scoped_state(state, media, "p")
    assert pending["files"]["B"] == relative and pending["snapshot"] is None

    before = state.read_bytes()
    lm.run(sp, [{"id": "child", "name": "Nested", "snapshot_id": "four"}], nested_root)
    assert state.read_bytes() == before


def test_round3_finalization_preserves_other_hardlinks(monkeypatch, tmp_path):
    folder = tmp_path / "Mix"
    folder.mkdir()
    outside = tmp_path / "original.mp3"
    _synthetic_mp3(outside, "A", "Artist")
    audio = folder / "Artist - A.mp3"
    os.link(outside, audio)
    before = outside.read_bytes(), outside.stat().st_mtime_ns
    track = dict(id="A", name="A", artist="Artist", isrc=None, keys={"artist|a"}, album="New tag",
                 when=datetime(2026, 1, 1, tzinfo=timezone.utc), duration_ms=1000)
    *_, files, _ = lm.finalize_folder(folder, [track])
    assert files == {"A": audio.name}
    assert (outside.read_bytes(), outside.stat().st_mtime_ns) == before


def test_round3_refresh_cannot_restore_truncated_audio_after_repair(monkeypatch, tmp_path):
    import subprocess

    import pytest

    if not (ffmpeg := lm._ffmpeg_path()):
        pytest.skip("FFmpeg is required to qualify truncated MP3 recovery")
    decode = lm._decode_audio
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    monkeypatch.setattr(lm, "_decode_audio", decode)
    original = tmp_path / "complete.mp3"
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                    "-c:a", "libmp3lame", "-b:a", "128k", "-metadata", "title=A", "-metadata", "artist=Artist",
                    str(original)], check=True, capture_output=True)
    good = original.read_bytes()

    def acquire(cmd, stage, timeout):
        (stage / "Artist - A.mp3").write_bytes(good)
        return 1, 0, 0, 0

    monkeypatch.setattr(lm, "_stream_spotdl", acquire)
    set_tracks("A")
    run()
    [audio] = (tmp_path / "media").rglob("Artist - A.mp3")
    [manifest] = audio.parent.glob("*.m3u8")
    audio.write_bytes(good[:len(good) // 2])
    run()
    assert manifest.read_text().splitlines()[-1] == "Recovered Audio/Artist - A.mp3"
    rendered = manifest.read_bytes()
    lm.refresh(lm._SpotifySource(sp), [{"id": "p", "name": "Mix", "snapshot_id": "one"}], tmp_path / "media")
    assert manifest.read_bytes() == rendered
    run()
    assert manifest.read_bytes() == rendered

    # Pending unlinks take a separate refresh render path.
    obsolete = audio.parent / "Artist - C.mp3"
    _synthetic_mp3(obsolete, "C", "Artist")
    state = tmp_path / "state.json"
    base = tmp_path / "media"
    saved = _scoped_state(state, base, "p")
    saved["files"]["C"] = obsolete.name
    saved["audio_stats"][obsolete.name] = lm._audio_stat(obsolete)
    saved["owned_audio"][obsolete.name] = lm._audio_stat(obsolete)
    saved["pending_unlinks"] = ["C"]
    saved["snapshot"] = None
    state.write_text(json.dumps({json.dumps([str(base), "spotify", "", "p"]): saved}))
    lm.refresh(lm._SpotifySource(sp), [{"id": "p", "name": "Mix", "snapshot_id": "one"}], base)
    assert manifest.read_bytes() == rendered
    assert obsolete.is_file()


def test_interrupted_staging_preserves_export_state_and_existing_audio(monkeypatch, tmp_path):
    import pytest

    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    media, state = tmp_path / "media", tmp_path / "state.json"
    before = state.read_bytes()
    [old] = media.rglob("Artist - C.mp3")
    [manifest] = old.parent.glob("*.m3u8")
    exported = manifest.read_bytes()
    original = old.read_bytes(), lm._audio_stat(old)
    copy = lm.shutil.copyfileobj

    def interrupted(src, dst):
        if Path(src.name).name == "Artist - B.mp3":
            assert Path(dst.name).suffix == ".part"
            dst.write(src.read(800))
            raise KeyboardInterrupt("fixture interrupted before promotion")
        return copy(src, dst)

    set_tracks("A", "B")
    sp.snapshot = "two"
    with monkeypatch.context() as fault:
        fault.setattr(lm.shutil, "copyfileobj", interrupted)
        with pytest.raises(KeyboardInterrupt):
            run()
    assert not list(media.rglob("Artist - B.mp3"))
    assert (old.read_bytes(), lm._audio_stat(old)) == original
    assert state.read_bytes() == before and manifest.read_bytes() == exported

    run()
    assert not old.exists()
    assert _scoped_state(state, media, "p")["files"]["B"] == "Artist - B.mp3"
    assert manifest.read_text().splitlines()[-2:] == ["#EXTINF:0,Artist - B", "Artist - B.mp3"]


def test_legacy_marked_audio_is_preserved_and_excluded(monkeypatch, tmp_path):
    _, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A")
    run()
    media = tmp_path / "media"
    [audio] = media.rglob("Artist - A.mp3")
    old = audio.read_bytes(), lm._audio_stat(audio)
    marker = lm._copy_marker(audio)
    marker.touch()
    run()
    assert marker.exists() and (audio.read_bytes(), lm._audio_stat(audio)) == old
    [manifest] = audio.parent.glob("*.m3u8")
    assert manifest.read_text().splitlines()[-1] == "Recovered Audio/Artist - A.mp3"


def test_promotion_refuses_target_created_after_placement_check(monkeypatch, tmp_path):
    import pytest

    stage, folder = tmp_path / "stage", tmp_path / "out"
    stage.mkdir()
    folder.mkdir()
    src = stage / "Test.mp3"
    _synthetic_mp3(src, "Test")
    target = folder / src.name
    promote = lm._promote_audio

    def race(staged, destination):
        assert staged.suffix == ".part" and staged.read_bytes() == src.read_bytes()
        destination.write_bytes(b"concurrent replacement")
        return promote(staged, destination)

    monkeypatch.setattr(lm, "_promote_audio", race)
    with pytest.raises(FileExistsError):
        lm._place_audio(stage, folder, src.name, 5)
    assert target.read_bytes() == b"concurrent replacement"
    assert not lm._copy_marker(target).exists()


def test_catalog_abort_cannot_mask_write_failure(monkeypatch, tmp_path):
    stream = lm._stream_spotdl
    _mock_audio_downloads(monkeypatch, tmp_path)
    monkeypatch.setattr(lm, "_stream_spotdl", stream)
    attempts = []

    def popen(*args, **kwargs):
        attempts.append(1)
        return types.SimpleNamespace(stdout=iter([
            "SONGMIRROR_SPOTDL ERROR An error occurred\n",
            "wrapper: PermissionError: [Errno 13] Permission denied\n",
            "SongError: No results found for: Band - A\n",
        ]), returncode=1, wait=lambda: 1, poll=lambda: 1)

    monkeypatch.setattr(lm.subprocess, "Popen", popen)
    native = lm.TargetSource(_FakeTarget([{"id": "A", "name": "A", "artist": "Band"}]))
    for _ in range(2):
        lm.run(native, [{"id": "mix", "name": "Mix"}], tmp_path / "media")
    assert len(attempts) == 2
    assert not (tmp_path / "state.json").exists()


def test_spotify_null_row_does_not_advance_a_full_count_snapshot(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A")
    run()
    state = tmp_path / "state.json"
    before = state.read_bytes()
    set_tracks("A", "B")
    sp.snapshot = "two"
    sp._items[1]["track"] = None
    run()
    assert state.read_bytes() == before
    set_tracks("A", "B")
    run()
    assert set(_scoped_state(state, tmp_path / "media", "p")["files"]) == {"A", "B"}


def test_spotify_partial_web_fallback_cannot_cache_the_official_revision(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A")
    run()
    partial = lm._read_tracks_api(sp, "p", verify=True)
    sp.snapshot = "two"
    set_tracks("A", "B")
    monkeypatch.setattr(lm.spotify_web, "enabled", lambda: True)
    monkeypatch.setattr(lm, "_read_tracks_web", lambda _: partial)

    def forbidden(*args, **kwargs):
        raise lm.spotipy.SpotifyException(403, -1, "fixture forbidden")

    with monkeypatch.context() as fallback:
        fallback.setattr(sp, "playlist_items", forbidden)
        run()
    state = tmp_path / "state.json"
    assert _scoped_state(state, tmp_path / "media", "p")["snapshot"] is None
    run()
    assert _scoped_state(state, tmp_path / "media", "p")["files"].keys() == {"A", "B"}


def test_matching_replacement_never_inherits_permission_to_unlink(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    [old] = (tmp_path / "media").rglob("Artist - C.mp3")
    old.unlink()
    _synthetic_mp3(old, "C", "Artist")  # Same path and metadata as the managed recording.
    os.utime(old, ns=(1_500_000_000_000_000_000, 1_500_000_000_000_000_000))
    before = old.read_bytes(), old.stat().st_mtime_ns
    sp.snapshot = "two"
    run()  # It can be matched for playback without becoming managed.
    saved = _scoped_state(tmp_path / "state.json", tmp_path / "media", "p")
    assert saved["files"]["C"] == old.name and old.name not in saved["owned_audio"]
    set_tracks("A")
    sp.snapshot = "three"
    run()
    assert (old.read_bytes(), old.stat().st_mtime_ns) == before


def test_copy_guard_preserves_long_filenames_and_fails_closed(monkeypatch, tmp_path):
    import errno
    import pytest

    stage, folder = tmp_path / "stage", tmp_path / "out"
    stage.mkdir()
    folder.mkdir()
    name = "A" * 246 + ".mp3"
    try:
        _synthetic_mp3(stage / name, "Long file")
    except OSError as exc:
        if exc.errno == errno.ENAMETOOLONG:
            pytest.skip("fixture volume does not support a 250-byte basename")
        raise
    path, created = lm._place_audio(stage, folder, name, 5)
    assert created and path.is_file()
    guard = lm._copy_marker(path)
    assert guard == lm._copy_marker(path.with_name(name.lower()))
    real = Path.lstat

    def unreadable(candidate):
        if candidate == guard:
            raise PermissionError("fixture")
        return real(candidate)

    monkeypatch.setattr(Path, "lstat", unreadable)
    assert lm._existing_audio(folder, name) is None
    with pytest.raises(PermissionError):
        lm._existing_audio(folder, name, strict=True)


def test_unsupported_promotion_preserves_state_and_committed_audio(monkeypatch, tmp_path):
    import errno

    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    before = state.read_bytes()
    [old] = media.rglob("Artist - C.mp3")
    original = old.read_bytes(), lm._audio_stat(old)
    warnings = []
    monkeypatch.setattr(lm, "log_warn", lambda message, **_: warnings.append(message))

    def unavailable(staged, target):
        assert staged.is_file() and staged.suffix == ".part" and not target.exists()
        raise OSError(errno.EOPNOTSUPP, "fixture")

    monkeypatch.setattr(lm, "_promote_audio", unavailable)
    set_tracks("A", "B")
    sp.snapshot = "two"
    run()
    assert state.read_bytes() == before
    assert (old.read_bytes(), lm._audio_stat(old)) == original
    assert not list(media.rglob("Artist - B.mp3"))
    assert any("atomic no-replace support" in line for line in warnings)


def test_short_successful_copy_cannot_publish(monkeypatch, tmp_path):
    import pytest

    stage, folder = tmp_path / "stage", tmp_path / "out"
    folder.mkdir()
    source = stage / "Test.mp3"
    _synthetic_mp3(source, "Test")
    monkeypatch.setattr(lm.shutil, "copyfileobj", lambda incoming, output: output.write(incoming.read(12)))
    with pytest.raises(PermissionError, match="incomplete"):
        lm._place_audio(stage, folder, source.name, 5)
    assert not list(folder.rglob("*.mp3"))


def test_kill_before_or_after_atomic_promotion_leaves_no_partial_media(tmp_path):
    import subprocess
    import sys

    stage, folder = tmp_path / "stage", tmp_path / "mirror"
    folder.mkdir()
    source = stage / "Artist - A.mp3"
    _synthetic_mp3(source, "A")
    script = """
import os
import sys
from pathlib import Path
from songmirror.engine import downloads as lm

stage, target, point = sys.argv[1:]
promote = lm._promote_audio
def interrupt(staged, final):
    if point == "after":
        promote(staged, final)
    os._exit(73)
lm._promote_audio = interrupt
lm._place_audio(Path(stage), Path(target), "Artist - A.mp3", 5)
"""
    final = folder / source.name
    for point in ("before", "after"):
        result = subprocess.run([sys.executable, "-c", script, str(stage), str(folder), point],
                                timeout=20, check=False)
        assert result.returncode == 73
        assert list(lm._mirror_audio_paths(folder)) == ([final] if point == "after" else [])
        if point == "before":
            assert not final.exists() and len(list(folder.rglob("*.part"))) == 1
        else:
            assert final.read_bytes() == source.read_bytes()
            if os.name != "nt":
                assert any(path.samefile(final) for path in folder.rglob("*.part"))

    path, ownership = lm._place_audio(stage, folder, source.name, 5)
    assert path == final and ownership is None


def test_case_alias_promotion_never_overwrites_on_case_insensitive_volume(monkeypatch, tmp_path):
    import pytest

    if _case_sensitive(tmp_path):
        pytest.skip("requires case-insensitive destination")
    stage, folder = tmp_path / "source", tmp_path / "out"
    folder.mkdir()
    source = stage / "TRACK.mp3"
    _synthetic_mp3(source, "Track")
    promote = lm._promote_audio

    def competing_alias(staged, target):
        target.with_name(target.name.lower()).write_bytes(b"independent recording")
        return promote(staged, target)

    monkeypatch.setattr(lm, "_promote_audio", competing_alias)
    with pytest.raises(FileExistsError):
        lm._place_audio(stage, folder, source.name, 5)
    assert (folder / "track.mp3").read_bytes() == b"independent recording"


def test_abort_export_replace_preserves_previous_export_and_audio(monkeypatch, tmp_path):
    import pytest

    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    [manifest] = media.rglob("*.m3u8")
    before = manifest.read_bytes(), state.read_bytes()
    replace = os.replace

    def interrupt(staged, dest):
        if dest == manifest:
            assert Path(staged).suffix == ".part" and Path(staged).stat().st_size
            assert manifest.read_bytes() == before[0]
            raise KeyboardInterrupt
        return replace(staged, dest)

    set_tracks("A", "B")
    sp.snapshot = "two"
    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", interrupt)
        with pytest.raises(KeyboardInterrupt):
            run()
    assert (manifest.read_bytes(), state.read_bytes()) == before
    assert len(list(media.rglob("Artist - C.mp3"))) == 1
    [b] = media.rglob("Artist - B.mp3")
    saved = b.read_bytes(), lm._audio_stat(b)
    run()
    assert not list(media.rglob("Artist - C.mp3"))
    assert (b.read_bytes(), lm._audio_stat(b)) == saved
    assert b.name not in _scoped_state(state, media, "p")["owned_audio"]


def test_restart_after_export_before_state_reuses_uncommitted_audio(monkeypatch, tmp_path):
    import pytest

    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    before = state.read_bytes()
    set_tracks("A", "B")
    sp.snapshot = "two"

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as fault:
        fault.setattr(lm, "_save_json", interrupt)
        with pytest.raises(KeyboardInterrupt):
            run()
    [manifest] = media.rglob("*.m3u8")
    [b] = media.rglob("Artist - B.mp3")
    assert b.name in manifest.read_text() and "Artist - C.mp3" not in manifest.read_text()
    assert state.read_bytes() == before
    original = b.read_bytes(), lm._audio_stat(b)

    def unexpected(*args):
        raise AssertionError("already published audio must be reused")

    monkeypatch.setattr(lm, "_stream_spotdl", unexpected)
    run()
    entry = _scoped_state(state, media, "p")
    assert entry["snapshot"] == "two" and entry["files"]["B"] == b.name
    assert b.name not in entry["owned_audio"]
    assert (b.read_bytes(), lm._audio_stat(b)) == original


def test_new_tags_and_artwork_are_ready_at_promotion(monkeypatch, tmp_path):
    from mutagen.id3 import ID3

    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A")
    sp._items[0]["track"]["album"] = {"name": "Release", "images": [{"url": "https://example.test/art"}]}
    monkeypatch.setattr(lm, "_fetch_image", lambda url, cache: b"synthetic cover")
    promote = lm._promote_audio
    calls = []

    def inspect_promotion(staged, final):
        tags = ID3(staged)
        assert str(tags["TALB"]) == "Release"
        assert tags.getall("APIC")[0].data == b"synthetic cover"
        assert not final.exists()
        calls.append(staged.read_bytes())
        return promote(staged, final)

    monkeypatch.setattr(lm, "_promote_audio", inspect_promotion)
    run()
    [audio] = (tmp_path / "media").rglob("Artist - A.mp3")
    assert calls == [audio.read_bytes()]


def test_refresh_keeps_audio_bytes_and_only_updates_proven_timestamps(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    [a], [c] = media.rglob("Artist - A.mp3"), media.rglob("Artist - C.mp3")
    [manifest] = media.rglob("*.m3u8")
    saved = _scoped_state(state, media, "p")
    a_before = a.read_bytes(), lm._audio_stat(a)
    c.unlink()
    _synthetic_mp3(c, "C", "Artist")
    c_before = c.read_bytes(), lm._audio_stat(c)
    for item in sp._items:
        item["added_at"] = "2026-02-01T00:00:00Z"
        item["track"]["album"] = {"name": "New tags", "images": [{"url": "https://example.test/art"}]}
    monkeypatch.setattr(lm, "_fetch_image", lambda url, cache: b"synthetic cover")
    manifest.unlink()
    lm.refresh(lm._SpotifySource(sp), [{"id": "p", "name": "Mix", "snapshot_id": "one"}], media)
    assert manifest.exists() and (a.parent / "cover.jpg").read_bytes() == b"synthetic cover"
    assert a.read_bytes() == a_before[0]
    assert (c.read_bytes(), lm._audio_stat(c)) == c_before
    recorded = _scoped_state(state, media, "p")
    assert recorded["owned_audio"][c.name] == saved["owned_audio"][c.name] != c_before[1]
    if lm.file_times.supported():
        now = lm._audio_stat(a)
        assert now[:3] == a_before[1][:3] and now[3] != a_before[1][3]
        assert recorded["owned_audio"][a.name] == recorded["audio_stats"][a.name] == now
    else:
        assert lm._audio_stat(a) == a_before[1]


def test_private_acquisition_hardlink_cannot_retag_existing_audio(monkeypatch, tmp_path):
    import pytest

    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    set_tracks("A", "C")
    run()
    media, state = tmp_path / "media", tmp_path / "state.json"
    [old] = media.rglob("Artist - C.mp3")
    original = old.read_bytes()
    saved = state.read_bytes()

    def aliased_download(cmd, folder, timeout):
        try:
            os.link(old, folder / "Artist - B.mp3")
        except OSError as exc:
            pytest.skip(f"test volume cannot create the hard link ({exc.errno})")
        return 1, 0, 0, 0

    set_tracks("A", "B")
    sp.snapshot = "two"
    sp._items[-1]["track"]["album"] = {"name": "Unrelated release"}
    monkeypatch.setattr(lm, "_stream_spotdl", aliased_download)
    run()
    assert old.read_bytes() == original and state.read_bytes() == saved
    assert not list(media.rglob("Artist - B.mp3"))


def test_atomic_export_keeps_scanner_read_permissions(tmp_path):
    import stat
    import pytest

    if os.name != "posix":
        pytest.skip("requires POSIX mode bits")
    playlist = tmp_path / "Mix.m3u8"
    previous_umask = os.umask(0o022)
    try:
        lm._write_export(playlist, ["#EXTM3U"])
    finally:
        os.umask(previous_umask)
    assert stat.S_IMODE(playlist.stat().st_mode) == 0o644
    playlist.chmod(0o640)
    lm._write_export(playlist, ["#EXTM3U", "track.mp3"])
    assert stat.S_IMODE(playlist.stat().st_mode) == 0o640
    assert playlist.read_text().splitlines() == ["#EXTM3U", "track.mp3"]


def test_export_does_not_authorize_removal_after_source_revision_changes(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    [old] = media.rglob("Artist - C.mp3")
    original = old.read_bytes(), lm._audio_stat(old)
    export = lm._write_export

    def change_source(path, lines):
        export(path, lines)
        sp.snapshot = "three"

    monkeypatch.setattr(lm, "_write_export", change_source)
    set_tracks("A", "B")
    sp.snapshot = "two"
    run()
    entry = _scoped_state(state, media, "p")
    assert entry["snapshot"] is None and entry["files"]["C"] == old.name
    assert (old.read_bytes(), lm._audio_stat(old)) == original


_SOURCE_DATE_NS = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()) * 1_000_000_000
_SIMULATED = pytest.mark.skipif(os.name == "nt", reason="simulates native Windows APIs on POSIX")


def _time_platform(monkeypatch, *, fd, nofollow, windows):
    """Give os.utime the requested capabilities and record every time change."""
    real = os.utime
    calls = {"path": [], "fd": [], "handle": [], "open": []}

    def utime(target, *args, follow_symlinks=True, **kwargs):
        if isinstance(target, int):
            if not fd:
                raise TypeError("utime: path should be string, bytes or os.PathLike, not int")
            calls["fd"].append(os.fstat(target).st_ino)
        elif not follow_symlinks and not nofollow:
            # The exact rejection from the shipped Windows CPython 3.13.18 build.
            raise NotImplementedError("utime: follow_symlinks unavailable on this platform")
        else:
            calls["path"].append(Path(target).name)
        return real(target, *args, follow_symlinks=follow_symlinks, **kwargs)

    def handle_times(handle, atime, mtime):
        calls["handle"].append(os.fstat(handle).st_ino)
        real(handle, ns=(atime, mtime))

    def attributes(path):
        calls["open"].append(Path(path).name)
        return os.open(path, os.O_RDONLY | os.O_NOFOLLOW)

    monkeypatch.setattr(os, "utime", utime)
    monkeypatch.setattr(os, "supports_fd", (os.supports_fd - {real}) | ({utime} if fd else set()))
    monkeypatch.setattr(os, "supports_follow_symlinks",
                        (os.supports_follow_symlinks - {real}) | ({utime} if nofollow else set()))
    monkeypatch.setattr(lm.file_times, "_WINDOWS", windows)
    monkeypatch.setattr(lm.file_times, "_os_handle", lambda descriptor: descriptor)
    monkeypatch.setattr(lm.file_times, "_windows_set_times", handle_times)
    monkeypatch.setattr(lm.file_times, "_windows_open_attributes", attributes)
    return calls


class _WindowsStat:
    """A stat result carrying Windows CPython ctime and birth-time values."""

    def __init__(self, info, ctime_ns, birthtime_ns):
        self._info, self.st_ctime_ns, self.st_birthtime_ns = info, ctime_ns, birthtime_ns

    def __getattr__(self, name):
        return getattr(self._info, name)

    def __getitem__(self, index):
        return self._info[index]


def _windows_stat_model(monkeypatch, *, path_ctime="creation"):
    """Model Windows CPython 3.13 stat semantics on POSIX.

    Path stat/lstat (win32_xstat) copy the creation time into st_ctime. fstat
    (_Py_attribute_data_to_stat) reports the NTFS ChangeTime as st_ctime. Both
    report the creation time as st_birthtime, which SetFileTime with a null
    creation time never changes. NTFS tunnelling gives a file created at a name
    that was just deleted or renamed away that name's creation time; the
    roughly 15 second window is ignored, which is the worst case for identity
    checks. A file at a fresh name gets a new creation time. path_ctime="change"
    models the change that CPython's st_ctime deprecation notice anticipates.
    """
    import itertools
    import stat as stat_module

    real = {name: getattr(os, name) for name in ("lstat", "stat", "fstat", "unlink", "rename", "replace")}
    created, tunnelled, sequence = {}, {}, itertools.count(1)

    def name_of(path, dir_fd=None):
        if isinstance(path, int) or dir_fd is not None:
            return None
        return os.path.abspath(os.fspath(path))

    def creation(info, name=None):
        key = (info.st_dev, info.st_ino)
        if key not in created:
            inherited = tunnelled.pop(name, None) if name else None
            # Otherwise unique, and earlier than any change time of the file.
            created[key] = inherited if inherited is not None else info.st_ctime_ns - 1_000 * next(sequence)
        return created[key]

    def path_stat(stat_name):
        def wrapped(path, *args, **kwargs):
            info = real[stat_name](path, *args, **kwargs)
            if isinstance(path, int) or not stat_module.S_ISREG(info.st_mode):
                return info
            birth = creation(info, name_of(path, kwargs.get("dir_fd")))
            return _WindowsStat(info, birth if path_ctime == "creation" else info.st_ctime_ns + 1, birth)
        return wrapped

    def fstat(fd):
        info = real["fstat"](fd)
        if not stat_module.S_ISREG(info.st_mode):
            return info
        return _WindowsStat(info, info.st_ctime_ns + 1, creation(info))

    def vacate(path, dir_fd, *, removing):
        try:
            info = real["lstat"](path, dir_fd=dir_fd)
        except (OSError, TypeError, ValueError):
            return
        if not stat_module.S_ISREG(info.st_mode):
            return
        name = name_of(path, dir_fd)
        if name:
            tunnelled[name] = creation(info, name)
        if removing and info.st_nlink <= 1:
            created.pop((info.st_dev, info.st_ino), None)

    def unlink(path, *, dir_fd=None):
        vacate(path, dir_fd, removing=True)
        return real["unlink"](path, dir_fd=dir_fd)

    def moving(move_name):
        def wrapped(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
            vacate(dst, dst_dir_fd, removing=True)
            vacate(src, src_dir_fd, removing=False)
            return real[move_name](src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        return wrapped

    monkeypatch.setattr(os, "lstat", path_stat("lstat"))
    monkeypatch.setattr(os, "stat", path_stat("stat"))
    monkeypatch.setattr(os, "fstat", fstat)
    monkeypatch.setattr(os, "unlink", unlink)
    monkeypatch.setattr(os, "remove", unlink)
    monkeypatch.setattr(os, "rename", moving("rename"))
    monkeypatch.setattr(os, "replace", moving("replace"))


_REFRESHED_NS = int(datetime(2026, 2, 1, tzinfo=timezone.utc).timestamp()) * 1_000_000_000
_STAT_PLATFORMS = pytest.mark.parametrize(
    "platform", ["native", pytest.param("windows-model", marks=_SIMULATED)])


def _refresh_platform(monkeypatch, platform):
    """Run natively, or under Windows CPython stat semantics with Windows timestamp APIs."""
    if platform == "windows-model":
        _windows_stat_model(monkeypatch)
        return _time_platform(monkeypatch, fd=False, nofollow=False, windows=True)
    return None


def _digest(path):
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _refresh_all(sp, media, added_at="2026-02-01T00:00:00Z"):
    for item in sp._items:
        item["added_at"] = added_at
    lm.refresh(lm._SpotifySource(sp), [{"id": "p", "name": "Mix", "snapshot_id": sp.snapshot}], media)


def _mirror_snapshot(media, state):
    """State bytes, exported audio references, and every published audio file."""
    [export] = media.rglob("*.m3u8")
    lines = export.read_text(encoding="utf-8").splitlines()
    audio = {path.relative_to(media).as_posix(): (path.read_bytes(), lm._audio_stat(path))
             for path in media.rglob("*.mp3")}
    return state.read_bytes(), sorted(line for line in lines if line and not line.startswith("#")), audio


def _no_new_media_or_staging(media, before):
    assert {path.relative_to(media).as_posix() for path in media.rglob("*.mp3")} == set(before[2])
    if os.name != "nt":
        assert not [path for path in media.rglob("*") if path.name.startswith(".songmirror-audio-")]


@_SIMULATED
@pytest.mark.parametrize("fd, nofollow, windows", [(False, False, True), (True, False, False)],
                         ids=["native-windows-apis", "descriptor-only"])
def test_dated_acquisition_dates_open_staging_file_without_no_follow_utime(monkeypatch, tmp_path, fd, nofollow,
                                                                           windows):
    calls = _time_platform(monkeypatch, fd=fd, nofollow=nofollow, windows=windows)
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    published = sorted(media.rglob("*.mp3"))
    assert [path.name for path in published] == ["Artist - A.mp3", "Artist - C.mp3"]
    assert [path.stat().st_mtime_ns for path in published] == [_SOURCE_DATE_NS] * 2
    # The staged inode dated through its handle is the inode that was published.
    assert sorted(calls["handle" if windows else "fd"]) == sorted(path.stat().st_ino for path in published)
    assert calls["path"] == [] and calls["handle" if fd else "fd"] == []
    saved = _scoped_state(state, media, "p")
    for path in published:
        assert saved["owned_audio"][path.name] == saved["audio_stats"][path.name] == lm._audio_stat(path)
    set_tracks("A", "C")
    before = _mirror_snapshot(media, state)
    run()
    assert _mirror_snapshot(media, state) == before


@_SIMULATED
def test_dated_acquisition_without_handle_timestamps_fails_closed_before_staging(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    before = _mirror_snapshot(media, state)
    # Path-based no-follow utime exists here, but it is never used as a fallback.
    calls = _time_platform(monkeypatch, fd=False, nofollow=True, windows=False)
    warnings = []
    monkeypatch.setattr(lm, "log_warn", lambda message, **_: warnings.append(message))
    set_tracks("A", "B")
    sp.snapshot = "two"
    run()
    assert _mirror_snapshot(media, state) == before
    _no_new_media_or_staging(media, before)
    assert calls == {"path": [], "fd": [], "handle": [], "open": []}
    assert any("(TimestampUnavailable)" in line and "atomic no-replace support" in line for line in warnings)


@pytest.mark.parametrize("failure", ["rejected", "not-persisted"])
def test_timestamp_failure_preserves_existing_audio_export_and_state(monkeypatch, tmp_path, failure):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    before = _mirror_snapshot(media, state)
    real = lm.file_times.set_times
    warnings = []

    def broken(fd, atime, mtime):
        if failure == "rejected":
            raise PermissionError(13, "fixture")
        real(fd, atime, mtime + 2_000_000_000)

    monkeypatch.setattr(lm.file_times, "set_times", broken)
    monkeypatch.setattr(lm, "log_warn", lambda message, **_: warnings.append(message))
    set_tracks("A", "B")
    sp.snapshot = "two"
    run()
    assert _mirror_snapshot(media, state) == before
    _no_new_media_or_staging(media, before)
    expected = "(PermissionError)" if failure == "rejected" else "(TimestampUnavailable)"
    assert any(expected in line for line in warnings)
    monkeypatch.setattr(lm.file_times, "set_times", real)
    run()
    [added] = media.rglob("Artist - B.mp3")
    assert added.stat().st_mtime_ns == _SOURCE_DATE_NS
    assert _scoped_state(state, media, "p")["owned_audio"][added.name] == lm._audio_stat(added)


@_SIMULATED
def test_substituted_staging_path_cannot_redirect_dates_or_publish(monkeypatch, tmp_path):
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    before = _mirror_snapshot(media, state)
    [existing] = media.rglob("Artist - C.mp3")
    real = lm.file_times.set_times
    substituted = []

    def substitute(fd, atime, mtime):
        [staging] = media.rglob(".songmirror-audio-*/audio.part")
        staging.unlink()
        staging.symlink_to(existing)
        substituted.append(staging)
        real(fd, atime, mtime + 7_000_000_000)

    monkeypatch.setattr(lm.file_times, "set_times", substitute)
    set_tracks("A", "B")
    sp.snapshot = "two"
    run()
    assert len(substituted) == 1
    assert _mirror_snapshot(media, state) == before
    assert not list(media.rglob("Artist - B.mp3"))
    # The substitute is retained for inspection, never removed or published.
    assert substituted[0].is_symlink() and os.readlink(substituted[0]) == str(existing)


def test_open_handle_date_survives_close_and_atomic_promotion(tmp_path):
    stage, folder = tmp_path / "stage", tmp_path / "mirror"
    folder.mkdir()
    source = stage / "Album" / "Artist - A.mp3"
    _synthetic_mp3(source, "A")
    stamp = lm.file_times.representable(_SOURCE_DATE_NS + 123_456_789)
    target, facts = lm._place_audio(stage, folder, "Album/Artist - A.mp3", 5, stamp=stamp)
    assert target == folder / "Album" / "Artist - A.mp3" and target.read_bytes() == source.read_bytes()
    assert target.stat().st_mtime_ns == stamp == facts[3] and lm._audio_stat(target) == facts
    assert [path.name for path in folder.rglob("*")] == ["Album", "Artist - A.mp3"]


def test_timestamp_handle_for_published_audio_cannot_write_bytes(tmp_path):
    path = tmp_path / "Artist - A.mp3"
    _synthetic_mp3(path, "A")
    original = path.read_bytes()
    stamp = lm.file_times.representable(_SOURCE_DATE_NS)
    fd = lm.file_times.open_for_times(path)
    try:
        info = os.fstat(fd)
        assert lm.file_times.is_plain_file(info) and lm._file_facts(info)[:2] == lm._audio_stat(path)[:2]
        with pytest.raises(OSError):
            os.write(fd, b"x")
        lm.file_times.set_times(fd, info.st_atime_ns, stamp)
    finally:
        os.close(fd)
    assert path.read_bytes() == original and path.stat().st_mtime_ns == stamp


def test_windows_file_time_conversion_and_resolution(monkeypatch):
    assert lm.file_times._filetime(0) == 116_444_736_000_000_000
    assert lm.file_times._filetime(_SOURCE_DATE_NS + 199) == (_SOURCE_DATE_NS + 100) // 100 + 116_444_736_000_000_000
    with pytest.raises(ValueError):
        lm.file_times._filetime(-11_644_473_600 * 1_000_000_000)
    monkeypatch.setattr(lm.file_times, "_WINDOWS", True)
    monkeypatch.setattr(os, "supports_fd", os.supports_fd - {os.utime})
    assert lm.file_times.supported()
    assert lm.file_times.representable(_SOURCE_DATE_NS + 199) == _SOURCE_DATE_NS + 100
    monkeypatch.setattr(lm.file_times, "_WINDOWS", False)
    assert not lm.file_times.supported()
    with pytest.raises(lm.file_times.TimestampUnavailable):
        lm.file_times.set_times(0, 0, 0)


@_SIMULATED
def test_refresh_dates_verified_audio_through_attribute_handle_on_windows_apis(monkeypatch, tmp_path):
    _windows_stat_model(monkeypatch)
    calls = _time_platform(monkeypatch, fd=False, nofollow=False, windows=True)
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    [a], [c] = media.rglob("Artist - A.mp3"), media.rglob("Artist - C.mp3")
    saved = _scoped_state(state, media, "p")
    a_before = a.read_bytes(), lm._audio_stat(a)
    c.unlink()
    _synthetic_mp3(c, "C", "Artist")
    c_before = c.read_bytes(), lm._audio_stat(c)
    for item in sp._items:
        item["added_at"] = "2026-02-01T00:00:00Z"
    calls["handle"].clear()
    lm.refresh(lm._SpotifySource(sp), [{"id": "p", "name": "Mix", "snapshot_id": "one"}], media)
    refreshed = int(datetime(2026, 2, 1, tzinfo=timezone.utc).timestamp()) * 1_000_000_000
    now = lm._audio_stat(a)
    assert a.read_bytes() == a_before[0] and now[:3] == a_before[1][:3] and now[3] == refreshed
    assert (c.read_bytes(), lm._audio_stat(c)) == c_before
    assert calls["open"] == [a.name] and calls["handle"] == [now[1]] and calls["path"] == []
    recorded = _scoped_state(state, media, "p")
    assert recorded["owned_audio"][a.name] == recorded["audio_stats"][a.name] == now
    assert recorded["owned_audio"][c.name] == saved["owned_audio"][c.name] != c_before[1]


@_SIMULATED
def test_windows_stat_model_matches_cpython_3_13_semantics(monkeypatch, tmp_path):
    _windows_stat_model(monkeypatch)
    _time_platform(monkeypatch, fd=False, nofollow=False, windows=True)
    path = tmp_path / "Artist - A.mp3"
    path.write_bytes(b"first")
    named = os.lstat(path)
    assert named.st_ctime_ns == named.st_birthtime_ns == os.stat(path).st_ctime_ns
    fd = lm.file_times.open_for_times(path)
    try:
        handle = os.fstat(fd)
        assert handle.st_birthtime_ns == named.st_ctime_ns != handle.st_ctime_ns
        lm.file_times.set_times(fd, handle.st_atime_ns, _REFRESHED_NS)
        dated = os.fstat(fd)
    finally:
        os.close(fd)
    after = os.lstat(path)
    assert after.st_ctime_ns == after.st_birthtime_ns == named.st_ctime_ns
    assert dated.st_ctime_ns != after.st_ctime_ns and dated.st_mtime_ns == after.st_mtime_ns == _REFRESHED_NS
    assert lm.file_times.path_ctime_established(after)
    assert lm._handle_facts(dated) == lm._file_facts(after) != lm._file_facts(dated)
    # NTFS tunnelling: a new file at the vacated name inherits its creation time.
    path.unlink()
    path.write_bytes(b"second")
    assert os.lstat(path).st_birthtime_ns == os.lstat(path).st_ctime_ns == named.st_birthtime_ns
    moved = tmp_path / "moved.bin"
    path.rename(moved)
    path.write_bytes(b"third")
    assert os.lstat(path).st_birthtime_ns == os.lstat(moved).st_birthtime_ns == named.st_birthtime_ns
    fresh = tmp_path / "Artist - B.mp3"
    fresh.write_bytes(b"x")
    assert os.lstat(fresh).st_birthtime_ns != named.st_birthtime_ns


@_STAT_PLATFORMS
def test_refreshed_owned_recording_remains_legitimately_removable(monkeypatch, tmp_path, platform):
    _refresh_platform(monkeypatch, platform)
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    [a] = media.rglob("Artist - A.mp3")
    digest = _digest(a)
    _refresh_all(sp, media)
    assert a.stat().st_mtime_ns == _REFRESHED_NS and _digest(a) == digest
    recorded = _scoped_state(state, media, "p")
    assert recorded["owned_audio"][a.name] == recorded["audio_stats"][a.name] == lm._audio_stat(a)
    set_tracks("C")
    sp.snapshot = "two"
    run()
    assert not a.exists()


@_STAT_PLATFORMS
def test_replacement_recording_stays_protected_after_attempted_refresh(monkeypatch, tmp_path, platform):
    _refresh_platform(monkeypatch, platform)
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    [a] = media.rglob("Artist - A.mp3")
    saved = _scoped_state(state, media, "p")["owned_audio"][a.name]
    a.unlink()
    _synthetic_mp3(a, "A", "Artist")
    replacement = _digest(a), lm._audio_stat(a)
    _refresh_all(sp, media)
    assert (_digest(a), lm._audio_stat(a)) == replacement
    assert _scoped_state(state, media, "p")["owned_audio"][a.name] == saved != replacement[1]
    set_tracks("C")
    sp.snapshot = "two"
    run()
    assert (_digest(a), lm._audio_stat(a)) == replacement


def _swap_for_copy(path, aside):
    """Move a recording away and put an identical-bytes copy, a new file, at its name."""
    import shutil

    path.rename(aside)
    shutil.copyfile(aside, path)


@_STAT_PLATFORMS
def test_substitution_before_handle_acquisition_is_not_dated_or_owned(monkeypatch, tmp_path, platform):
    _refresh_platform(monkeypatch, platform)
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    [a] = media.rglob("Artist - A.mp3")
    aside = tmp_path / "moved-original.bin"
    saved = _scoped_state(state, media, "p")["owned_audio"][a.name]
    original = _digest(a), lm._audio_stat(a)
    acquire = lm.file_times.open_for_times

    def substitute_first(path):
        if path.name == a.name and not aside.exists():
            _swap_for_copy(path, aside)
        return acquire(path)

    monkeypatch.setattr(lm.file_times, "open_for_times", substitute_first)
    _refresh_all(sp, media)
    assert aside.exists() and (_digest(aside), lm._audio_stat(aside)[:4]) == (original[0], original[1][:4])
    substitute = _digest(a), lm._audio_stat(a)
    assert substitute[0] == original[0] and substitute[1][3] != _REFRESHED_NS
    assert _scoped_state(state, media, "p")["owned_audio"][a.name] == saved != substitute[1]
    set_tracks("C")
    sp.snapshot = "two"
    run()
    assert (_digest(a), lm._audio_stat(a)) == substitute


@_STAT_PLATFORMS
def test_substitution_after_handle_close_never_transfers_ownership(monkeypatch, tmp_path, platform):
    _refresh_platform(monkeypatch, platform)
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    [a] = media.rglob("Artist - A.mp3")
    aside = tmp_path / "moved-original.bin"
    digest = _digest(a)
    stamp = lm._refresh_stamp

    def substitute_after(path, expected, when):
        facts = stamp(path, expected, when)
        if facts and path.name == a.name:
            _swap_for_copy(path, aside)
        return facts

    monkeypatch.setattr(lm, "_refresh_stamp", substitute_after)
    _refresh_all(sp, media)
    recorded = _scoped_state(state, media, "p")["owned_audio"][a.name]
    substitute = _digest(a), lm._audio_stat(a)
    assert recorded == lm._audio_stat(aside) and recorded[:2] != substitute[1][:2]
    assert _digest(aside) == substitute[0] == digest
    set_tracks("C")
    sp.snapshot = "two"
    run()
    assert (_digest(a), lm._audio_stat(a)) == substitute and _digest(aside) == digest


@pytest.mark.parametrize("platform, failure", [
    ("native", "set-times-rejected"),
    pytest.param("windows-model", "set-times-rejected", marks=_SIMULATED),
    pytest.param("windows-model", "ctime-semantics-unestablished", marks=_SIMULATED),
])
def test_refresh_that_cannot_complete_preserves_audio_and_state(monkeypatch, tmp_path, platform, failure):
    if failure == "ctime-semantics-unestablished":
        _windows_stat_model(monkeypatch, path_ctime="change")
        _time_platform(monkeypatch, fd=False, nofollow=False, windows=True)
    else:
        _refresh_platform(monkeypatch, platform)
    sp, set_tracks, run = _review_spotify(monkeypatch, tmp_path)
    media, state = tmp_path / "media", tmp_path / "state.json"
    set_tracks("A", "C")
    run()
    before = state.read_bytes()
    audio = {path.name: (_digest(path), lm._audio_stat(path)) for path in media.rglob("*.mp3")}
    warnings = []
    monkeypatch.setattr(lm, "log_warn", lambda message, **_: warnings.append(message))
    if failure == "set-times-rejected":
        def rejected(fd, atime, mtime):
            raise PermissionError(13, "fixture")

        monkeypatch.setattr(lm.file_times, "set_times", rejected)
    _refresh_all(sp, media)
    assert state.read_bytes() == before
    assert {path.name: (_digest(path), lm._audio_stat(path)) for path in media.rglob("*.mp3")} == audio
    if failure == "set-times-rejected":
        assert any("(PermissionError)" in line for line in warnings)
