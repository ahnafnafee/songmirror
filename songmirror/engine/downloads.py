"""Local audio mirror via spotDL, in a Jellyfin-ready layout.

One folder per playlist, `AlbumArtist/Album/Artists - Title.<ext>` inside, plus
a `<Playlist>.m3u8` Jellyfin imports as the playlist and the Spotify cover art
saved as `cover.jpg`/`folder.jpg`. spotDL's `sync` is incremental and
resumable: completed files are skipped, tracks removed from the playlist are
deleted, and an interrupted run just continues on the next pass (only the file
being downloaded when it stopped is re-fetched). New Spotify audio is stamped with its added-at date before publication.
"""

import filecmp
import hashlib
import importlib.util
import json
import os
import queue
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import spotipy

from . import file_times, local_library, media, spotify, spotify_cookie, spotify_web
from .logs import fmt_secs, log_download, log_miss, log_note, log_section, log_summary, log_warn
from .matching import CATALOG_DURATION_TOLERANCE_MS, track_artist
from .matching import normalize_text as _norm
from .resolve_cache import _writer_lock
from .targets import target_provider
from .targets.base import _normalize

AUDIO_EXTS = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".wav"}
_STATE_VERSION = 3
DEFAULT_TIMEOUT_S = 3600  # ponytail: blunt per-playlist cap; a killed run resumes next pass
_SPOTDL_LOG_PREFIX = "SONGMIRROR_SPOTDL "


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("Invalid download state")
            return data
    except FileNotFoundError:
        return {}


def _save_json(path, changes, *, migrated=None):
    with _writer_lock(path):
        state = _load_json(path)
        if migrated is not None:
            key, previous = migrated
            if state.get(key) == previous:
                del state[key]
        state.update(changes)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=Path(path).parent,
                                         delete=False) as handle:
            temporary = Path(handle.name)
            try:
                json.dump(state, handle)
                handle.flush()
                os.fsync(handle.fileno())
                handle.close()
                os.replace(temporary, path)
            finally:
                handle.close()
                temporary.unlink(missing_ok=True)


def sanitize_folder(name):
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip().rstrip(" .")
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", cleaned, re.I):
        cleaned = "_" + cleaned
    return cleaned or "playlist"


def _ffmpeg_path():
    if executable := shutil.which("ffmpeg"):
        return executable
    bundled = Path.home() / ".spotdl" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    return str(bundled) if bundled.is_file() else None


def ffmpeg_available():
    return _ffmpeg_path() is not None


class _UnverifiedSpotifyTracks(list):
    """Fallback membership can supply acquisitions without proving a revision."""


def read_tracks(sp, playlist_id, *, verify=False):
    """Ordered per-track info from the live playlist: added-at, ISRC, match keys,
    and display name/artist/duration. Falls back to the web-player read on a 403
    (a followed playlist the official API forbids) so the mirror covers those too."""
    if sp is None:
        return _UnverifiedSpotifyTracks(_read_tracks_cookie(playlist_id))
    try:
        return _read_tracks_api(sp, playlist_id, verify=verify)
    except spotipy.SpotifyException as e:
        if e.http_status == 403 and spotify_web.enabled():
            log_note(f"{playlist_id}: playlist read forbidden (403); web-player fallback for the local mirror", tag="local")
            try:
                return _UnverifiedSpotifyTracks(_read_tracks_web(playlist_id))
            except Exception as we:
                log_warn(f"{playlist_id}: web-player fallback failed ({type(we).__name__})", tag="local")
                raise e
        raise


def _read_tracks_web(playlist_id):
    """read_tracks' shape for a followed playlist read via the web player. The
    web payload carries no album art, so per-track `image` is None (spotDL still
    embeds whatever cover it finds); tracks with no added-at are skipped, same as
    the official read."""
    return _read_tracks_from_web_rows(spotify_web.playlist_tracks(playlist_id))


def _read_tracks_cookie(playlist_id):
    """Cookie-only local mirror input; the same shape as the public fallback."""
    return _read_tracks_from_web_rows(spotify_cookie.playlist_tracks(playlist_id))


def _credit_keys(title, credits):
    """Keep the complete credit first, followed by distinct fallback spellings."""
    title = _norm(title)
    if not title:
        return ()
    return tuple(dict.fromkeys(f"{artist}|{title}" for credit in credits if (artist := _norm(credit))))


def _tag_keys(title, artists):
    # Some files store one joined artist tag, others one tag per artist.
    credits = [", ".join(artists)]
    for raw in artists:
        credits.extend((raw, re.split(r"[,;/]", raw)[0]))
    return _credit_keys(title, credits)


def _read_tracks_from_web_rows(rows):
    out = []
    for t in rows:
        try:
            when = datetime.fromisoformat((t.get("added_at") or "").replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            continue
        name = t.get("name", "")
        artists = [a for a in (t.get("artists") or []) if a]
        keys = _credit_keys(name, [", ".join(artists), *artists[:1]])
        out.append({"id": t.get("id"), "when": when, "isrc": None, "keys": keys,
                    "name": name, "artist": ", ".join(artists), "album": t.get("album"),
                    "image": None, "duration_ms": t.get("duration_ms")})
    return out


def _read_tracks_api(sp, playlist_id, *, verify=False):
    out = []
    seen = 0
    page = spotify._retry(lambda: sp.playlist_items(playlist_id, additional_types=("track",), limit=100), "playlist_items")
    # Even a read with no removals can advance the cached snapshot. Reject
    # truncated pages before treating an additions-only revision as complete.
    total = page.get("total") if page else None
    if type(total) is not int or total < 0:
        raise ValueError("Missing Spotify membership total")
    while page:
        if (page.get("total") != total or page.get("offset") != seen
                or not isinstance(page.get("items"), list) or (page.get("next") and not page["items"])):
            raise ValueError("Incomplete Spotify membership page")
        for item in page.get("items", []):
            seen += 1
            track = spotify.playlist_item_track(item)
            if verify and track is None:
                raw = item.get("track")
                if not isinstance(raw, dict):
                    raw = item.get("item")
                if (isinstance(raw, dict) and raw.get("type", "track") == "track"
                        and (item.get("is_local") is True or raw.get("is_local") is True)
                        and raw.get("id") is None
                        and str(raw.get("uri", "")).startswith("spotify:local:")):
                    continue  # Local files occupy a row but have no catalog membership ID.
            added = item.get("added_at")
            if not added or not track:
                if verify:
                    raise ValueError("Unidentified Spotify membership entry")
                continue
            try:
                when = datetime.fromisoformat(added.replace("Z", "+00:00"))
            except ValueError:
                if verify:
                    raise
                continue
            if verify and not _stable_id(track.get("id")):
                raise ValueError("Unidentified Spotify membership entry")
            name = track.get("name", "")
            artists = [a.get("name", "") for a in track.get("artists", []) if a.get("name")]
            isrc = (track.get("external_ids") or {}).get("isrc")
            keys = _credit_keys(name, [", ".join(artists), *artists[:1]])
            album = track.get("album") or {}
            images = album.get("images") or []
            out.append({"id": track.get("id"), "when": when,
                        "isrc": isrc.strip().upper() if isrc else None, "keys": keys,
                        "name": name, "artist": ", ".join(artists), "album": album.get("name"),
                        "image": images[0].get("url") if images else None,  # largest first
                        "duration_ms": track.get("duration_ms")})
        prev = page
        page = spotify._retry(lambda: sp.next(prev), "tracks page") if page.get("next") else None
        if seen > total or (not page and (prev.get("next") or seen != total)):
            raise ValueError("Incomplete Spotify membership read")
    return out


def added_at_indexes(tracks):
    by_isrc, by_key, aliases = {}, {}, {}
    for t in tracks:
        if not t["when"]:
            continue
        if t["isrc"]:
            by_isrc[t["isrc"]] = t["when"]
        for index, key in enumerate(t["keys"]):
            (aliases if index else by_key)[key] = t["when"]
    return by_isrc, aliases | by_key


def match_added_at(isrcs, title, raw_artists, by_isrc, by_key):
    for isrc in isrcs:
        when = by_isrc.get(str(isrc).strip().upper())
        if when:
            return when
    for key in _tag_keys(title, raw_artists):
        if when := by_key.get(key):
            return when
    return None


def _track_lookups(tracks):
    """Track objects keyed by ISRC, artist|title, and filename-stem — for
    backfilling tags onto files, including ones spotDL tagged poorly (matched by
    its '{artists} - {title}' filename when the file itself has no tags)."""
    by_isrc, by_key, by_stem = {}, {}, {}
    key_aliases, stem_aliases = {}, {}
    for t in tracks:
        if t.get("isrc"):
            by_isrc.setdefault(t["isrc"], t)
        for index, key in enumerate(t["keys"]):
            (key_aliases if index else by_key).setdefault(key, t)
        joined, title = t["artist"], t["name"]
        primary = joined.split(",")[0].strip()
        if stem := _norm(f"{joined} - {title}"):
            by_stem.setdefault(stem, t)
        if primary != joined and (stem := _norm(f"{primary} - {title}")):
            stem_aliases.setdefault(stem, t)
    return by_isrc, key_aliases | by_key, stem_aliases | by_stem


def _match_track(isrcs, title, artists, stem, by_isrc, by_key, by_stem):
    for i in isrcs:
        t = by_isrc.get(str(i).strip().upper())
        if t:
            return t
    for key in _tag_keys(title, artists):
        if t := by_key.get(key):
            return t
    return by_stem.get(_norm(stem))  # untagged file -> match by spotDL's filename


def _fill_missing(audio, track):
    """Set Jellyfin-relevant tags that are MISSING; never overwrite what spotDL
    already wrote. Returns True if anything was added."""
    primary = (track.get("artist") or "").split(",")[0].strip()
    wanted = {
        "title": track.get("name"),
        "artist": track.get("artist"),
        "album": track.get("album"),
        "albumartist": primary or None,
        "isrc": track.get("isrc"),
    }
    changed = False
    for key, value in wanted.items():
        if value and not audio.get(key):
            try:
                audio[key] = [value]
                changed = True
            except (KeyError, ValueError, TypeError):
                pass  # tag unsupported for this file format
    return changed


def _fetch_image(url, cache):
    if url not in cache:
        try:
            cache[url] = media.fetch_image(url)
        except Exception:
            cache[url] = None
    return cache[url]


def _embed_cover(path, data):
    """Embed cover art if the file has none (mp3/flac/m4a). Returns True if
    added. Never overwrites art spotDL already embedded; other formats rely on
    the album-folder cover.jpg instead."""
    ext = path.suffix.lower()
    try:
        if ext == ".mp3":
            from mutagen.id3 import APIC, ID3, ID3NoHeaderError
            try:
                tags = ID3(path)
            except ID3NoHeaderError:
                tags = ID3()
            if tags.getall("APIC"):
                return False
            tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=data))
            tags.save(path)
            return True
        if ext == ".flac":
            from mutagen.flac import FLAC, Picture
            f = FLAC(path)
            if f.pictures:
                return False
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, "image/jpeg", data
            f.add_picture(pic)
            f.save()
            return True
        if ext in (".m4a", ".mp4"):
            from mutagen.mp4 import MP4, MP4Cover
            f = MP4(path)
            if f.get("covr"):
                return False
            f["covr"] = [MP4Cover(data, imageformat=MP4Cover.FORMAT_JPEG)]
            f.save()
            return True
    except Exception:
        return False
    return False


