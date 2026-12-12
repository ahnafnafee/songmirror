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
        return 2, 0, 0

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
