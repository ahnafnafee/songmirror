"""Local audio mirror via spotDL, in a Jellyfin-ready layout.

One folder per playlist, `AlbumArtist/Album/Artists - Title.<ext>` inside, plus
a `<Playlist>.m3u8` Jellyfin imports as the playlist and the Spotify cover art
saved as `cover.jpg`/`folder.jpg`. spotDL's `sync` is incremental and
resumable: completed files are skipped, tracks removed from the playlist are
deleted, and an interrupted run just continues on the next pass (only the file
being downloaded when it stopped is re-fetched). Each pass restamps every
file's mtime to its Spotify added-at date so Date-Modified sort = date-added.
"""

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

from . import local_library, media, spotify, spotify_cookie, spotify_web
from .logs import fmt_secs, log_download, log_miss, log_note, log_section, log_summary, log_warn
from .matching import track_artist
from .matching import normalize_text as _norm
from .resolve_cache import _writer_lock
from .targets import target_provider
from .targets.base import _normalize

AUDIO_EXTS = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".wav"}
DEFAULT_TIMEOUT_S = 3600  # ponytail: blunt per-playlist cap; a killed run resumes next pass
_SPOTDL_LOG_PREFIX = "SONGMIRROR_SPOTDL "


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_json(path, changes):
    with _writer_lock(path):
        state = _load_json(path)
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


