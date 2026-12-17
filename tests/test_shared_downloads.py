"""Shared mirror behavior at the same filesystem entry points used by sync."""

import base64
import errno
import json
import os
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC

from songmirror.engine import downloads, local_library, shared_downloads
from songmirror.engine.resolve_cache import file_lock


# 20 ms of silence with no tags. Tests use real FLAC parsing and copying.
SILENCE = base64.b64decode(
    "ZkxhQwAAACICQAJAAAAAAASVAfQA8AAAAAAAAAAAAAAAAAAAAAAAAAAAhAAADgYAAABmZm1wZWcAAAAA//hkCACfNwAAAEEt"
)
ISRC = "GBSMU2629433"


def audio(path, title, isrc=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(SILENCE)
    tags = FLAC(path)
    tags["title"] = title
    tags["artist"] = "Artist"
    tags["album"] = "Album"
    if isrc:
        tags["isrc"] = isrc
    tags.save(padding=lambda _: 0)
    return path


def track(track_id, name, added_at="", isrc=None):
    return {"id": track_id, "name": name, "artist": "Artist", "album": "Album",
            "added_at": added_at, "isrc": isrc, "duration_ms": 20}


def playlist(name, tracks, source_id=None):
    return {"id": source_id or name, "name": name, "tracks": tracks}


def source(account="account", read=lambda pl: pl["tracks"]):
    target = SimpleNamespace(source=account, provider="example", catalog_ids_global=False,
                             playlist_tracks=read, playlist_count=lambda pl: pl.get("count"))
    return downloads.TargetSource(target)


def entries(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "#EXTM3U"
    return [path.parent / line for line in lines if line and not line.startswith("#")]


def titles(path):
    return [FLAC(file)["title"][0] for file in entries(path)]


@pytest.fixture
def mirror(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_MIRROR_LAYOUT", "shared")
    monkeypatch.setenv("LOCAL_MIRROR_ORDER", "newest")
    monkeypatch.delenv("LOCAL_LIBRARY_DIR", raising=False)
    monkeypatch.setenv("DOWNLOAD_STATE_FILE", str(tmp_path / "legacy.json"))
    monkeypatch.setattr(downloads, "_spotdl_cmd", lambda: ["spotdl"])
    monkeypatch.setattr(downloads, "ffmpeg_available", lambda: True)
    local_library._INDEX_CACHE.clear()
    yield tmp_path / "downloads", tmp_path / "downloads" / "SongMirror Shared Library"
    local_library._INDEX_CACHE.clear()


@pytest.fixture
def acquisitions(monkeypatch):
    seen = []

    def download(command, folder, timeout):
        name = command[2].removeprefix("Artist - ")
        seen.append(name)
        audio(folder / "spotdl.flac", name)
        return 1, 0, 0

    monkeypatch.setattr(downloads, "_stream_spotdl", download)
    return seen


def test_shared_audio_across_passes_and_reference_only_removal(mirror, acquisitions, tmp_path, monkeypatch):
    base, shared = mirror
    original = audio(tmp_path / "local" / "original.flac", "Both", ISRC)
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(original.parent))
    original_stat = original.stat().st_mtime_ns, original.read_bytes()
    a = playlist("First", [track("a", "Both", "2026-12-01", "GB-SMU-26-29433"),
                           track("b", "Only first", "2026-12-02")])
    b = playlist("Second", [track("c", "Only second", "2026-12-01"),
                            track("d", "Both", "2026-12-02", ISRC)])

    downloads.run(source(), [a], base)
    first = shared / "First.m3u8"
    common = entries(first)[1]
    audio_stat = common.stat().st_mtime_ns, common.read_bytes()
    downloads.run(source("another"), [b], base)
    second = shared / "Second.m3u8"
    assert titles(first) == ["Only first", "Both"]
    assert titles(second) == ["Both", "Only second"]
    assert entries(second)[0] == common
    assert common != original and FLAC(common)["isrc"] == [ISRC]
    assert acquisitions == ["Only first", "Only second"]
    assert len(list(shared.rglob("*.flac"))) == 3

    downloads.run(source(), [{**a, "tracks": []}], base)
    assert entries(first) == [] and entries(second)[0] == common
    downloads.run(source("another"), [{**b, "tracks": []}], base)
    assert entries(second) == []
    assert (common.stat().st_mtime_ns, common.read_bytes()) == audio_stat
    assert (original.stat().st_mtime_ns, original.read_bytes()) == original_stat


def test_refresh_reuses_audio_and_keeps_ties_and_undated_positions(mirror, acquisitions, monkeypatch):
    base, shared = mirror
    tracks = [track("a", "First tie", "2026-12-02"), track("b", "Undated first"),
              track("c", "Old", "2026-12-01"), track("d", "Second tie", "2026-12-02"),
              track("e", "Undated second"), track("a", "First tie", "2026-12-02")]
    pl = playlist("Order", tracks)
    downloads.run(source(), [pl], base)
    m3u = shared / "Order.m3u8"
    assert titles(m3u) == ["First tie", "Second tie", "Old", "Undated first", "Undated second"]
    mtimes = {file: file.stat().st_mtime_ns for file in entries(m3u)}
    monkeypatch.setenv("LOCAL_MIRROR_ORDER", "oldest")
    downloads.refresh(source(), [pl], base)
    assert titles(m3u) == ["Old", "First tie", "Second tie", "Undated first", "Undated second"]
    assert {file: file.stat().st_mtime_ns for file in entries(m3u)} == mtimes
    assert len(acquisitions) == 5


def test_same_names_and_server_local_ids_do_not_overwrite(mirror, acquisitions):
    base, shared = mirror
    for account in ("first", "second"):
        downloads.run(source(account), [playlist("Same", [track("raw", "Same title")])], base)
    m3us = sorted(shared.glob("*.m3u8"))
    assert len(m3us) == 2
    assert entries(m3us[0]) != entries(m3us[1])
    assert len(acquisitions) == 2

    downloads.run(source("second"), [playlist("Same", [])], base)
    assert entries(shared / "Same.m3u8")
    assert sum(not entries(m3u) for m3u in m3us) == 1


def test_conflicting_recordings_are_kept_separate(mirror, acquisitions):
    base, shared = mirror
    first = playlist("Studio", [track("studio", "Song", isrc=ISRC)])
    second = playlist("Alternate", [track("alt", "Song", isrc="USUM71900001")])
    third = playlist("Live", [track("live", "Song (Live)", isrc=ISRC)])
    fourth = playlist("Mislabeled", [track("other", "Different title", isrc=ISRC)])
    downloads.run(source(), [first, second, third, fourth], base)
    assert len({entries(m3u)[0] for m3u in shared.glob("*.m3u8")}) == 4
    assert len(acquisitions) == 4


def test_shared_acquisition_rejects_conflicting_local_and_downloaded_recordings(mirror, tmp_path, monkeypatch):
    base, shared = mirror
    original = audio(tmp_path / "local" / "other.flac", "Song", "USUM71900001")
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(original.parent))

    def download(command, folder, timeout):
        audio(folder / "spotdl.flac", "Song (Live)", ISRC)
        return 1, 0, 0

    monkeypatch.setattr(downloads, "_stream_spotdl", download)
    downloads.run(source(), [playlist("Studio", [track("id", "Song", isrc=ISRC)])], base)
    assert entries(shared / "Studio.m3u8") == []
    assert not list(shared.rglob("*.flac"))
    assert FLAC(original)["isrc"] == ["USUM71900001"]


def test_failed_and_incomplete_reads_keep_last_playlist(mirror, acquisitions):
    base, shared = mirror
    pl = playlist("Keep", [track("id", "Song"), track("id2", "Other")])
    downloads.run(source(), [pl], base)
    m3u = shared / "Keep.m3u8"
    old = m3u.read_bytes()

    def failed(pl):
        raise OSError("provider unavailable")

    downloads.run(source(read=failed), [pl], base)
    downloads.run(source(), [{**pl, "count": 2, "tracks": pl["tracks"][:1]}], base)
    downloads.run(source(), [{**pl, "tracks": [
        {**pl["tracks"][0], "_metadata_incomplete": True},
    ]}], base)
    assert m3u.read_bytes() == old
    assert acquisitions == ["Song", "Other"]


def test_spotify_premature_end_keeps_last_playlist(mirror, tmp_path, monkeypatch):
    base, shared = mirror
    original = audio(tmp_path / "local" / "one.flac", "Song", ISRC)
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(original.parent))
    item = {"added_at": None, "track": {"id": "song", "type": "track", "name": "Song",
            "external_ids": {"isrc": ISRC}, "artists": [{"name": "Artist"}], "duration_ms": 20}}
    page = {"items": [item], "next": None, "total": 1, "offset": 0}
    sp = SimpleNamespace(playlist_items=lambda *args, **kwargs: page)
    pl = playlist("Spotify", [])
    downloads.run(sp, [pl], base)
    m3u = shared / "Spotify.m3u8"
    assert titles(m3u) == ["Song"]
    page.update(items=[{"track": None}, {"item": None}, item,
                       {"track": {"type": "track", "id": None, "is_local": True}},
                       {"track": {"type": "episode"}},
                       {"track": {"type": "track", "id": None, "is_playable": False}}],
                total=6)
    downloads.run(sp, [{**pl, "id": "mixed", "name": "Mixed"}], base)
    assert titles(shared / "Mixed.m3u8") == ["Song"]
    page.update(items=[], total=1)
    downloads.refresh(sp, [pl], base)
    assert titles(m3u) == ["Song"]


