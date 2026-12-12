"""Qobuz playlist peer through its first-party web API.

The signed-in web-player token is used only for catalog metadata and playlist
changes; stream/file-url endpoints are deliberately not part of this adapter.
Approved partner credentials remain a backward-compatible fallback.
"""

import datetime
import math
import os
import random
import re
import time

import requests

from ...qobuz_web import parse_web_request
from ..config import cache_file_path, REQUEST_TIMEOUT, polite_sleep, required_env
from ..logs import log_warn
from ..matching import (
    FUZZY_THRESHOLD,
    _artist_similarity,
    creative_version_markers,
    loose_name,
    normalize_text,
    recording_metadata_compatible,
    romanized,
    score_candidate,
    track_key,
)
from .base import MirrorTarget, TargetAuthError, TargetTransientError
from .provider_utils import best_candidate, compatible_isrc_candidates, source_playlist_details, title_with_version

API = "https://www.qobuz.com/api.json/0.2"


def _positive_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return value if math.isfinite(value) and value > 0 else 0


def _resolution_rank(candidate):
    """Sort key `(bit_depth, sampling_rate, hires flag)` for one candidate.

    It orders editions of one recording; it says nothing about whether two
    candidates are the same recording. Missing or malformed data ranks lowest.
    """
    return (
        _positive_number(candidate.get("bit_depth")),
        _positive_number(candidate.get("sampling_rate")),
        1 if candidate.get("hires") is True else 0,
    )


def _score(track, candidate):
    """`(score, acceptable)` for a candidate, as `best_candidate` computes it."""
    if candidate.get("streamable") is False:
        return 0.0, False
    return score_candidate(
        track.get("name", ""),
        track.get("artists") or [track.get("artist", "")],
        track.get("duration_ms"),
        candidate.get("name", ""),
        candidate.get("artist", ""),
        candidate.get("duration_ms"),
    )


def _quality_record(candidate, via=None, superseded_id=None, album=None, base=None):
    record = {
        "id": str(candidate["id"]),
        "bit_depth": candidate.get("bit_depth"),
        "sampling_rate": candidate.get("sampling_rate"),
        "hires": candidate.get("hires"),
        "isrc": candidate.get("isrc"),
    }
    if via:
        record["via"] = via
    if superseded_id is not None:
        record["superseded_id"] = str(superseded_id)
    if album is not None:
        record["album"] = album
    if base is not None:
        record["base"] = base
    return record


def _remember_quality(cache, key, candidate, *, via=None, superseded_id=None, album=None, base=None):
    """Record the edition chosen for `key`; mark dirty only on a real change."""
    quality = cache.setdefault("quality", {})
    if candidate is None:
        if quality.pop(key, None) is not None:
            cache["dirty"] = True
        return
    record = _quality_record(candidate, via, superseded_id, album, base)
    if quality.get(key) != record:
        quality[key] = record
        cache["dirty"] = True


def _artist_name(track):
    performer = track.get("performer") or {}
    if performer.get("name"):
        return performer["name"]
    album = track.get("album") or {}
    artist = album.get("artist") or {}
    return artist.get("name") or track.get("performers") or ""


def _quality_field(album, track, field):
    """Quality metadata is on the album object, sometimes repeated on the track."""
    for source in (album, track):
        value = source.get(field)
        if value is not None:
            return value
    return None


def _normalized_track(track):
    artist = _artist_name(track)
    duration = track.get("duration")
    album = track.get("album") or {}
    album_image = album.get("image") or {}
    if isinstance(album_image, dict):
        image = album_image.get("small") or album_image.get("thumbnail") or album_image.get("large") or ""
    else:
        image = album_image if isinstance(album_image, str) else ""
    return {
        "id": str(track.get("id")) if track.get("id") is not None else None,
        "relationship_id": track.get("playlist_track_id"),
        "name": title_with_version(track.get("title"), track.get("version")),
        "artist": artist,
        "artists": [artist] if artist else [""],
        "album": album.get("title"),
        "album_position": track.get("track_number"),
        "duration_ms": int(duration * 1000) if isinstance(duration, (int, float)) else None,
        "isrc": track.get("isrc"),
        "bit_depth": _quality_field(album, track, "maximum_bit_depth"),
        "sampling_rate": _quality_field(album, track, "maximum_sampling_rate"),
        "hires": _quality_field(album, track, "hires"),
        "added_at": str(track.get("favorited_at") or track.get("created_at") or ""),
        "image": image,
    }


