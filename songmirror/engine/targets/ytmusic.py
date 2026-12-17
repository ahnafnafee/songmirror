"""YouTube Music target — hybrid: Data API v3 for reads/writes, ytmusicapi for search.

The playlist reads and writes (list/create/add/remove) go through the official
YouTube Data API v3 with a durable OAuth refresh token — ytmusicapi's internal
youtubei API rejects self-made OAuth clients (HTTP 400) and its browser cookies
die within a day, so neither survives an unattended write loop. Its writes
share YouTube's playlist/video namespace, so they show up in the YouTube Music
app.

Resolution (matching a track to a video id) instead uses ytmusicapi's PUBLIC,
unauthenticated search. Two reasons: it costs no Data API quota (the killer
constraint — a Data API search is 100 of only 10k units/day), and it returns
real catalog songs (`- Topic` art-tracks) with durations, so matches are both
free and higher quality than the Data API's video search.

Setup: create a Google "TVs and Limited Input devices" OAuth client, then
    uvx ytmusicapi oauth --file data/ytmusic_oauth.json \
        --client-id <ID> --client-secret <SECRET>
and set YTMUSIC_OAUTH_CLIENT_ID / YTMUSIC_OAUTH_CLIENT_SECRET.
"""

import json
import os
import random
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import requests

from ...ytmusic_auth import browser_session_alive, oauth_token_path
from ..config import cache_file_path, REQUEST_TIMEOUT, polite_sleep
from ..logs import log, log_note, log_warn
from ..matching import (
    featured_artists, normalize_text, recording_version_signature,
    recording_versions_compatible, romanized, score_candidate, track_key,
)
from .base import MirrorTarget, TargetAuthError, TargetCapabilityError, TargetTransientError
from .provider_utils import source_playlist_details

API = "https://www.googleapis.com/youtube/v3"

_TOPIC_RE = re.compile(r"\s*-\s*Topic$", re.IGNORECASE)
_CHANNEL_DECORATION_RE = re.compile(
    r"(?:\s*vevo|\s+official(?:\s+channel)?|\s+resmi)$",
    re.IGNORECASE,
)
_TITLE_SEPARATOR = r"(?:\s+-\s+|\s*[–—]\s*|\s+\|\s+|:\s+)"
_TITLE_PREFIX_RE = re.compile(
    rf"^(?P<prefix>.+?){_TITLE_SEPARATOR}(?P<title>.+)$"
)
_COLLABORATOR_RE = re.compile(r"\s+(?:x|×|&|feat\.?|ft\.?)\s+|\s*,\s*", re.IGNORECASE)
_PUBLISHER_RE = re.compile(r"\b(?:production|productions|records|recordings|muzik|muzikplay|fabrick)\b")
_HASHTAGS_RE = re.compile(r"(?:\s+#[^\W\d]\w*)+\s*$", re.UNICODE)
_TRAILING_BRACKET_RE = re.compile(
    r"\s*(?:\((?P<paren>[^()]*)\)|\[(?P<bracket>[^\[\]]*)\]|\{(?P<brace>[^{}]*)\})\s*$"
)
_TRAILING_SEPARATOR_RE = re.compile(
    rf"^(?P<title>.+){_TITLE_SEPARATOR}(?P<tag>.+)$"
)
_VIDEO_PRODUCTION_TAGS = {
    "audio",
    "audio video",
    "clip",
    "lyrics",
    "lyric video",
    "lyrics video",
    "m v",
    "music clip",
    "music video",
    "mv",
    "official audio",
    "official audio video",
    "official clip",
    "official lyrics",
    "official lyric video",
    "official lyrics video",
    "official m v",
    "official music clip",
    "official music video",
    "official music video clip",
    "official performance video",
    "official mv",
    "official video",
    "official video clip",
    "official visualiser",
    "official visualizer",
    "video",
    "video clip",
    "visualiser",
    "visualizer",
    "visualizer music video",
    "visualiser music video",
    "resmi muzik videosu",
    "resmi ai muzik videosu",
    "resmi video",
    "resmi video klip",
    "resmi klip",
    "sarki sozleri",
}
_VIDEO_QUALITY_TAGS = {
    "4k", "8k", "720p", "1080p", "1440p", "2160p", "hd", "hq", "uhd",
}
_PRODUCER_CREDIT_RE = re.compile(r"(?:prod\s+(?:by\s+)?|produced\s+by\s+).+")


ROTATE_URL = "https://accounts.youtube.com/RotateCookies"
ROTATE_COOKIE = "__Secure-1PSIDTS"


def rotate_browser_cookie(auth_file):
    """Keep a pasted browser session alive by refreshing its one perishable cookie.

    Of everything in a pasted `Cookie:` header, only `__Secure-1PSIDTS` goes
    stale: Google invalidates it server-side within days, while the signing
    cookies (SAPISID, __Secure-3PAPISID) stay valid for months. A signed-in
    browser is continuously reissued one from this endpoint, which is the only
    reason its session outlives a copied snapshot — so calling it on the same
    cadence is what lets an unattended paste survive.

    This is a keep-alive, not a repair: an already-expired session is refused,
    so it has to run well inside the stored cookie's lifetime. Best-effort —
    a refusal, a rate limit (rotation is throttled) or an offline host leaves
    the file untouched and the pass runs on the cookie already there.
    """
    try:
        with open(auth_file) as f:
            auth = json.load(f)
        pairs = [p.strip().split("=", 1) for p in auth.get("cookie", "").split(";") if "=" in p]
        jar = dict(pairs)
        if ROTATE_COOKIE not in jar:
            return False
        r = requests.post(
            ROTATE_URL, cookies=jar, data=json.dumps([0, "-0000000000000000000"]),
            headers={"Content-Type": "application/json", "User-Agent": auth.get("user-agent", ""),
                     "Origin": "https://www.youtube.com", "Referer": "https://www.youtube.com/"},
            timeout=REQUEST_TIMEOUT)
        issued = r.cookies.get_dict()  # response Set-Cookie only, never the jar we sent
        if r.status_code != 200 or issued.get(ROTATE_COOKIE, jar[ROTATE_COOKIE]) == jar[ROTATE_COOKIE]:
            return False
        auth["cookie"] = "; ".join(f"{k}={issued.get(k, v)}" for k, v in pairs)
        tmp = f"{auth_file}.tmp"
        with open(tmp, "w") as f:
            json.dump(auth, f)
        os.replace(tmp, auth_file)  # swap whole, so a torn write can't replace a working session
        return True
    except (OSError, ValueError, requests.RequestException):
        return False


def _preferred_browser_file(config):
    browser = config.get("YTMUSIC_BROWSER_AUTH")
    preferred = config.get("YTMUSIC_PREFER_BROWSER", "").lower() in ("1", "on", "true", "yes")
    if preferred and browser and os.path.isfile(browser):
        return browser
    return None