def ffmpeg_available():
    if shutil.which("ffmpeg"):
        return True
    return (Path.home() / ".spotdl" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")).is_file()


def read_tracks(sp, playlist_id):
    """Ordered per-track info from the live playlist: added-at, ISRC, match keys,
    and display name/artist/duration. Falls back to the web-player read on a 403
    (a followed playlist the official API forbids) so the mirror covers those too."""
    if sp is None:
        return _read_tracks_cookie(playlist_id)
    try:
        return _read_tracks_api(sp, playlist_id)
    except spotipy.SpotifyException as e:
        if e.http_status == 403 and spotify_web.enabled():
            log_note(f"{playlist_id}: playlist read forbidden (403); web-player fallback for the local mirror", tag="local")
            try:
                return _read_tracks_web(playlist_id)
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


def _file_for_track(track, file_by_isrc, file_by_key, file_by_stem=None, file_aliases=None):
    if track.get("isrc") and track["isrc"] in file_by_isrc:
        return file_by_isrc[track["isrc"]]
    # An exact duet filename outranks a tag matching only its first artist.
    keys = tuple(track["keys"])
    if keys and keys[0] in file_by_key:
        return file_by_key[keys[0]]
    if file_by_stem:
        if rel := file_by_stem.get(_norm(f"{track['artist']} - {track['name']}")):
            return rel
    for key in keys[1:]:
        if key in file_by_key:
            return file_by_key[key]
    if file_aliases:
        for key in keys:
            if key in file_aliases:
                return file_aliases[key]
    if file_by_stem:
        primary = track["artist"].split(",")[0].strip()
        return file_by_stem.get(_norm(f"{primary} - {track['name']}"))
    return None


def build_m3u(tracks, file_by_isrc, file_by_key, all_rels, newest_first=True, file_by_stem=None, file_aliases=None):
    """Keep source order when no date sort is requested, then append unmatched files."""
    lines, used = ["#EXTM3U"], set()
    ordered = tracks if newest_first is None else sorted(tracks, key=lambda t: t["when"], reverse=newest_first)
    for t in ordered:
        rel = _file_for_track(t, file_by_isrc, file_by_key, file_by_stem, file_aliases)
        if not rel or (newest_first is not None and rel in used):
            continue
        used.add(rel)
        lines.append(f"#EXTINF:{int((t['duration_ms'] or 0) / 1000)},{t['artist']} - {t['name']}")
        lines.append(rel)
    for rel in all_rels:
        if rel not in used:
            used.add(rel)
            lines.append(rel)
    return lines


def finalize_folder(folder, tracks, newest_first=True, *, omit_unmatched=(), render=True):
    """One tag scan of the folder that does everything per audio file: stamp its
    mtime to the Spotify added-at date, backfill any missing Jellyfin tags
    (title/artist/album/albumartist/isrc) + cover art from Spotify, and index it
    for the date-ordered `<folder>.m3u8`. Returns
    (stamped, unmatched, tagged, id_to_file, missing_ids) — the last two map
    each track to its downloaded file (for removals) and list tracks with none
    (unavailable), so the caller doesn't need a second scan."""
    import mutagen  # spotDL dependency

    m3u = folder / f"{folder.name}.m3u8"
    if m3u.is_symlink():
        raise ValueError("Local playlist output is a symbolic link")

    by_isrc, by_key = added_at_indexes(tracks)
    t_by_isrc, t_by_key, t_by_stem = _track_lookups(tracks)
    backfill = os.getenv("LOCAL_MIRROR_TAG_BACKFILL", "1") != "0"
    file_by_isrc, file_by_key, file_by_stem, all_rels, img_cache = {}, {}, {}, [], {}
    file_aliases = {}
    stamped = unmatched = tagged = 0
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in AUDIO_EXTS:
            continue
        rel = path.relative_to(folder).as_posix()
        all_rels.append(rel)
        try:
            audio = mutagen.File(path, easy=True)
        except Exception:
            audio = None
        isrcs = (audio.get("isrc") if audio else []) or []
        title = (audio.get("title") if audio else [""])[0] if audio else ""
        artists = (audio.get("artist") if audio else []) or []
        for i in isrcs:
            file_by_isrc.setdefault(str(i).strip().upper(), rel)
        for index, key in enumerate(_tag_keys(title, artists)):
            (file_aliases if index else file_by_key).setdefault(key, rel)
        file_by_stem.setdefault(_norm(path.stem), rel)  # untagged files match by filename
        when = match_added_at(isrcs, title, artists, by_isrc, by_key)
        if when:
            os.utime(path, (when.timestamp(), when.timestamp()))
            stamped += 1
        else:
            unmatched += 1
        if backfill and audio is not None:
            track = _match_track(isrcs, title, artists, path.stem, t_by_isrc, t_by_key, t_by_stem)
            if track:
                touched = _fill_missing(audio, track)
                if touched:
                    try:
                        audio.save()
                    except Exception:
                        touched = False
                # Album image for Jellyfin: a cover.jpg in the album folder,
                # plus embedded art on any file that lacks it. Only spend a
                # download when the folder art is missing or we just fixed tags.
                cover = path.parent / "cover.jpg"
                if track.get("image") and not cover.is_symlink() and (not cover.exists() or touched):
                    data = _fetch_image(track["image"], img_cache)
                    if data:
                        if not cover.exists():
                            try:
                                cover.write_bytes(data)
                                touched = True
                            except Exception:
                                pass
                        if _embed_cover(path, data):
                            touched = True
                if touched:
                    tagged += 1

    if render:
        visible = (rel for rel in all_rels if rel not in omit_unmatched)
        lines = build_m3u(tracks, file_by_isrc, file_by_key, visible, newest_first,
                          file_by_stem if newest_first is None else None, file_aliases)
        m3u.write_text("\n".join(lines) + "\n", encoding="utf-8")

    id_to_file, missing_ids = {}, []
    for t in tracks:
        rel = _file_for_track(t, file_by_isrc, file_by_key, file_by_stem, file_aliases)
        if rel and t.get("id"):
            id_to_file[t["id"]] = rel
        elif not rel and t.get("id"):
            missing_ids.append(t["id"])
    return stamped, unmatched, tagged, id_to_file, missing_ids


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
        if any((folder / name).is_symlink() for name in ("cover.jpg", "folder.jpg", ".cover_url")):
            raise ValueError("Local cover output is a symbolic link")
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
    """Run spotDL, streaming meaningful lines live. Returns (downloaded, skipped,
    status). A watchdog kills a hung run after timeout_s; because the read
    loop ends when the pipe closes, completed downloads are preserved and the
    next pass resumes."""
    counts = {"downloaded": 0, "skipped": 0}
    retryable_error = False
    exhausted_search = False
    catalog_miss = False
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
                exhausted_search = True
                log_miss("spotDL found no audio source for a track", tag="local")
            elif line.startswith("--- Logging error") or "charmap_encode" in line or line.startswith("self.handleError"):
                continue  # spotDL child logging noise (defused by the UTF-8 env above)
            elif line.startswith(("PermissionError:", "[Errno 13] Permission denied")):
                retryable_error = True
                log_warn("Permission denied writing to the download folder. Check its write permissions.", tag="local")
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
    if catalog_miss and proc.returncode == 1 and not (counts["downloaded"] or counts["skipped"]):
        raise _CatalogMiss
    # spotDL can report a per-track write failure while the process exits zero.
    if not proc.returncode and not (retryable_error or counts["downloaded"] or counts["skipped"] or exhausted_search):
        log_warn("spotDL provided no acquisition result; this attempt will be retried", tag="local")
        retryable_error = True
    return counts["downloaded"], counts["skipped"], proc.returncode or int(retryable_error)


def _download_queries(queries, folder, deadline):
    """Isolate a failed catalog lookup without retrying unrelated process errors."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return 0, 1
    try:
        downloaded, _, code = _stream_spotdl(build_download_cmd(queries), folder, remaining)
        return downloaded, code
    except _CatalogMiss:
        if len(queries) == 1:
            log_miss("spotDL found no catalog match for a track", tag="local")
            return 0, 0
    # spotDL resolves all search terms before starting the first download.
    mid = len(queries) // 2
    left, left_code = _download_queries(queries[:mid], folder, deadline)
    right, right_code = _download_queries(queries[mid:], folder, deadline)
    return left + right, left_code or right_code


def _diff_ids(current_ids, prev_files, unavailable):
    """(new_ids, removed_ids): tracks to download (not yet downloaded and not
    known-unavailable) and tracks that left the playlist (whose files we delete).
    First run (empty prev) => every current track is new."""
    have = set(prev_files) | set(unavailable)
    current = set(current_ids)
    return [i for i in current_ids if i not in have], [i for i in have if i not in current]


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
                return None
        resolved = path.resolve(strict=True)
        if resolved.is_relative_to(root) and resolved == path and stat.S_ISREG(path.lstat().st_mode):
            return path
    except (FileNotFoundError, NotADirectoryError):
        pass
    except (OSError, RuntimeError):
        if strict:
            raise
    return None


def _delete_removed(folder, removed_ids, prev_files, retained=(), *, pending=None, omit=None, preview=False):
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
    for rid, relative in removed.items():
        try:
            path = _existing_audio(root, relative, strict=True)
            if path is None:
                continue
            info = path.stat()
            if (info.st_dev, info.st_ino) in retained_ids:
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
        return read_tracks(self._sp, playlist.get("id", ""))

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


def _download_one(source, playlist, folder, timeout_s, tracks, new_ids, removed_ids, prev_files):
    """Delete removed tracks, download only the new ones (whole-playlist on the
    first/large sync, otherwise just the new tracks' URLs so spotDL skips its
    whole-playlist re-processing), then finalize. Returns
    (clean, id_to_file, unavailable, pending_removals, pending_unlinks)."""
    name = playlist.get("name") or playlist["id"]
    folder.mkdir(parents=True, exist_ok=True)
    save_cover(playlist, folder)
    started = time.monotonic()
    newest_first = _date_order(source)

    downloaded = code = 0
    deferred = set()
    # Anything the local library already holds is copied in first, keeping its
    # own format, so only the genuine gaps reach spotDL.
    pending = local_library.serve(folder, tracks, new_ids)
    served = len(new_ids) - len(pending)
    if pending:
        pl_url = source.playlist_query(playlist)
        # The whole-playlist download is only a win when nothing was served
        # locally; otherwise it re-processes the tracks just placed.
        if pl_url and not served and (not prev_files or len(pending) > 40):
            log_note(f"'{name}': downloading {len(pending)} track(s) (full playlist)...", tag="local")
            downloaded, _, code = _stream_spotdl(build_download_cmd([pl_url]), folder, timeout_s)
        else:  # just the new tracks, no whole-playlist re-processing
            log_note(f"'{name}': downloading {len(pending)} new track(s)...", tag="local")
            native = isinstance(source, TargetSource)
            queries = (source.track_queries(pending, tracks, deferred=deferred) if native
                       else source.track_queries(pending, tracks))
            for chunk in _chunks(queries, 40):
                if native:
                    d, c = _download_queries(chunk, folder, started + timeout_s)
                else:
                    d, _, c = _stream_spotdl(build_download_cmd(chunk), folder, timeout_s)
                downloaded += d
                code = c or code
        if code != 0:
            log_warn(f"'{name}': spotDL reported a failure (partial progress kept; retries next pass)", tag="local")

    check_removals = (not code and bool(removed_ids) and isinstance(source, _SpotifySource)
                      and bool(playlist.get("snapshot_id")))
    stamped, _, tagged, id_to_file, missing = finalize_folder(folder, tracks, newest_first, render=not check_removals)
    # Resolve current IDs before deleting: several IDs can share a recording.
    pending_removals = {}
    pending_unlinks = {}
    removed = 0
    if not code and removed_ids:
        if (check_removals and source.removals_verified(playlist, tracks)
                and _owned_by(folder, _folder_identity(source, playlist["id"]))):
            retained = set(id_to_file.values())
            retained.update(prev_files[track["id"]] for track in tracks if track.get("id") in prev_files)
            removed = _delete_removed(folder, removed_ids, prev_files, retained,
                                      pending=pending_removals, omit=pending_unlinks)
        else:
            pending_removals = {rid: prev_files[rid] for rid in removed_ids}
        if pending_removals:
            log_warn(f"'{name}': holding {len(pending_removals)} pending removal(s)", tag="local")
    if check_removals:
        stamped, _, tagged_again, id_to_file, missing = finalize_folder(
            folder, tracks, newest_first, omit_unmatched=set(pending_unlinks.values()))
        tagged += tagged_again
    order = _ORDER_LABEL[newest_first]
    # A missing title can be transient. Only remember unavailable tracks
    # when there was enough metadata to attempt a search.
    retry = set(missing) if code else deferred.intersection(missing)
    unavailable = set(missing) - retry
    parts = [p for p in (f"{served} from library" if served else "",
                         f"{downloaded} downloaded" if downloaded else "",
                         f"{removed} removed" if removed else "",
                         f"{tagged} tagged" if tagged else "",
                         f"{len(retry)} retry pending" if retry else "",
                         f"{len(unavailable)} unavailable" if unavailable else "") if p]
    summary = ", ".join(parts) or "no changes"
    log_summary(f"{name}: {summary}, {stamped} date-stamped, m3u {order}"
                f"  (in {fmt_secs(time.monotonic() - started)})", tag="local")
    return (code == 0), id_to_file, unavailable, pending_removals, pending_unlinks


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
    with _writer_lock(base / ".songmirror-folders", lock_threads=False, should_continue=should_continue) as locked:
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
            key = json.dumps([str(base), *scope, pid]) if scope else pid
            prev = state.get(key) or {}
            if not scope and (stored := prev.get("folder")) and Path(stored).parent != base:
                # Retain the legacy Spotify key for its established root.
                key = json.dumps([str(base), "spotify", "", pid])
                prev = state.get(key) or {}
            if key in seen:
                continue
            stored = Path(prev["folder"]) if prev.get("folder") else None
            previous = stored.name if stored and stored.parent == base else None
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
            if stored != folder:
                prev = {}
            yield native, playlist, folder, key, prev
        except Exception as e:
            log_warn(f"'{name}': unable to prepare download folder ({type(e).__name__})", tag="local")


def refresh(source, spotify_playlists, download_dir):
    """Rebuild covers, mtimes and the newest-first m3u from ALREADY-downloaded
    files: no spotDL, no mirrors. For when you just want the playlist files
    regenerated. Never raises out.

    `source` is a mirror source, or a bare Spotify client / None as before."""
    try:
        source = _as_source(source)
        if importlib.util.find_spec("mutagen") is None:
            log_note("refresh skipped: mutagen not installed (uv sync --extra download)", tag="local")
            return
        base = Path(download_dir).resolve()
        if not base.exists():
            log_note(f"refresh skipped: {download_dir} does not exist", tag="local")
            return
        newest_first = _date_order(source)
        log_section("Refresh local playlists", f"{len(spotify_playlists)} playlist(s) -> {download_dir}", tag="local")
        state_file = os.getenv("DOWNLOAD_STATE_FILE", "download_state.json")
        state = _load_json(state_file)
        for native, playlist, folder, key, _ in _mirror_playlists(source, spotify_playlists, base, state, create=False):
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
                        saved = _load_json(state_file).get(key) or {}
                        current = {track["id"] for track in tracks if track.get("id")}
                        queued = set(saved.get("pending_unlinks") or ()) - current
                        recheck = (queued and saved.get("folder") == str(folder)
                                   and isinstance(source, _SpotifySource) and source.removals_verified(playlist, tracks))
                        stamped, _, tagged, matched, _ = finalize_folder(folder, tracks, newest_first, render=not recheck)
                        if recheck:
                            files = saved.get("files") or {}
                            retained = set(matched.values()) | {files[tid] for tid in current & files.keys()}
                            omit = {}
                            _delete_removed(folder, queued, files, retained, omit=omit, preview=True)
                            stamped, _, extra_tags, _, _ = finalize_folder(
                                folder, tracks, newest_first, omit_unmatched=set(omit.values()))
                            tagged += extra_tags
                order = _ORDER_LABEL[newest_first]
                extra = f", {tagged} tagged" if tagged else ""
                log_summary(f"{name}: m3u {order}, {stamped} date-stamped{extra}", tag="local")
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
        base.mkdir(parents=True, exist_ok=True)
        timeout_s = int(os.getenv("LOCAL_MIRROR_TIMEOUT", DEFAULT_TIMEOUT_S))
        log_section("Local downloads", f"{len(spotify_playlists)} playlist(s) -> {download_dir}", tag="local")

        state_file = os.getenv("DOWNLOAD_STATE_FILE", "download_state.json")
        state = _load_json(state_file)
        for native, playlist, folder, key, prev in _mirror_playlists(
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
                    latest = _load_json(state_file).get(key) or {}
                    if latest.get("folder") == str(folder):
                        prev = latest
                    saved_files = prev.get("files", {})
                    prev_files = {tid: rel for tid, rel in saved_files.items() if _existing_audio(folder, rel)}
                    if snapshot and prev.get("snapshot") == snapshot and len(prev_files) == len(saved_files):
                        log_note(f"'{name}': unchanged since last download - skipped", tag="local")
                        continue
                    tracks = source.read(native)
                    current_ids = list(dict.fromkeys(t["id"] for t in tracks if t.get("id")))
                    new_ids, _ = _diff_ids(current_ids, prev_files, prev.get("unavailable", []))
                    removed_ids = sorted(saved_files.keys() - set(current_ids))
                    if not new_ids and not removed_ids and prev:
                        log_note(f"'{name}': no new or removed tracks - refreshing m3u only", tag="local")
                    with media.trusted_origins(getattr(source, "media_origins", lambda: ())()):
                        clean, id_to_file, unavailable, pending, pending_unlinks = _download_one(
                            source, playlist, folder, timeout_s, tracks, new_ids, removed_ids, saved_files)
                    if clean:
                        entry = {"snapshot": None if pending else snapshot, "folder": str(folder),
                                 "files": pending | id_to_file, "unavailable": sorted(unavailable)}
                        if pending_unlinks:
                            entry["pending_unlinks"] = sorted(pending_unlinks)
                        _save_json(state_file, {key: entry})
            except Exception as e:
                log_warn(f"'{name}': local download failed ({type(e).__name__})", tag="local")
    except Exception as e:
        log_warn(f"local mirror failed ({type(e).__name__})", tag="local")
    return covers