def test_web_sync_mirror_uses_spotify_playlist_profile_scope(mirror, tmp_path, monkeypatch):
    from songmirror.engine import runner

    base, shared = mirror
    original = audio(tmp_path / "local" / "one.flac", "Song", ISRC)
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(original.parent))
    monkeypatch.delenv("JELLYFIN_URL", raising=False)
    item = {"track": {"id": "song", "name": "Song", "artists": [{"name": "Artist"}],
                      "external_ids": {"isrc": ISRC}, "duration_ms": 20}}
    page = {"items": [item], "next": None, "total": 1, "offset": 0}
    sp = SimpleNamespace(playlist_items=lambda *args, **kwargs: page)
    opts = SimpleNamespace(download_dir=str(base), execute=True)

    for account in ("one", "two"):
        target = SimpleNamespace(provider="spotify", source=account, _sp=sp)
        runner._post_sync(opts, sp, [playlist("Same", [])], source=target)
    first, second = sorted(shared.glob("*.m3u8"))
    assert entries(first) == entries(second) and titles(first) == ["Song"]


def test_cookie_mirror_rejects_an_unidentified_entry(mirror, tmp_path, monkeypatch):
    from songmirror.engine import spotify_cookie

    base, shared = mirror
    original = audio(tmp_path / "local" / "one.flac", "Song")
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(original.parent))
    page = {"items": [{"itemV2": {"data": {
        "uri": "spotify:track:id", "name": "Song",
        "artists": {"items": [{"profile": {"name": "Artist"}}]},
        "trackDuration": {"totalMilliseconds": 20},
    }}}], "totalCount": 1}
    monkeypatch.setattr(spotify_cookie, "_pf", lambda *args: {"playlistV2": {"content": page}})
    pl = playlist("Cookie", [])
    downloads.run(None, [pl], base)
    m3u = shared / "Cookie.m3u8"
    assert titles(m3u) == ["Song"]
    page["items"] = [{"itemV2": {"data": {}}}]
    downloads.run(None, [pl], base)
    assert titles(m3u) == ["Song"]


