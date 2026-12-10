"""A managed audio tree with one ordered M3U8 per mirrored playlist."""

import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path, PurePosixPath
from secrets import token_hex
from time import monotonic, time as time_now

from . import downloads, local_library
from .logs import log_note, log_summary, log_warn
from .matching import (catalog_name, normalize_isrc, recording_metadata_compatible,
                       same_catalog_recording, track_addition_order_key, track_artist)
from .resolve_cache import file_lock


RETRY_FIRST_S = 300
RETRY_MAX_S = 6 * 3600
STAGE_NAME = re.compile(r"\.songmirror-(write|work)-[0-9a-f]{24}")
STAGE_OWNER = "songmirror-shared-stage-v1"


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


def _publish_new(staged, path):
    if os.name == "nt":
        os.rename(staged, path)  # Windows rename fails if the destination exists.
        return
    try:
        os.link(staged, path)
        return
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EXDEV):
            raise
    if sys.platform == "linux":
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is not None:
            # Linux AT_FDCWD and RENAME_NOREPLACE require an exclusive rename from the filesystem.
            if rename(-100, os.fsencode(staged), -100, os.fsencode(path), 1) == 0:
                return
            error = ctypes.get_errno()
            if error not in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP):
                raise OSError(error, os.strerror(error), str(path))
    raise OSError(errno.EOPNOTSUPP, "Shared storage needs hard links or exclusive rename", str(path))


def _open_no_links(name, flags, *, dir_fd=None):
    return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), dir_fd=dir_fd)


@contextmanager
def _stage_parent(root, path):
    if os.unlink not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        yield path, None
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in path.parent.relative_to(root).parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield path.name, fd
    finally:
        os.close(fd)


def _discard_stage(root, marker):
    match = STAGE_NAME.fullmatch(marker.name.removesuffix(".owner"))
    if not marker.name.endswith(".owner") or not match:
        return
    try:
        with _stage_parent(root, _path(root, marker.name)) as (name, fd):
            with open(name, encoding="utf-8", opener=lambda n, f: _open_no_links(n, f, dir_fd=fd)) as stream:
                marker_attrs = os.fstat(stream.fileno())
                if not stat.S_ISREG(marker_attrs.st_mode):
                    return
                tag, relative, device, inode = json.loads(stream.read(4096))
        if tag != STAGE_OWNER or type(device) is not int or type(inode) is not int or inode < 0:
            return
        parts = PurePosixPath(relative).parts
        directory = match[1] == "work"
        if (not parts or parts[-1] != match[0]
                or len(parts) != 1 and (directory or len(parts) != 4 or parts[0] != "Audio")):
            return
        path = _path(root, relative, directory=directory)
        with _stage_parent(root, path) as (name, fd):
            try:
                attrs = os.lstat(name, dir_fd=fd)
            except FileNotFoundError:
                pass  # exclusive rename may have consumed the stage
            else:
                expected = stat.S_ISDIR if directory else stat.S_ISREG
                if not inode or not expected(attrs.st_mode) or (attrs.st_dev, attrs.st_ino) != (device, inode):
                    return
                if directory:
                    shutil.rmtree(name, dir_fd=fd)
                else:
                    os.unlink(name, dir_fd=fd)
        with _stage_parent(root, marker) as (name, fd):
            attrs = os.lstat(name, dir_fd=fd)
            if attrs.st_ino and os.path.samestat(attrs, marker_attrs):
                os.unlink(name, dir_fd=fd)
    except (OSError, ValueError, TypeError):
        # A changed path or an unreadable marker is insufficient ownership evidence.
        return


@contextmanager
def _owned_stage(root, stage, attrs):
    marker = root / (stage.name + ".owner")
    with marker.open("x", encoding="utf-8") as stream:
        json.dump([STAGE_OWNER, stage.relative_to(root).as_posix(), attrs.st_dev, attrs.st_ino], stream)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        yield
    finally:
        _discard_stage(root, marker)


@contextmanager
def _work_directory(root):
    work = root / f".songmirror-work-{token_hex(12)}"
    work.mkdir(mode=0o700)
    with _owned_stage(root, work, work.lstat()):
        yield work


@contextmanager
def _staged_file(path, mode, *, root, **kwargs):
    temp = path.parent / f".songmirror-write-{token_hex(12)}"
    # Inherit the destination's group and ACL, with ordinary read permissions subject to umask.
    with open(temp, mode, opener=lambda name, flags: os.open(name, flags, 0o644), **kwargs) as stream:
        with _owned_stage(root, temp, os.fstat(stream.fileno())):
            try:
                yield temp, stream
            finally:
                stream.close()


