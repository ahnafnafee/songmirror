"""Folder reservation costs and consistency across a local mirror pass."""

import json
from pathlib import Path

from songmirror.engine import downloads


def _owned_folder(base, name, pid):
    folder = base / name
    folder.mkdir()
    (folder / downloads._FOLDER_OWNER).write_bytes(downloads._folder_identity(None, pid))
    return folder


def test_unchanged_playlists_read_ownership_markers_linearly(monkeypatch, tmp_path, capsys):
    base = tmp_path / "media"
    base.mkdir()
    playlists = [{"id": str(i), "name": f"Mix {i}", "snapshot_id": "same"} for i in range(24)]
    state = {}
    for playlist in playlists:
        folder = _owned_folder(base, playlist["name"], playlist["id"])
        key = json.dumps([str(base), "spotify", "", playlist["id"]])
        state[key] = {"folder": str(folder), "snapshot": "same", "files": {}, "version": downloads._STATE_VERSION}
    state_file = tmp_path / "state.json"
    state_file.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setenv("DOWNLOAD_STATE_FILE", str(state_file))
    monkeypatch.setattr(downloads, "_spotdl_cmd", lambda: ["spotdl"])
    monkeypatch.setattr(downloads, "ffmpeg_available", lambda: True)
    marker_reads = 0
    read_bytes = Path.read_bytes

    def count_reads(path):
        nonlocal marker_reads
        if path.name == downloads._FOLDER_OWNER:
            marker_reads += 1
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", count_reads)
    downloads.run(None, playlists, base)
    assert capsys.readouterr().out.count("unchanged since last download") == len(playlists)
    # One directory scan, one reservation check and one under the run lock.
    assert marker_reads <= 3 * len(playlists)


def test_duplicate_owners_do_not_break_unrelated_playlists(tmp_path):
    _owned_folder(tmp_path, "A", "a")
    for name in ("B", "B copy", "B another copy"):
        _owned_folder(tmp_path, name, "b")
    _owned_folder(tmp_path, "C", "c")
    playlists = [{"id": pid} for pid in ("a", "b", "c")]
    rows = downloads._mirror_playlists(None, playlists, tmp_path, {})
    assert [folder.name for _, _, folder, _, _ in rows] == ["A", "C"]


def test_reservation_rechecks_cached_marker_before_reuse(tmp_path):
    _owned_folder(tmp_path, "A", "a")
    second = _owned_folder(tmp_path, "B", "b")
    rows = downloads._mirror_playlists(None, [{"id": "a"}, {"id": "b"}], tmp_path, {}, create=False)
    assert next(rows)[2].name == "A"
    (second / downloads._FOLDER_OWNER).write_bytes(downloads._folder_identity(None, "c"))
    assert list(rows) == []


def test_reservation_sees_concurrent_claim_in_existing_directory(tmp_path):
    _owned_folder(tmp_path, "A", "a")
    second = tmp_path / "B"
    second.mkdir()
    rows = downloads._mirror_playlists(None, [{"id": "a"}, {"id": "b"}], tmp_path, {})
    assert next(rows)[2].name == "A"
    (second / downloads._FOLDER_OWNER).write_bytes(downloads._folder_identity(None, "b"))
    assert next(rows)[2] == second
