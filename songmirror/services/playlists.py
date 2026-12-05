"""Playlist browsing, portable metadata export, and cross-service pairing.

Browse reuses each provider's existing list_playlists; pairing lets the user link
differently-named playlists and set a per-pair direction, overriding the default
same-name matching. Services tier — drives the engine (build_one), never the web.
"""

import json
import os
import secrets
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from threading import RLock
from urllib.parse import quote

from ..engine import archive, spotify, spotify_cookie
from ..engine.config import parse_args, spotify_write_backend
from ..engine.logs import log_warn
from ..engine.targets import TargetCapabilityError, build_one, target_provider
from ..engine.targets.provider_utils import source_playlist_details
from .playlist_exports import render_backup
from .playlist_links import external_url, provider_label
from .private_files import write_private


MAX_PLAYLIST_NAME = 200
# The largest description any supported provider accepts (YouTube).
MAX_PLAYLIST_DESCRIPTION = 5000
_DETAIL_LABELS = {"name": "name", "description": "description", "public": "visibility"}


class PlaylistServiceError(RuntimeError):
    status_code = 502


class PlaylistBrowseError(PlaylistServiceError):
    pass


class PlaylistNotFoundError(PlaylistServiceError):
    status_code = 404


class PlaylistReadOnlyError(PlaylistServiceError):
    status_code = 403


class PlaylistChangedError(PlaylistServiceError):
    status_code = 409


def _removal_result(requested, removed):
    if removed != requested:
        raise PlaylistServiceError(
            f"Removed {removed} of {requested} selected tracks. "
            "The provider rejected the remaining removals; refresh the playlist before retrying."
        )
    return {"ok": True, "removed": removed}