def _atomic_text(root, path, text, previous):
    with _staged_file(path, "x", root=root, encoding="utf-8", newline="\n") as (temp, stream):
        with stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if previous is None:
            _publish_new(temp, path)
            return
        if _path(path.parent, path.name).read_text(encoding="utf-8") != previous:
            raise OSError(f"{path.name} changed outside SongMirror. Review the file and rerun the mirror.")
        os.replace(temp, path)


def _setup_metadata(path):
    if path.is_symlink() or path.is_junction():
        return False
    if path.name == "@eaDir":
        return path.is_dir()
    return path.is_file() and (
        path.name in {".DS_Store", "Thumbs.db", "desktop.ini"}
        or re.fullmatch(r"\.songmirror-write-[0-9a-f]{24}(?:\.owner)?", path.name) is not None
    )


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
    def __init__(self, root, local_root):
        self.root = root
        self.local_root = local_root
        self.local_index = None
        self.state_path = _path(root, downloads.SHARED_STATE)
        self.previous_state = None
        if self.state_path.exists():
            self.previous_state = self.state_path.read_text(encoding="utf-8")
            self.state = json.loads(self.previous_state)
            if (not isinstance(self.state, dict) or self.state.get("version") != 1
                    or any(not isinstance(self.state.get(key), dict) for key in ("files", "tracks", "playlists"))
                    or not isinstance(self.state.get("retry", {}), dict)):
                raise ValueError("Invalid shared mirror state")
        else:
            if any(path.name != self.state_path.name + ".lock"
                   and not _setup_metadata(path) for path in root.iterdir()):
                raise ValueError("Shared mirror output directory is already in use")
            self.state = {"version": 1, "files": {}, "tracks": {}, "playlists": {}}
            self.save()
        self.isrcs = {}
        for relative, recording in self.state["files"].items():
            if recording["isrc"]:
                self.isrcs.setdefault(recording["isrc"], []).append(relative)
        self.dirty = False

    def save(self):
        content = json.dumps(self.state, ensure_ascii=False)
        _atomic_text(self.root, _path(self.root, self.state_path.name), content, self.previous_state)
        self.previous_state = content
        self.dirty = False

    def local_audio(self, recording):
        if not self.local_root:
            return None
        if self.local_index is None:
            self.local_index = local_library.index(self.local_root, refresh=True, follow_links=False)
        hit = local_library.find(recording, self.local_index)
        if hit:
            path = Path(hit)
            if not path.is_symlink() and path.resolve().is_relative_to(self.local_root):
                tags = local_library.audio_metadata(path)
                if _match_audio(recording, tags):
                    return path, tags
        return None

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

    def find(self, identity, recording, *, existing_only=False):
        previous = self.state["tracks"].get(identity)
        files = self.state["files"]
        if previous:
            known = files[previous]
            if existing_only:
                recording = {key: value or known[key] for key, value in recording.items()}
            if _compatible(recording, known) and self.has_audio(previous):
                return previous
        if existing_only:
            return None
        candidates = [
            relative for relative in self.isrcs.get(recording["isrc"], ())
            if relative != previous and _compatible(recording, files[relative]) and self.has_audio(relative)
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
                    log_warn(f"{path.name} differs from the reserved audio. Keeping the file in place.",
                             tag="local")
                    return False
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
        if identity in self.state.get("retry", {}):
            del self.state["retry"][identity]
            self.dirty = True

    def retry_due(self, identity):
        return time_now() >= self.state.get("retry", {}).get(identity, (0, 0))[1]

    def back_off(self, identity):
        retry = self.state.setdefault("retry", {})
        delay = retry.get(identity, (RETRY_FIRST_S // 2, 0))[0]
        delay = min(delay * 2, RETRY_MAX_S)
        retry[identity] = [delay, time_now() + delay]
        self.dirty = True

    def place(self, identity, recording, audio, tags, track):
        files, tracks = self.state["files"], self.state["tracks"]
        relative = tracks.get(identity)
        allocate = (not relative or not _compatible(recording, files[relative])
                    or Path(relative).suffix != audio.suffix.lower() or _audio_path(self.root, relative).exists())
        if allocate:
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
        destination = _audio_path(self.root, relative)
        destination.parent.mkdir(parents=True, exist_ok=True)

        with (open(audio, "rb", opener=_open_no_links) as original,
              _staged_file(destination, "xb", root=self.root) as (temp, stream)):
            original_stat = os.fstat(original.fileno())
            if not stat.S_ISREG(original_stat.st_mode):
                raise ValueError("Shared audio must be a regular file")
            with stream:
                shutil.copyfileobj(original, stream)
                stream.flush()
                os.utime(temp, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
                os.fsync(stream.fileno())
            # A restart can trust a file at this reservation only when its contents match.
            with temp.open("rb") as staged:
                digest = hashlib.file_digest(staged, "sha256").hexdigest()
            if allocate:
                files[relative] = recording.copy()
                tracks[identity] = relative
                if recording["isrc"]:
                    self.isrcs.setdefault(recording["isrc"], []).append(relative)
            files[relative]["pending_digest"] = digest
            self.save()
            _publish_new(temp, destination)
        del files[relative]["pending_digest"]
        self.dirty = True
        self.remember(identity, recording, relative)
        return relative


def _acquire(source, track, recording, work, timeout):
    if not downloads._spotdl_cmd() or not downloads.ffmpeg_available():
        log_note("shared audio not available locally and spotDL or ffmpeg is missing", tag="local")
        return None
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
        raise RuntimeError("spotDL failed for this track")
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


def _mirror_playlist(library, source, playlist, work, *, refresh, should_continue):
    tracks = source.read_shared(playlist)
    if not isinstance(tracks, list) or any(
        not isinstance(track, dict) or (
            not (track.get("unavailable") or track.get("is_local"))
            and (not track.get("id") or track.get("_metadata_incomplete"))
        )
        for track in tracks
    ):
        raise ValueError("Shared mirror received an incomplete playlist")
    playlist_id = _identity(source.namespace, playlist["id"])
    deadline = None if refresh else monotonic() + int(
        os.getenv("LOCAL_MIRROR_TIMEOUT", downloads.DEFAULT_TIMEOUT_S)
    )
    if should_continue and should_continue() != "run":
        return
    name = playlist.get("name") or str(playlist["id"])
    path = library.playlist_path(playlist_id, name)
    owner = f"#SONGMIRROR:{hashlib.sha256(playlist_id.encode()).hexdigest()}"
    previous = path.read_text(encoding="utf-8") if path.is_file() else None
    if previous is not None and not previous.startswith(f"#EXTM3U\n{owner}\n"):
        raise ValueError(f"{path.name} has no matching SongMirror ownership marker. "
                         "Move or rename it, then rerun the mirror to recreate it.")
    newest_first = os.getenv("LOCAL_MIRROR_ORDER", "newest").strip().lower() != "oldest"
    resolved = []
    for track in tracks:
        if should_continue and should_continue() != "run":
            return
        if track.get("is_local") or not track.get("id"):
            continue
        recording = _recording(track)
        identity = _identity(source.recording_namespace, track["id"])
        unavailable = bool(track.get("unavailable"))
        relative = library.find(identity, recording, existing_only=unavailable)
        if relative:
            library.remember(identity, recording, relative)
            if unavailable:
                recording = library.state["files"][relative]
        elif (deadline is not None and not unavailable and library.retry_due(identity) and monotonic() < deadline):
            failed = False
            try:
                acquired = library.local_audio(recording)
                if acquired:
                    relative = library.place(identity, recording, *acquired, track)
                elif (timeout := deadline - monotonic()) > 0:
                    with tempfile.TemporaryDirectory(dir=work) as directory:
                        acquired = _acquire(source, track, recording, Path(directory), timeout)
                        if acquired:
                            relative = library.place(identity, recording, *acquired, track)
                    failed = relative is None
            except Exception as exc:
                log_warn(f"'{name}', track {track['id']}: {exc!r}", tag="local")
                failed = True
            if failed:
                library.back_off(identity)
        resolved.append(({**track, **recording}, relative))

    def order(entry):
        undated, timestamp, *_ = track_addition_order_key(entry[0])
        return undated, -timestamp if newest_first else timestamp

    if should_continue and should_continue() != "run":
        return
    lines = downloads.m3u_lines(sorted(resolved, key=order))
    lines.insert(1, owner)
    content = "\n".join(lines) + "\n"
    if previous == content:
        return
    _atomic_text(library.root, path, content, previous)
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
    with file_lock(state, should_continue=should_continue or (lambda: "run")) as locked:
        if not locked:
            return
        value = os.getenv("LOCAL_LIBRARY_DIR", "").strip()
        library = SharedLibrary(root, Path(value).resolve() if value else None)
        for marker in root.glob(".songmirror-*.owner"):
            _discard_stage(root, marker)
        with nullcontext() if refresh else _work_directory(root) as work:
            try:
                for playlist in playlists:
                    if should_continue and should_continue() != "run":
                        break
                    try:
                        _mirror_playlist(library, source, playlist, work,
                                         refresh=refresh, should_continue=should_continue)
                    except Exception as exc:
                        log_warn(f"'{playlist.get('name', '')}': {exc!r}", tag="local")
            finally:
                if library.dirty:
                    library.save()
