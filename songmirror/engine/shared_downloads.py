"""A managed audio tree with one ordered M3U8 per mirrored playlist."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path, PurePosixPath
from secrets import token_hex

from . import downloads, local_library
from .logs import log_note, log_summary, log_warn
from .matching import (catalog_name, normalize_isrc, recording_metadata_compatible,
                       same_catalog_recording, track_addition_order_key, track_artist)
from .resolve_cache import file_lock


def _path(root, relative, *, directory=False):
    """Accept only ordinary managed paths, including when read back from JSON."""
    rel = PurePosixPath(relative)
    if (not rel.parts or rel.is_absolute() or any(part.endswith((".", " ")) for part in rel.parts)
            or re.search(r'[<>:"\\|?*\x00-\x1f]', relative)):
        raise ValueError("Invalid shared mirror path")
    path = root
    for index, part in enumerate(rel.parts, 1):
        path /= part
        expected = path.is_dir if directory or index < len(rel.parts) else path.is_file
        if path.is_symlink() or path.is_junction():
            raise ValueError("Shared mirror paths cannot contain links")
        if path.exists() and not expected():
            raise ValueError("Unexpected file type in shared mirror path")
    return path


def _audio_path(root, relative):
    parts = PurePosixPath(relative).parts
    if len(parts) != 4 or parts[0] != "Audio" or Path(relative).suffix not in downloads.AUDIO_EXTS:
        raise ValueError("Shared audio must be inside the managed audio tree")
    return _path(root, relative)


def _atomic_text(path, text, *, replace=True):
    temp = path.parent / f".songmirror-write-{token_hex(12)}"
    stream = temp.open("x", encoding="utf-8", newline="\n")
    try:
        with stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temp, path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _component(value):
    return downloads.sanitize_folder(" ".join(str(value or "").splitlines())[:50])


def _identity(namespace, track_id):
    return json.dumps([namespace, str(track_id)], separators=(",", ":"))


def _recording(track):
    isrc = normalize_isrc(track.get("isrc"))
    duration = track.get("duration_ms")
    return {
        "name": " ".join(str(track.get("name") or "").splitlines()),
        "artist": " ".join(track_artist(track).splitlines()),
        "isrc": isrc if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}", isrc) else "",
        "duration_ms": duration if type(duration) is int and duration > 0 else None,
    }


def _compatible(track, candidate):
    if track["isrc"] and candidate["isrc"] and track["isrc"] != candidate["isrc"]:
        return False
    if track["name"] and candidate["name"] and catalog_name(track["name"]) != catalog_name(candidate["name"]):
        return False
    return recording_metadata_compatible(track, candidate)


def _match_audio(track, tags, *, exact_id=False):
    return bool(tags and _compatible(track, tags) and (
        exact_id or (track["isrc"] and track["isrc"] == tags["isrc"])
        or same_catalog_recording(track, tags)
    ))


class SharedLibrary:
    def __init__(self, root):
        self.root = root
        self.state_path = _path(root, downloads.SHARED_STATE)
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
            if (not isinstance(self.state, dict) or self.state.get("version") != 1
                    or any(not isinstance(self.state.get(key), dict) for key in ("files", "tracks", "playlists"))):
                raise ValueError("Invalid shared mirror state")
        else:
            if any(path.name != self.state_path.name + ".lock"
                   and not path.name.startswith(".songmirror-write-") for path in root.iterdir()):
                raise ValueError("Shared mirror output directory is already in use")
            self.state = {"version": 1, "files": {}, "tracks": {}, "playlists": {}}
            self.save()
        self.isrcs = {}
        for relative, recording in self.state["files"].items():
            if recording["isrc"]:
                self.isrcs.setdefault(recording["isrc"], []).append(relative)
        self.dirty = False

    def save(self):
        _atomic_text(_path(self.root, self.state_path.name), json.dumps(self.state, ensure_ascii=False))
        self.dirty = False

    def playlist_path(self, identity, name):
        filenames = self.state["playlists"]
        filename = filenames.get(identity)
        if filename is None:
            used = {path.name.casefold() for path in self.root.iterdir()}
            used.update(path.casefold() for path in filenames.values())
            stem = _component(name)
            filename = f"{stem}.m3u8"
            number = 1
            while filename.casefold() in used:
                number += 1
                filename = f"{stem} ({number}).m3u8"
            filenames[identity] = filename
            self.save()
        if len(PurePosixPath(filename).parts) != 1 or not filename.endswith(".m3u8"):
            raise ValueError("Invalid shared playlist filename")
        return _path(self.root, filename)

    def find(self, identity, recording):
        previous = self.state["tracks"].get(identity)
        files = self.state["files"]
        if previous and _compatible(recording, files[previous]) and self.has_audio(previous):
            return previous
        candidates = [
            relative for relative in self.isrcs.get(recording["isrc"], ())
            if _compatible(recording, files[relative]) and self.has_audio(relative)
        ]
        return candidates[0] if len(candidates) == 1 else None

    def has_audio(self, relative):
        path = _audio_path(self.root, relative)
        if not path.is_file():
            return False
        recording = self.state["files"][relative]
        pending = recording.get("pending_digest")
        if pending:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != pending:
                    raise FileExistsError("Unrecognized file at a reserved shared audio path")
            del recording["pending_digest"]
            self.dirty = True
        return True

    def remember(self, identity, recording, relative):
        files, tracks = self.state["files"], self.state["tracks"]
        known = files[relative]
        learned_isrc = bool(recording["isrc"] and not known["isrc"])
        if tracks.get(identity) != relative or learned_isrc:
            tracks[identity] = relative
            if learned_isrc:
                known["isrc"] = recording["isrc"]
                self.isrcs.setdefault(known["isrc"], []).append(relative)
            self.dirty = True

    def place(self, identity, recording, audio, tags, track):
        files, tracks = self.state["files"], self.state["tracks"]
        relative = tracks.get(identity)
        if (not relative or not _compatible(recording, files[relative])
                or Path(relative).suffix != audio.suffix.lower() or _audio_path(self.root, relative).exists()):
            artist = _component(tags["album_artist"] or tags["artist"] or recording["artist"] or "Unknown Artist")
            album = _component(tags["album"] or track.get("album") or "Unknown Album")
            title = _component(f"{recording['artist']} - {recording['name']}")
            index = 0
            while True:
                suffix = hashlib.sha256(f"{identity}:{index}".encode()).hexdigest()[:16]
                relative = f"Audio/{artist}/{album}/{title} [{suffix}]{audio.suffix.lower()}"
                if relative not in files and not _audio_path(self.root, relative).exists():
                    break
                index += 1
            files[relative] = recording.copy()
            tracks[identity] = relative
            if recording["isrc"]:
                self.isrcs.setdefault(recording["isrc"], []).append(relative)
        # A restart can trust a file at this reservation only when its contents match.
        with audio.open("rb") as stream:
            os.fsync(stream.fileno())
            files[relative]["pending_digest"] = hashlib.file_digest(stream, "sha256").hexdigest()
        self.save()
        destination = _audio_path(self.root, relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Link the completed staging file, never the user's input, without clobbering a destination.
        os.link(audio, destination)
        del files[relative]["pending_digest"]
        self.dirty = True
        self.remember(identity, recording, relative)
        return relative


def _acquire(source, track, recording, work, library_root, deadline):
    if library_root:
        hit = local_library.find(recording, local_library.index(library_root, follow_links=False))
        if hit:
            path = Path(hit)
            # A library symlink can point outside the configured source tree.
            safe = path.resolve().is_relative_to(library_root) and not path.is_symlink()
            tags = local_library.audio_metadata(path) if safe else None
            if _match_audio(recording, tags):
                copy = work / ("local" + path.suffix.lower())
                shutil.copy2(path, copy)
                return copy, tags

    if not downloads._spotdl_cmd() or not downloads.ffmpeg_available():
        log_note("shared audio not available locally and spotDL or ffmpeg is missing", tag="local")
        return None
    timeout = deadline - time.monotonic()
    if timeout <= 0:
        raise RuntimeError("Shared mirror playlist download timed out")
    queries = source.track_queries([track["id"]], [track])
    if len(queries) != 1 or queries[0].startswith("-") or not queries[0].isprintable():
        return None
    spotify = isinstance(source, downloads._SpotifySource)
    if spotify:
        if not re.fullmatch(r"[A-Za-z0-9]{22}", str(track["id"])):
            return None
    elif (not recording["artist"]
          or re.search(r"(?:https?://|open\.spotify\.com|[\w.-]+\.\w+/|watch\?v=|"
                       r"(?:album|playlist|artist):|\.spotdl\s*$|\|)", queries[0], re.IGNORECASE)):
        # spotDL treats these as files, URLs or collections even inside a search string.
        return None
    command = downloads.build_download_cmd(queries, output="{track-id}.{output-ext}")
    # shortcut: isolate queries for reliable attribution, batch once spotDL reports per-query files.
    _, _, status = downloads._stream_spotdl(command, work, timeout)
    if status:
        raise RuntimeError("spotDL failed; shared playlist will retry")
    outputs = [path for path in work.iterdir()
               if path.suffix.lower() in downloads.AUDIO_EXTS and not path.is_symlink() and path.is_file()]
    if len(outputs) == 1:
        audio = outputs[0]
        tags = local_library.audio_metadata(audio)
        exact = spotify and audio.stem == track["id"]
        if _match_audio(recording, tags, exact_id=exact):
            return audio, tags
    log_note("no verified audio for a shared mirror track", tag="local")
    return None


def _mirror_playlist(library, source, playlist, work, library_root, *, refresh, should_continue):
    tracks = source.read_shared(playlist)
    if not isinstance(tracks, list) or any(
        not isinstance(track, dict) or not track.get("id")
        or track.get("_metadata_incomplete") or track.get("unavailable")
        for track in tracks
    ):
        raise ValueError("Shared mirror received an incomplete playlist")
    playlist_id = _identity(source.namespace, playlist["id"])
    deadline = None if refresh else time.monotonic() + int(
        os.getenv("LOCAL_MIRROR_TIMEOUT", downloads.DEFAULT_TIMEOUT_S)
    )
    newest_first = os.getenv("LOCAL_MIRROR_ORDER", "newest").strip().lower() != "oldest"
    resolved = []
    for track in tracks:
        if should_continue and should_continue() != "run":
            return
        recording = _recording(track)
        identity = _identity(source.recording_namespace, track["id"])
        relative = library.find(identity, recording)
        if relative:
            library.remember(identity, recording, relative)
        elif not refresh:
            with tempfile.TemporaryDirectory(dir=work) as directory:
                acquired = _acquire(source, track, recording, Path(directory), library_root, deadline)
                if acquired:
                    relative = library.place(identity, recording, *acquired, track)
        resolved.append(({**track, **recording}, relative))

    def order(entry):
        undated, timestamp, *_ = track_addition_order_key(entry[0])
        return undated, -timestamp if newest_first else timestamp

    if should_continue and should_continue() != "run":
        return
    name = playlist.get("name") or str(playlist["id"])
    path = library.playlist_path(playlist_id, name)
    owner = f"#SONGMIRROR:{hashlib.sha256(playlist_id.encode()).hexdigest()}"
    lines = downloads.m3u_lines(sorted(resolved, key=order))
    lines.insert(1, owner)
    content = "\n".join(lines) + "\n"
    exists = path.is_file()
    if exists:
        previous = path.read_text(encoding="utf-8")
        if not previous.startswith(f"#EXTM3U\n{owner}\n"):
            raise ValueError("Refusing to overwrite an unmanaged playlist")
        if previous == content:
            return
    _atomic_text(path, content, replace=exists)
    log_summary(f"{name}: {sum(rel is not None for _, rel in resolved)} shared tracks", tag="local")


def run(source, playlists, download_dir, *, refresh=False, should_continue=None):
    if not playlists:
        return
    root = _path(Path(download_dir).resolve(), downloads.SHARED_FOLDER, directory=True)
    if refresh and not (root / downloads.SHARED_STATE).is_file():
        return
    root.mkdir(parents=True, exist_ok=True)
    state = _path(root, downloads.SHARED_STATE)
    _path(root, state.name + ".lock")
    with file_lock(state):
        library = SharedLibrary(root)
        work = _path(root, ".work", directory=True)
        if not refresh:
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(mode=0o700)
        try:
            value = os.getenv("LOCAL_LIBRARY_DIR", "").strip()
            local_root = Path(value).resolve() if value else None
            for playlist in playlists:
                if should_continue and should_continue() != "run":
                    break
                try:
                    _mirror_playlist(library, source, playlist, work, local_root,
                                     refresh=refresh, should_continue=should_continue)
                except Exception as exc:
                    log_warn(f"'{playlist.get('name', '')}': {exc!r}", tag="local")
        finally:
            if not refresh:
                shutil.rmtree(work)
            if library.dirty:
                library.save()