class _PlainTextParser(HTMLParser):
    """Extract provider-authored description text without rendering markup."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _plain_text(value):
    parser = _PlainTextParser()
    parser.feed(str(value or ""))
    parser.close()
    return " ".join("".join(parser.parts).split())


# ponytail: provider playlist dicts store name/id differently (Spotify `name`,
# Apple `attributes.name`, YT `title`/`playlistId`). Read defensively here until
# Phase 3 adds playlist_name/playlist_id accessors to the MirrorTarget protocol.
def _pl_name(pl):
    return pl.get("name") or (pl.get("attributes") or {}).get("name") or pl.get("title") or ""


def _pl_id(pl):
    # The frontend/link-store contract uses string ids, but some providers
    # (notably Qobuz) return JSON numbers. Normalize at this shared boundary so
    # every consumer sees the same stable type.
    for key in ("id", "playlistId"):
        value = pl.get(key)
        if value is not None and value != "":
            return str(value)
    return _pl_name(pl)


def playlist_image(pl):
    """Best-effort cover-art URL across provider shapes (empty string if none)."""
    def entry_url(value):
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, dict):
            for key in ("url", "href", "src"):
                url = value.get(key)
                if isinstance(url, str) and url.strip():
                    return url.strip()
        return ""

    def first_url(values, *, reverse=False):
        if not isinstance(values, (list, tuple)):
            return entry_url(values)
        entries = reversed(values) if reverse else values
        for entry in entries:
            if url := entry_url(entry):
                return url
        return ""

    # Qobuz returns playlist and collage artwork as lists of URL strings.
    for key in ("image_rectangle", "images300", "image_rectangle_mini"):
        if url := first_url(pl.get(key)):
            return url

    # Deezer's Pipe API returns Picture objects, while its REST API returns
    # size-specific scalar fields. Picture.urls is ordered from small to large.
    for key in ("picture_xl", "picture_big", "picture_medium"):
        if url := entry_url(pl.get(key)):
            return url
    for key in ("picture", "defaultPicture"):
        picture = pl.get(key)
        if isinstance(picture, dict) and (url := first_url(picture.get("urls"), reverse=True)):
            return url
        if url := entry_url(picture):
            return url

    # Spotify, TIDAL, and Amazon use image objects; current Qobuz responses use
    # strings. Mixed/empty arrays are tolerated so one malformed card cannot
    # fail the entire provider browse response.
    if url := first_url(pl.get("images")):
        return url
    art = (pl.get("attributes") or {}).get("artwork") or {}  # Apple: {w}x{h} template
    if isinstance(art, dict) and art.get("url"):
        return art["url"].replace("{w}", "300").replace("{h}", "300")
    thumbs = pl.get("thumbnails") or (pl.get("snippet") or {}).get("thumbnails")  # YouTube
    if isinstance(thumbs, list) and thumbs:
        return first_url(thumbs, reverse=True)
    if isinstance(thumbs, dict):
        for size in ("high", "medium", "default"):
            if url := entry_url(thumbs.get(size)):
                return url
    return ""


def _track_artist(track):
    if track.get("artist"):
        return str(track["artist"])
    artists = track.get("artists") or []
    names = []
    for artist in artists:
        name = artist.get("name") if isinstance(artist, dict) else artist
        if name:
            names.append(str(name))
    if names:
        return ", ".join(names)
    return str((track.get("attributes") or {}).get("artistName") or "")


class PlaylistService:
    def __init__(self, settings, profiles=None):
        self._settings = settings
        self._profiles = profiles

    def _provider(self, account_id):
        return self._profiles.provider_of(account_id) if self._profiles else account_id

    def _account(self, account_id):
        return self._profiles.canonical_id(account_id) if self._profiles else account_id

    def _label(self, account_id):
        provider = self._provider(account_id)
        base = provider_label(provider)
        return self._profiles.display_name(account_id, base) if self._profiles else base

    def _failure(self, provider_id, action, exc):
        label = self._label(provider_id)
        log_warn(f"{action} failed: {exc!r}", tag=provider_id)
        if isinstance(exc, TargetCapabilityError):
            raise PlaylistReadOnlyError(str(exc)) from exc
        raise PlaylistBrowseError(
            f"{label} could not {action} right now. Retry; if it continues, reconnect the account."
        ) from exc

    def _target(self, provider_id):
        if self._provider(provider_id) == "jellyfin":
            raise PlaylistReadOnlyError(
                "Jellyfin playlist tracks are managed in Jellyfin. Open the service to edit them."
            )
        self._settings.apply_to_env()
        opts = parse_args([])
        opts.account_profiles = self._profiles
        try:
            provider = self._provider(provider_id)
            cookie = (
                self._profiles is None
                and provider == "spotify"
                and spotify_write_backend() == "cookie"
                and spotify_cookie.configured()
            )
            sp = (
                spotify.client()
                if self._profiles is None and provider == "spotify" and not cookie
                else None
            )
            target = build_one(provider_id, opts, sp)
        except Exception as exc:
            self._failure(provider_id, "load playlists", exc)
        if target is None:
            label = self._label(provider_id)
            raise PlaylistBrowseError(
                f"{label} is not available. Connect or reconnect the account and retry."
            )
        return target

    def _with_cache(self, callback):
        """Run a short operation against the configured persistent song DB."""
        cache_file = self._settings.get("SONG_CACHE_FILE") or os.getenv("SONG_CACHE_FILE") or str(
            self._settings.data_dir / "song_cache.db"
        )
        conn = archive.connect_playlist_cache(
            cache_file,
            source_aliases=(
                self._profiles.archive_aliases() if self._profiles is not None else None
            ),
        )
        try:
            return callback(conn)
        finally:
            conn.close()

    @staticmethod
    def _cache_warning(action, exc):
        # A sync may hold the only SQLite writer slot. Cache maintenance can
        # retry on the next browse; the live provider response is still valid.
        code = getattr(exc, "sqlite_errorcode", None)
        if isinstance(exc, sqlite3.OperationalError) and code is not None and (
            code & 0xFF
        ) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return
        log_warn(f"playlist cache {action} failed: {exc!r}", tag="cache")

    def _cached_detail(self, provider_id, playlist_id):
        provider_id = self._account(provider_id)
        try:
            return self._with_cache(
                lambda conn: archive.get_playlist_detail_cache(
                    conn, provider_id, playlist_id
                )
            )
        except Exception as exc:
            self._cache_warning("read", exc)
            return None

    def _cache_detail(self, detail):
        detail = {**detail, "provider": self._account(detail["provider"])}
        try:
            self._with_cache(lambda conn: archive.set_playlist_detail_cache(conn, detail))
        except Exception as exc:
            self._cache_warning("write", exc)

    def _invalidate_detail(self, provider_id, playlist_id):
        provider_id = self._account(provider_id)
        try:
            self._with_cache(
                lambda conn: archive.invalidate_playlist_detail_cache(
                    conn, provider_id, playlist_id
                )
            )
        except Exception as exc:
            self._cache_warning("invalidation", exc)

    def _prune_details(self, provider_id, playlist_ids):
        provider_id = self._account(provider_id)
        try:
            self._with_cache(
                lambda conn: archive.prune_playlist_detail_cache(
                    conn, provider_id, playlist_ids
                )
            )
        except Exception as exc:
            self._cache_warning("pruning", exc)

    def _jellyfin_config(self, provider_id):
        if self._profiles is not None:
            return self._profiles.environment_snapshot(provider_id)
        values = {key: os.environ[key] for key in (
            "JELLYFIN_URL", "JELLYFIN_API_KEY", "JELLYFIN_USER_ID",
        ) if key in os.environ}
        values.update(self._settings.load())
        return values

    def browse(self, provider_id):
        """[{id, name, count, image, owned}] for one connected provider (empty if
        unconfigured). Provider-agnostic: every service is listed through its
        MirrorTarget.browse_playlists() + accessors, so adding a provider needs no
        change here. `owned` is False only for a followed (non-owned) playlist — a
        provider surfaces those by overriding browse_playlists (Spotify does today).
        Jellyfin lists via its own API, which works without the User ID that
        its sync target needs."""
        if self._provider(provider_id) == "jellyfin":
            from ..engine import jellyfin
            try:
                config = self._jellyfin_config(provider_id)
                configured_url = config.get("JELLYFIN_URL")
                server = jellyfin.server_url(configured_url) if configured_url else ""
                editable = set()
                if str(config.get("JELLYFIN_USER_ID") or "").strip():
                    from ..engine.targets.jellyfin import JellyfinTarget

                    target = JellyfinTarget(config)
                    editable = {str(target.playlist_id(playlist)) for playlist in target.browse_playlists()
                                if target.is_editable(playlist)}
                rows = [{
                    **row,
                    "owned": str(row["id"]) in editable,
                    "external_url": (
                        f"{server}/web/#/details?id={quote(str(row['id']), safe='')}"
                        if server else ""
                    ),
                } for row in jellyfin.list_playlists(config=config)]
            except jellyfin.JellyfinError as exc:
                raise PlaylistBrowseError(str(exc)) from exc
            return sorted(rows, key=lambda r: (r["name"] or "").casefold())
        target = self._target(provider_id)
        try:
            playlists = list(target.browse_playlists())
            hydrate_counts = getattr(target, "hydrate_playlist_counts", None)
            if hydrate_counts:
                playlists = hydrate_counts(playlists) or playlists
        except Exception as exc:
            self._failure(provider_id, "load playlists", exc)
        rows = [{"id": _pl_id(pl), "name": _pl_name(pl),
                 "description": _plain_text(source_playlist_details(pl)[1]),
                 "count": target.playlist_count(pl),
                 "image": playlist_image(pl), "owned": bool(pl.get("_owned", True)),
                 **({"library_kind": pl["_library_kind"]}
                    if pl.get("_library_kind") in {"music", "video"} else {}),
                 "public": getattr(target, "playlist_public", lambda _pl: None)(pl),
                 "external_url": external_url(target_provider(target, self._provider(provider_id)), "playlist", _pl_id(pl))}
                for pl in playlists]
        self._prune_details(provider_id, [row["id"] for row in rows])
        return sorted(rows, key=lambda r: (r.get("library_kind") == "video", (r["name"] or "").casefold()))

    @staticmethod
    def _normalize_tracks(
        provider_id,
        target,
        tracks,
        *,
        offset=0,
        retain_idless=False,
    ):
        normalized = []
        occurrence_id_getter = getattr(target, "occurrence_id", lambda track: None)
        for position, track in enumerate(tracks, start=offset):
            track_id = target.track_id(track)
            if track_id is None and not retain_idless:
                continue
            unavailable = bool(track.get("unavailable")) or track_id is None
            row = {
                "position": position,
                "id": "" if track_id is None else str(track_id),
                "isrc": str(track.get("isrc") or ""),
                "occurrence_id": str(occurrence_id_getter(track) or ""),
                "name": str(track.get("name") or track.get("title") or "Unknown track"),
                "artist": _track_artist(track),
                "album": track.get("album") or track.get("albumName"),
                "duration_ms": track.get("duration_ms") or track.get("durationInMillis"),
                "image": str(track.get("image") or playlist_image(track) or ""),
                "added_at": str(
                    track.get("added_at")
                    or track.get("addedAt")
                    or (track.get("attributes") or {}).get("dateAdded")
                    or ""
                ),
                "external_url": (
                    "" if unavailable
                    else external_url(target_provider(target, provider_id), "track", track_id)
                ),
            }
            try:
                album_position = int(track.get("album_position"))
            except (TypeError, ValueError):
                album_position = None
            if album_position is not None and album_position > 0:
                row["album_position"] = album_position
            if unavailable:
                row["unavailable"] = True
            normalized.append(row)
        return normalized

    @staticmethod
    def _detail_payload(provider_id, playlist_id, target, playlist, tracks, *, count=None):
        playlist_id_getter = getattr(target, "playlist_id", _pl_id)
        playlist_id = str(playlist_id_getter(playlist) or playlist_id)
        return {
            "provider": provider_id,
            "id": playlist_id,
            "name": target.playlist_name(playlist),
            "description": _plain_text(target.playlist_description(playlist)),
            "count": len(tracks) if count is None else count,
            "image": playlist_image(playlist),
            "owned": bool(playlist.get("_owned", True)),
            "editable": bool(target.is_editable(playlist)),
            "external_url": external_url(target_provider(target, provider_id), "playlist", playlist_id),
            "tracks": tracks,
        }

    def _read_detail(
        self,
        provider_id,
        playlist_id,
        target,
        playlist,
        *,
        retain_idless=False,
    ):
        read_tracks = getattr(
            target,
            "playlist_tracks_for_browse",
            target.playlist_tracks,
        )
        tracks = read_tracks(playlist)
        normalized = self._normalize_tracks(
            provider_id,
            target,
            tracks,
            retain_idless=retain_idless,
        )
        detail = self._detail_payload(
            provider_id,
            playlist_id,
            target,
            playlist,
            normalized,
        )
        # Hidden TIDAL relationships are useful in the inspector and in an
        # explicit export, but they are not authoritative song metadata. Avoid
        # persisting placeholders into the archive, where a later strict sync
        # read could mistake them for truth.
        if not any(track.get("unavailable", False) for track in normalized):
            self._cache_detail(detail)
        return detail

    def _jellyfin_page(self, provider_id, playlist_id, *, offset=0, limit=20):
        from ..engine import jellyfin

        try:
            page = jellyfin.playlist_page(
                playlist_id, offset=offset, limit=limit, config=self._jellyfin_config(provider_id),
            )
        except jellyfin.JellyfinError as exc:
            raise PlaylistBrowseError(str(exc)) from exc
        if page is None:
            self._invalidate_detail(provider_id, playlist_id)
            raise PlaylistNotFoundError(
                f"That {self._label(provider_id)} playlist no longer exists. Refresh Browse."
            )
        return {**page, "provider": provider_id, "description": _plain_text(page["description"])}

    def detail(self, provider_id, playlist_id, *, refresh=False, expected_count=None):
        cached = self._cached_detail(provider_id, playlist_id)
        if (
            cached is not None
            and not refresh
            and (expected_count is None or cached["count"] == expected_count)
        ):
            return cached
        if self._provider(provider_id) == "jellyfin":
            detail = self._jellyfin_page(provider_id, playlist_id, limit=200)
            while detail["next_cursor"] is not None:
                page = self._jellyfin_page(
                    provider_id, playlist_id, offset=int(detail["next_cursor"]), limit=200,
                )
                detail = {**detail, "tracks": detail["tracks"] + page["tracks"],
                          "count": page["count"], "next_cursor": page["next_cursor"],
                          "complete": page["complete"]}
            self._cache_detail(detail)
            return detail
        target = self._target(provider_id)
        try:
            playlist = target.find_playlist(str(playlist_id))
            if playlist is None:
                self._invalidate_detail(provider_id, playlist_id)
                raise PlaylistNotFoundError(
                    f"That {self._label(provider_id)} playlist no longer exists. Refresh Browse."
                )
            return self._read_detail(
                provider_id,
                playlist_id,
                target,
                playlist,
            )
        except PlaylistServiceError:
            raise
        except Exception as exc:
            self._failure(provider_id, "open that playlist", exc)

    def export(self, provider_id, export_format, *, playlist_id=None, on_progress=None):
        """Read fresh provider metadata and return a browser-download payload.

        A provider-wide JSON/XML export uses one target instance and one library
        read, then snapshots every playlist. Soundiiz's documented JSON shape is
        playlist-scoped, so that interoperability format requires playlist_id.

        ``on_progress(done=, total=, tracks=, playlist=)`` fires before each
        playlist read and once after the last, with ``playlist=None``.
        """
        export_format = str(export_format).casefold()
        if self._provider(provider_id) == "jellyfin":
            raise PlaylistReadOnlyError(
                "Jellyfin playlist tracks are managed in Jellyfin and cannot be exported here."
            )
        if export_format == "soundiiz" and playlist_id is None:
            raise PlaylistServiceError(
                "Soundiiz JSON exports contain one playlist. Open a playlist and export it there."
            )

        target = self._target(provider_id)
        try:
            if playlist_id is not None:
                playlist = target.find_playlist(str(playlist_id))
                if playlist is None:
                    self._invalidate_detail(provider_id, playlist_id)
                    raise PlaylistNotFoundError(
                        f"That {self._label(provider_id)} playlist no longer exists. Refresh Browse."
                    )
                playlists = [playlist]
            else:
                playlists = list(target.browse_playlists())

            report = on_progress or (lambda **_state: None)
            details = []
            tracks = 0
            for done, playlist in enumerate(playlists):
                report(
                    done=done,
                    total=len(playlists),
                    tracks=tracks,
                    playlist=target.playlist_name(playlist),
                )
                details.append(self._read_detail(
                    provider_id,
                    target.playlist_id(playlist) or _pl_id(playlist),
                    target,
                    playlist,
                    retain_idless=True,
                ))
                tracks += len(details[-1]["tracks"])
            report(done=len(playlists), total=len(playlists), tracks=tracks, playlist=None)
            details.sort(key=lambda detail: (detail["name"].casefold(), detail["id"]))
            return render_backup(
                target_provider(target),
                self._label(provider_id) or getattr(target, "name", provider_id),
                details,
                export_format,
                filename_scope="all-playlists" if playlist_id is None else None,
            )
        except PlaylistServiceError:
            raise
        except ValueError as exc:
            raise PlaylistServiceError(str(exc)) from exc
        except Exception as exc:
            action = "export that playlist" if playlist_id is not None else "export playlists"
            self._failure(provider_id, action, exc)

    def detail_page(
        self,
        provider_id,
        playlist_id,
        *,
        cursor=None,
        offset=0,
        refresh=False,
        expected_count=None,
    ):
        """Return one provider-native track page for progressive playlist UI."""
        if cursor is None:
            cached = self._cached_detail(provider_id, playlist_id)
            if (
                cached is not None
                and not refresh
                and (expected_count is None or cached["count"] == expected_count)
            ):
                return {**cached, "next_cursor": None, "complete": True}
            if refresh:
                self._invalidate_detail(provider_id, playlist_id)

        if self._provider(provider_id) == "jellyfin":
            if cursor is not None and (not cursor.isdecimal() or int(cursor) != offset):
                raise PlaylistChangedError("The playlist page is out of date. Refresh it and retry.")
            return self._jellyfin_page(provider_id, playlist_id, offset=offset)

        target = self._target(provider_id)
        page_reader = getattr(target, "playlist_tracks_page", None)
        if page_reader is None:
            return {
                **self.detail(
                    provider_id,
                    playlist_id,
                    refresh=refresh,
                    expected_count=expected_count,
                ),
                "next_cursor": None,
                "complete": True,
            }
        try:
            page_reference = getattr(target, "playlist_page_reference", None)
            playlist = (
                page_reference(str(playlist_id), expected_count)
                if cursor is not None and page_reference is not None
                else target.find_playlist(str(playlist_id))
            )
            if playlist is None:
                self._invalidate_detail(provider_id, playlist_id)
                raise PlaylistNotFoundError(
                    f"That {self._label(provider_id)} playlist no longer exists. Refresh Browse."
                )
            tracks, next_cursor = page_reader(playlist, cursor=cursor)
        except PlaylistServiceError:
            raise
        except Exception as exc:
            self._failure(provider_id, "open that playlist", exc)

        normalized = self._normalize_tracks(
            provider_id,
            target,
            tracks,
            offset=offset,
        )
        count = target.playlist_count(playlist)
        if count is None:
            count = expected_count
        if count is None:
            count = offset + len(normalized)
        return {
            **self._detail_payload(
                provider_id,
                playlist_id,
                target,
                playlist,
                normalized,
                count=count,
            ),
            "next_cursor": next_cursor,
            "complete": next_cursor is None,
        }

    def update_details(self, provider_id, playlist_id, *, changes):
        """Rename, re-describe, or change the visibility of one owned playlist.
        ``changes`` holds only validated fields the caller wants to change."""
        target = self._target(provider_id)
        try:
            playlist = target.find_playlist(str(playlist_id))
            if playlist is None:
                raise PlaylistNotFoundError("That playlist no longer exists. Refresh Browse.")
            if not target.is_editable(playlist):
                raise PlaylistReadOnlyError(
                    "This playlist is read-only on the provider and cannot be edited here."
                )
            unsupported = sorted(set(changes) - set(target.editable_details()))
            if unsupported:
                raise PlaylistReadOnlyError(
                    f"{self._label(provider_id)} can't change a playlist's "
                    f"{_DETAIL_LABELS[unsupported[0]]} from SongMirror."
                )
            self._invalidate_detail(provider_id, playlist_id)
            target.update_details(playlist, changes)
        except PlaylistServiceError:
            raise
        except Exception as exc:
            self._failure(provider_id, "update that playlist", exc)
        return {"ok": True}

    def remove_track(self, provider_id, playlist_id, *, position, track_id, occurrence_id=""):
        self.remove_tracks(provider_id, playlist_id, selections=[{
            "position": position,
            "track_id": track_id,
            "occurrence_id": occurrence_id,
        }])
        return {"ok": True}

    def remove_tracks(self, provider_id, playlist_id, *, selections):
        """Remove one or more explicitly selected physical playlist entries.

        Providers with durable occurrence ids can address each selected entry
        directly. Position-only providers are reread once and every selection
        is validated before the first mutation, so drift never turns a range
        selection into deletion of unrelated tracks.
        """
        target = self._target(provider_id)
        try:
            playlist = target.find_playlist(str(playlist_id))
            if playlist is None:
                raise PlaylistNotFoundError(
                    "That playlist no longer exists. Refresh Browse."
                )
            if not target.is_editable(playlist):
                raise PlaylistReadOnlyError(
                    "This playlist is read-only on the provider and cannot be edited here."
                )
            stable = bool(getattr(target, "stable_occurrence_ids", False))
            if stable and all(selection.get("occurrence_id") for selection in selections):
                # Invalidate before the first provider write: a later transient
                # failure can leave a valid partial result that must be reread.
                self._invalidate_detail(provider_id, playlist_id)
                removed = 0
                for selection in selections:
                    outcome = target.remove_occurrence(
                        playlist,
                        str(selection["track_id"]),
                        str(selection["occurrence_id"]),
                    )
                    if outcome is not False:
                        removed += 1
                return _removal_result(len(selections), removed)

            tracks = target.playlist_tracks(playlist)
            positioned = []
            for selection in selections:
                position = int(selection["position"])
                if position < 0 or position >= len(tracks):
                    raise PlaylistChangedError(
                        "The playlist changed since it was opened. Refresh it before editing."
                    )
                track = tracks[position]
                if str(target.track_id(track)) != str(selection["track_id"]):
                    raise PlaylistChangedError(
                        "The playlist changed since it was opened. Refresh it before editing."
                    )
                positioned.append((position, track))
            self._invalidate_detail(provider_id, playlist_id)
            outcome = target.remove_occurrences(playlist, positioned)
            removed = len(positioned) if outcome is None else outcome
            return _removal_result(len(positioned), removed)
        except PlaylistServiceError:
            raise
        except Exception as exc:
            self._failure(provider_id, "remove the selected tracks", exc)

    def clear_tracks(self, provider_id, playlist_id, *, expected_ids):
        """Remove every entry while keeping the playlist itself.

        The server rereads the entries with the inspector's reader. They must
        match, in order, the track ids the user confirmed; that list is only a
        guard, never the removal list. A provider count above the readable
        entries (local files, episodes) refuses, because those would survive.
        """
        target = self._target(provider_id)
        try:
            playlist = target.find_playlist(str(playlist_id))
            if playlist is None:
                raise PlaylistNotFoundError(
                    "That playlist no longer exists. Refresh Browse."
                )
            if not target.is_editable(playlist):
                raise PlaylistReadOnlyError(
                    "This playlist is read-only on the provider and cannot be edited here."
                )
            read_tracks = getattr(target, "playlist_tracks_for_browse", target.playlist_tracks)
            entries = list(read_tracks(playlist))
            ids = [target.track_id(track) for track in entries]
            total = target.playlist_count(playlist)
            if None in ids or (total is not None and total != len(entries)):
                raise PlaylistReadOnlyError(
                    "This playlist holds entries SongMirror cannot read, such as local "
                    f"files or episodes. Remove those in {self._label(provider_id)}, then retry."
                )
            if [str(track_id) for track_id in ids] != list(expected_ids):
                raise PlaylistChangedError(
                    "The playlist changed since it was opened. Refresh it before editing."
                )
            positioned = list(enumerate(entries))
            if not positioned:
                return {"ok": True, "removed": 0}
            self._invalidate_detail(provider_id, playlist_id)
            outcome = target.remove_occurrences(playlist, positioned)
            removed = len(positioned) if outcome is None else outcome
            result = _removal_result(len(positioned), removed)
            return {**result, "undo": _remember_clear(provider_id, playlist_id, [
                (str(track_id), bool(track.get("unavailable"))) for track_id, track in zip(ids, entries)
            ])}
        except PlaylistServiceError:
            raise
        except Exception as exc:
            self._failure(provider_id, "clear the playlist", exc)

    def restore_tracks(self, provider_id, playlist_id, *, token):
        """Re-add the entries one clear removed, one at a time in their original order.

        The removed list lives on the server; the client holds only its token.
        The current entries must be an in-order part of that list (empty, or a
        partial earlier restore), so the original order is never interleaved.
        """
        record = _CLEAR_UNDO.get(token)
        if (
            record is None
            or record["expires"] < time.monotonic()
            or (record["account"], record["playlist"]) != (provider_id, str(playlist_id))
        ):
            raise PlaylistChangedError("This undo is no longer available.")
        target = self._target(provider_id)
        try:
            playlist = target.find_playlist(str(playlist_id))
            if playlist is None:
                raise PlaylistNotFoundError("That playlist no longer exists. Refresh Browse.")
            if not target.is_editable(playlist):
                raise PlaylistReadOnlyError(
                    "This playlist is read-only on the provider and cannot be edited here."
                )
            read_tracks = getattr(target, "playlist_tracks_for_browse", target.playlist_tracks)
            current = [str(target.track_id(track)) for track in read_tracks(playlist)]
            resume = _resume_point(current, [track_id for track_id, _ in record["entries"]])
            if resume is None:
                raise PlaylistChangedError(
                    "The playlist changed since it was cleared, so its original order "
                    "cannot be restored. Undo is no longer available."
                )
            missing = [track_id for track_id, unavailable in record["entries"][resume:] if not unavailable]
            self._invalidate_detail(provider_id, playlist_id)
            if missing:
                target.add(playlist, missing)
            _CLEAR_UNDO.pop(token, None)
            restored = len(list(read_tracks(target.find_playlist(str(playlist_id)) or playlist)))
            return {"ok": True, "restored": restored, "requested": len(record["entries"])}
        except PlaylistServiceError:
            raise
        except Exception as exc:
            self._failure(provider_id, "restore the cleared tracks", exc)


# shortcut: undo records live in this process only and expire, so a restart
# drops them; persist them if undo must survive a restart.
_CLEAR_UNDO = {}
_UNDO_SECONDS = 30 * 60


def _remember_clear(provider_id, playlist_id, entries):
    now = time.monotonic()
    for token in [token for token, record in _CLEAR_UNDO.items() if record["expires"] < now]:
        _CLEAR_UNDO.pop(token, None)
    token = secrets.token_urlsafe(16)
    _CLEAR_UNDO[token] = {"account": provider_id, "playlist": str(playlist_id),
                          "entries": entries, "expires": now + _UNDO_SECONDS}
    return token


def _resume_point(current, removed):
    """Index in removed after the last entry already present, or None when current
    is not an in-order part of removed. Refused duplicates leave gaps, never reorder."""
    index = 0
    for track_id in current:
        while index < len(removed) and removed[index] != track_id:
            index += 1
        if index == len(removed):
            return None
        index += 1
    return index


@dataclass
class PlaylistLink:
    name: str
    members: dict = field(default_factory=dict)  # provider_id -> playlist_id | None (None = create by name)
    direction: str = "oneway"                     # oneway | nway
    source: str | None = "spotify"
    enabled: bool = True
    id: str = ""


class LinkStore:
    """Explicit pairings persisted to data/links.json (owner-only, alongside the
    other data-dir state)."""

    _lock = RLock()

    def __init__(self, dir="data", profiles=None):
        self._path = Path(dir) / "links.json"
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._profiles = profiles

    def list(self):
        with self._lock:
            return self._read()

    def _read(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                rows = json.load(f)
            if not isinstance(rows, list):
                return []
            links = []
            migrated = False
            for row in rows:
                if (
                    not isinstance(row, dict)
                    or not isinstance(row.get("name"), str)
                    or not row["name"].strip()
                    or not isinstance(row.get("members", {}), dict)
                ):
                    continue
                data = dict(row)
                if self._profiles is not None:
                    members = {
                        self._profiles.canonical_id(identity): playlist_id
                        for identity, playlist_id in (data.get("members") or {}).items()
                    }
                    source = data.get("source")
                    canonical_source = self._profiles.canonical_id(source) if source else source
                    migrated = migrated or members != data.get("members") or canonical_source != source
                    data["members"] = members
                    data["source"] = canonical_source
                links.append(PlaylistLink(**data))
            if migrated:
                self._save(links)
            return links
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def upsert(self, link):
        with self._lock:
            if not link.id:
                link.id = uuid.uuid4().hex[:8]
            links = [l for l in self._read() if l.id != link.id]
            links.append(link)
            self._save(links)
        return link

    def bind_member(self, link, source, playlist_id):
        """Persist a resolved create-by-name member without overwriting a concurrent edit."""
        with self._lock:
            links = self._read()
            current = next((saved for saved in links if saved.id == link.id), None)
            if current != link or source not in current.members or current.members[source] is not None:
                raise RuntimeError("Pairing changed during sync. Recheck its playlists and run again.")
            current.members[source] = str(playlist_id)
            self._save(links)
            link.members[source] = str(playlist_id)

    def delete(self, link_id):
        with self._lock:
            self._save([l for l in self._read() if l.id != link_id])

    def _save(self, links):
        write_private(self._path, [asdict(link) for link in links])