def build_m3u(tracks, file_by_isrc, file_by_key, all_rels, newest_first=True, *, resolved=None):
    """Render the same associations used for download state. A native export
    (newest_first=None) lists only current source entries."""
    if resolved is None:
        resolved = [file_by_isrc.get(t.get("isrc")) or next(
            (file_by_key[key] for key in t["keys"] if key in file_by_key), None) for t in tracks]
    ordered = list(zip(tracks, resolved))
    if newest_first is not None:
        ordered.sort(key=lambda item: item[0]["when"], reverse=newest_first)
    lines, used = ["#EXTM3U"], set()
    for track, rel in ordered:
        if not rel or (newest_first is not None and rel in used):
            continue
        used.add(rel)
        lines.append(f"#EXTINF:{int((track['duration_ms'] or 0) / 1000)},{track['artist']} - {track['name']}")
        lines.append(rel)
    for rel in all_rels if newest_first is not None else ():
        if rel not in used:
            used.add(rel)
            lines.append(rel)
    return lines


def _recording_paths(folder, tracks, audio_files):
    """Files for each track, files whose match is uncertain, and, by track
    position, files that only their measured length ruled out."""
    by_isrc, by_key, by_stem, tags, identities = {}, {}, {}, {}, {}
    for rel, audio in audio_files.items():
        isrcs = {str(i).strip().upper() for i in audio.get("isrc") or ()}
        title = (audio.get("title") or [""])[0]
        artists = audio.get("artist") or []
        tags[rel] = isrcs, _norm(title), _norm(", ".join(artists))
        info = (folder / rel).stat()
        identities[rel] = (info.st_dev, info.st_ino)
        for isrc in isrcs:
            by_isrc.setdefault(isrc, []).append(rel)
        for key in _tag_keys(title, artists)[:1]:
            by_key.setdefault(key, []).append(rel)
        by_stem.setdefault(_norm(Path(rel).stem), []).append(rel)

    claims, resolved, uncertain, mismatched = {}, [], set(), {}
    for position, track in enumerate(tracks):
        wrong = set()

        def right_length(candidate):
            if not local_library.wrong_length(audio_files[candidate], track.get("duration_ms")):
                return True
            wrong.add(candidate)
            return False

        isrc = track.get("isrc")
        title = _norm(track["name"])
        full = _norm(track["artist"])
        primary = _norm(track["artist"].split(",")[0])
        rel = next(filter(right_length, by_isrc.get(isrc, ())), None)
        if not rel and title and full:
            # A full-credit filename can disambiguate a shortened artist tag.
            # A conflicting ISRC, title or complete credit remains disqualifying.
            stem = _norm(f"{track['artist']} - {track['name']}")
            for paths in (by_stem.get(stem, ()), by_key.get(f"{full}|{title}", ())):
                eligible = []
                for candidate in paths:
                    codes, tagged_title, tagged_artist = tags[candidate]
                    if ((not isrc or not codes or isrc in codes) and tagged_title in ("", title)
                            and tagged_artist in ("", full, primary) and right_length(candidate)):
                        eligible.append(candidate)
                uncertain.update(paths)
                if eligible:
                    rel = eligible[0] if len(eligible) == 1 else None
                    break
            if full != primary:
                uncertain.update(by_key.get(f"{primary}|{title}", ()))
        uncertain |= wrong
        if wrong and not rel:
            mismatched[position] = wrong
        if rel:
            claims.setdefault(identities[rel], []).append((isrc, title, full, track.get("duration_ms")))
        resolved.append(rel)

    conflicts = set()
    for identity, recordings in claims.items():
        ids = {row[0] for row in recordings if row[0]}
        same_isrc = len(ids) == 1 and all(row[0] for row in recordings)
        durations = [row[3] for row in recordings if isinstance(row[3], (int, float)) and row[3] > 0]
        duration_conflict = bool(durations and max(durations) - min(durations) > CATALOG_DURATION_TOLERANCE_MS)
        if len(ids) > 1 or duration_conflict or (not same_isrc and len({row[1:3] for row in recordings}) > 1):
            conflicts.add(identity)
    rejected = {rel for rel, identity in identities.items() if identity in conflicts}
    return [None if rel in rejected else rel for rel in resolved], uncertain | rejected, mismatched


def _write_export(path, lines):
    try:
        previous = path.lstat()
    except FileNotFoundError:
        previous = None
    temporary = path.with_name(f".songmirror-export-{os.urandom(12).hex()}.part")
    with temporary.open("x", encoding="utf-8") as handle:
        own = os.fstat(handle.fileno())
        try:
            handle.write("\n".join(lines) + "\n")
            handle.flush()
            if previous is not None and os.name == "posix":
                os.fchmod(handle.fileno(), previous.st_mode & 0o777)
            os.fsync(handle.fileno())
            handle.close()
            if _protected_output(path):
                raise ValueError("Local playlist output is not a private file")
            os.replace(temporary, path)
        finally:
            handle.close()
            try:
                if os.path.samestat(own, temporary.lstat()):
                    temporary.unlink()
            except FileNotFoundError:
                pass


def _save_album_cover(path, track, cache):
    cover = path.parent / "cover.jpg"
    if not track.get("image") or _protected_output(cover) or cover.exists():
        return
    if data := _fetch_image(track["image"], cache):
        try:
            with cover.open("xb") as handle:
                handle.write(data)
        except OSError:
            pass