def _flag(value):
    return "true" if value else "false"


def _available(track):
    """Qobuz search still lists tracks the account can't play (region or
    rights). Those can't be added to a playlist, so they never count as a match."""
    return track.get("streamable") is not False and track.get("displayable") is not False


UPGRADE_RECHECK_DAYS = 30
UPGRADE_DURATION_TOLERANCE_MS = 4000

_NOISE_KEYWORD = re.compile(r"remaster(?:ed)?|deluxe|anniversary|expanded|edition|reissue")
_NOISE_FILLER = re.compile(
    r"remaster(?:ed)?|deluxe|anniversary|expanded|edition|reissue|version|\d{4}|\d+(?:st|nd|rd|th)")
_BRACKET_GROUP = re.compile(r"\s*[\(\[]([^()\[\]]*)[\)\]]")
_DASH_SUFFIX = re.compile(r"\s+[-–—]\s+([^-–—]+)$")
# Albums that hold a different performance of the song, not a remaster of it.
_ALBUM_MARKER = re.compile(
    r"\b(?:live|acoustic|unplugged|demos?|sessions?|instrumental|karaoke|remix|"
    r"re[- ]?record(?:ed|ing)?|taylor[’']?s version|songs of surrender)\b",
    re.IGNORECASE,
)


def _today():
    return datetime.date.today()


def _is_noise(text):
    lowered = str(text).casefold()
    if not _NOISE_KEYWORD.search(lowered):
        return False
    return not re.sub(r"[\W_]+", "", _NOISE_FILLER.sub(" ", lowered))


def _strip_noise(title):
    """Drop remaster/reissue decoration that does not change the recording."""
    title = _BRACKET_GROUP.sub(lambda m: "" if _is_noise(m.group(1)) else m.group(0), str(title or ""))
    return _DASH_SUFFIX.sub(lambda m: "" if _is_noise(m.group(1)) else m.group(0), title).strip()


def _album_markers(album):
    if isinstance(album, dict):
        album = album.get("title")
    return {re.sub(r"[- ’']", "", m.casefold()) for m in _ALBUM_MARKER.findall(str(album or ""))}


def _is_hires(candidate):
    return candidate.get("hires") is True or _positive_number(candidate.get("bit_depth")) > 16


def _upgrade_eligible(track, pick, candidate):
    """Whether `candidate` is a remaster or reissue of the recording `track` names."""
    if not candidate.get("id") or not _available(candidate):
        return False
    if _resolution_rank(candidate) <= _resolution_rank(pick):
        return False
    primary = (track.get("artists") or [track.get("artist", "")])[0]
    if _artist_similarity({"artists": [primary]}, {"artist": candidate.get("artist")}) < FUZZY_THRESHOLD:
        return False
    duration, candidate_duration = _positive_number(track.get("duration_ms")), _positive_number(
        candidate.get("duration_ms"))
    if not duration or not candidate_duration:
        return False
    if abs(duration - candidate_duration) > UPGRADE_DURATION_TOLERANCE_MS:
        return False
    source_title, candidate_title = _strip_noise(track.get("name")), _strip_noise(candidate.get("name"))
    stripped_track, stripped_candidate = {**track, "name": source_title}, {**candidate, "name": candidate_title}
    if not _score(stripped_track, stripped_candidate)[1] or not recording_metadata_compatible(
            stripped_track, stripped_candidate):
        return False
    if loose_name(source_title) != loose_name(candidate_title):
        return False
    if creative_version_markers(candidate_title) - creative_version_markers(source_title):
        return False
    return not (_album_markers(candidate.get("album")) - _album_markers(track.get("album")))