def test_shared_playlist_skips_unavailable_rows_but_keeps_a_valid_reference(mirror, acquisitions):
    base, shared = mirror
    known = track("known", "Known (Live)")
    downloads.run(source(), [playlist("Grey", [known])], base)
    pl = playlist("Grey", [
        {"id": "known", "unavailable": True},
        {"id": "hidden", "unavailable": True, "_metadata_incomplete": True},
        {"id": None, "is_local": True},
        track("a", "Song"),
    ])
    downloads.run(source(), [{**pl, "count": 4}], base)
    assert titles(shared / "Grey.m3u8") == ["Known (Live)", "Song"]
    assert acquisitions == ["Known (Live)", "Song"]


def test_cookie_mirror_skips_typed_ghosts_and_hidden_tracks(mirror, tmp_path, monkeypatch):
    from songmirror.engine import spotify_cookie

    base, shared = mirror
    original = audio(tmp_path / "local" / "one.flac", "Song")
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(original.parent))
    items = [{"uri": "spotify:track:id", "name": "Song",
              "artists": {"items": [{"profile": {"name": "Artist"}}]},
              "trackDuration": {"totalMilliseconds": 20}},
             {"uri": "spotify:track:hidden", "is_metadata_hidden": True},
             {"uri": "spotify:local:this:that"}, {"__typename": "NotFound"}]
    page = {"items": [{"itemV2": {"data": item}} for item in items] + [{"itemV2": None}],
            "totalCount": len(items) + 1}
    monkeypatch.setattr(spotify_cookie, "_pf", lambda *args: {"playlistV2": {"content": page}})
    downloads.run(None, [playlist("Cookie", [])], base)
    assert titles(shared / "Cookie.m3u8") == ["Song"]


def test_web_fallback_skips_known_rows_but_rejects_unexplained_shortfall(monkeypatch):
    import spotify_scraper

    from songmirror.engine import spotify_web

    rows = [
        SimpleNamespace(track=None),
        SimpleNamespace(track=SimpleNamespace(uri="spotify:local:a:b:c")),
        SimpleNamespace(track=SimpleNamespace(id="normal", name="Song", playable=True)),
        SimpleNamespace(track=SimpleNamespace(id="hidden", name="", playable=False)),
    ]
    page = SimpleNamespace(tracks=rows, total_tracks=len(rows))
    monkeypatch.setattr(spotify_scraper, "SpotifyClient", lambda: SimpleNamespace(
        get_playlist=lambda *args, **kwargs: page, close=lambda: None,
    ))
    normal, hidden = spotify_web.playlist_tracks("playlist", strict=True)
    assert normal["id"] == "normal" and hidden["unavailable"] is True
    rows.pop()
    with pytest.raises(RuntimeError, match="full playlist"):
        spotify_web.playlist_tracks("playlist", strict=True)