def finalize_folder(folder, tracks, newest_first=True, *, omit_unmatched=(), render=True,
                    update=True, verify_audio=None, writable=None, restamp=None):
    """Associate and export published files without changing their audio bytes."""
    m3u = folder / f"{folder.name}.m3u8"
    if render and _protected_output(m3u):
        raise ValueError("Local playlist output is not a private file")
    audio_files = {}
    for path in sorted(_mirror_audio_paths(folder)):
        rel = path.relative_to(folder).as_posix()
        if (_existing_audio(folder, rel) and (audio := _read_audio(path)) is not None
                and (verify_audio is None or verify_audio(path, rel))):
            audio_files[rel] = audio
    resolved, uncertain, _ = _recording_paths(folder, tracks, audio_files)
    selected = {rel: track for track, rel in zip(tracks, resolved) if rel}
    stamped = 0
    if update:
        img_cache = {}
        backfill = os.getenv("LOCAL_MIRROR_TAG_BACKFILL", "1") != "0"
        for rel, track in selected.items():
            path = folder / rel
            if writable is None or rel not in writable or path.stat().st_nlink != 1:
                continue
            if backfill:
                _save_album_cover(path, track, img_cache)
            if restamp is not None:
                stamped += restamp(path, rel, track)

    id_to_file, missing_ids = {}, []
    for track, rel in zip(tracks, resolved):
        if track.get("id"):
            if rel:
                id_to_file[track["id"]] = rel
            else:
                missing_ids.append(track["id"])
    if render:
        omitted = set(omit_unmatched) | uncertain
        visible = (rel for rel in audio_files if rel not in omitted)
        lines = build_m3u(tracks, {}, {}, visible, newest_first, resolved=resolved)
        _write_export(m3u, lines)
    return stamped, len(audio_files.keys() - selected.keys()), 0, id_to_file, missing_ids


def save_cover(playlist, folder):
    """Save the highest-resolution Spotify playlist cover as cover.jpg +
    folder.jpg (Jellyfin folder image). Re-downloads only when the URL changes."""
    images = playlist.get("images") or []
    url = images[0].get("url") if images else None  # Spotify lists largest first
    if not url:
        return
    marker = folder / ".cover_url"
    marker_value = hashlib.sha256(url.encode()).hexdigest()
    try:
        if any(_protected_output(folder / name) for name in ("cover.jpg", "folder.jpg", ".cover_url")):
            raise ValueError("Local cover output is not a private file")
        if (folder / "cover.jpg").exists() and marker.exists():
            if marker.read_text(encoding="utf-8").strip() in (url, marker_value):
                return
        content = media.fetch_image(url)
        for fname in ("cover.jpg", "folder.jpg"):
            (folder / fname).write_bytes(content)
        marker.write_text(marker_value, encoding="utf-8")
        log_download(f"cover art saved ({len(content) // 1024} KB)", tag="local")
    except Exception as e:
        log_warn(f"cover art failed ({type(e).__name__})", tag="local")


