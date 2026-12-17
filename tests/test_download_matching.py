"""The same title and primary artist can identify different recordings."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from mutagen.easyid3 import EasyID3

from songmirror.engine import downloads
from songmirror.engine.targets.ytmusic import YTMusicBrowserTarget


@pytest.mark.parametrize("first_file", ["solo", "duet"])
@pytest.mark.parametrize("credits", [["Star, Guest"], ["Star", "Guest"], None])
def test_native_exact_credits_survive_scan_order_and_repeat_sync(tmp_path, monkeypatch, first_file, credits):
    def row(video_id, *artists):
        return {"videoId": video_id, "title": "Song", "videoType": "MUSIC_VIDEO_TYPE_ATV",
                "artists": [{"name": name} for name in artists]}

    solo, duet = row("solo", "Star"), row("duet", "Star", "Guest")
    rows = [duet, solo, duet]
    target = object.__new__(YTMusicBrowserTarget)
    target._api = SimpleNamespace(get_playlist=lambda *args, **kwargs: {"tracks": rows})
    source = downloads.TargetSource(target)
    playlist = {"playlistId": "p", "title": "Mix"}
    state = tmp_path / "state.json"
    monkeypatch.setenv("DOWNLOAD_STATE_FILE", str(state))
    monkeypatch.delenv("LOCAL_LIBRARY_DIR", raising=False)
    monkeypatch.setattr(downloads, "_spotdl_cmd", lambda: ["spotdl"])
    monkeypatch.setattr(downloads, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(downloads, "_decode_audio", lambda path, _: downloads._read_audio(path) is not None)
    expected = {}

    def download(cmd, folder, timeout):
        assert not expected, "both files should have been mapped on the first scan"
        for tid, artist, tags in [("solo", "Star", ["Star"]), ("duet", "Star, Guest", credits)]:
            album = "A" if tid == first_file else "B"
            # Tagged files have no useful filename. The untagged duet has
            # only its filename, while the solo still has an exact tag.
            path = folder / album / ("audio.mp3" if tags else f"{artist} - Song.mp3")
            path.parent.mkdir()
            path.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * 4)
            if tags:
                audio = EasyID3()
                audio["artist"] = tags
                audio["title"] = ["Song"]
                audio.save(path)
            expected[tid] = path.relative_to(folder).as_posix()
        return 2, 0, 0, 0

    monkeypatch.setattr(downloads, "_stream_spotdl", download)
    for _ in range(2):
        downloads.run(source, [playlist], tmp_path / "downloads")
        [saved] = json.loads(state.read_text()).values()
        assert saved["files"] == expected
        folder = Path(saved["folder"])
        lines = (folder / f"{folder.name}.m3u8").read_text(encoding="utf-8").splitlines()
        assert [line for line in lines if line.endswith(".mp3")] == [expected[r["videoId"]] for r in rows]
        rows[:] = [solo, duet, solo]


def test_backfill_and_dates_prefer_exact_credits_but_keep_primary_fallback():
    solo, duet = downloads._read_tracks_from_web_rows([
        {"name": "Song", "artists": ["Star"], "added_at": "2024-01-01T00:00:00Z"},
        {"name": "Song", "artists": ["Star", "Guest"], "added_at": "2025-01-01T00:00:00Z"},
    ])
    for tracks in ([solo, duet], [duet, solo]):
        dates = downloads.added_at_indexes(tracks)
        lookups = downloads._track_lookups(tracks)
        for artists, track in [(["Star"], solo), (["Star", "Guest"], duet), (["Star, Guest"], duet)]:
            assert downloads.match_added_at([], "Song", artists, *dates) == track["when"]
            assert downloads._match_track([], "Song", artists, "", *lookups) is track
        assert downloads._match_track([], "", [], "Star - Song", *lookups) is solo
    assert downloads._match_track([], "Song", ["Star"], "", *downloads._track_lookups([duet])) is duet


def test_partial_credits_never_replace_a_missing_duet(tmp_path):
    def simulate(tags_only, hardlinked=False):
        folder = tmp_path / f"credit-{tags_only}-{hardlinked}"
        folder.mkdir()
        solo = folder / "B" / "Star - Song.mp3"
        solo.parent.mkdir()
        solo.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * 4)
        tags = EasyID3()
        tags["artist"], tags["title"] = ["Star"], ["Song"]
        tags.save(solo)
        duet = folder / "A" / "Star, Guest - Song.mp3"
        if tags_only:
            duet.parent.mkdir()
            if hardlinked:
                duet.hardlink_to(solo)
            else:
                duet.write_bytes(solo.read_bytes())
        source = downloads._read_tracks_from_web_rows([
            {"id": "duet", "name": "Song", "artists": ["Star", "Guest"], "added_at": "2024-01-01T00:00:00Z"},
            {"id": "solo", "name": "Song", "artists": ["Star"], "added_at": "2024-01-01T00:00:00Z"},
            {"id": "duet", "name": "Song", "artists": ["Star", "Guest"], "added_at": "2024-01-01T00:00:00Z"},
        ])
        *_, matched, missing = downloads.finalize_folder(folder, source, newest_first=None)
        manifest = (folder / f"{folder.name}.m3u8").read_text()
        refs = [line for line in manifest.splitlines() if line.endswith(".mp3")]
        return matched, missing, refs

    solo, duet = "B/Star - Song.mp3", "A/Star, Guest - Song.mp3"
    assert simulate(False) == ({"solo": solo}, ["duet", "duet"], [solo])
    assert simulate(True) == ({"solo": solo, "duet": duet}, [], [duet, solo, duet])
    assert simulate(True, hardlinked=True) == ({}, ["duet", "solo", "duet"], [])


def _recording(path, seconds, isrc=None):
    path.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * round(seconds * 44100 / 1152))
    tags = EasyID3()
    tags["artist"], tags["title"] = ["Star"], ["Song"]
    if isrc:
        tags["isrc"] = [isrc]
    tags.save(path)


@pytest.mark.parametrize("order", [None, True])
@pytest.mark.parametrize("isrc", [None, "USAAA2400001"])
def test_one_source_row_rejects_audio_of_the_wrong_length(tmp_path, order, isrc):
    wrong = tmp_path / "A - wrong copy.mp3"
    _recording(wrong, 91, isrc)
    original = wrong.read_bytes()
    [row] = downloads._read_tracks_from_web_rows([
        {"id": "long", "name": "Song", "artists": ["Star"], "added_at": "2025-01-01T00:00:00Z"}])
    row["isrc"] = isrc

    def finalize(duration_ms):
        row["duration_ms"] = duration_ms
        *_, files, missing = downloads.finalize_folder(tmp_path, [row], newest_first=order)
        lines = (tmp_path / f"{tmp_path.name}.m3u8").read_text().splitlines()
        return files, missing, [line for line in lines if not line.startswith("#")]

    assert finalize(380_000) == ({}, ["long"], [])
    assert wrong.read_bytes() == original
    for usable in (None, 0, 91_000, 100_000):  # Unknown or comparable lengths still match.
        assert finalize(usable) == ({"long": wrong.name}, [], [wrong.name])

    right = tmp_path / "B - right copy.mp3"
    _recording(right, 380, isrc)
    assert finalize(380_000) == ({"long": right.name}, [], [right.name])


def test_incompatible_durations_do_not_share_an_audio_file(tmp_path):
    path = tmp_path / "Star - Song.mp3"
    _recording(path, 91)
    rows = downloads._read_tracks_from_web_rows([
        {"id": "single", "name": "Song", "artists": ["Star"], "added_at": "2025-01-01T00:00:00Z"},
        {"id": "long", "name": "Song", "artists": ["Star"], "added_at": "2025-01-01T00:00:00Z"},
    ])
    rows[0]["duration_ms"], rows[1]["duration_ms"] = 91000, 380000
    *_, files, missing = downloads.finalize_folder(tmp_path, rows, newest_first=None)
    assert files == {"single": path.name} and missing == ["long"]

    # The file's length fits both rows, but they are not the same recording.
    rows[1]["duration_ms"] = 100000
    *_, files, missing = downloads.finalize_folder(tmp_path, rows, newest_first=None)
    assert files == {} and missing == ["single", "long"]

    rows[1]["duration_ms"] = 96000
    *_, files, missing = downloads.finalize_folder(tmp_path, rows, newest_first=None)
    assert files == {"single": path.name, "long": path.name}
    assert missing == []