@pytest.mark.parametrize(("artist", "name"), [
    ("Artist", "../secret.spotdl"), ("Artist", "artist:other"),
    ("Artist", "https://youtu.be/unknown"), ("", "all-user-playlists"),
])
def test_track_metadata_cannot_request_a_file_url_or_collection(mirror, acquisitions, artist, name):
    base, shared = mirror
    downloads.run(source(), [playlist("Untrusted", [{**track("id", name), "artist": artist}])], base)
    assert entries(shared / "Untrusted.m3u8") == []
    assert acquisitions == []


def test_local_library_does_not_index_linked_files_in_shared_mode(mirror, acquisitions, tmp_path, monkeypatch):
    base, shared = mirror
    outside = audio(tmp_path / "external" / "one.flac", "Song", ISRC)
    local = tmp_path / "local"
    local.mkdir()
    (local / "one.flac").symlink_to(outside)
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(local))
    read_tags = local_library._tags

    def check_tags(path):
        assert not path.is_symlink(), "the index must skip symlinks before reading any tags"
        return read_tags(path)

    monkeypatch.setattr(local_library, "_tags", check_tags)
    downloads.run(source(), [playlist("Link", [track("id", "Song", isrc=ISRC)])], base)
    assert titles(shared / "Link.m3u8") == ["Song"]
    assert acquisitions == ["Song"] and FLAC(outside)["isrc"] == [ISRC]


def test_retry_after_interrupted_playlist_publication(mirror, acquisitions, monkeypatch):
    base, shared = mirror
    pl = playlist("Interrupted", [track("a", "Song")])
    downloads.run(source(), [{**pl, "tracks": []}], base)
    m3u = shared / "Interrupted.m3u8"
    previous = m3u.read_bytes()
    replace = os.replace

    def fail_playlist(src, dest):
        if str(dest).endswith(".m3u8"):
            raise OSError("disk temporarily full")
        return replace(src, dest)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_playlist)
        downloads.run(source(), [pl], base)
    assert m3u.read_bytes() == previous
    assert len(list(shared.rglob("*.flac"))) == 1

    downloads.run(source(), [pl], base)
    assert titles(m3u) == ["Song"] and acquisitions == ["Song"]
    entries(m3u)[0].unlink()
    downloads.run(source(), [pl], base)
    assert titles(m3u) == ["Song"] and acquisitions == ["Song", "Song"]


@pytest.mark.parametrize("same_audio", [True, False])
def test_shared_recovers_a_reserved_audio_file_only_if_its_contents_match(
    mirror, acquisitions, monkeypatch, same_audio,
):
    base, shared = mirror
    pl = playlist("Interrupted", [track("a", "Song")])
    clock = [50_000.0]
    monkeypatch.setattr(shared_downloads, "time_now", lambda: clock[0])
    publish = shared_downloads._publish_new

    def interrupted(source_path, destination):
        if destination.suffix != ".flac":
            return publish(source_path, destination)
        if same_audio:
            publish(source_path, destination)
        else:
            audio(destination, "Unrelated")
        raise OSError("stopped after a file appeared at the reserved path")

    with monkeypatch.context() as patch:
        patch.setattr(shared_downloads, "_publish_new", interrupted)
        downloads.run(source(), [pl], base)

    if not same_audio:
        clock[0] += 300
    downloads.run(source(), [pl], base)
    m3u = shared / "Interrupted.m3u8"
    assert titles(m3u) == ["Song"]
    files = sorted(FLAC(path)["title"][0] for path in shared.rglob("*.flac"))
    assert files == (["Song"] if same_audio else ["Song", "Unrelated"])
    assert acquisitions == (["Song"] if same_audio else ["Song", "Song"])