class QobuzRequestRejected(RuntimeError):
    """Qobuz refused a request with a 4xx that isn't auth or rate limiting."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _error_message(response):
    try:
        body = response.json()
    except ValueError:
        return (response.text or "").strip()[:200]
    if isinstance(body, dict):
        return str(body.get("message") or body.get("error") or "").strip()
    return ""


class QobuzTarget(MirrorTarget):
    name = "Qobuz"
    tag = "qobuz"
    source = "qobuz"
    transfer_batch_size = 1  # Each playlist/addTracks request acknowledges one track.
    replay_chronology = None
    stable_occurrence_ids = True
    favorite_tracks_name = "Favorite Tracks"

    @classmethod
    def resolve_cache_path(cls, opts=None):
        return cache_file_path("QOBUZ_CACHE_FILE", "qobuz_resolve_cache.json")

    def __init__(self):
        self.cache_file = self.resolve_cache_path()
        web_request = (os.getenv("QOBUZ_WEB_REQUEST") or "").strip()
        self._browser_mode = bool(web_request)
        if web_request:
            try:
                credentials = parse_web_request(web_request)
            except ValueError as exc:
                raise RuntimeError(f"Invalid QOBUZ_WEB_REQUEST: {exc}") from exc
            self._app_id = credentials["app_id"]
            self._user_token = credentials["user_auth_token"]
            self._user_id = credentials.get("user_id")
        else:
            # Backward-compatible approved partner configuration.
            self._app_id = required_env("QOBUZ_APP_ID")
            self._user_token = required_env("QOBUZ_USER_AUTH_TOKEN")
            self._user_id = required_env("QOBUZ_USER_ID")
        self._session = requests.Session()

    def _request(self, method, endpoint, *, params=None):
        query = dict(params or {})
        url = endpoint if str(endpoint).startswith("http") else f"{API}/{str(endpoint).lstrip('/')}"
        short = url.split("?", 1)[0].removeprefix(API + "/")
        if self._browser_mode:
            headers = {"X-App-Id": self._app_id, "X-User-Auth-Token": self._user_token}
            request_args = {"params": query} if method == "GET" else {"data": query}
        else:
            headers = None
            query.update({"app_id": self._app_id, "user_auth_token": self._user_token})
            request_args = {"params": query}
        attempts = 4
        for attempt in range(attempts):
            try:
                response = self._session.request(
                    method,
                    url,
                    **request_args,
                    headers=headers,
                    timeout=REQUEST_TIMEOUT,
                )
            except requests.RequestException as exc:
                if method == "GET" and attempt < attempts - 1:
                    time.sleep(min(2**attempt, 12) + random.uniform(0, 1))
                    continue
                raise TargetTransientError(
                    f"Qobuz transport failure for {method} {short}."
                ) from None
            if response.status_code == 429:
                if attempt < attempts - 1:
                    time.sleep(float(response.headers.get("Retry-After") or 2**attempt) + random.uniform(0.5, 1.5))
                    continue
                raise TargetTransientError(f"Qobuz kept returning HTTP 429 for {method} {short}")
            if response.status_code in (401, 403):
                raise TargetAuthError(
                    f"Qobuz rejected the web API session ({response.status_code}); reconnect Qobuz in Accounts."
                )
            if response.status_code >= 500:
                if method == "GET" and attempt < attempts - 1:
                    time.sleep(min(2**attempt, 12) + random.uniform(0, 1))
                    continue
                raise TargetTransientError(
                    f"Qobuz kept returning HTTP {response.status_code} for {method} {short}"
                )
            if response.status_code >= 400:
                detail = _error_message(response) or response.reason or "no details"
                raise QobuzRequestRejected(
                    response.status_code,
                    f"Qobuz returned HTTP {response.status_code} for {method} {short}: {detail}",
                )
            body = response.json()
            if isinstance(body, dict) and body.get("code") and body.get("message"):
                code, message = body.get("code"), body.get("message")
                code_text = str(code)
                if code_text.startswith("5"):
                    raise TargetTransientError(f"Qobuz API temporary failure ({message}).")
                if code_text.startswith("4"):
                    raise TargetAuthError(f"Qobuz API rejected the credentials ({message}).")
                raise RuntimeError(f"Qobuz API error {code}: {message}")
            return body
        raise TargetTransientError("Qobuz request retry budget exhausted")

    def list_playlists(self):
        return self._first_playlists_by_name(self.browse_playlists())

    def browse_playlists(self):
        out, offset = [], 0
        while True:
            params = {"limit": 100, "offset": offset}
            if self._user_id:
                params["user_id"] = self._user_id
            body = self._request(
                "GET", "playlist/getUserPlaylists", params=params
            )
            container = body.get("playlists") or body
            items = container.get("items") or []
            for playlist in items:
                image = playlist.get("image_rectangle") or playlist.get("image")
                if image and not playlist.get("images"):
                    playlist = {**playlist, "images": [{"url": image}]}
                if (playlist.get("name") or "").strip():
                    out.append(playlist)
            offset += len(items)
            total = container.get("total")
            if total is not None:
                total = int(total)
                if offset >= total:
                    return out
                if not items:
                    raise RuntimeError(
                        f"Qobuz playlist listing incomplete: stopped at {offset} of {total}"
                    )
            elif not items or len(items) < 100:
                return out

    @classmethod
    def creates_public_playlists(cls):
        return True

    @classmethod
    def editable_details(cls):
        return frozenset({"name", "description", "public"})

    def update_details(self, playlist, changes):
        params = {"playlist_id": str(self.playlist_id(playlist))}
        params.update({key: changes[key] for key in ("name", "description") if key in changes})
        if "public" in changes:
            params["is_public"] = _flag(changes["public"])
        self._request("POST", "playlist/update", params=params)

    def playlist_public(self, playlist):
        public = playlist.get("is_public")
        return public if isinstance(public, bool) else None

    def create(self, source_playlist):
        name, description = source_playlist_details(source_playlist)
        public = _flag(self._create_public(source_playlist))
        playlist = self._request(
            "POST", "playlist/create", params={"name": name, "description": description, "is_public": public}
        )
        polite_sleep(0.4)
        return playlist

    def fetch_playlist(self, playlist_id):
        """A playlist by id, public ones included. `playlist/get` is not scoped
        to the caller's own playlists."""
        try:
            playlist = self._request(
                "GET", "playlist/get", params={"playlist_id": str(playlist_id)})
        except Exception:
            return None
        return playlist if isinstance(playlist, dict) and playlist.get("id") is not None else None

    @staticmethod
    def playlist_page_reference(playlist_id, expected_count=None):
        return {
            "id": str(playlist_id),
            "name": "",
            "description": "",
            "tracks_count": expected_count,
        }

    def playlist_tracks_page(self, playlist, cursor=None):
        try:
            offset = 0 if cursor is None else int(cursor)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Qobuz playlist cursor is not a valid offset") from exc
        if offset < 0:
            raise RuntimeError("Qobuz playlist cursor is not a valid offset")

        body = self._request(
            "GET",
            "playlist/get",
            params={
                "playlist_id": playlist["id"],
                "extra": "tracks",
                "limit": 20,
                "offset": offset,
            },
        )
        container = body.get("tracks") or {}
        items = container.get("items") or []
        if any(track.get("id") is None for track in items):
            raise RuntimeError(
                "Qobuz playlist read incomplete: a playlist item is missing its track id"
            )
        next_offset = offset + len(items)
        total = container.get("total")
        if total is not None:
            total = int(total)
            if not items and next_offset < total:
                raise RuntimeError(
                    f"Qobuz playlist read incomplete: stopped at {offset} of {total} tracks"
                )
            next_cursor = str(next_offset) if next_offset < total else None
        else:
            next_cursor = str(next_offset) if len(items) == 20 else None
        return [_normalized_track(track) for track in items], next_cursor

    def playlist_tracks(self, playlist):
        tracks, offset = [], 0
        while True:
            body = self._request(
                "GET",
                "playlist/get",
                params={"playlist_id": playlist["id"], "extra": "tracks", "limit": 100, "offset": offset},
            )
            container = body.get("tracks") or {}
            items = container.get("items") or []
            if any(track.get("id") is None for track in items):
                raise RuntimeError(
                    "Qobuz playlist read incomplete: a playlist item is missing its track id"
                )
            tracks.extend(_normalized_track(track) for track in items)
            offset += len(items)
            total = container.get("total")
            if total is not None:
                total = int(total)
                if offset >= total:
                    return tracks
                if not items:
                    raise RuntimeError(
                        f"Qobuz playlist read incomplete: stopped at {offset} of {total} tracks"
                    )
            elif not items or len(items) < 100:
                return tracks

    def favorite_tracks(self):
        tracks, offset = [], 0
        while True:
            body = self._request(
                "GET",
                "favorite/getUserFavorites",
                params={"type": "tracks", "limit": 100, "offset": offset},
            )
            container = body.get("tracks") or {}
            items = container.get("items") or []
            tracks.extend(_normalized_track(track) for track in items if track.get("id") is not None)
            offset += len(items)
            total = container.get("total")
            if total is not None:
                if offset >= int(total):
                    return tracks
                if not items:
                    raise RuntimeError(
                        f"Qobuz favorites read incomplete: stopped at {offset} of {int(total)} tracks"
                    )
            elif not items or len(items) < 100:
                return tracks

    def add_favorite_tracks(self, target_ids):
        for target_id in target_ids:
            self._request(
                "POST",
                "favorite/create",
                params={"track_ids": str(target_id)},
            )
            polite_sleep(0.3)

    def remove_favorite_track(self, track):
        target_id = self.track_id(track)
        if not target_id:
            return
        self._request(
            "POST",
            "favorite/delete",
            params={"track_ids": target_id},
        )
        polite_sleep(0.3)

    def track_id(self, track):
        return str(track.get("id")) if track.get("id") is not None else None

    def playlist_count(self, playlist):
        return playlist.get("tracks_count")

    def playlist_name(self, playlist):
        return playlist.get("name", "")

    def playlist_description(self, playlist):
        return playlist.get("description", "") or ""

    def _search(self, query, limit=20):
        body = self._request("GET", "catalog/search", params={"query": query, "type": "tracks", "limit": limit})
        items = (body.get("tracks") or {}).get("items") or []
        return [_normalized_track(track) for track in items if _available(track)]

    def search_candidates(self, query, *, limit=5):
        query = str(query or "").strip()
        if not query:
            return []
        try:
            rows = self._search(query, limit=max(limit, 1))
        except TargetAuthError:
            raise
        except TargetTransientError:
            raise
        except Exception:
            return []
        out = []
        seen = set()
        for candidate in rows:
            target_id = candidate.get("id")
            if not target_id or str(target_id) in seen:
                continue
            seen.add(str(target_id))
            row = dict(candidate)
            row["external_url"] = f"https://open.qobuz.com/track/{target_id}"
            out.append(row)
            if len(out) >= limit:
                break
        return out

    def search_by_isrc(self, isrc):
        isrc = str(isrc or "").strip()
        if not isrc:
            return []
        return [
            candidate
            for candidate in self.search_candidates(isrc, limit=10)
            if str(candidate.get("isrc") or "") == isrc
        ]

    def prefetch(self, source_tracks, cache, *, should_continue=None):
        for isrc in sorted({t.get("isrc") for t in source_tracks if t.get("isrc")}):
            if should_continue and should_continue() != "run":
                return
            if isrc in cache["isrc"]:
                continue
            candidates = [candidate for candidate in self._search(isrc, 10) if candidate.get("isrc") == isrc]
            cache["isrc"][isrc] = candidates
            cache["dirty"] = True
            polite_sleep(0.2)
        # Tracks already in the destination never reach resolve(), so this is
        # the only place a remaster/reissue of an existing pick is looked for.
        for track in source_tracks:
            if should_continue and should_continue() != "run":
                return
            if self._is_manual(track, cache):
                continue
            key = self._key(track)
            pick = self._current_pick(track, cache, key)
            if pick is None:
                continue
            if _is_hires(pick):
                self._void_upgrade(cache, key, pick)
                continue
            upgrade = self._upgrade(track, cache, pick)
            if upgrade is None:
                self._drop_reissue(cache, key, pick)
            elif not upgrade.get("_cached"):
                self._remember_reissue(cache, key, pick, upgrade)

    @staticmethod
    def _key(track):
        return track_key(track.get("name", ""), " ".join(track.get("artists") or []))

    @staticmethod
    def _is_manual(track, cache):
        key = QobuzTarget._key(track)
        return key in cache.get("manual", ()) and bool(cache.get("search", {}).get(key))

    @staticmethod
    def _isrc_pick(track, cache):
        """The ISRC-matched edition resolve() would choose; no network."""
        candidates = compatible_isrc_candidates(track, cache)
        if not candidates:
            return None
        acceptable = []
        for candidate in candidates:
            score, ok = _score(track, candidate)
            if ok:
                acceptable.append((score, _resolution_rank(candidate), candidate))
        if acceptable:
            # Quality first, score second; catalog order breaks full ties.
            return max(acceptable, key=lambda row: (row[1], row[0]))[2]
        return max(candidates, key=_resolution_rank)

    @staticmethod
    def _search_pick(cache, key):
        """Quality facts of a cached text-search pick, or None when unknown."""
        found = cache.get("search", {}).get(key)
        if not found:
            return None
        record = (cache.get("quality") or {}).get(key)
        if isinstance(record, dict) and str(record.get("id")) == str(found) and record.get("via") != "reissue":
            return record
        if isinstance(record, dict) and record.get("via") == "reissue" and str(record.get("superseded_id")) == str(found):
            base = record.get("base")
            if isinstance(base, dict) and str(base.get("id")) == str(found):
                return base
            # The CD row is gone; an upgrade only happens off a non-hi-res pick.
            return {"id": str(found), "bit_depth": 16, "sampling_rate": 44.1, "hires": False}
        return None

    def _current_pick(self, track, cache, key):
        return self._isrc_pick(track, cache) or self._search_pick(cache, key)

    @staticmethod
    def _entry_fits(entry, track, pick):
        """Whether a cached upgrade entry was found for this very recording and base edition."""
        if pick is None or not isinstance(entry, dict) or str(entry.get("base")) != str(pick["id"]):
            return False
        duration, cached = _positive_number(track.get("duration_ms")), _positive_number(entry.get("duration_ms"))
        if duration and cached:
            return abs(duration - cached) <= UPGRADE_DURATION_TOLERANCE_MS
        return not duration and not cached

    @staticmethod
    def _upgrade_id(track, cache):
        key = QobuzTarget._key(track)
        entry = (cache.get("upgrade") or {}).get(key)
        found = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(found, str) or not found or QobuzTarget._is_manual(track, cache):
            return None
        pick = QobuzTarget._isrc_pick(track, cache) or QobuzTarget._search_pick(cache, key)
        if pick is None or _is_hires(pick):
            return None  # refreshed ISRC data already offers hi-res; never swap it away
        return found if QobuzTarget._entry_fits(entry, track, pick) else None

    def forget_rejected_upgrade(self, track, target_id, cache):
        """The target permanently refused `target_id`: stop offering it for this recording."""
        key = self._key(track)
        entry = (cache.get("upgrade") or {}).get(key)
        if not isinstance(entry, dict) or not entry.get("id") or entry["id"] != str(target_id):
            return
        negative = {"checked": _today().isoformat(), "id": None}
        negative.update({name: entry[name] for name in ("base", "duration_ms") if name in entry})
        cache["upgrade"][key] = negative
        cache["dirty"] = True
        record = (cache.get("quality") or {}).get(key)
        pick = self._current_pick(track, cache, key)
        if pick is None and isinstance(record, dict) and record.get("superseded_id"):
            pick = {"id": record["superseded_id"]}
        if pick is not None:
            self._drop_reissue(cache, key, pick)

    @staticmethod
    def _void_upgrade(cache, key, pick):
        """The current pick is hi-res: forget any upgrade recorded for `key`."""
        if (cache.get("upgrade") or {}).pop(key, None) is not None:
            cache["dirty"] = True
        QobuzTarget._drop_reissue(cache, key, pick)

    def _upgrade(self, track, cache, pick, results=None):
        """A same-recording edition ranking above `pick`, else None.

        Returns a candidate row, or `{"id", "_cached": True}` when a fresh
        cached answer is used. Checks are cached for 30 days, negatives too."""
        if pick is None or _is_hires(pick) or self._is_manual(track, cache):
            return None
        key = self._key(track)
        today = _today()
        entry = (cache.get("upgrade") or {}).get(key)
        if isinstance(entry, dict):
            try:
                age = (today - datetime.date.fromisoformat(str(entry.get("checked")))).days
            except ValueError:
                age = None
            if age is not None and 0 <= age <= UPGRADE_RECHECK_DAYS and self._entry_fits(entry, track, pick):
                return {"id": entry["id"], "_cached": True} if entry.get("id") else None
        searched = results is None
        if searched:
            try:
                results = self._search(self._upgrade_query(track)) or []
            except TargetTransientError:
                # Best effort: keep the earlier answer and retry on the next pass.
                if isinstance(entry, dict) and entry.get("id") and self._entry_fits(entry, track, pick):
                    return {"id": entry["id"], "_cached": True}
                return None
        eligible = [row for row in results if _upgrade_eligible(track, pick, row)]
        best = max(eligible, key=lambda row: (_resolution_rank(row), _score(track, row)[0]), default=None)
        cache.setdefault("upgrade", {})[key] = {
            "checked": today.isoformat(), "id": str(best["id"]) if best else None,
            "base": str(pick["id"]), "duration_ms": _positive_number(track.get("duration_ms")) or None}
        cache["dirty"] = True
        if searched:
            polite_sleep(0.2)
        return best

    @staticmethod
    def _upgrade_query(track):
        primary = (track.get("artists") or [""])[0]
        return f"{track.get('name', '')} {primary}".strip()

    @staticmethod
    def _remember_reissue(cache, key, pick, upgrade, via=None):
        base = _quality_record(pick, via=pick.get("via") or via or "isrc")
        _remember_quality(cache, key, upgrade, via="reissue", superseded_id=pick["id"],
                          album=upgrade.get("album"), base=base)

    @staticmethod
    def _drop_reissue(cache, key, pick):
        """The upgrade lapsed: stop describing the key as a reissue."""
        record = (cache.get("quality") or {}).get(key)
        if not isinstance(record, dict) or record.get("via") != "reissue":
            return
        if pick.get("name") is not None:
            _remember_quality(cache, key, pick, via="isrc")
            return
        base = record.get("base")
        if isinstance(base, dict) and str(base.get("id")) == str(pick["id"]):
            cache["quality"][key] = dict(base)
            cache["dirty"] = True
        else:
            _remember_quality(cache, key, {"id": pick["id"]}, via="search")

    def superseded_ids(self, source_tracks, cache):
        """{source id: {CD id}} for tracks served by a cached reissue upgrade. No network."""
        out = {}
        for track in source_tracks:
            upgrade_id = self._upgrade_id(track, cache)
            if not upgrade_id:
                continue
            key = self._key(track)
            pick = self._isrc_pick(track, cache)
            found = pick["id"] if pick else cache.get("search", {}).get(key)
            if not found:
                record = (cache.get("quality") or {}).get(key)
                found = record.get("superseded_id") if isinstance(record, dict) else None
            if found and str(found) != upgrade_id:
                out[track.get("id")] = {str(found)}
        return out

    def native_isrc_map(self, cache):
        return {
            str(candidate["id"]): isrc
            for isrc, candidates in cache.get("isrc", {}).items()
            for candidate in candidates
            if candidate.get("id")
        }

    def expected_ids(self, source_tracks, links, cache):
        out = {}
        for track in source_tracks:
            if upgrade_id := self._upgrade_id(track, cache):
                # Archive links record the old CD id automatically; the upgrade
                # alone satisfies the track so the CD favorite is swapped out.
                out[track.get("id")] = {upgrade_id}
                continue
            ids = {str(c["id"]) for c in compatible_isrc_candidates(track, cache)}
            if links.get(track.get("id")):
                ids.add(str(links[track["id"]]))
            if ids:
                out[track.get("id")] = ids
        return out

    def validate_link(self, track, target_id, cache):
        """An archived CD link yields to a cached reissue upgrade."""
        if upgrade_id := self._upgrade_id(track, cache):
            return upgrade_id, "link"
        return target_id, "link"

    def _resolve_upgraded(self, track, cache, key, pick, method, results=None):
        """`(id, method)` after considering an upgrade of `pick`, or None to keep it."""
        if _is_hires(pick):
            self._void_upgrade(cache, key, pick)
            return None
        upgrade = self._upgrade(track, cache, pick, results)
        if upgrade is None:
            return None
        if upgrade.get("_cached"):
            return str(upgrade["id"]), method
        self._remember_reissue(cache, key, pick, upgrade, via="search" if method == "search" else None)
        return str(upgrade["id"]), method

    def resolve(self, track, cache):
        if manual := self.manual_resolution(track, cache):
            return manual
        key = self._key(track)
        pick = self._isrc_pick(track, cache)
        if pick is not None:
            if upgraded := self._resolve_upgraded(track, cache, key, pick, "isrc"):
                return upgraded
            _remember_quality(cache, key, pick, via="isrc")
            return str(pick["id"]), "isrc"
        if key in cache["search"]:
            cached = self._cached_id(key, cache)
            search_pick = self._search_pick(cache, key)
            if cached and search_pick is not None:
                upgraded = self._resolve_upgraded(track, cache, key, search_pick, "search")
                if upgraded:
                    return upgraded
                self._drop_reissue(cache, key, search_pick)
            return cached, "search"
        primary = (track.get("artists") or [""])[0]
        queries = [f"{track.get('name', '')} {primary}".strip()]
        roman = f"{romanized(track.get('name'))} {romanized(primary)}".strip()
        if roman and roman != normalize_text(queries[0]):
            queries.append(roman)
        best, results, ran = None, [], None
        for query in queries:
            results, ran = self._search(query), query
            best = best_candidate(track, results)
            if best:
                break
        chosen = next((row for row in results if best and row.get("id") == best), None)
        cache["search"][key] = best
        cache["dirty"] = True
        polite_sleep(0.2)
        if chosen is not None:
            reuse = results if ran == self._upgrade_query(track) else None
            if upgraded := self._resolve_upgraded(track, cache, key, chosen, "search", reuse):
                return upgraded
        _remember_quality(cache, key, chosen, via="search")
        return best, "search"

    def _track_unavailable(self, target_id):
        try:
            track = self._request("GET", "track/get", params={"track_id": str(target_id)})
        except QobuzRequestRejected as exc:
            if exc.status == 404:
                return True
            raise
        return (isinstance(track, dict)
                and self.track_id(track) == str(target_id)
                and not _available(track))

    def add(self, playlist, target_ids):
        """Add tracks one at a time and return the ids Qobuz accepted.

        A 400 skips a track only when a fresh catalog lookup reports it missing
        or explicitly unavailable. Playlist and unclassified request failures
        still raise, including when the batch contains only one track."""
        confirmed = []
        for target_id in target_ids:
            try:
                self._request(
                    "POST",
                    "playlist/addTracks",
                    params={
                        "playlist_id": playlist["id"],
                        "track_ids": str(target_id),
                        "no_duplicate": "true",
                    },
                )
            except QobuzRequestRejected as exc:
                if exc.status != 400 or not self._track_unavailable(target_id):
                    raise
                log_warn(f"Qobuz refused track {target_id}: {exc}", tag=self.tag)
            else:
                confirmed.append(str(target_id))
            polite_sleep(0.3)
        return confirmed

    def remove(self, playlist, track):
        entry_id = track.get("relationship_id")
        if entry_id is None:
            raise RuntimeError(f"Qobuz did not return the playlist_track_id for track {track.get('id')}")
        self._request(
            "POST",
            "playlist/deleteTracks",
            params={"playlist_id": playlist["id"], "playlist_track_ids": str(entry_id)},
        )
        polite_sleep(0.3)