def _chunks(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def _spotdl_cmd():
    """Base command to invoke spotDL, kept out of this app's own interpreter so
    spotDL's tight pins (old FastAPI/uvicorn) never constrain the web stack.
    Precedence: SPOTDL_CMD override -> a `spotdl` on PATH (recommended:
    `uv tool install spotdl` / `pipx install spotdl`) -> spotDL in this venv.
    Returns None when spotDL isn't reachable any of those ways."""
    override = os.getenv("SPOTDL_CMD")
    if override:
        return shlex.split(override)
    if shutil.which("spotdl"):
        return ["spotdl"]
    if importlib.util.find_spec("spotdl") is not None:
        return [sys.executable, "-m", "spotdl"]
    return None


def build_download_cmd(queries):
    """`spotdl download <queries>` — queries is a playlist URL (full download)
    or specific track URLs (incremental). No `sync`, so no whole-playlist
    re-processing when only a few tracks are new; removals are handled here
    instead, and the m3u is written by finalize_folder in date-added order."""
    cmd = [*(_spotdl_cmd() or [sys.executable, "-m", "spotdl"]), "download", *queries]
    cmd += [
        "--output", "{album-artist}/{album}/{artists} - {title}.{output-ext}",
        "--overwrite", "skip",  # never re-download a file that already exists (resume-friendly)
        "--simple-tui",
        "--log-level", "INFO",
        "--log-format", _SPOTDL_LOG_PREFIX + "%(levelname)s %(message)s",
    ]
    # Fall back from YouTube Music to plain YouTube: OSTs / instrumentals /
    # indie tracks that aren't catalog "songs" exist there as videos.
    cmd += ["--audio", *os.getenv("LOCAL_MIRROR_AUDIO_PROVIDERS", "youtube-music youtube").split()]
    client_id, client_secret = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
    if client_id and client_secret:
        cmd += ["--client-id", client_id, "--client-secret", client_secret]
    audio_format = os.getenv("LOCAL_MIRROR_FORMAT")
    if audio_format:
        cmd += ["--format", audio_format]
    bitrate = os.getenv("LOCAL_MIRROR_BITRATE")
    if bitrate:  # e.g. 320k, or "disable" to copy the source without re-encoding
        cmd += ["--bitrate", bitrate]
    cookie_file = os.getenv("LOCAL_MIRROR_COOKIE_FILE")
    if cookie_file:  # a YT Music Premium cookie file unlocks 256 kbps AAC
        cmd += ["--cookie-file", cookie_file]
    return cmd


def _kill_tree(proc):
    """Kill spotDL and its yt-dlp children. On Windows proc.kill() alone orphans
    the grandchildren, so use taskkill /T to take down the whole tree."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            proc.kill()
    except Exception:
        pass


class _CatalogMiss(Exception):
    """spotDL aborted query parsing before it could download the batch."""


def _stream_spotdl(cmd, folder, timeout_s):
    """Run spotDL with sanitized progress. Return downloads, skips, misses and status. A watchdog kills a hung run after timeout_s; because the read
    loop ends when the pipe closes, completed downloads are preserved and the
    next pass resumes."""
    counts = {"downloaded": 0, "skipped": 0}
    retryable_error = False
    exhausted_search = 0
    catalog_miss = False
    error_banner = False
    # PYTHONUNBUFFERED so spotDL's lines reach us promptly (a piped child
    # block-buffers otherwise); PYTHONUTF8/IOENCODING so its own logging doesn't
    # crash (cp1252) on non-Latin track names.
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", bufsize=1, cwd=str(folder), env=env)

    # Read spotDL's output on a side thread into a queue so the MAIN loop polls
    # with a timeout and stays interruptible — a blocking readline on the main
    # thread can't be broken by Ctrl+C on Windows, which is why it "wouldn't stop".
    lines = queue.Queue()

    def reader():
        try:
            for raw in proc.stdout:
                lines.put(raw)
        finally:
            lines.put(None)  # EOF sentinel

    threading.Thread(target=reader, daemon=True).start()

    killer = threading.Timer(timeout_s, lambda: _kill_tree(proc))
    killer.start()

    # Heartbeat: spotDL can go silent for a while (searching, or downloading one
    # big file), so tick every 15s with the running counts — never looks stuck.
    stop = threading.Event()

    def heartbeat():
        start = time.monotonic()
        while not stop.wait(15):
            log_note(f"...still working: {counts['downloaded']} downloaded, {counts['skipped']} skipped"
                     f" ({fmt_secs(time.monotonic() - start)} elapsed)", tag="local")

    threading.Thread(target=heartbeat, daemon=True).start()
    try:
        while True:
            try:
                raw = lines.get(timeout=1)  # returns to Python every 1s, so Ctrl+C lands here
            except queue.Empty:
                continue
            if raw is None:
                break
            line = raw.strip()
            level = None
            if line.startswith(_SPOTDL_LOG_PREFIX):
                level, _, line = line[len(_SPOTDL_LOG_PREFIX):].partition(" ")
            if not line and level is None:
                continue
            if line.startswith("Downloaded"):
                counts["downloaded"] += 1
                log_download(f"track {counts['downloaded']} downloaded", tag="local")
            elif line.startswith("Skipping"):
                counts["skipped"] += 1
            elif re.match(r"(?:spotdl\.types\.song\.)?SongError: No results found for:", line):
                catalog_miss = True
            elif re.match(r"(?:LookupError: )?No results found\b", line):
                exhausted_search += 1
                log_miss("spotDL found no audio source for a track", tag="local")
            elif line.startswith("--- Logging error") or "charmap_encode" in line or line.startswith("self.handleError"):
                continue  # spotDL child logging noise (defused by the UTF-8 env above)
            elif "PermissionError:" in line or "[Errno 13] Permission denied" in line:
                retryable_error = True
                log_warn("Permission denied writing to the download folder. Check its write permissions.", tag="local")
            elif level == "ERROR" and line == "An error occurred":
                error_banner = True  # spotDL emits this before the catalog traceback.
            elif (level in ("ERROR", "CRITICAL") or (level is None and (
                    re.match(r"(?:[\w.]*(?:Error|Exception)|ERROR):", line)
                    or line.startswith(("Error occurred while reinitializing song:",
                                        "Song is missing required fields:"))))):
                retryable_error = True
                log_warn("spotDL reported a retryable error", tag="local")
        proc.wait()
    except KeyboardInterrupt:
        _kill_tree(proc)  # stop spotDL + yt-dlp immediately, then propagate
        raise
    finally:
        stop.set()
        killer.cancel()
        _kill_tree(proc)
    if (catalog_miss and proc.returncode == 1
            and not (retryable_error or exhausted_search or counts["downloaded"] or counts["skipped"])):
        raise _CatalogMiss
    retryable_error |= catalog_miss or error_banner
    # spotDL can report a per-track write failure while the process exits zero.
    if not proc.returncode and not (retryable_error or counts["downloaded"] or counts["skipped"] or exhausted_search):
        log_warn("spotDL provided no acquisition result; this attempt will be retried", tag="local")
        retryable_error = True
    return counts["downloaded"], counts["skipped"], exhausted_search, proc.returncode or int(retryable_error)


def _download_queries(batch, folder, owner, deadline, *, split, facts, owned):
    """Isolate catalog misses and publish only independently verified outputs."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return 0, set(), True
    with tempfile.TemporaryDirectory(prefix="songmirror-acquire-") as staging:
        stage = Path(staging).resolve()
        if stage.is_relative_to(folder.parent):
            log_warn("Local audio staging must be outside the download directory. Check the temporary directory setting.",
                     tag="local")
            return 0, set(), True
        try:
            added, skipped, misses, code = _stream_spotdl(
                build_download_cmd([query for _, query in batch]), stage, remaining)
        except _CatalogMiss:
            if not split or any(_mirror_audio_paths(stage)):
                return 0, set(), True
            if len(batch) == 1:
                log_miss("spotDL found no catalog match for a track", tag="local")
                return 0, {batch[0][0]["id"]}, False
        else:
            if code or skipped or added + misses != len(batch):
                return 0, set(), True
            tracks = [track for track, _ in batch]
            discarded, retryable = _discard_wrong_lengths(stage, tracks)
            added -= discarded
            unavailable = set()
            if misses:
                _, _, _, matched, missing = finalize_folder(stage, tracks, render=False, update=False)
                missing = set(missing) - retryable
                if len(missing) != misses or len(set(matched.values())) != added:
                    return 0, set(), True
                unavailable.update(missing)
            if not _place_batch(stage, folder, owner, added, remaining, facts, owned, tracks):
                return 0, set(), True
            return added, unavailable, False
    # spotDL resolves the whole query list before starting any download.
    mid = len(batch) // 2
    left, left_misses, left_failed = _download_queries(batch[:mid], folder, owner, deadline, split=True, facts=facts, owned=owned)
    right, right_misses, right_failed = _download_queries(batch[mid:], folder, owner, deadline, split=True, facts=facts, owned=owned)
    return left + right, left_misses | right_misses, left_failed or right_failed


def _diff_ids(current_ids, prev_files, unavailable):
    """(new_ids, removed_ids): tracks to download (not yet downloaded and not
    known-unavailable) and tracks that left the playlist (whose files we delete).
    First run (empty prev) => every current track is new."""
    have = set(prev_files) | set(unavailable)
    current = set(current_ids)
    return [i for i in current_ids if i not in have], [i for i in have if i not in current]


def _protected_output(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return not stat.S_ISREG(info.st_mode) or path.is_junction() or info.st_nlink != 1


def _nested_mirror(directory):
    for marker in (_FOLDER_OWNER, _FOLDER_LOCK + ".lock"):
        try:
            (directory / marker).lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        return True
    return False


def _check_download_root(base):
    # Refuse a second writer below an owned playlist. Older nested folders
    # are still excluded by the parent scan and retained-file checks.
    for directory in (base, *base.parents):
        try:
            (directory / _FOLDER_OWNER).lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        log_warn("Download root overlaps an owned playlist folder; use a separate directory", tag="local")
        return False
    return True


def _mirror_audio_paths(folder):
    for directory, children, files in folder.walk():
        children[:] = [name for name in children if not (
            (path := directory / name).is_symlink() or path.is_junction() or _nested_mirror(path)
        )]
        yield from (directory / name for name in files if Path(name).suffix.lower() in AUDIO_EXTS)


def _check_nested_path(folder, path):
    for directory in path.parents:
        if directory == folder:
            return
        if _nested_mirror(directory):
            raise PermissionError("Nested mirror ownership boundary")


def _existing_audio(root, relative, *, strict=False):
    if not isinstance(relative, str):
        return None
    rel = Path(relative)
    if rel.anchor or ".." in rel.parts or rel.suffix.lower() not in AUDIO_EXTS:
        return None
    path = root / rel
    try:
        for component in (path, *path.parents[:len(rel.parts) - 1]):
            if component.is_symlink() or component.is_junction():
                raise PermissionError("Unverified symbolic link in audio path")
        _check_nested_path(root, path)
        if _unpublished_audio(path):
            raise PermissionError("Audio copy has not completed")
        resolved = path.resolve(strict=True)
        if resolved.is_relative_to(root) and resolved == path and stat.S_ISREG(path.lstat().st_mode):
            return path
    except (FileNotFoundError, NotADirectoryError):
        pass
    except (OSError, RuntimeError):
        if strict:
            raise
    return None


def _read_audio(path):
    import mutagen

    try:
        audio = mutagen.File(path, easy=True)
        return audio if audio is not None and audio.info.length > 0 else None
    except (OSError, ValueError, mutagen.MutagenError):
        return None


def _decode_audio(path, timeout):
    audio = _read_audio(path)
    ffmpeg = _ffmpeg_path()
    if audio is None or not ffmpeg:
        return False
    try:
        result = subprocess.run(
            [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-err_detect", "explode",
             "-i", str(path), "-map", "0:a:0", "-progress", "pipe:1", "-f", "null", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode:
        return False
    decoded_us = 0
    for line in result.stdout.splitlines():
        key, _, value = line.partition("=")
        if key == "out_time_us" and value.isdecimal():
            decoded_us = max(decoded_us, int(value))
    elapsed = decoded_us / 1_000_000
    # A truncated stream can decode cleanly up to EOF. Compare decoded time
    # with the advertised length, allowing for codec delay and frame rounding.
    length = audio.info.length
    tolerance = max(0.06, min(0.35, length * 0.01))
    return 0 < elapsed and elapsed >= length - tolerance


def _file_facts(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _audio_stat(path):
    return _file_facts(path.stat())


def _copy_marker(path):
    # Bound the basename length. On a case-insensitive mount either spelling
    # must see the same guard, including CIFS mounts on Linux.
    key = hashlib.sha256(os.fsencode(path.name.casefold())).hexdigest()
    return path.with_name(f".songmirror-incomplete-{key}")


def _unpublished_audio(path):
    # Only a known-absent marker can authorize use of the destination.
    try:
        _copy_marker(path).lstat()
    except FileNotFoundError:
        return False
    return True


def _promote_audio(staged, target):
    if os.name == "nt":
        # CPython uses MoveFileExW without REPLACE_EXISTING or COPY_ALLOWED.
        os.rename(staged, target)
    else:
        os.link(staged, target, follow_symlinks=False)


def _place_audio(stage, folder, relative, timeout, *, stamp=None, owner=None, duration_ms=None):
    source = stage / relative

    def usable_target(path):
        _check_nested_path(folder, path)
        if path.resolve() != path or path.is_symlink() or path.is_junction():
            raise ValueError("Invalid acquisition output path")
        if _unpublished_audio(path):
            return False
        if not path.exists():
            return True
        if not path.is_file():
            raise ValueError("Acquisition conflicts with an existing path")
        if filecmp.cmp(source, path, shallow=False):
            return True
        # Keep a readable recording of the wrong length, but publish beside it.
        if _decode_audio(path, timeout) and not local_library.wrong_length(_read_audio(path), duration_ms):
            raise ValueError("Acquisition conflicts with an existing recording")
        return False

    target = folder / relative
    if not usable_target(target):
        target = folder / "Recovered Audio" / relative
        if not usable_target(target):
            raise FileExistsError("Recovery output requires inspection")
    if target.exists():
        if _existing_audio(folder, target.relative_to(folder).as_posix()) and filecmp.cmp(source, target, shallow=False):
            return target, None
        raise FileExistsError("Acquisition target appeared")
    if stamp is not None and not file_times.supported():
        raise file_times.TimestampUnavailable("Acquisition source dates cannot be preserved")
    target.parent.mkdir(parents=True, exist_ok=True)
    parent = target.parent
    parent_info = parent.stat()
    private = None
    if os.name == "nt":
        # A sibling inherits the normal Windows ACL. Rename consumes it on success.
        temporary = parent / f".songmirror-audio-{os.urandom(12).hex()}.part"
    else:
        private = Path(tempfile.mkdtemp(prefix=".songmirror-audio-", dir=parent))
        temporary = private / "audio.part"
    staged = None
    try:
        with temporary.open("xb") as output:
            inode = _file_facts(os.fstat(output.fileno()))[:2]
            staged = inode
            with source.open("rb") as incoming:
                shutil.copyfileobj(incoming, output)
            output.flush()
            os.fsync(output.fileno())
            if stamp is not None:
                # Bytes and tags are final. Date this open staging file, never a path.
                file_times.set_times(output.fileno(), stamp, stamp)
                os.fsync(output.fileno())
            written = _file_facts(os.fstat(output.fileno()))
        complete = _file_facts(temporary.lstat())
        if complete[:3] != written[:3] or not filecmp.cmp(temporary, source, shallow=False):
            raise PermissionError("Acquisition staging changed or copy is incomplete")
        if stamp is not None and complete[3] != stamp:
            raise file_times.TimestampUnavailable("Acquisition source date was not preserved")
        _check_nested_path(folder, target)
        if (parent.resolve() != parent or not os.path.samestat(parent_info, parent.stat())
                or (owner is not None and not _owned_by(folder, owner))
                or _unpublished_audio(target) or _file_facts(temporary.lstat()) != complete):
            raise PermissionError("Acquisition staging or destination changed")
        _promote_audio(temporary, target)
    finally:
        # On Windows a failed attempt can leave its non-media path. A POSIX
        # hard-link alias is removed only inside this attempt's private directory.
        if private is not None:
            if staged is not None:
                try:
                    info = temporary.lstat()
                except FileNotFoundError:
                    pass
                else:
                    if stat.S_ISREG(info.st_mode) and _file_facts(info)[:2] == staged:
                        temporary.unlink()
            try:
                private.rmdir()
            except OSError:
                pass
    info = target.lstat()
    final = _file_facts(info)
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and final[:4] == complete[:4]:
        return target, final
    raise PermissionError("Published audio could not be verified")


def _discard_wrong_lengths(stage, tracks):
    """Drop acquisitions of the wrong length from private staging, so their
    tracks stay retryable without holding back the rest of the batch."""
    audio = {path.relative_to(stage).as_posix(): recording for path in sorted(_mirror_audio_paths(stage))
             if (recording := _read_audio(path)) is not None}
    resolved, _, mismatched = _recording_paths(stage, tracks, audio)
    wrong = set().union(*mismatched.values()) - set(resolved)
    for rel in wrong:
        (stage / rel).unlink()
    if wrong:
        log_warn(f"Discarded {len(wrong)} download(s) whose length does not match the requested track. "
                 "They will be retried.", tag="local")
    return len(wrong), {tracks[position]["id"] for position, files in mismatched.items() if files & wrong}


def _place_batch(stage, folder, owner, count, timeout, facts, owned, tracks):
    paths = sorted(path.relative_to(stage).as_posix() for path in _mirror_audio_paths(stage))
    if len(paths) != count:
        return False
    audio = {}
    for rel in paths:
        path = _existing_audio(stage, rel)
        # A downloader can create aliases even inside its private staging root.
        if path is None or path.stat().st_nlink != 1 or (recording := _read_audio(path)) is None:
            return False
        audio[rel] = recording
    resolved, _, _ = _recording_paths(stage, tracks, audio)
    selected = {rel: track for track, rel in zip(tracks, resolved) if rel}
    img_cache = {}
    backfill = os.getenv("LOCAL_MIRROR_TAG_BACKFILL", "1") != "0"
    try:
        for rel, track in selected.items():
            if backfill:
                if _fill_missing(audio[rel], track):
                    audio[rel].save()
                if track.get("image") and (data := _fetch_image(track["image"], img_cache)):
                    _embed_cover(stage / rel, data)
        if not all(_decode_audio(stage / rel, timeout) for rel in paths) or not _owned_by(folder, owner):
            return False
        for rel in paths:
            track = selected.get(rel, {})
            when = track.get("when")
            stamp = file_times.representable(int(when.timestamp() * 1_000_000_000)) if when else None
            dst, placed_facts = _place_audio(stage, folder, rel, timeout, stamp=stamp, owner=owner,
                                             duration_ms=track.get("duration_ms"))
            relative = dst.relative_to(folder).as_posix()
            if placed_facts is not None:
                facts[relative] = owned[relative] = placed_facts
    except (OSError, ValueError, RuntimeError) as e:
        log_warn(f"Could not safely publish local audio ({type(e).__name__}). Check write access and "
                 "atomic no-replace support on the download filesystem.", tag="local")
        return False
    return True


def _delete_removed(folder, removed_ids, prev_files, retained=(), *,
                    expected=None, pending=None, omit=None, preview=False, planned=None):
    """Remove unretained files, or preview omissions with the same identity checks."""
    removed = {rid: prev_files[rid] for rid in removed_ids if rid in prev_files}
    if not removed:
        return 0
    pending = {} if pending is None else pending
    if folder.is_symlink() or folder.is_junction():
        pending.update(removed)
        return 0
    root = folder.resolve()
    retained_ids = set()
    try:
        for relative in retained:
            path = _existing_audio(root, relative, strict=True)
            if path is None:
                pending.update(removed)
                return 0
            info = path.stat()
            retained_ids.add((info.st_dev, info.st_ino))
    except OSError:
        pending.update(removed)
        return 0
    deleted = 0
    unverified_ownership = 0
    for rid, relative in removed.items():
        try:
            path = _existing_audio(root, relative, strict=True)
            if path is None:
                continue
            info = path.stat()
            if (info.st_dev, info.st_ino) in retained_ids:
                continue
            if expected is not None and expected.get(relative) != _audio_stat(path):
                unverified_ownership += 1
                pending[rid] = relative
                continue
            if planned is not None and planned.get(rid) != path.relative_to(root).as_posix():
                pending[rid] = relative
                continue
        except FileNotFoundError:
            continue
        except OSError:
            pending[rid] = relative
            continue
        try:
            if not preview:
                path.unlink()
        except FileNotFoundError:
            continue
        except OSError:
            pending[rid] = relative
        else:
            if not preview:
                deleted += 1
                try:
                    for parent in (path.parent, path.parent.parent):
                        if parent.is_relative_to(root) and parent != root and not any(parent.iterdir()):
                            parent.rmdir()
                except OSError:
                    pass
                continue
        if omit is not None:
            try:
                omit[rid] = path.resolve(strict=True).relative_to(root).as_posix()
            except (OSError, RuntimeError, ValueError):
                pass
    if unverified_ownership and not preview:
        log_warn(f"Skipped removal of {unverified_ownership} local audio file(s) because saved ownership could not be verified. "
                 "Check for moved or replaced files or storage that changes file timestamps.", tag="local")
    return deleted


def _stable_id(value):
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return str(value).strip()
    return ""


class _SpotifySource:
    """The mirror's original source: a Spotify client, or None in cookie mode.
    Downloads address one track by its Spotify URL and a whole playlist by the
    playlist's own URL."""

    def __init__(self, sp, account_id=None):
        self._sp = sp
        self.scope = ("spotify", account_id) if account_id else None

    def read(self, playlist):
        return read_tracks(self._sp, playlist.get("id", ""), verify=True)

    def removals_verified(self, playlist, tracks):
        # An unchanged snapshot brackets the strict, complete official read.
        snapshot = playlist.get("snapshot_id")
        if self._sp is None or not snapshot:
            return False
        pid = playlist["id"]
        try:
            confirmed = _read_tracks_api(self._sp, pid, verify=True)
            if [row["id"] for row in confirmed] != [row["id"] for row in tracks]:
                return False
            current = spotify._retry(lambda: self._sp.playlist(pid, fields="snapshot_id"), "playlist snapshot")
            return current.get("snapshot_id") == snapshot
        except Exception:
            return False

    def playlist_query(self, playlist):
        return ((playlist.get("external_urls") or {}).get("spotify")
                or f"https://open.spotify.com/playlist/{playlist['id']}")

    def track_queries(self, ids, tracks):
        return [f"https://open.spotify.com/track/{i}" for i in ids]


class TargetSource:
    """Any MirrorTarget as a mirror source. Its track ids are not Spotify ids,
    so spotDL is given free-text `artist - title` searches, and there is no
    whole-playlist URL to hand it."""

    def __init__(self, target):
        self._target = target
        self.provider = target_provider(target)
        account = "" if getattr(target, "is_default_account", False) else getattr(target, "account_id", "")
        self.scope = (self.provider, account)

    def playlist(self, native):
        url = media.playlist_image(native)
        return {"id": self._target.playlist_id(native), "name": self._target.playlist_name(native),
                "images": [{"url": url}] if url else []}

    def read(self, playlist):
        tracks, _ = self.read_with_count(playlist)
        return tracks

    def read_with_count(self, playlist):
        rows, count = self._target.playlist_tracks_for_download(playlist)
        out = []
        for raw in rows:
            track = _normalize(raw, self.provider)
            # Membership-only IDs (e.g. Apple library uploads) stay within this mirror.
            track_id = _stable_id(self._target.membership_id(raw))
            try:
                when = datetime.fromisoformat(track["added_at"])
                when = when if when.tzinfo is not None else when.replace(tzinfo=timezone.utc)
            except (ValueError, TypeError):
                when = None
            keys = _credit_keys(track["name"], (track["artist"], track["artists"][0]))
            out.append({**track, "id": track_id, "when": when, "keys": keys,
                        "album": raw.get("album"), "image": raw.get("image")})
        return out, count

    def playlist_query(self, playlist):
        return None

    def media_origins(self):
        profile_value = getattr(self._target, "profile_value", None)
        if profile_value:
            return [profile_value(key) for key in ("SUBSONIC_URL", "JELLYFIN_URL") if profile_value(key)]
        url = getattr(getattr(self._target, "_api", None), "url", None)
        return [url] if url else []

    def track_queries(self, ids, tracks, *, deferred=None):
        by_id = {str(t["id"]): t for t in tracks if t.get("id")}
        queries = []
        for track_id in ids:
            track = by_id.get(str(track_id))
            name = (track.get("name") or "").strip() if track else ""
            artist = (track_artist(track) or "").strip() if track else ""
            query = f"{artist} - {name}" if artist and name else name
            # A leading dash would be read as a spotDL flag.
            if query := query.lstrip("-").strip():
                queries.append(query)
            elif deferred is not None:
                deferred.add(track_id)
        return queries


def _as_source(sp_or_source):
    """Accept a mirror source, or a bare Spotify client / None as before."""
    return (sp_or_source if hasattr(sp_or_source, "read")
            else _SpotifySource(sp_or_source))


def _retained_files(tracks, matched, saved_files):
    return set(matched.values()) | {saved_files[t["id"]] for t in tracks if t.get("id") in saved_files}


def _preview_pending(source, playlist, folder, tracks, matched, previous):
    files = previous.get("files", {})
    current = {track["id"] for track in tracks if track.get("id")}
    queued = set(previous.get("pending_unlinks", ())) - current
    omit = {}
    if (queued and isinstance(source, _SpotifySource)
            and _owned_by(folder, _folder_identity(source, playlist["id"]))
            and source.removals_verified(playlist, tracks)):
        _delete_removed(folder, queued, files, _retained_files(tracks, matched, files),
                        expected=previous.get("owned_audio", {}), omit=omit, preview=True)
    return set(omit.values())


def _audio_verifier(verified, timeout_s):
    checked = {}

    def verify_audio(path, rel):
        facts = _audio_stat(path)
        if verified.get(rel) == facts:
            return True
        if rel not in checked or checked[rel][0] != facts:
            checked[rel] = facts, _decode_audio(path, timeout_s)
        return checked[rel][1]

    return verify_audio


def _acquire(source, folder, owner, deadline, tracks, new_ids, facts, owned):
    with tempfile.TemporaryDirectory(prefix="songmirror-library-") as staging:
        stage = Path(staging).resolve()
        if stage.is_relative_to(folder.parent):
            log_warn("Local audio staging must be outside the download directory. Check the temporary directory setting.",
                     tag="local")
            return 0, 0, set(), set(), True
        pending = local_library.serve(stage, tracks, new_ids)
        served = len(new_ids) - len(pending)
        failed = bool(served and not _place_batch(stage, folder, owner, served, deadline - time.monotonic(), facts, owned, tracks))

    native = isinstance(source, TargetSource)
    by_id = {t["id"]: t for t in tracks if t.get("id")}
    deferred, unavailable, requests = set(), set(), []
    for track_id in pending:
        track = by_id[track_id]
        if native:
            query = source.track_queries([track_id], [track], deferred=deferred)
        else:
            query = source.track_queries([track_id], [track])
        if len(query) == 1:
            requests.append((track, query[0]))
        elif track_id not in deferred:
            failed = True
    downloaded = 0
    for batch in _chunks(requests, 40):
        added, misses, unclean = _download_queries(batch, folder, owner, deadline, split=native, facts=facts, owned=owned)
        downloaded += added
        unavailable.update(misses)
        failed |= unclean
    return served, downloaded, unavailable, deferred, failed


def _confirmed_owned_audio(folder, state):
    return {rel: facts for rel, facts in state.get("owned_audio", {}).items()
            if (path := _existing_audio(folder, rel)) and _audio_stat(path) == facts}


def _download_one(source, playlist, folder, timeout_s, tracks, removed_ids, previous):
    name = playlist.get("name") or playlist["id"]
    if _protected_output(folder / f"{folder.name}.m3u8"):
        raise ValueError("Local playlist output is not a private file")
    save_cover(playlist, folder)
    started = time.monotonic()
    order = _date_order(source)
    owner = _folder_identity(source, playlist["id"])
    saved_files = previous.get("files", {})
    unavailable = set(previous.get("unavailable", ())) if previous.get("version") == _STATE_VERSION else set()
    verified = dict(previous.get("audio_stats", {}))
    owned = _confirmed_owned_audio(folder, previous)
    verify = _audio_verifier(verified, timeout_s)
    _, _, _, _, missing = finalize_folder(folder, tracks, order, render=False, update=False, verify_audio=verify)
    new_ids, _ = _diff_ids(dict.fromkeys(missing), {}, unavailable)
    served = downloaded = 0
    deferred = set()
    failed = False
    if new_ids:
        log_note(f"'{name}': acquiring {len(new_ids)} track(s)...", tag="local")
        served, downloaded, misses, deferred, failed = _acquire(
            source, folder, owner, started + timeout_s, tracks, new_ids, verified, owned)
        unavailable.update(misses)

    check_removals = bool(removed_ids) and isinstance(source, _SpotifySource) and bool(playlist.get("snapshot_id"))
    preview = bool(previous.get("pending_unlinks"))
    _, _, _, matched, missing = finalize_folder(
        folder, tracks, order, render=not (check_removals or preview), verify_audio=verify, writable=owned)
    retry = set(missing) - unavailable
    failed |= bool(retry - deferred)
    if not _owned_by(folder, owner):
        raise ValueError("Playlist folder ownership changed")

    removed = 0
    pending = {}
    pending_unlinks = {}
    omitted = set()
    planned = None
    if failed:
        log_warn(f"'{name}': acquisition results incomplete; preserving state and audio", tag="local")
        omitted = _preview_pending(source, playlist, folder, tracks, matched, previous)
    elif removed_ids:
        if check_removals and source.removals_verified(playlist, tracks):
            retained = _retained_files(tracks, matched, saved_files)
            expected = previous.get("owned_audio", {})
            planned = {}
            _delete_removed(folder, removed_ids, saved_files, retained, expected=expected, omit=planned, preview=True)
            omitted = set(planned.values())
        else:
            pending = {rid: saved_files[rid] for rid in removed_ids}
    if check_removals or preview:
        _, _, _, matched, missing = finalize_folder(
            folder, tracks, order, omit_unmatched=omitted, verify_audio=verify, writable=owned)
    if planned is not None and not (set(missing) - unavailable - deferred):
        # Publish the complete export before unlinking, then recheck authorization.
        if not _owned_by(folder, owner):
            raise ValueError("Playlist folder ownership changed")
        if planned and not source.removals_verified(playlist, tracks):
            pending = {rid: saved_files[rid] for rid in removed_ids}
        else:
            removed = _delete_removed(folder, removed_ids, saved_files, _retained_files(tracks, matched, saved_files),
                                      expected=expected, pending=pending, omit=pending_unlinks, planned=planned)
            # A late mismatch can defer an omission already visible in the export.
            pending_unlinks.update({rid: rel for rid, rel in planned.items() if rid in pending})
    if pending:
        log_warn(f"'{name}': holding {len(pending)} pending removal(s)", tag="local")
    if failed:
        retry = set(missing)
    elif set(missing) - unavailable - deferred:
        failed = True
        retry = set(missing)
    parts = [f"{n} {label}" for n, label in (
        (served, "from library"), (downloaded, "downloaded"), (removed, "removed"),
        (len(retry), "retry pending"), (len(set(missing) - retry), "unavailable")) if n]
    summary = ", ".join(parts) or "no changes"
    log_summary(f"{name}: {summary}, m3u {_ORDER_LABEL[order]}"
                f"  (in {fmt_secs(time.monotonic() - started)})", tag="local")
    owned_now = {}
    if not failed:
        for rel in set(matched.values()) & owned.keys():
            facts = _audio_stat(folder / rel)
            if facts == owned[rel]:
                owned_now[rel] = facts
    return not failed, matched, set(missing) - retry, pending, pending_unlinks, owned_now


def _folder_for(base, playlist, used, previous=None):
    name = playlist.get("name") or playlist.get("id", "playlist")
    folder_name = previous or sanitize_folder(name)
    if not previous and folder_name.casefold() in used:  # same-named playlists must not collide
        identity = str(playlist.get("id", ""))
        suffix = identity[:8]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,8}", suffix):
            suffix = hashlib.sha256(identity.encode()).hexdigest()[:12]
        folder_name = f"{folder_name} [{suffix}]"
        counter = 2
        original = folder_name
        while folder_name.casefold() in used:
            folder_name = f"{original} ({counter})"
            counter += 1
    used.add(folder_name.casefold())
    candidate = base / folder_name
    root, resolved = base.resolve(), candidate.resolve()
    if candidate.is_symlink() or candidate.is_junction() or resolved.parent != root:
        raise ValueError("Playlist folder must stay inside the download directory")
    return candidate


_ORDER_LABEL = {None: "source order", True: "newest-first", False: "oldest-first"}


def _date_order(source):
    if isinstance(source, TargetSource):
        return None
    return os.getenv("LOCAL_MIRROR_ORDER", "newest").strip().lower() != "oldest"


_FOLDER_OWNER = ".songmirror-owner"
_FOLDER_LOCK = ".songmirror-folders"


def _folder_identity(source, playlist_id):
    scope = getattr(source, "scope", None) or ("spotify", "")
    return hashlib.sha256(json.dumps([*scope, playlist_id]).encode()).hexdigest().encode()


def _read_folder_owner(folder):
    if folder.is_symlink() or folder.is_junction():
        return None
    marker = folder / _FOLDER_OWNER
    try:
        mode = marker.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not stat.S_ISREG(mode):
        raise ValueError("Invalid playlist ownership marker")
    owner = marker.read_bytes()
    if not re.fullmatch(rb"[0-9a-f]{64}", owner):
        raise ValueError("Invalid playlist ownership marker")
    return owner


def _owned_by(folder, owner):
    return _read_folder_owner(folder) == owner


def _legacy_audio_is_accounted_for(folder, known):
    # The ownership check cannot use rglob(), which skips unreadable subtrees.
    directories = [folder]
    try:
        while directories:
            for path in directories.pop().iterdir():
                if path.is_symlink() or path.is_junction():
                    return False
                mode = path.lstat().st_mode
                if stat.S_ISDIR(mode):
                    if _nested_mirror(path):
                        return False
                    directories.append(path)
                elif (stat.S_ISREG(mode) and path.suffix.lower() in AUDIO_EXTS
                      and path.relative_to(folder).as_posix() not in known):
                    return False
    except OSError:
        return False
    return True


class _FolderIndex:
    """Per-pass hints for unique reservations, used only under the allocation lock."""

    def __init__(self):
        self.by_owner = {}
        self.directory_mtime = None

    def lookup(self, base, owner):
        folder = self.by_owner.get(owner)
        if folder is None or base.stat().st_mtime_ns != self.directory_mtime:
            return None
        try:
            if _owned_by(folder, owner):
                return folder
        except (OSError, ValueError):
            pass  # Rescan to apply the normal per-folder error handling.
        return None

    def scan(self, base):
        mtime = base.stat().st_mtime_ns
        folders = list(base.iterdir())
        owners, held = {}, set()
        for folder in folders:
            try:
                identity = _read_folder_owner(folder)
            except (OSError, ValueError):
                held.add(folder.name)
                log_warn(f"Cannot verify ownership marker for {folder.name[:120]!r}. "
                         "Check permissions or restore the marker from a trusted backup.", tag="local")
                continue
            if identity is not None:
                # Keep duplicate owners ambiguous, even when a third copy exists.
                owners[identity] = None if identity in owners else folder
        self.by_owner = owners
        self.directory_mtime = mtime
        return folders, held


def _reserve_folder(base, playlist, owner, previous, legacy_files, *, create, should_continue=None, index=None):
    # Allocation spans state files and processes. The on-disk marker is written
    # before any cover, M3U8, or audio, independently of the download outcome.
    with _writer_lock(base / _FOLDER_LOCK, lock_threads=False, should_continue=should_continue) as locked:
        if not locked:
            return None
        if index is None:
            index = _FolderIndex()
        owned = index.lookup(base, owner)
        if owned is not None:
            return _folder_for(base, playlist, set(), owned.name)
        # Always rescan before allocating or migrating. Another process may
        # have claimed an existing directory without changing the root mtime.
        folders, held = index.scan(base)
        if owner in index.by_owner:
            owned = index.by_owner[owner]
            if owned is None:
                raise ValueError("Conflicting playlist folder reservations")
            return _folder_for(base, playlist, set(), owned.name)
        if previous in held:
            return None
        # Migrate a unique, populated folder from the previous format only
        # when every existing audio path is accounted for by that binding.
        folder = None
        if previous and legacy_files is not None:
            bound = _folder_for(base, playlist, set(), previous)
            marker = bound / _FOLDER_OWNER
            if bound.is_dir() and not marker.exists() and not marker.is_symlink():
                mapped = {rel for rel in legacy_files if _existing_audio(bound, rel)}
                if _legacy_audio_is_accounted_for(bound, mapped):
                    folder = bound
        if folder is None:
            if not create:
                return None
            used = {path.name.casefold() for path in folders}
            folder = _folder_for(base, playlist, used)
            folder.mkdir()
        marker = folder / _FOLDER_OWNER
        with tempfile.NamedTemporaryFile(dir=folder, prefix=f"{_FOLDER_OWNER}.", delete=False) as staged:
            temporary = Path(staged.name)
            try:
                staged.write(owner)
                staged.flush()
                os.fsync(staged.fileno())
                staged.close()  # Windows requires the staging handle closed before rename.
                if _read_folder_owner(folder) is not None:
                    raise ValueError("Playlist ownership changed during reservation")
                os.replace(temporary, marker)
            finally:
                staged.close()
                temporary.unlink(missing_ok=True)
        return folder


def _download_state(state, key, legacy_key, base):
    """Read a scoped entry or a legacy entry explicitly bound to this root."""
    if key in state:
        entry, migrated = state[key], None
        if not isinstance(entry, dict) or not isinstance(entry.get("folder"), str):
            raise ValueError("Invalid scoped download state")
        if Path(entry["folder"]).parent != base:
            raise ValueError("Scoped download state is bound to another root")
    else:
        entry = state.get(legacy_key)
        if not isinstance(entry, dict) or not isinstance(entry.get("folder"), str):
            return {}, None
        if Path(entry["folder"]).parent != base:
            return {}, None
        migrated = (legacy_key, entry)
    files = entry.get("files", {})
    if (entry.get("version") not in (None, 2, _STATE_VERSION)
            or any(not isinstance(entry.get(field, {}), dict) for field in ("audio_stats", "owned_audio"))
            or not isinstance(files, dict)
            or any(not isinstance(tid, str) or not isinstance(path, str) for tid, path in files.items())
            or any(not isinstance(entry.get(field, []), list)
                   or any(not isinstance(tid, str) for tid in entry.get(field, []))
                   for field in ("unavailable", "pending_unlinks"))):
        raise ValueError("Invalid playlist download state")
    return entry, migrated


def _mirror_playlists(source, playlists, base, state, *, create=True, should_continue=None):
    index = _FolderIndex()
    bound_folders = {}
    for entry in state.values():
        if isinstance(entry, dict) and isinstance(entry.get("folder"), str):
            folder = Path(entry["folder"])
            bound_folders[folder] = bound_folders.get(folder, 0) + 1
    seen = set()
    for native in playlists:
        if should_continue and should_continue() != "run":
            return
        name = "playlist"
        try:
            playlist = source.playlist(native) if isinstance(source, TargetSource) else native
            name = playlist.get("name") or "playlist"
            pid = _stable_id(playlist.get("id"))
            if not pid:
                log_warn(f"'{name}': missing playlist ID - skipped", tag="local")
                continue
            playlist = {**playlist, "id": pid, "name": playlist.get("name") or pid}
            name = playlist["name"]
            scope = getattr(source, "scope", None)
            if scope:
                suffix = hashlib.sha256(json.dumps([*scope, pid]).encode()).hexdigest()[:16]
                folder_playlist = {**playlist, "name": f"{sanitize_folder(name)} [{suffix}]"}
            else:
                folder_playlist = playlist
            key = json.dumps([str(base), *(scope or ("spotify", "")), pid])
            legacy_key = pid if not scope else None
            if key in seen:
                continue
            prev, _ = _download_state(state, key, legacy_key, base)
            stored = Path(prev["folder"]) if prev.get("folder") else None
            previous = stored.name if stored else None
            owner = _folder_identity(source, pid)
            legacy_files = prev.get("files", {}).values() if bound_folders.get(stored) == 1 else None
            folder = _reserve_folder(base, folder_playlist, owner, previous, legacy_files, create=create,
                                     should_continue=should_continue, index=index)
            if should_continue and should_continue() != "run":
                return
            seen.add(key)
            if folder is None:
                log_note(f"'{name}': no verified download folder - skipped", tag="local")
                continue
            yield native, playlist, folder, key, legacy_key
        except Exception as e:
            log_warn(f"'{name}': unable to prepare download folder ({type(e).__name__})", tag="local")


def _handle_facts(info):
    """Ownership facts for an open file, with ctime meaning what path lstat gives it."""
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, file_times.handle_ctime_ns(info)]


def _refresh_stamp(path, expected, when):
    """Date only a proven open file, and return its new exact lstat facts."""
    if not when or not file_times.supported():
        return None
    stamp = file_times.representable(int(when.timestamp() * 1_000_000_000))
    if stamp == expected[3]:
        return None
    # Saved ownership facts come from path lstat; prove the whole saved record there first.
    before = path.lstat()
    if (not file_times.path_ctime_established(before) or not file_times.is_plain_file(before)
            or before.st_nlink != 1 or _file_facts(before) != expected):
        return None
    fd = file_times.open_for_times(path)
    try:
        info = os.fstat(fd)
        # The open file must be that same recording, compared on every field.
        if not file_times.is_plain_file(info) or info.st_nlink != 1 or _handle_facts(info) != expected:
            return None
        file_times.set_times(fd, info.st_atime_ns, stamp)
        dated_info = os.fstat(fd)
        dated = _handle_facts(dated_info)
        if dated_info.st_nlink != 1 or dated[:3] != expected[:3] or dated[3] != stamp:
            return None
        after = path.lstat()
        current = _file_facts(after)
        if file_times.path_ctime_established(after) and file_times.is_plain_file(after) and current == dated:
            return current
    finally:
        os.close(fd)
    return None


def refresh(source, spotify_playlists, download_dir):
    """Rebuild exports and separate covers without rewriting published audio."""
    try:
        source = _as_source(source)
        if importlib.util.find_spec("mutagen") is None:
            log_note("refresh skipped: mutagen not installed (uv sync --extra download)", tag="local")
            return
        if not ffmpeg_available():
            log_note("refresh skipped: FFmpeg is required to verify mirror audio", tag="local")
            return
        if not file_times.supported():
            log_note("refresh cannot update dates: this platform cannot date an open file", tag="local")
        timeout = int(os.getenv("LOCAL_MIRROR_TIMEOUT", DEFAULT_TIMEOUT_S))
        base = Path(download_dir).resolve()
        if not _check_download_root(base):
            return
        if not base.exists():
            log_note(f"refresh skipped: {download_dir} does not exist", tag="local")
            return
        newest_first = _date_order(source)
        log_section("Refresh local playlists", f"{len(spotify_playlists)} playlist(s) -> {download_dir}", tag="local")
        state_file = os.getenv("DOWNLOAD_STATE_FILE", "download_state.json")
        state = _load_json(state_file)
        for native, playlist, folder, key, legacy in _mirror_playlists(source, spotify_playlists, base, state, create=False):
            name = playlist["name"]
            if not folder.exists():
                log_note(f"'{name}': no download folder yet - skipped", tag="local")
                continue
            try:
                with _writer_lock(folder / ".songmirror-run", lock_threads=False):
                    if not _owned_by(folder, _folder_identity(source, playlist["id"])):
                        raise ValueError("Playlist folder ownership changed")
                    with media.trusted_origins(getattr(source, "media_origins", lambda: ())()):
                        save_cover(playlist, folder)
                        tracks = source.read(native)
                        saved, migrated = _download_state(_load_json(state_file), key, legacy, base)
                        if saved.get("folder") != str(folder):
                            saved = {}
                        preview = saved.get("pending_unlinks")
                        verify_audio = _audio_verifier(saved.get("audio_stats", {}), timeout)
                        owned = _confirmed_owned_audio(folder, saved)
                        dated = {}

                        def restamp(path, rel, track):
                            if migrated is None and (facts := _refresh_stamp(path, owned[rel], track.get("when"))):
                                dated[rel] = facts
                                return 1
                            return 0

                        omitted = ()
                        if preview:
                            _, _, _, matched, _ = finalize_folder(
                                folder, tracks, newest_first, render=False, update=False, verify_audio=verify_audio)
                            omitted = _preview_pending(source, playlist, folder, tracks, matched, saved)
                        stamped, _, _, _, _ = finalize_folder(
                            folder, tracks, newest_first, omit_unmatched=omitted, verify_audio=verify_audio,
                            writable=owned, restamp=restamp)
                        if dated:
                            updated = {**saved, "owned_audio": {**saved.get("owned_audio", {}), **dated},
                                       "audio_stats": {**saved.get("audio_stats", {}), **dated}}
                            _save_json(state_file, {key: updated})
                order = _ORDER_LABEL[newest_first]
                log_summary(f"'{name}': m3u {order}, {stamped} date-stamped", tag="local")
            except Exception as e:
                log_warn(f"'{name}': local refresh failed ({type(e).__name__})", tag="local")
    except Exception as e:
        log_warn(f"local refresh failed ({type(e).__name__})", tag="local")


def run(source, spotify_playlists, download_dir, should_continue=None):
    """Never raises out; logs one skip line if spotdl/ffmpeg aren't set up.

    `source` is a mirror source, or a bare Spotify client / None as before.
    Return normalized cover records keyed by the actual exported playlist
    names, including unchanged playlists that Jellyfin may just have indexed.

    Per-playlist download state (Spotify snapshot_id, track ids, and the set of
    tracks spotDL couldn't source) lives in a JSON file so spotDL is invoked
    only when it's actually needed: an unchanged playlist is skipped outright,
    and a changed one runs spotDL only if a genuinely new/removed track appears
    (not merely because some already-known-unavailable tracks are 'missing')."""
    covers = []
    try:
        source = _as_source(source)
        if _spotdl_cmd() is None:
            log_note("local mirror skipped: spotdl not found "
                     "(install it: `uv tool install spotdl` or `pipx install spotdl`)", tag="local")
            return
        if not ffmpeg_available():
            log_note("local mirror skipped: ffmpeg not found (install it or run `spotdl --download-ffmpeg`)", tag="local")
            return

        base = Path(download_dir).resolve()
        if not _check_download_root(base):
            return
        base.mkdir(parents=True, exist_ok=True)
        timeout_s = int(os.getenv("LOCAL_MIRROR_TIMEOUT", DEFAULT_TIMEOUT_S))
        log_section("Local downloads", f"{len(spotify_playlists)} playlist(s) -> {download_dir}", tag="local")

        state_file = os.getenv("DOWNLOAD_STATE_FILE", "download_state.json")
        state = _load_json(state_file)
        for native, playlist, folder, key, legacy in _mirror_playlists(
                source, spotify_playlists, base, state, should_continue=should_continue):
            if should_continue and should_continue() != "run":
                break  # Stop/Pause requested — halt before the next download
            name = playlist["name"]
            snapshot = playlist.get("snapshot_id")
            try:
                with _writer_lock(folder / ".songmirror-run", lock_threads=False, should_continue=should_continue) as locked:
                    if not locked:
                        break
                    if not _owned_by(folder, _folder_identity(source, playlist["id"])):
                        raise ValueError("Playlist folder ownership changed")
                    if playlist.get("images"):
                        covers.append({"name": folder.name, "images": playlist["images"]})
                    prev, migrated = _download_state(_load_json(state_file), key, legacy, base)
                    if prev.get("folder") != str(folder):
                        prev, migrated = {}, None
                    saved_files = prev.get("files", {})
                    audio_stats = prev.get("audio_stats", {})
                    if (prev.get("version") == _STATE_VERSION and snapshot and prev.get("snapshot") == snapshot
                            and all((path := _existing_audio(folder, rel)) and audio_stats.get(rel) == _audio_stat(path)
                                    for rel in saved_files.values())):
                        log_note(f"'{name}': unchanged since last download - skipped", tag="local")
                        continue
                    tracks = source.read(native)
                    current_ids = {t["id"] for t in tracks if t.get("id")}
                    removed_ids = sorted(saved_files.keys() - current_ids)
                    with media.trusted_origins(getattr(source, "media_origins", lambda: ())()):
                        clean, matched, unavailable, pending, pending_unlinks, owned = _download_one(
                            source, playlist, folder, timeout_s, tracks, removed_ids, prev)
                    if clean:
                        verified = {rel: audio_stats[rel] for rel in pending.values() if rel in audio_stats}
                        verified.update({rel: _audio_stat(folder / rel) for rel in set(matched.values())})
                        prior_owned = prev.get("owned_audio", {})
                        owned.update({rel: prior_owned[rel] for rel in pending.values() if rel in prior_owned})
                        entry = {"version": _STATE_VERSION,
                                 "snapshot": None if pending or isinstance(tracks, _UnverifiedSpotifyTracks) else snapshot,
                                 "folder": str(folder), "files": pending | matched,
                                 "unavailable": sorted(unavailable), "audio_stats": verified, "owned_audio": owned}
                        if pending_unlinks:
                            entry["pending_unlinks"] = sorted(pending_unlinks)
                        _save_json(state_file, {key: entry}, migrated=migrated)
            except Exception as e:
                log_warn(f"'{name}': local download failed ({type(e).__name__})", tag="local")
    except Exception as e:
        log_warn(f"local mirror failed ({type(e).__name__})", tag="local")
    return covers