def test_failed_stage_copy_does_not_leave_an_unverified_reservation(mirror, acquisitions, monkeypatch):
    base, shared = mirror
    pl = playlist("First", [track("id", "Song")])
    clock = [50_000.0]
    monkeypatch.setattr(shared_downloads, "time_now", lambda: clock[0])

    def failed_copy(*args):
        raise OSError("staging write interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(shared_downloads.shutil, "copyfileobj", failed_copy)
        downloads.run(source(), [pl, playlist("Second", [])], base)
    state = json.loads((shared / downloads.SHARED_STATE).read_text(encoding="utf-8"))
    assert not state["tracks"] and not state["files"]
    clock[0] += 300
    downloads.run(source(), [pl], base)
    assert titles(shared / "First.m3u8") == ["Song"]


def test_placement_failure_persists_backoff_without_redownloading(mirror, acquisitions, monkeypatch):
    base, shared = mirror
    clock = [50_000.0]
    monkeypatch.setattr(shared_downloads, "time_now", lambda: clock[0])
    pl = playlist("Retry", [track("a", "Song")])
    publish = shared_downloads._publish_new

    def disk_full(staged, destination):
        if destination.suffix == ".flac":
            raise OSError(errno.ENOSPC, "No space left on device")
        publish(staged, destination)

    with monkeypatch.context() as patch:
        patch.setattr(shared_downloads, "_publish_new", disk_full)
        downloads.run(source(), [pl], base)
    assert entries(shared / "Retry.m3u8") == []
    downloads.run(source(), [pl], base)
    clock[0] += 299
    downloads.run(source(), [pl], base)
    assert acquisitions == ["Song"]
    clock[0] += 1
    downloads.run(source(), [pl], base)
    assert titles(shared / "Retry.m3u8") == ["Song"]
    assert acquisitions == ["Song", "Song"]


def test_failed_download_isolated_from_additions_and_removals(mirror, acquisitions, monkeypatch):
    base, shared = mirror
    kept = track("kept", "Keep")
    pl = playlist("Retry", [kept, track("old", "Old")])
    downloads.run(source(), [pl], base)
    m3u = shared / "Retry.m3u8"
    download = downloads._stream_spotdl

    def fail_one(command, work, timeout):
        if command[2] == "Artist - Broken":
            return 0, 0, 1
        return download(command, work, timeout)

    monkeypatch.setattr(downloads, "_stream_spotdl", fail_one)
    downloads.run(source(), [{**pl, "tracks": [track("broken", "Broken"), kept, track("new", "New")]}], base)
    assert titles(m3u) == ["Keep", "New"]


def test_deadline_publishes_progress_and_keeps_existing_later_tracks(mirror, acquisitions, monkeypatch):
    base, shared = mirror
    kept = track("kept", "Keep")
    pl = playlist("Deadline", [kept, track("old", "Old")])
    downloads.run(source(), [pl], base)
    clock = [100.0]
    monkeypatch.setattr(shared_downloads, "monotonic", lambda: clock[0])
    monkeypatch.setenv("LOCAL_MIRROR_TIMEOUT", "5")
    download = downloads._stream_spotdl

    def use_budget(*args):
        result = download(*args)
        clock[0] += 5
        return result

    monkeypatch.setattr(downloads, "_stream_spotdl", use_budget)
    downloads.run(source(), [{**pl, "tracks": [track("new", "New"), track("later", "Later"), kept]}], base)
    assert titles(shared / "Deadline.m3u8") == ["New", "Keep"]
    assert acquisitions == ["Keep", "Old", "New"]


@pytest.mark.parametrize("status", [0, 1])
def test_unresolved_tracks_back_off_and_eventually_retry(mirror, monkeypatch, status):
    base, shared = mirror
    clock = [50_000.0]
    monkeypatch.setattr(shared_downloads, "time_now", lambda: clock[0])
    calls = []

    def missing(command, work, timeout):
        calls.append(command[2])
        return 0, 0, status

    monkeypatch.setattr(downloads, "_stream_spotdl", missing)
    pl = playlist("Miss", [track("a", "Gone"), track("a", "Gone")])
    for _ in range(3):
        downloads.run(source(), [pl], base)
    assert entries(shared / "Miss.m3u8") == []
    assert calls == ["Artist - Gone"]
    clock[0] += 24 * 60 * 60
    downloads.run(source(), [pl], base)
    assert calls == ["Artist - Gone", "Artist - Gone"]
    for _ in range(8):
        clock[0] += 24 * 60 * 60
        downloads.run(source(), [pl], base)
    clock[0] += 6 * 60 * 60 - 1
    downloads.run(source(), [pl], base)
    assert len(calls) == 10
    clock[0] += 1
    downloads.run(source(), [pl], base)
    assert len(calls) == 11


def test_local_index_stays_idle_until_retry_and_discovers_new_audio(mirror, tmp_path, monkeypatch):
    base, shared = mirror
    local = tmp_path / "local"
    local.mkdir()
    monkeypatch.setenv("LOCAL_LIBRARY_DIR", str(local))
    clock = [50_000.0]
    monkeypatch.setattr(shared_downloads, "time_now", lambda: clock[0])
    calls = []
    scans = []
    index = local_library.index

    def scan(*args, **kwargs):
        scans.append(1)
        return index(*args, **kwargs)

    def missing(*args):
        calls.append(args[0])
        return 0, 0, 0

    monkeypatch.setattr(downloads, "_stream_spotdl", missing)
    monkeypatch.setattr(local_library, "index", scan)
    pl = playlist("Fresh", [track("id", "Song")])
    downloads.run(source(), [pl], base)
    original = audio(local / "one.flac", "Song")
    original.chmod(0o600)
    clock[0] += 299
    downloads.run(source(), [pl], base)
    assert not entries(shared / "Fresh.m3u8")
    assert len(scans) == 1
    clock[0] += 1
    mask = os.umask(0o022)
    try:
        downloads.run(source(), [pl], base)
    finally:
        os.umask(mask)
    path, = entries(shared / "Fresh.m3u8")
    assert path.read_bytes() == original.read_bytes() and len(calls) == 1 and len(scans) == 2
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
        assert stat.S_IMODE(original.stat().st_mode) == 0o600


@pytest.mark.parametrize("change", ["none", "replace", "link"])
def test_restart_cleans_only_identified_staging_files(mirror, acquisitions, tmp_path, change):
    base, shared = mirror
    cli = """
import os
import sys

from test_shared_downloads import audio, downloads, playlist, shared_downloads, source, track

def download(command, folder, timeout):
    audio(folder / "song.flac", "Song")
    return 1, 0, 0

publish = shared_downloads._publish_new
def crash(staged, destination):
    if destination.suffix == ".flac":
        os._exit(9)
    publish(staged, destination)

downloads._spotdl_cmd = lambda: ["spotdl"]
downloads.ffmpeg_available = lambda: True
downloads._stream_spotdl = download
shared_downloads._publish_new = crash
downloads.run(source(), [playlist("Crash", [track("a", "Song")])], sys.argv[1])
"""
    result = subprocess.run([sys.executable, "-c", cli, str(base)], check=False, timeout=15,
                            env={**os.environ, "PYTHONPATH": os.pathsep.join(
                                (str(Path.cwd()), str(Path(__file__).resolve().parent)))})
    assert result.returncode == 9
    staged, = (shared / "Audio").glob("*/*/.songmirror-write-*")
    assert staged.stat().st_size > 0
    unrelated = shared / (".songmirror-write-" + "a" * 24)
    unrelated.write_text("unrelated", encoding="utf-8")
    legacy_work = shared / ".work" / "unrelated"
    legacy_work.parent.mkdir()
    legacy_work.write_text("keep this too", encoding="utf-8")
    if change == "replace":
        replacement = tmp_path / "replacement"
        replacement.write_text("external replacement", encoding="utf-8")
        replacement.replace(staged)
    elif change == "link":
        album = staged.parent
        outside = tmp_path / "external-album"
        album.rename(outside)
        album.symlink_to(outside, target_is_directory=True)

    if change == "none":
        with file_lock(shared / downloads.SHARED_STATE):
            downloads.run(source(), [playlist("Empty", [])], base, should_continue=lambda: "stop")
        assert staged.exists()
    downloads.run(source(), [playlist("Empty", [])], base)
    assert unrelated.read_text(encoding="utf-8") == "unrelated"
    assert legacy_work.read_text(encoding="utf-8") == "keep this too"
    assert not list(shared.glob(".songmirror-work-*"))
    if change == "none":
        assert not staged.exists()
        downloads.run(source(), [playlist("Crash", [track("a", "Song")])], base)
        assert titles(shared / "Crash.m3u8") == ["Song"]
    elif change == "replace":
        assert staged.read_text(encoding="utf-8") == "external replacement"
    else:
        assert (outside / staged.name).is_file()


@pytest.mark.parametrize("mode", [errno.EPERM, errno.EOPNOTSUPP])
@pytest.mark.skipif(sys.platform != "linux", reason="Linux NAS publication uses renameat2")
def test_shared_creation_without_hard_links(mirror, acquisitions, monkeypatch, mode):
    base, shared = mirror

    def no_link(*args):
        raise OSError(mode, "no hard links")

    monkeypatch.setattr(os, "link", no_link)
    downloads.run(source(), [playlist("Filled", [track("id", "Song")]), playlist("Empty", [])], base)
    assert titles(shared / "Filled.m3u8") == ["Song"]
    assert entries(shared / "Empty.m3u8") == []


@pytest.mark.skipif(sys.platform != "linux", reason="Linux NAS publication uses renameat2")
def test_nas_publication_cannot_clobber_file_created_after_reservation(mirror, acquisitions, monkeypatch):
    base, shared = mirror

    def concurrent_file(staged, destination):
        if destination.suffix == ".flac":
            audio(destination, "External audio")
        elif destination.suffix == ".m3u8":
            destination.write_text("#EXTM3U\nexternal playlist\n", encoding="utf-8")
        raise OSError(errno.EOPNOTSUPP, "no hard links")

    monkeypatch.setattr(os, "link", concurrent_file)
    downloads.run(source(), [playlist("Race", [track("id", "Song")])], base)
    existing, = shared.rglob("*.flac")
    assert FLAC(existing)["title"] == ["External audio"]
    assert (shared / "Race.m3u8").read_text(encoding="utf-8") == "#EXTM3U\nexternal playlist\n"


@pytest.mark.skipif(sys.platform != "linux", reason="Linux NAS publication uses renameat2")
def test_unsupported_exclusive_publication_fails_closed(mirror, acquisitions, monkeypatch, capsys):
    base, shared = mirror

    def no_link(*args):
        raise OSError(errno.EOPNOTSUPP, "no hard links")

    def no_exclusive_rename(*args):
        shared_downloads.ctypes.set_errno(errno.EINVAL)
        return -1

    monkeypatch.setattr(os, "link", no_link)
    monkeypatch.setattr(shared_downloads.ctypes, "CDLL", lambda *args, **kwargs:
                        SimpleNamespace(renameat2=no_exclusive_rename))
    downloads.run(source(), [playlist("Empty", [])], base)
    assert not (shared / "Empty.m3u8").exists()
    assert not (shared / downloads.SHARED_STATE).is_file()
    assert "exclusive rename" in capsys.readouterr().out


def test_known_nas_metadata_does_not_prevent_setup(mirror, acquisitions):
    base, shared = mirror
    shared.mkdir(parents=True)
    metadata = shared / "@eaDir"
    metadata.mkdir()
    trash = shared / ".DS_Store"
    trash.write_bytes(b"metadata")
    downloads.run(source(), [playlist("Music", [track("id", "Song")])], base)
    assert titles(shared / "Music.m3u8") == ["Song"]
    assert metadata.is_dir() and trash.read_bytes() == b"metadata"


def test_nas_metadata_allowlist_does_not_adopt_symlinks(mirror, acquisitions, tmp_path):
    base, shared = mirror
    shared.mkdir(parents=True)
    outside = tmp_path / "important"
    outside.mkdir()
    (shared / "@eaDir").symlink_to(outside, target_is_directory=True)
    downloads.run(source(), [playlist("Music", [track("id", "Song")])], base)
    assert acquisitions == [] and (shared / "@eaDir").is_symlink()
    assert not (shared / downloads.SHARED_STATE).exists()


def test_shared_wait_can_cancel_while_another_process_lock_is_held(mirror, acquisitions):
    base, shared = mirror
    shared.mkdir(parents=True)
    waiting = threading.Event()
    cancel = threading.Event()

    def control():
        waiting.set()
        return "stop" if cancel.is_set() else "run"

    with ThreadPoolExecutor(max_workers=1) as pool, file_lock(shared / downloads.SHARED_STATE):
        run = pool.submit(downloads.run, source(), [playlist("Music", [track("id", "Song")])], base, control)
        assert waiting.wait(2)
        cancel.set()
        run.result(timeout=2)
    assert acquisitions == [] and not (shared / "Music.m3u8").exists()


def test_shared_mode_refuses_unmanaged_root_and_symlinks(mirror, acquisitions, tmp_path):
    base, shared = mirror
    outside = tmp_path / "outside"
    outside.mkdir()
    unrelated = outside / "Existing.m3u8"
    unrelated.write_text("mine", encoding="utf-8")
    pl = playlist("Existing", [track("id", "Song")])
    base.mkdir()
    shared.symlink_to(outside, target_is_directory=True)
    downloads.run(source(), [pl], base)
    assert sorted(outside.iterdir()) == [unrelated] and acquisitions == []
    shared.unlink()

    shared.mkdir()
    (shared / unrelated.name).write_text("unmanaged", encoding="utf-8")
    downloads.run(source(), [pl], base)
    assert (shared / unrelated.name).read_text(encoding="utf-8") == "unmanaged"
    assert acquisitions == []


def test_shared_mode_refuses_symlink_in_managed_paths(mirror, acquisitions, tmp_path):
    base, shared = mirror
    pl = playlist("../First", [track("id", "Song")])
    downloads.run(source(), [pl], base)
    m3u, = shared.glob("*.m3u8")
    assert m3u.parent == shared and titles(m3u) == ["Song"]
    file, = entries(m3u)
    outside = tmp_path / "outside.flac"
    outside.write_bytes(b"unrelated")
    file.unlink()
    file.symlink_to(outside)
    previous = m3u.read_bytes()
    downloads.run(source(), [pl], base)
    assert file.is_symlink() and outside.read_bytes() == b"unrelated"
    assert m3u.read_bytes() == previous and acquisitions == ["Song"]


def test_shared_mode_rejects_paths_that_escape_its_index(mirror, acquisitions, tmp_path):
    base, shared = mirror
    pl = playlist("Original", [track("id", "Song")])
    downloads.run(source(), [pl], base)
    m3u = shared / "Original.m3u8"
    previous = m3u.read_bytes()
    outside = tmp_path / "outside.m3u8"
    outside.write_text("mine", encoding="utf-8")
    path = shared / downloads.SHARED_STATE
    state = json.loads(path.read_text())
    key, = state["playlists"]
    state["playlists"][key] = "../../outside.m3u8"
    path.write_text(json.dumps(state))
    downloads.run(source(), [{**pl, "tracks": []}], base)
    assert outside.read_text(encoding="utf-8") == "mine"
    assert m3u.read_bytes() == previous


def test_shared_playlist_replacement_requires_songmirror_ownership(mirror, acquisitions, capsys):
    base, shared = mirror
    pl = playlist("Original", [track("id", "Song")])
    downloads.run(source(), [pl], base)
    m3u = shared / "Original.m3u8"
    m3u.write_text("#EXTM3U\nI added my own playlist here\n", encoding="utf-8")
    downloads.run(source(), [{**pl, "tracks": []}], base)
    assert m3u.read_text(encoding="utf-8") == "#EXTM3U\nI added my own playlist here\n"
    warning = capsys.readouterr().out
    assert "Original.m3u8" in warning and "move" in warning.lower() and "rerun" in warning.lower()
    moved = m3u.with_name("My playlist.m3u8")
    m3u.rename(moved)
    downloads.run(source(), [pl], base)
    assert titles(m3u) == ["Song"]
    assert moved.read_text(encoding="utf-8") == "#EXTM3U\nI added my own playlist here\n"


def test_playlist_change_during_staging_is_preserved(mirror, acquisitions, monkeypatch):
    base, shared = mirror
    pl = playlist("Original", [track("id", "Song")])
    downloads.run(source(), [pl], base)
    m3u = shared / "Original.m3u8"
    stage = shared_downloads._staged_file
    replacement = "#EXTM3U\nexternal edit\n"

    @contextmanager
    def edit_during_write(path, *args, **kwargs):
        with stage(path, *args, **kwargs) as staged:
            if path == m3u:
                m3u.write_text(replacement, encoding="utf-8")
            yield staged

    monkeypatch.setattr(shared_downloads, "_staged_file", edit_during_write)
    downloads.run(source(), [{**pl, "tracks": []}], base)
    assert m3u.read_text(encoding="utf-8") == replacement


def test_overlapping_cli_and_web_writers_share_the_result(mirror, acquisitions, monkeypatch, tmp_path):
    base, shared = mirror
    started = threading.Event()
    release = threading.Event()
    download = downloads._stream_spotdl

    def slow(*args):
        started.set()
        assert release.wait(5)
        return download(*args)

    monkeypatch.setattr(downloads, "_stream_spotdl", slow)
    tracks = [track("id", "Song")]
    ready = tmp_path / "cli-ready"
    cli = """
import sys
from pathlib import Path
from types import SimpleNamespace
from songmirror.engine import downloads, shared_downloads

file_lock = shared_downloads.file_lock
def enter(path, **kwargs):
    Path(sys.argv[2]).touch()
    return file_lock(path, **kwargs)

shared_downloads.file_lock = enter
target = SimpleNamespace(
    source="account", provider="example", catalog_ids_global=False,
    playlist_tracks=lambda pl: [{"id": "id", "name": "Song", "artist": "Artist"}],
    playlist_count=lambda pl: 1,
)
downloads.run(downloads.TargetSource(target), [{"id": "Second", "name": "Second"}], sys.argv[1])
"""
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(downloads.run, source(), [playlist("First", tracks)], base)
        assert started.wait(5)
        with subprocess.Popen([sys.executable, "-c", cli, str(base), str(ready)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as second:
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and second.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert ready.exists(), "CLI process did not reach the shared lock"
                assert not (shared / "Second.m3u8").exists()
                release.set()
                first.result(timeout=5)
                output, _ = second.communicate(timeout=5)
                assert second.returncode == 0, output
            finally:
                release.set()
                if second.poll() is None:
                    second.kill()
    assert acquisitions == ["Song"]
    assert entries(shared / "First.m3u8") == entries(shared / "Second.m3u8")


def test_legacy_layout_remains_default_and_leaves_shared_output_alone(mirror, acquisitions, monkeypatch):
    base, shared = mirror
    pl = playlist("Mix", [track("id", "Song")])
    downloads.run(source(), [pl], base)
    m3u = shared / "Mix.m3u8"
    previous = m3u.read_bytes()
    monkeypatch.delenv("LOCAL_MIRROR_LAYOUT")
    legacy = playlist("Mix", [{**pl["tracks"][0], "when": downloads.datetime.fromisoformat("2026-12-01"),
                               "keys": {"artist|song"}}])
    downloads.run(source(), [legacy], base)
    assert titles(base / "Mix" / "Mix.m3u8") == ["Song"]
    assert m3u.read_bytes() == previous