def catalog_configured(config):
    """Check the selected profile without rotating cookies or refreshing tokens."""
    if _preferred_browser_file(config):
        return True
    return bool(config.get("YTMUSIC_OAUTH_CLIENT_ID") and config.get("YTMUSIC_OAUTH_CLIENT_SECRET")
                and os.path.isfile(oauth_token_path(environ=config)))


def build():
    """A ready YT target, or None (logged) when YT isn't set up. Prefers the
    no-quota browser (youtubei) backend when YTMUSIC_PREFER_BROWSER is on and
    YTMUSIC_BROWSER_AUTH points at a ytmusicapi browser-auth file; otherwise the
    durable OAuth Data API (the default)."""
    browser = _preferred_browser_file(os.environ)
    if browser:
        try:
            if rotate_browser_cookie(browser):
                log_note("refreshed the YouTube Music session cookie", tag="yt")
            return YTMusicBrowserTarget(browser)
        except Exception as e:
            log_warn(f"YouTube Music no-quota (browser) mode failed ({e!r}); falling back to the Data API", tag="yt")
    auth = oauth_token_path()
    cid, secret = os.getenv("YTMUSIC_OAUTH_CLIENT_ID"), os.getenv("YTMUSIC_OAUTH_CLIENT_SECRET")
    if not os.path.exists(auth):
        log_note(f"YouTube Music skipped: no OAuth token '{auth}' (create with: "
                 "uvx ytmusicapi oauth --file data/ytmusic_oauth.json --client-id ... --client-secret ...)", tag="yt")
        return None
    if not (cid and secret):
        log_note("YouTube Music skipped: set YTMUSIC_OAUTH_CLIENT_ID and YTMUSIC_OAUTH_CLIENT_SECRET", tag="yt")
        return None
    try:
        from ytmusicapi.auth.oauth import OAuthCredentials
    except ImportError:
        log_note("YouTube Music skipped: ytmusicapi not installed", tag="yt")
        return None
    try:
        return YTMusicTarget(auth, OAuthCredentials(client_id=cid, client_secret=secret))
    except Exception as e:
        log_warn(f"YouTube Music unavailable (re-run the ytmusicapi oauth setup?): {e!r}", tag="yt")
        return None


