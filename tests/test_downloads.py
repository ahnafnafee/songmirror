"""Offline self-check for the local download mirror: `uv run python test_downloads.py`."""

import json
import os
import tempfile
import types
from datetime import datetime, timezone
from pathlib import Path

from songmirror.engine import downloads as lm
from songmirror.engine.targets.base import MirrorTarget


class FakeSp:
    def __init__(self, items):
        self._items = items

    def playlist_items(self, playlist_id, additional_types=("track",), limit=100):
        return {"items": self._items, "next": None}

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
            downloaded, skipped, code = lm._stream_spotdl(["x"], Path(tmp), 5)
    finally:
        lm.subprocess.Popen = real
    assert (downloaded, skipped, code) == (1, 1, 0)


def test_run_retries_track_after_spotdl_permission_error(monkeypatch, tmp_path):
    state = tmp_path / "state.json"
    monkeypatch.setenv("DOWNLOAD_STATE_FILE", str(state))
    monkeypatch.setattr(lm, "_spotdl_cmd", lambda: ["spotdl"])
    monkeypatch.setattr(lm, "ffmpeg_available", lambda: True)
    source = types.SimpleNamespace(
        read=lambda playlist: [{"id": "song"}],
        playlist_query=lambda playlist: None,
        track_queries=lambda ids, tracks: ids,
    )
    playlist = {"id": "playlist", "name": "Mix", "snapshot_id": "snapshot"}
    results = iter([
        ["PermissionError: [Errno 13] Permission denied: 'Artist/Album'\n"],
        ['Downloaded "Artist - Title"\n'],
    ])
    monkeypatch.setattr(lm.subprocess, "Popen", lambda *args, **kwargs: types.SimpleNamespace(
        stdout=iter(next(results)), returncode=0, wait=lambda: None, poll=lambda: 0,
    ))
    files = iter([(0, 0, 0, {}, ["song"]), (0, 0, 0, {"song": "Artist/Album/Track.mp3"}, [])])
    monkeypatch.setattr(lm, "finalize_folder", lambda *args: next(files))

    lm.run(source, [playlist], str(tmp_path))
    assert not state.exists()

    lm.run(source, [playlist], str(tmp_path))
    assert lm._load_json(state)["playlist"] == {
        "snapshot": "snapshot", "folder": str(tmp_path / "Mix"),
        "files": {"song": "Artist/Album/Track.mp3"}, "unavailable": [],
    }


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
        (folder / "A" / "Alpha - Song One.mp3").write_bytes(b"x")  # untagged -> matched by filename stem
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
    lm.read_tracks = lambda sp, pid: []
    lm._download_one = lambda sp, pl, folder, t, tracks, new, rem, prev: (calls.append(folder.name), (True, {}, set()))[1]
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
    monkeypatch.setattr(lm, "_stream_spotdl", lambda cmd, *_: (queries.append(cmd[2]) or 0, 0, 0))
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
    monkeypatch.setattr(lm, "_stream_spotdl", lambda cmd, *_: (queries.append(cmd[2]) or 0, 0, 0))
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


def _synthetic_mp3(path, title, artist="Example Artist"):
    from mutagen.easyid3 import EasyID3

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * 4)
    tags = EasyID3()
    tags["title"] = [title]
    tags["artist"] = [artist]
    tags.save(path)


def _mock_audio_downloads(monkeypatch, tmp_path):
    queries = []
    monkeypatch.setenv("DOWNLOAD_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.delenv("LOCAL_LIBRARY_DIR", raising=False)
    monkeypatch.setattr(lm, "_spotdl_cmd", lambda: ["mock-spotdl"])
    monkeypatch.setattr(lm, "ffmpeg_available", lambda: True)

    def download(cmd, folder, timeout):
        batch = cmd[2:cmd.index("--output")]
        for query in batch:
            artist, title = query.split(" - ", 1)
            _synthetic_mp3(folder / f"{query}.mp3", title, artist)
        queries.extend(batch)
        return len(batch), 0, 0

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
    assert entry["files"] == {"replacement": "Artist - Song.mp3"}

    target._tracks.clear()
    lm.run(source, [native], base)
    assert not audio.exists()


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
    assert lm._stream_spotdl(["mock-spotdl"], tmp_path, 5) == (1, 0, 0)
    output = capsys.readouterr().out
    assert "local download failed (RuntimeError)" in output
    assert "spotDL reported an error" in output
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
    assert not second.exists()

    rows.clear()
    data["trackCount"] = 0
    lm.run(source, [playlist], base)
    assert not list(base.rglob("*.mp3"))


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
    item = fake_item("Current", ["Artist"], None, "2026-01-01T00:00:00Z")
    item["track"]["id"] = "current"
    sp = FakeSp([item])
    playlist = {"id": "valid", "name": "Mix", "snapshot_id": "two"}

    lm.run(sp, [playlist], base)
    assert old.is_file() and current.is_file()
    sp._items.clear()
    lm.run(sp, [{**playlist, "snapshot_id": "three"}], base)
    assert old.is_file() and not current.exists()