def _parse_count(value):
    try:
        return int(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _artist_from_channel(channel):
    """Remove channel branding from source artist credits consistently.

    Both YT readers run every artist through this because the two shapes name the
    SAME artist, and YouTube serves them interchangeably for one unchanging
    video. Leaving them apart makes a track's identity flap between passes."""
    raw = unicodedata.normalize("NFC", str(channel or "")).strip()
    artist = _HASHTAGS_RE.sub("", raw)
    while artist:
        cleaned = _CHANNEL_DECORATION_RE.sub("", _TOPIC_RE.sub("", artist)).strip()
        if cleaned == artist:
            break
        artist = cleaned
    return artist or raw


def _channel_name_keys(channel):
    """Comparable channel spellings used only for a video-title prefix.

    YouTube appends branding such as ``VEVO`` and ``Official Channel`` to many
    owner names while the video's leading credit remains the plain artist.
    Accept progressively undecorated spellings when verifying a video credit.
    """
    variants = set()
    current = str(channel or "").strip()
    while current:
        key = romanized(current)
        if key:
            variants.add(key)
        undecorated = _CHANNEL_DECORATION_RE.sub("", current).strip()
        undecorated = re.sub(r"^Official(?=[A-ZÇĞİÖŞÜ])", "", undecorated)
        if undecorated == current:
            break
        current = undecorated
    return variants


def _is_video_production_tag(value):
    normalized = romanized(value)
    if _PRODUCER_CREDIT_RE.fullmatch(normalized):
        return True
    words = normalized.split()
    without_quality = [word for word in words if word not in _VIDEO_QUALITY_TAGS]
    without_year = [word for word in without_quality if not re.fullmatch(r"(?:19|20)\d{2}", word)]
    return bool(words) and (
        not without_quality or " ".join(without_year) in _VIDEO_PRODUCTION_TAGS
    )


def _credit_matches(credit, artist):
    """Accept a credited artist's channel spelling or longer display name."""
    key = romanized(credit)
    compact = key.replace(" ", "")
    return any(
        compact == channel.replace(" ", "")
        or (len(compact) >= 4 and channel.startswith(key + " "))
        for channel in _channel_name_keys(artist)
    )


def _clean_video_hashtags(title):
    """Drop promotion tags, but turn recording/guest tags into title qualifiers."""
    def replace(match):
        versions, features = [], []
        for hashtag in match[0].split():
            tag = hashtag.lstrip("#").replace("_", " ")
            tag = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", tag)
            tag = re.sub(r"([a-z])([A-Z])", r"\1 \2", tag)
            if recording_version_signature(tag)[0]:
                versions.append(tag)
            elif featured_artists(f" {tag}"):
                features.append(tag)
        qualifiers = ([" ".join(versions)] if versions else []) + features
        return "".join(f" ({qualifier})" for qualifier in qualifiers)

    return _HASHTAGS_RE.sub(replace, title)


def _strip_video_tags(title):
    """Remove production decoration, retaining recording and subtitle text."""
    raw = unicodedata.normalize("NFC", str(title or "")).strip()
    cleaned = _clean_video_hashtags(raw)
    while cleaned:
        bracket = _TRAILING_BRACKET_RE.search(cleaned)
        if bracket:
            tag = next(
                value
                for value in (
                    bracket.group("paren"),
                    bracket.group("bracket"),
                    bracket.group("brace"),
                )
                if value is not None
            )
            parts = re.split(r"\s*(?:[|·]|\s+-\s+)\s*", tag)
            remaining = [part for part in parts if not _is_video_production_tag(part)]
            if not remaining:
                candidate = cleaned[:bracket.start()].rstrip(" -–—|:")
                if candidate:
                    cleaned = candidate
                    continue
            elif len(remaining) != len(parts):
                # "Version 2.0 - Resmi Müzik Videosu" still identifies a
                # different recording after the production label is removed.
                start = next(i for i in range(bracket.start(), bracket.end()) if cleaned[i] in "([{")
                cleaned = cleaned[:start + 1] + " - ".join(remaining) + cleaned[-1]

        suffix = _TRAILING_SEPARATOR_RE.match(cleaned)
        if suffix and _is_video_production_tag(suffix.group("tag")):
            candidate = suffix.group("title").rstrip(" -–—|:")
            if candidate:
                cleaned = candidate
                continue
        break

    return cleaned or raw


def _video_title_keys(title):
    """Title hints may omit a version; only use that fact to locate the credit."""
    title = _strip_video_tags(title)
    keys = {romanized(title)} if title else set()
    while bracket := _TRAILING_BRACKET_RE.search(title):
        tag = bracket.group().strip()
        if not (recording_version_signature(tag)[0] or featured_artists(tag)):
            break
        title = title[:bracket.start()].strip()
        if title:
            keys.add(romanized(title))
    return keys


def _clean_video_metadata(title, artists, *, song_title=None):
    """Recover video credits using channel evidence or the same video's title.

    A clean Music title can establish which part of an upload title is the
    song, even when the uploader is a label or a renamed band. Without that
    evidence, a separator alone is insufficient to invent an artist.
    """
    raw = unicodedata.normalize("NFC", str(title or "")).strip()
    artists = [_artist_from_channel(artist) for artist in artists]
    cleaned = _clean_video_hashtags(raw)
    suffix = _TRAILING_SEPARATOR_RE.match(_strip_video_tags(cleaned))
    if suffix and _TITLE_PREFIX_RE.match(suffix.group("title")) and any(
        _credit_matches(suffix.group("tag"), artist)
        and _PUBLISHER_RE.search(romanized(artist)) for artist in artists
    ):
        cleaned = _strip_video_tags(suffix.group("title"))

    prefix_guests = []
    prefix = _TITLE_PREFIX_RE.match(cleaned)
    if prefix:
        credit, rest = prefix.group("prefix").strip(), prefix.group("title").strip()
        if any(_credit_matches(credit, artist) for artist in artists):
            credits = [credit]  # Whole band names precede collaborator splitting.
        else:
            credits = [part.strip() for part in _COLLABORATOR_RE.split(credit) if part.strip()]
        confirmed = any(_credit_matches(part, artist) for part in credits for artist in artists)
        publisher = any(_PUBLISHER_RE.search(romanized(artist)) for artist in artists)
        same_title = _video_title_keys(rest) & _video_title_keys(song_title)
        production = _TRAILING_BRACKET_RE.search(raw)
        collaboration = len(credits) > 1 and production is not None and any(
            value is not None and _is_video_production_tag(value) for value in production.groups()
        )
        uploader_credit = False
        if production:
            tag = next(value for value in production.groups() if value is not None)
            credited_producer = _PRODUCER_CREDIT_RE.fullmatch(romanized(tag))
            named_remix = "remix" in recording_version_signature(tag)[0]
            uploader_credit = (credited_producer or named_remix) and any(
                len(key.replace(" ", "")) >= 4
                and key.replace(" ", "") in romanized(tag).replace(" ", "")
                for artist in artists for key in _channel_name_keys(artist)
            )
        if confirmed or publisher or same_title or collaboration or uploader_credit:
            cleaned, artists = _strip_video_tags(rest), credits
            prefix_guests = [
                part.strip() for guest in featured_artists(credit)
                for part in _COLLABORATOR_RE.split(guest) if part.strip()
            ]
        elif any(_credit_matches(rest, artist) for artist in artists) and (
            _strip_video_tags(credit) != credit
            or (_video_title_keys(credit) & _video_title_keys(song_title))
        ):
            cleaned, artists = _strip_video_tags(credit), [rest]

    cleaned = _strip_video_tags(cleaned)
    # Uppercase unseparated credits also occur, e.g. ADANALI AYHAN Song Title.
    if cleaned == _strip_video_tags(raw):
        for boundary in re.finditer(r"\s+", cleaned):
            credit = cleaned[:boundary.start()]
            if credit.isupper() and any(
                romanized(credit).replace(" ", "")
                in {key.replace(" ", "") for key in _channel_name_keys(artist)}
                for artist in artists
            ):
                cleaned = cleaned[boundary.end():]
                artists = [credit]
                break
    if prefix_guests and not featured_artists(cleaned):
        cleaned += f" (feat. {', '.join(prefix_guests)})"
    return cleaned, artists


def _clean_data_api_video_title(title, channel):
    return _clean_video_metadata(title, [channel])[0]


def _normalized_data_api_playlist_item(item, music_metadata=None):
    video_id = item.get("contentDetails", {}).get("videoId")
    if not video_id:
        return None
    snippet = item.get("snippet", {})
    artist = _artist_from_channel(snippet.get("videoOwnerChannelTitle", ""))
    name, artists = _clean_video_metadata(snippet.get("title", ""), [artist] if artist else [""])
    thumbnails = snippet.get("thumbnails") or {}
    image = next((
        (thumbnails.get(size) or {}).get("url")
        for size in ("medium", "high", "default")
        if (thumbnails.get(size) or {}).get("url")
    ), "")
    track = {
        "id": video_id,
        "videoId": video_id,
        "playlistItemId": item.get("id"),
        "name": name,
        "artist": ", ".join(artists),
        "artists": artists,
        "album": None,
        "duration_ms": None,
        "added_at": snippet.get("publishedAt") or "",
        "image": image,
    }
    if (
        isinstance(music_metadata, dict)
        and music_metadata.get("videoId") == video_id
        and isinstance(music_metadata.get("title"), str)
        and isinstance(music_metadata.get("artists"), list)
        and all(
            isinstance(credit, dict) and isinstance(credit.get("name"), str)
            for credit in music_metadata["artists"]
        )
    ):
        music = _normalized_youtubei_playlist_track(music_metadata)
        if music and music["name"] and any(music["artists"]):
            raw_title = snippet.get("title", "")
            raw_name, raw_artists = _clean_video_metadata(
                raw_title, [artist, *music["artists"]], song_title=music["name"],
            )
            # Music's artist field may itself be the uploader. A credit from
            # the title outranks that channel. Keep a distinct catalog alias
            # when Music supplies evidence beyond the uploader, e.g. Can
            # Demir is cataloged as Candemirtheater rather than netd müzik.
            credited = raw_name != _strip_video_tags(raw_title)
            catalog_alias = artist and all(
                not _credit_matches(credit, artist) for credit in music["artists"]
            ) and not any(
                _credit_matches(credit, other) for credit in raw_artists for other in music["artists"]
            )
            resolved_artists = raw_artists if credited and not catalog_alias else music["artists"]
            # The same video can appear in Music with its studio title. Keep
            # explicit live/remix/version information from the original video.
            raw_markers, raw_details = recording_version_signature(raw_name)
            music_markers, music_details = recording_version_signature(music["name"])
            keep_raw = (raw_markers - music_markers or raw_details - music_details) or (
                featured_artists(raw_name) and not recording_versions_compatible(
                    raw_name, raw_artists, music["name"], music["artists"],
                )
            )
            track.update({
                "name": raw_name if keep_raw else music["name"],
                "artist": ", ".join(resolved_artists), "artists": resolved_artists,
                "album": music["album"], "duration_ms": music["duration_ms"],
            })
    return track


def _normalized_youtubei_playlist_track(track, video_metadata=None):
    video_id = track.get("videoId")
    if not video_id:
        return None
    artists = [
        artist
        for artist in (
            _artist_from_channel(value.get("name", ""))
            for value in (track.get("artists") or [])
        )
        if artist
    ]
    name, artists = _clean_video_metadata(track.get("title", ""), artists or [""])
    if video_metadata:
        enriched = _normalized_data_api_playlist_item({
            "contentDetails": {"videoId": video_id},
            "snippet": {
                "title": video_metadata["title"],
                "videoOwnerChannelTitle": video_metadata["author_name"],
            },
        }, track)
        name, artists = enriched["name"], enriched["artists"]
    album = track.get("album")
    duration_seconds = track.get("duration_seconds")
    thumbnails = track.get("thumbnails") or []
    image = next((
        thumb.get("url")
        for thumb in reversed(thumbnails)
        if isinstance(thumb, dict) and thumb.get("url")
    ), "")
    return {
        "id": video_id,
        "videoId": video_id,
        "setVideoId": track.get("setVideoId"),
        "name": name,
        "artist": ", ".join(artists),
        "artists": artists or [""],
        "album": album.get("name") if isinstance(album, dict) else None,
        "duration_ms": duration_seconds * 1000 if duration_seconds else None,
        "added_at": track.get("dateAdded") or "",
        "image": image,
    }


def _public_video_metadata(video_id):
    """Read the original title without forwarding a signed-in Music session."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", str(video_id or "")):
        return None
    try:
        response = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            timeout=min(REQUEST_TIMEOUT, 10),
        )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict) and all(isinstance(data.get(key), str) and data[key].strip()
                                          for key in ("title", "author_name")):
            return data
    except (requests.RequestException, ValueError):
        pass  # An unavailable public video does not invalidate a private read.
    return None


def _privacy(public):
    """Data API privacyStatus; the youtubei session takes it upper-cased."""
    return "public" if public else "private"


def _err_reason(response):
    try:
        errors = response.json().get("error", {}).get("errors", [])
        return errors[0].get("reason", "") if errors else ""
    except ValueError:
        return ""


def _with_backoff(fn, what):
    """Retry a ytmusicapi search past YouTube's bot-detection throttle (403/429).
    This path spends no Data API quota — the limit here is IP-based, not the
    daily unit budget — so backing off and retrying is worthwhile."""
    for attempt in range(4):
        try:
            return fn()
        except Exception as e:
            if not any(code in str(e) for code in ("403", "429")) or attempt == 3:
                raise
            wait = 15 * (2 ** attempt) + random.uniform(0, 8)
            log(f"  YT search throttled ({what}); backing off {int(wait)}s", tag="yt")
            time.sleep(wait)


class YTMusicTarget(MirrorTarget):
    name = "YouTube Music"
    tag = "yt"
    source = "ytmusic"
    replay_chronology = None
    stable_occurrence_ids = True
    transfer_batch_size = 1  # Confirm and check Pause/Stop between video writes.
    favorite_tracks_name = "Liked Music"

    @classmethod
    def resolve_cache_path(cls, opts=None):
        return cache_file_path("YTMUSIC_CACHE_FILE", "ytmusic_resolve_cache.json")

    def __init__(self, auth_file, creds):
        self._auth_file = auth_file
        self._creds = creds
        with open(auth_file) as f:
            self._tok = json.load(f)
        self.cache_file = self.resolve_cache_path()
        self._session = requests.Session()  # Data API (reads + writes)
        from ytmusicapi import YTMusic
        self._ytm = YTMusic()  # public, unauthenticated search for resolution (no Data API quota)

    # -- auth ------------------------------------------------------------------
    def _access(self):
        """A valid access token, refreshed and persisted when near expiry. The
        refresh token is durable — this is the whole point of the Data API."""
        if time.time() >= self._tok.get("expires_at", 0) - 60:
            fresh = self._creds.refresh_token(self._tok["refresh_token"])
            fresh = fresh if isinstance(fresh, dict) else fresh.as_dict()
            self._tok.update(fresh)
            self._tok["expires_at"] = int(time.time()) + int(fresh.get("expires_in", 3600))
            with open(self._auth_file, "w") as f:
                json.dump(self._tok, f)
        return self._tok["access_token"]

    # -- HTTP (Data API: reads + writes only; search never touches this) --------
    def _request(self, method, path, *, params=None, json_body=None, ok404=False):
        """One Data API call. GET/5xx retry with backoff; 429/409 back off and
        retry (write volume is low now that search is off the Data API); 401 ->
        re-auth; 403 quota -> fail closed for the pass."""
        attempts = 5
        for attempt in range(attempts):
            headers = {"Authorization": f"Bearer {self._access()}"}
            try:
                r = self._session.request(method, f"{API}/{path}", params=params,
                                          json=json_body, headers=headers, timeout=REQUEST_TIMEOUT)
            except requests.RequestException as exc:
                if method == "GET" and attempt < attempts - 1:
                    time.sleep(min(2 ** attempt, 20) + random.uniform(0, 2))
                    continue
                raise TargetTransientError(
                    f"YouTube Music transport failure for {method} {path}: {exc}"
                ) from exc
            if r.status_code == 401:
                raise TargetAuthError("YouTube rejected the OAuth token (401). Re-run the ytmusicapi oauth setup.")
            if r.status_code == 403:
                reason = _err_reason(r)
                if reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
                    raise TargetAuthError(
                        f"YouTube Data API quota exhausted ({reason}); YT paused until the daily reset (~midnight PT).")
                raise TargetAuthError(f"YouTube refused {method} {path} (403 {reason or 'forbidden'}).")
            if r.status_code == 404 and ok404:
                return None
            if r.status_code in (409, 429):
                if attempt < attempts - 1:
                    # 409 = transient write-conflict on rapid edits; 429 = brief rate
                    # blip. The write didn't apply, so a backed-off retry is safe.
                    wait = float(r.headers.get("Retry-After") or 0) + min(2 ** attempt, 15) + random.uniform(1, 4)
                    time.sleep(wait)
                    continue
                raise TargetTransientError(
                    f"YouTube Music kept returning HTTP {r.status_code} for {method} {path}"
                )
            if r.status_code >= 500:
                if method == "GET" and attempt < attempts - 1:
                    time.sleep(min(2 ** attempt, 20) + random.uniform(0, 2))
                    continue
                raise TargetTransientError(
                    f"YouTube Music kept returning HTTP {r.status_code} for {method} {path}"
                )
            r.raise_for_status()
            return r
        return None

    def _paged(self, path, params):
        params = dict(params)
        while True:
            data = self._request("GET", path, params=params).json()
            yield from data.get("items", [])
            token = data.get("nextPageToken")
            if not token:
                return
            params["pageToken"] = token

    # -- MirrorTarget ----------------------------------------------------------
    def list_playlists(self):
        return self._first_playlists_by_name(self.browse_playlists())

    def browse_playlists(self):
        out = []
        for pl in self._paged("playlists", {"part": "snippet,contentDetails,status", "mine": "true", "maxResults": 50}):
            title = (pl.get("snippet", {}).get("title") or "").strip()
            if title:
                out.append({"playlistId": pl["id"], "title": title,
                            "count": pl.get("contentDetails", {}).get("itemCount"),
                            "privacy": pl.get("status", {}).get("privacyStatus"),
                            "thumbnails": pl.get("snippet", {}).get("thumbnails")})  # cover art for browse
        return out

    def is_editable(self, playlist):
        return True  # mine=true only returns playlists we own

    def playlist_count(self, playlist):
        return _parse_count(playlist.get("count"))

    def playlist_id(self, playlist):
        return playlist.get("playlistId")

    def playlist_name(self, playlist):
        return playlist.get("title", "")

    @classmethod
    def creates_public_playlists(cls):
        return True

    @classmethod
    def editable_details(cls):
        return frozenset({"name", "description", "public"})

    def update_details(self, playlist, changes):
        playlist_id = self.playlist_id(playlist)
        body, parts = {"id": playlist_id}, []
        if "name" in changes or "description" in changes:
            rows = self._request(
                "GET", "playlists", params={"part": "snippet", "id": playlist_id},
            ).json().get("items") or []
            if not rows:
                raise RuntimeError("YouTube did not return that playlist")
            current = rows[0].get("snippet") or {}
            # An update deletes every mutable snippet property it leaves out.
            body["snippet"] = {
                "title": changes.get("name", current.get("title", "")),
                "description": changes.get("description", current.get("description", "")),
                **{key: current[key] for key in ("defaultLanguage", "tags") if key in current},
            }
            parts.append("snippet")
        if "public" in changes:
            body["status"] = {"privacyStatus": _privacy(changes["public"])}
            parts.append("status")
        self._request("PUT", "playlists", params={"part": ",".join(parts)}, json_body=body)

    def playlist_public(self, playlist):
        privacy = playlist.get("privacy")
        return None if privacy is None else privacy == "public"

    def create(self, sp_playlist):
        name, description = source_playlist_details(sp_playlist)
        body = {"snippet": {"title": name, "description": description},
                "status": {"privacyStatus": _privacy(self._create_public(sp_playlist))}}
        pid = self._request("POST", "playlists", params={"part": "snippet,status"}, json_body=body).json()["id"]
        polite_sleep(2.0)  # let the new playlist settle before writing to it
        return {"playlistId": pid, "title": name, "count": 0}

    def fetch_playlist(self, playlist_id):
        """A playlist by id, public ones included. `playlists?id=` reads any
        playlist the id addresses, unlike the `mine=true` listing."""
        try:
            data = self._request(
                "GET",
                "playlists",
                params={"part": "snippet,contentDetails", "id": str(playlist_id)},
            ).json()
        except Exception:
            return None
        rows = data.get("items") or []
        if not rows:
            return None
        row = rows[0]
        snippet = row.get("snippet") or {}
        return {
            "playlistId": row.get("id") or str(playlist_id),
            "title": snippet.get("title") or "",
            "description": snippet.get("description") or "",
            "count": (row.get("contentDetails") or {}).get("itemCount"),
            "thumbnails": snippet.get("thumbnails"),
        }

    @staticmethod
    def playlist_page_reference(playlist_id, expected_count=None):
        return {
            "playlistId": str(playlist_id),
            "title": "",
            "count": expected_count,
        }

    def playlist_tracks_page(self, playlist, cursor=None):
        params = {
            "part": "snippet,contentDetails",
            "playlistId": playlist["playlistId"],
            "maxResults": 20,
        }
        if cursor:
            params["pageToken"] = cursor
        data = self._request("GET", "playlistItems", params=params).json()
        items = data.get("items") or []
        next_cursor = data.get("nextPageToken") or None
        if next_cursor is not None and next_cursor == cursor:
            raise RuntimeError("YouTube Music returned a non-advancing playlist cursor")
        if next_cursor is not None and not items:
            raise RuntimeError(
                "YouTube Music playlist read incomplete: an empty page advertised more tracks"
            )
        return self._playlist_items(playlist["playlistId"], items), next_cursor

    def _playlist_items(self, playlist_id, items):
        """Use Music's credits for matching, retaining Data API occurrences.

        Public metadata is optional: private playlists and an unavailable Music
        endpoint still use the successful authenticated read. Match by video id,
        never position, since unavailable videos can shift the public listing.
        Progressive reads request only the prefix needed for the current page.
        """
        music = {}
        public = getattr(self, "_ytm", None)
        if public is not None and items:
            positions = [item.get("snippet", {}).get("position") for item in items]
            limit = max([len(items), *(position + 1 for position in positions if isinstance(position, int))])
            try:
                data = public.get_playlist(str(playlist_id), limit=limit)
                music = {
                    row["videoId"]: row for row in data.get("tracks") or []
                    if isinstance(row, dict) and row.get("videoId")
                }
            except Exception:
                pass  # The authenticated Data API remains authoritative.
        return [
            track for item in items
            if (track := _normalized_data_api_playlist_item(
                item, music.get(item.get("contentDetails", {}).get("videoId"))
            )) is not None
        ]

    def playlist_tracks_for_download(self, playlist):
        return self.playlist_tracks(playlist, require_complete=True), None

    def playlist_tracks(self, playlist, *, require_complete=False):
        items = list(self._paged("playlistItems", {
            "part": "snippet,contentDetails",
            "playlistId": playlist["playlistId"],
            "maxResults": 50,
        }))
        tracks = self._playlist_items(playlist["playlistId"], items)
        if require_complete and len(tracks) != len(items):
            raise TargetTransientError("YouTube Music returned playlist entries without a video ID")
        return tracks

    def _liked_playlist_id(self):
        data = self._request(
            "GET",
            "channels",
            params={"part": "contentDetails", "mine": "true", "maxResults": 1},
        ).json()
        channels = data.get("items") or []
        playlist_id = (
            (((channels[0].get("contentDetails") or {}).get("relatedPlaylists") or {}).get("likes"))
            if channels
            else None
        )
        if not playlist_id:
            raise RuntimeError("YouTube did not return the account's liked-videos collection")
        return str(playlist_id)

    def favorite_tracks(self):
        return self.playlist_tracks({
            "playlistId": self._liked_playlist_id(),
            "title": self.favorite_tracks_name,
        })

    def add_favorite_tracks(self, target_ids):
        for target_id in target_ids:
            self._request(
                "POST",
                "videos/rate",
                params={"id": str(target_id), "rating": "like"},
            )
            polite_sleep(1.0)

    def remove_favorite_track(self, track):
        target_id = self.track_id(track)
        if not target_id:
            return
        self._request(
            "POST",
            "videos/rate",
            params={"id": target_id, "rating": "none"},
        )
        polite_sleep(1.0)

    def track_id(self, track):
        return track.get("videoId")

    def resolve(self, track, cache):
        if manual := self.manual_resolution(track, cache):
            return manual
        primary = track["artists"][0] if track["artists"] else ""
        if not f"{track['name']} {primary}".strip():
            return None, None
        key = track_key(track["name"], " ".join(track["artists"]))
        if key in cache["search"]:
            return self._cached_id(key, cache), "search"
        best_id, method = self._search(track, primary)
        cache["search"][key] = best_id
        cache["dirty"] = True
        polite_sleep(0.4)
        return best_id, method

    @staticmethod
    def _normalize_search_result(cand):
        vid = cand.get("videoId")
        if not vid:
            return None
        artists = [a.get("name", "") for a in (cand.get("artists") or []) if a.get("name")]
        artist = ", ".join(artists) or cand.get("author") or ""
        ds = cand.get("duration_seconds")
        thumbnails = cand.get("thumbnails") or []
        image = ""
        if isinstance(thumbnails, list):
            for thumb in reversed(thumbnails):
                if isinstance(thumb, dict) and thumb.get("url"):
                    image = thumb["url"]
                    break
        album = cand.get("album") or {}
        album_name = album.get("name") if isinstance(album, dict) else album
        return {
            "id": str(vid),
            "videoId": str(vid),
            "name": cand.get("title", ""),
            "artist": artist,
            "artists": artists or ([artist] if artist else []),
            "album": album_name,
            "duration_ms": ds * 1000 if ds else None,
            "image": image or None,
            "external_url": f"https://music.youtube.com/watch?v={vid}",
        }

    @staticmethod
    def _promote_transport_error(exc, filt):
        """Promote ytmusicapi-wrapped transport failures so callers do not cache empty misses.

        ytmusicapi often surfaces bot-detection/throttle and connection failures as
        plain exceptions. Align with `_with_backoff`, which already treats 403/429 as
        transient: after retries are exhausted, raise TargetTransientError instead of
        letting resolve()/search soft-miss and cache None.
        """
        text = str(exc).lower()
        # ytmusicapi wraps non-200 responses in YTMusicServerError, whose
        # status is exposed in "Server returned HTTP NNN", not a Response.
        http_error = re.search(r"\bhttp\s+(\d{3})\b", text)
        status = int(http_error[1]) if http_error else None
        if isinstance(exc, requests.RequestException) or (
            status == 408 or status is not None and 500 <= status < 600
        ) or any(
            marker in text
            for marker in (
                "connection",
                "timeout",
                "temporarily unavailable",
                "503",
                "429",
                "403",
            )
        ):
            raise TargetTransientError(
                f"YouTube Music search transport failure ({filt}): {exc}"
            ) from exc

    def search_candidates(self, query, *, limit=5):
        return self._catalog_candidates(self._ytm, query, limit, retry=True)

    def search_import_catalog(self, query, *, limit, mode="auto"):
        query, mode = self.prepare_import_query(query, mode)
        return self._catalog_candidates(self._ytm, query, limit, retry=True, mode=mode)

    @classmethod
    def search_public_catalog(cls, query, *, limit, mode="auto"):
        """Interactive lookup uses a separate anonymous client and surfaces throttling immediately."""
        from ytmusicapi import YTMusic

        query, mode = cls.prepare_import_query(query, mode)
        return cls._catalog_candidates(YTMusic(), query, limit, retry=False, mode=mode)

    @classmethod
    def prepare_import_query(cls, query, mode):
        """Resolve an explicit link to a video ID without setting up a catalog client."""
        query = str(query or "").strip()
        if mode == "auto":
            looks_like_link = query.lower().startswith(("http://", "https://")) or re.fullmatch(
                r"(?:[\w-]+\.)+[\w-]+/\S+", query
            )
            mode = "link" if looks_like_link else "text"
        if mode == "link":
            if any(char.isspace() for char in query):
                raise ValueError("Paste a YouTube Music track link without spaces.")
            query = cls.normalize_manual_track_id(query)
        return query, mode

    @classmethod
    def _catalog_candidates(cls, client, query, limit, *, retry, mode="text"):
        query = str(query or "").strip()
        if not query:
            return []
        if mode == "link":
            return cls._lookup_video(client, query, retry=retry)
        out = []
        seen = set()
        for filt in ("songs", "videos"):
            try:
                def fetch():
                    return client.search(query, filter=filt, limit=max(limit, 1))

                results = _with_backoff(fetch, filt) if retry else fetch()
            except TargetAuthError:
                raise
            except TargetTransientError:
                raise
            except Exception as exc:
                cls._promote_transport_error(exc, filt)
                results = []
            for cand in results or []:
                normalized = cls._normalize_search_result(cand)
                if not normalized or normalized["id"] in seen:
                    continue
                seen.add(normalized["id"])
                out.append(normalized)
                if len(out) >= limit:
                    return out
            if out:
                return out
        return out

    @classmethod
    def _lookup_video(cls, client, video_id, *, retry):
        def fetch():
            return client.get_song(video_id)

        song = _with_backoff(fetch, "get_song") if retry else fetch()
        details = song.get("videoDetails") or {}
        if (song.get("playabilityStatus") or {}).get("status") != "OK":
            return []
        if details.get("videoId") != video_id or not details.get("title"):
            return []
        return [cls._normalize_search_result({
            "videoId": video_id,
            "title": details["title"],
            "author": _artist_from_channel(details.get("author")),
            "duration_seconds": _parse_count(details.get("lengthSeconds")),
            "thumbnails": (details.get("thumbnail") or {}).get("thumbnails"),
        })]

    def _search(self, track, primary):
        """Resolve via ytmusicapi's public search (no Data API quota). Prefer a
        `songs` (art-track) match so tracks land as native songs; fall back to
        `videos` only when no song scores acceptably."""
        queries = [f"{track['name']} {primary}".strip()]
        rom = f"{romanized(track['name'])} {romanized(primary)}".strip()
        if rom and rom != normalize_text(queries[0]):
            queries.append(rom)  # romanized retry for cross-script titles
        for query in queries:
            for filt in ("songs", "videos"):
                try:
                    results = _with_backoff(lambda q=query, f=filt: self._ytm.search(q, filter=f, limit=8),
                                            f"{filt}")
                except TargetAuthError:
                    raise
                except TargetTransientError:
                    raise
                except Exception as exc:
                    self._promote_transport_error(exc, filt)
                    results = []
                best_id, best_score = None, -1.0
                for cand in results or []:
                    vid = cand.get("videoId")
                    if not vid:
                        continue
                    cand_artist = ", ".join(a.get("name", "") for a in cand.get("artists") or []) or cand.get("author") or ""
                    ds = cand.get("duration_seconds")
                    score, ok = score_candidate(track["name"], track["artists"], track["duration_ms"],
                                                cand.get("title", ""), cand_artist, ds * 1000 if ds else None)
                    if ok and score > best_score:
                        best_id, best_score = vid, score
                if best_id:
                    return best_id, ("song" if filt == "songs" else "video")
        return None, None

    def add(self, playlist, target_ids):
        for video_id in target_ids:  # one at a time, in order — append order is date-added order
            self._request("POST", "playlistItems", params={"part": "snippet"}, json_body={
                "snippet": {"playlistId": playlist["playlistId"],
                            "resourceId": {"kind": "youtube#video", "videoId": video_id}}})
            polite_sleep(1.0)

    def remove(self, playlist, track):
        if not track.get("playlistItemId"):
            return  # removal needs the playlist-item id (from playlist_tracks)
        self._request("DELETE", "playlistItems", params={"id": track["playlistItemId"]})
        polite_sleep(1.0)


def _expired(fn, what):
    """Translate an expired browser session into the auth error it actually is.
    A logged-out youtubei response carries no `contents`, which ytmusicapi walks
    into a bare KeyError — unreadable, and easily mistaken for a broken playlist
    rather than dead cookies."""
    try:
        return fn()
    except KeyError:
        raise TargetAuthError(f"YouTube Music session expired while reading {what}; "
                              "re-export the browser cookies (Settings -> YouTube Music).")


_YOUTUBEI_COLLABORATIVE_CURSOR_PREFIX = "songmirror:ytmusic:collaborative:"


def _youtubei_playlist_page(api, playlist_id, cursor=None):
    """Read one native youtubei shelf page while retaining its continuation.

    ytmusicapi's public ``get_playlist`` intentionally follows every shelf
    continuation and discards the token. The inspector needs the lower-level
    page boundary, so use the same parser/navigation helpers as that method and
    return the opaque token to the browser. YouTube currently serves up to 100
    entries in a native page; unlike the Data API, that size is not configurable.
    """
    from ytmusicapi.continuations import get_continuation_token
    from ytmusicapi.navigation import (
        CONTENT,
        EDITABLE_PLAYLIST_DETAIL_HEADER,
        HEADER,
        RESPONSIVE_HEADER,
        SECTION,
        SECTION_LIST_ITEM,
        TAB_CONTENT,
        TWO_COLUMN_RENDERER,
        nav,
    )
    from ytmusicapi.parsers.playlists import parse_playlist_header_meta, parse_playlist_items

    native_cursor = cursor
    is_collaborative = False
    if cursor and cursor.startswith(_YOUTUBEI_COLLABORATIVE_CURSOR_PREFIX):
        native_cursor = cursor[len(_YOUTUBEI_COLLABORATIVE_CURSOR_PREFIX):]
        if not native_cursor:
            raise RuntimeError("YouTube Music returned an invalid playlist cursor")
        is_collaborative = True

    if native_cursor:
        response = api._send_request("browse", {"continuation": native_cursor})
        items = nav(
            response,
            [
                "onResponseReceivedActions",
                0,
                "appendContinuationItemsAction",
                "continuationItems",
            ],
            True,
        )
        if not items:
            raise RuntimeError(
                "YouTube Music playlist read incomplete: a continuation returned no items"
            )
    else:
        browse_id = str(playlist_id)
        if not browse_id.startswith("VL"):
            browse_id = f"VL{browse_id}"
        response = api._send_request("browse", {"browseId": browse_id}, "")
        header_data = nav(
            response,
            [*TWO_COLUMN_RENDERER, *TAB_CONTENT, *SECTION_LIST_ITEM],
            True,
        )
        is_audio_playlist = str(playlist_id).startswith(("OLA", "VLOLA"))
        if header_data:
            if EDITABLE_PLAYLIST_DETAIL_HEADER[0] in header_data:
                header = nav(
                    header_data,
                    [*EDITABLE_PLAYLIST_DETAIL_HEADER, *HEADER, *RESPONSIVE_HEADER],
                )
            else:
                header = nav(header_data, RESPONSIVE_HEADER)
            is_collaborative = "collaborators" in parse_playlist_header_meta(header)
        elif not is_audio_playlist:
            # Logged-out responses are translated by _expired after their
            # missing shelf raises below. OLA/audio playlists legitimately
            # omit the normal playlist header, matching ytmusicapi's reader.
            is_collaborative = False
        section = nav(
            response,
            [*TWO_COLUMN_RENDERER, "secondaryContents", *SECTION],
        )
        shelf = nav(
            section,
            [*CONTENT, "musicPlaylistShelfRenderer"],
        )
        items = shelf.get("contents") or []

    next_native_cursor = get_continuation_token(items) if items else None
    if next_native_cursor is not None and next_native_cursor == native_cursor:
        raise RuntimeError("YouTube Music returned a non-advancing playlist cursor")
    next_cursor = (
        f"{_YOUTUBEI_COLLABORATIVE_CURSOR_PREFIX}{next_native_cursor}"
        if is_collaborative and next_native_cursor is not None
        else next_native_cursor
    )
    return parse_playlist_items(items, is_collaborative=is_collaborative), next_cursor


class YTMusicBrowserTarget(YTMusicTarget):
    """No-quota YT reads/writes via ytmusicapi's authenticated youtubei API, so a
    large backfill isn't capped at the Data API's ~200 adds/day. Trade-off: the
    browser cookies are a session snapshot Google rotates, so they need
    re-exporting periodically (the OAuth refresh token is durable by comparison).
    Inherits resolve/search (still the free public ytmusicapi) and the dict-shape
    accessors — only the reads/writes swap to the youtubei path."""

    def __init__(self, browser_auth_file):
        self.cache_file = self.resolve_cache_path()
        from ytmusicapi import YTMusic
        self._ytm = YTMusic()                   # public search (used by inherited resolve/_search)
        self._api = YTMusic(browser_auth_file)  # authenticated reads + writes, no Data API quota
        from ..youtube_browser import YouTubeBrowser
        self._youtube = YouTubeBrowser(self._api)

    def _session_alive(self, *, playlists=None):
        """Whether the cookies still authenticate. Needed because the logged-out
        stub reaches ytmusicapi's library parser as an empty list, indistinguishable
        from an account that genuinely owns no playlists."""
        try:
            return browser_session_alive(self._api, playlists=playlists)
        except Exception:
            return False

    def _music_playlists(self):
        out = []
        for pl in _expired(lambda: self._api.get_library_playlists(limit=None), "the library"):
            title = (pl.get("title") or "").strip()
            if title:
                out.append({"playlistId": pl.get("playlistId"), "title": title, "count": pl.get("count"),
                            "thumbnails": pl.get("thumbnails")})
        # An empty read must fail the pass, not report "no playlists" — the caller
        # creates whatever it can't find, so a degraded read would duplicate every
        # playlist. Only a live session is allowed to answer "genuinely empty".
        if not out and not self._session_alive(playlists=[]):
            raise TargetAuthError("YouTube Music returned an empty library on a logged-out session; "
                                  "re-export the browser cookies (Settings -> YouTube Music).")
        return out

    def list_playlists(self):
        ownership = {row["playlistId"]: row.get("_owned") is True
                     for row in self._youtube.playlists()} if hasattr(self, "_youtube") else {}
        out = {}
        for playlist in self._music_playlists():
            playlist = {**playlist, "_owned": ownership.get(playlist["playlistId"], False)}
            key = playlist["title"].casefold()
            if key not in out or self.is_editable(playlist) and not self.is_editable(out[key]):
                out[key] = playlist
        return out

    def is_editable(self, playlist):
        return playlist.get("_owned") is True

    def _require_editable(self, playlist):
        if not self.is_editable(playlist):
            raise TargetCapabilityError("Only a verified owned YouTube playlist can be changed.")

    def update_details(self, playlist, changes):
        self._require_editable(playlist)
        description = changes.get("description")
        result = self._api.edit_playlist(
            self.playlist_id(playlist),
            title=changes.get("name"),
            # edit_playlist skips a falsy description, so one space stands in
            # for clearing it; YouTube Music shows it as empty.
            description=" " if description == "" else description,
            privacyStatus=_privacy(changes["public"]).upper() if "public" in changes else None,
        )
        if result != "STATUS_SUCCEEDED":
            raise TargetAuthError(f"YouTube Music refused to update the playlist ({result!r}).")

    def browse_playlists(self):
        music = self._music_playlists()
        if not hasattr(self, "_youtube"):
            return music
        # Keep Music's order and metadata, supplementing it with video-only
        # playlists and ownership from the signed-in YouTube library.
        videos = {playlist["playlistId"]: playlist for playlist in self._youtube.playlists()}
        result = []
        for playlist in music:
            video = videos.pop(playlist["playlistId"], {})
            result.append({**playlist, **video, "_library_kind": "music"})
        return result + [{**playlist, "_library_kind": "video"} for playlist in videos.values()]

    def playlist_tracks_for_transfer(self, playlist):
        if not hasattr(self, "_youtube"):
            return self.playlist_tracks(playlist)
        return self._youtube.tracks(playlist["playlistId"])

    def playlist_tracks_for_import(self, playlist, limit):
        if hasattr(self, "_youtube"):
            return self._youtube.tracks(playlist["playlistId"], limit=limit)
        return super().playlist_tracks_for_import(playlist, limit)

    def create(self, sp_playlist):
        name, description = source_playlist_details(sp_playlist)
        privacy = _privacy(self._create_public(sp_playlist)).upper()
        pid = self._api.create_playlist(name, description, privacy_status=privacy)
        # An authenticated Google account can still need YouTube channel setup.
        # This response is an action for the user, not an expired session.
        actions = pid.get("actions") if isinstance(pid, dict) else None
        if isinstance(actions, list) and any(
            isinstance(action, dict) and "channelCreationFormEndpoint" in action
            for action in actions
        ):
            raise TargetCapabilityError(
                "YouTube requires a channel before this destination account can create the playlist. "
                "Open YouTube with the destination account, select Create a channel, complete setup, "
                "then return to SongMirror and retry the copy. If you already have a channel, "
                "reconnect that account in Accounts using the correct YouTube channel."
            )
        if not isinstance(pid, str) or not pid.strip():
            # Failure payloads can contain channel tokens and tracking data.
            raise TargetAuthError(
                "YouTube Music did not confirm playlist creation. Check that you can create a "
                "playlist in YouTube Music with the destination account, then retry. If needed, "
                "reconnect that account in Accounts."
            )
        polite_sleep(2.0)
        return {"playlistId": pid, "title": name, "count": 0, "_owned": True}

    def fetch_playlist(self, playlist_id):
        """A playlist by id, public ones included. youtubei's get_playlist is not
        limited to the signed-in library."""
        try:
            data = self._api.get_playlist(str(playlist_id), limit=1) or {}
        except Exception:
            return None
        if not data.get("title"):
            return None
        return {
            "playlistId": data.get("id") or str(playlist_id),
            "title": data.get("title") or "",
            "description": data.get("description") or "",
            "count": data.get("trackCount"),
            "thumbnails": data.get("thumbnails"),
        }

    def _read_music_playlist(self, playlist):
        return _expired(lambda: self._api.get_playlist(playlist["playlistId"], limit=None),
                        f"playlist '{playlist.get('title', '')}'") or {}

    def playlist_tracks(self, playlist):
        return self._music_tracks(self._read_music_playlist(playlist).get("tracks") or [])

    def playlist_tracks_for_download(self, playlist):
        data = self._read_music_playlist(playlist)
        rows = data.get("tracks")
        tracks = self._music_tracks(rows or [])
        count = _parse_count(data.get("trackCount"))
        if rows is None or len(tracks) != len(rows) or (count is not None and len(tracks) < count):
            raise TargetTransientError("YouTube Music returned an incomplete playlist")
        return tracks, count

    def _music_tracks(self, rows):
        """Recover original video credits while retaining Music occurrences.

        Art tracks already carry catalog metadata. Music videos need their
        original title because the playlist can name an uploader and omit a
        live/remix qualifier. Bound public reads and reuse them across pages.
        """
        metadata = getattr(self, "_video_metadata", {})
        video_ids = list(dict.fromkeys(
            row["videoId"] for row in rows
            if row.get("videoId") and row["videoId"] not in metadata
            and (row.get("videoType") in {"MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_UGC"}
                 or (row.get("videoType") != "MUSIC_VIDEO_TYPE_ATV" and any(
                     _PUBLISHER_RE.search(romanized(artist.get("name")))
                     for artist in row.get("artists") or []
                 )))
        ))
        if video_ids:
            with ThreadPoolExecutor(max_workers=4) as pool:
                metadata.update(zip(video_ids, pool.map(_public_video_metadata, video_ids)))
            self._video_metadata = metadata
        return [
            track
            for raw in rows
            if (track := _normalized_youtubei_playlist_track(raw, metadata.get(raw.get("videoId")))) is not None
        ]

    def favorite_tracks(self):
        data = _expired(
            lambda: self._api.get_liked_songs(limit=None),
            self.favorite_tracks_name,
        ) or {}
        return self._music_tracks(data.get("tracks") or [])

    def add_favorite_tracks(self, target_ids):
        for target_id in target_ids:
            self._api.rate_song(str(target_id), "LIKE")
            polite_sleep(1.0)

    def remove_favorite_track(self, track):
        target_id = self.track_id(track)
        if target_id:
            self._api.rate_song(target_id, "INDIFFERENT")
            polite_sleep(1.0)

    def playlist_tracks_page(self, playlist, cursor=None):
        rows, next_cursor = _expired(
            lambda: _youtubei_playlist_page(
                self._api,
                playlist["playlistId"],
                cursor=cursor,
            ),
            f"playlist '{playlist.get('title', '')}'",
        )
        return self._music_tracks(rows), next_cursor

    def add(self, playlist, target_ids):
        # YouTube may stamp a whole batch alike and reorder it. Singleton writes
        # make its append chronology match every other provider's contract.
        self._require_editable(playlist)
        for target_id in target_ids:
            result = self._api.add_playlist_items(
                playlist["playlistId"], [target_id], duplicates=True)
            if not isinstance(result, dict) or result.get("status") != "STATUS_SUCCEEDED":
                raise TargetTransientError(
                    "YouTube did not confirm adding a video. Check the destination playlist, "
                    "then retry the copy into that existing playlist to add only missing videos."
                )
            polite_sleep(1.0)

    def remove(self, playlist, track):
        self._require_editable(playlist)
        if not track.get("setVideoId"):
            return  # youtubei removal needs setVideoId (from playlist_tracks)
        self._api.remove_playlist_items(
            playlist["playlistId"], [{"videoId": track["videoId"], "setVideoId": track["setVideoId"]}])
        polite_sleep(1.0)
