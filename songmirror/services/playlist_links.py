"""How a provider is named and addressed on the public web.

`parse_playlist_link` turns a pasted playlist link into (provider, playlist id)
so a transfer can read a playlist the account does not own. `external_url` and
`track_url` build the reverse, so a browse row or a resolve-mapping links back
out to the provider. `provider_label` is the display name those messages use.

All three live here so the URL shapes and service names have one home rather
than being restated per service module and again in the frontend.
"""

import re
from urllib.parse import parse_qs, quote, unquote, urlsplit

import requests

from ..engine.config import REQUEST_TIMEOUT
from ..deezer_links import share_location, share_url
from ..engine.targets.deezer import SHARE_LINK_HOSTS as _DEEZER_SHARE_HOSTS
from ..engine.targets.public_playlists import PUBLIC_PLAYLIST_TARGETS

# Shown when a paste does not resolve to a playlist on any known service.
PLAYLIST_LINK_HINT = (
    "That does not look like a playlist link. Paste a playlist URL from Spotify, "
    "Apple Music, YouTube Music, TIDAL, Deezer, Qobuz, Amazon Music, Anghami, QQ Music, "
    "Audiomack, Gaana, JioSaavn, LINE MUSIC, NetEase Cloud Music, Pandora, or Naver Vibe."
)


class PlaylistLinkError(ValueError):
    """A paste that names a service but cannot be turned into a playlist id."""


# host suffix -> provider id. Matched against the URL's hostname, longest first,
# so a more specific host wins over a bare domain.
_HOSTS = {
    "open.spotify.com": "spotify",
    "play.spotify.com": "spotify",
    "spotify.com": "spotify",
    "music.apple.com": "apple",
    "music.youtube.com": "ytmusic",
    "youtube.com": "ytmusic",
    "youtu.be": "ytmusic",
    "tidal.com": "tidal",
    "listen.tidal.com": "tidal",
    "deezer.com": "deezer",
    "link.deezer.com": "deezer",
    "qobuz.com": "qobuz",
    "open.qobuz.com": "qobuz",
    "play.qobuz.com": "qobuz",
    "music.amazon.com": "amazon",
    "play.anghami.com": "anghami",
    "i2.y.qq.com": "qqmusic",
    "y.qq.com": "qqmusic",
    "audiomack.com": "audiomack",
    "gaana.com": "gaana",
    "jiosaavn.com": "jiosaavn",
    "saavn.com": "jiosaavn",
    "music.line.me": "linemusic",
    "music.163.com": "netease",
    "pandora.com": "pandora",
    "vibe.naver.com": "vibe",
}

# Amazon runs one host per marketplace (music.amazon.co.uk, .de, .co.jp, ...),
# so it is matched by prefix instead of being enumerated.
_AMAZON_HOST_PREFIX = "music.amazon."

_SPOTIFY_PATH_RE = re.compile(r"/playlist/([A-Za-z0-9]+)")
_SPOTIFY_URI_RE = re.compile(r"^spotify:playlist:([A-Za-z0-9]+)$", re.IGNORECASE)
_APPLE_PATH_RE = re.compile(r"/playlist/(?:[^/]+/)?(pl\.[A-Za-z0-9._-]+)")
_TIDAL_PATH_RE = re.compile(r"/playlist/([0-9a-fA-F-]{16,})")
_DEEZER_PATH_RE = re.compile(r"/playlist/(\d+)")
_QOBUZ_PATH_RE = re.compile(r"/playlist/(?:[^/]*?-)?(\d+)")
_AMAZON_PATH_RE = re.compile(r"/(?:user-playlists|playlists)/([A-Za-z0-9._-]+)")
_ANGHAMI_PATH_RE = re.compile(r"^/playlist/([A-Za-z0-9_-]+)/?$")
_QQMUSIC_PATH_RE = re.compile(r"^/(?:a/playlist|n/ryqq(?:_v2)?/playlist)/(\d+)/?$")
_PUBLIC_PLAYLIST_PREFIXES = {
    "audiomack": "", "gaana": "playlist/", "jiosaavn": "", "linemusic": "webapp/playlist/",
    "netease": "", "pandora": "playlist/", "vibe": "playlist/",
}
_PUBLIC_PLAYLIST_HOSTS = {
    "audiomack": "audiomack.com", "gaana": "gaana.com", "jiosaavn": "www.jiosaavn.com",
    "linemusic": "music.line.me", "netease": "music.163.com", "pandora": "www.pandora.com", "vibe": "vibe.naver.com",
}


def _host(parts):
    return (parts.hostname or "").lower().removeprefix("www.")


def _provider_for(host):
    if host.startswith(_AMAZON_HOST_PREFIX):
        return "amazon"
    if host in _HOSTS:
        return _HOSTS[host]
    # A regional or app subdomain (listen.tidal.com, embed.music.apple.com) still
    # ends in the service's registrable domain.
    for known, provider in sorted(_HOSTS.items(), key=lambda kv: -len(kv[0])):
        if host.endswith("." + known):
            return provider
    return None


def _ytmusic_id(parts):
    """YouTube exposes a playlist as ?list=<id>, and its browse route as VL<id>."""
    listed = parse_qs(parts.query).get("list") or []
    if listed and listed[0]:
        return listed[0]
    match = re.search(r"/browse/VL([A-Za-z0-9_-]+)", parts.path)
    return match.group(1) if match else None


def _resolve_share_link(url, resolve_redirect):
    """Follow a Deezer share link one hop to the real playlist URL."""
    location = resolve_redirect(url)
    if not location:
        raise PlaylistLinkError(
            "Could not resolve that Deezer share link. Open it once and paste the "
            "full playlist URL instead."
        )
    return location


def _head_location(url):
    try:
        return share_location(url, timeout=REQUEST_TIMEOUT)
    except (requests.RequestException, ValueError):
        return None


def parse_playlist_link(text, *, resolve_redirect=_head_location, _visited=()):
    """(provider_id, playlist_id) for a pasted playlist link, or None.

    None means "not a playlist link on any service we know". A link that names a
    known service but points at something else (an album, a track, a profile)
    raises PlaylistLinkError, because that distinction is worth telling the user.
    """
    raw = unquote(str(text or "").strip())
    if not raw:
        return None

    uri = _SPOTIFY_URI_RE.match(raw)
    if uri:
        return "spotify", uri.group(1)

    try:
        parts = urlsplit(raw if "//" in raw else f"https://{raw}")
    except ValueError:
        return None
    provider = _provider_for(_host(parts))
    if provider is None:
        return None

    if provider == "deezer" and _host(parts) in _DEEZER_SHARE_HOSTS:
        try:
            raw = share_url(raw)
        except ValueError as exc:
            raise PlaylistLinkError("Invalid Deezer share URL.") from exc
        if raw in _visited or len(_visited) >= 3:
            raise PlaylistLinkError("Deezer share link has too many redirects.")
        location = _resolve_share_link(raw, resolve_redirect)
        try:
            if _provider_for(_host(urlsplit(location))) != "deezer":
                raise ValueError
        except ValueError as exc:
            raise PlaylistLinkError("Deezer share link did not name a Deezer playlist.") from exc
        return parse_playlist_link(
            location,
            resolve_redirect=resolve_redirect,
            _visited=(*_visited, raw),
        )

    playlist_id = _playlist_id(provider, parts)
    if not playlist_id:
        raise PlaylistLinkError(
            f"That {_LABELS[provider]} link is not a playlist. Open the playlist "
            "itself and copy its link."
        )
    return provider, playlist_id


def _playlist_id(provider, parts):
    if provider == "ytmusic":
        return _ytmusic_id(parts)
    if provider in PUBLIC_PLAYLIST_TARGETS:
        if parts.scheme not in {"https", "http"} or parts.username is not None or parts.password is not None:
            return None
        if provider == "netease":
            if parts.path == "/" and parts.fragment.startswith("/playlist?"):
                parts = urlsplit(parts.fragment)
            ids = parse_qs(parts.query).get("id", []) if parts.path == "/playlist" else []
            return ids[0] if len(ids) == 1 and PUBLIC_PLAYLIST_TARGETS[provider].id_pattern.fullmatch(ids[0]) else None
        prefix = "/" + _PUBLIC_PLAYLIST_PREFIXES[provider]
        key = parts.path.removesuffix("/").removeprefix(prefix)
        if not parts.path.startswith(prefix) or any(segment in {".", ".."} for segment in key.split("/")):
            return None
        return key if PUBLIC_PLAYLIST_TARGETS[provider].id_pattern.fullmatch(key) else None
    pattern = {
        "spotify": _SPOTIFY_PATH_RE,
        "apple": _APPLE_PATH_RE,
        "tidal": _TIDAL_PATH_RE,
        "deezer": _DEEZER_PATH_RE,
        "qobuz": _QOBUZ_PATH_RE,
        "amazon": _AMAZON_PATH_RE,
        "anghami": _ANGHAMI_PATH_RE,
        "qqmusic": _QQMUSIC_PATH_RE,
    }[provider]
    match = pattern.search(parts.path)
    return match.group(1) if match else None


_LABELS = {
    "spotify": "Spotify",
    "apple": "Apple Music",
    "ytmusic": "YouTube Music",
    "tidal": "TIDAL",
    "deezer": "Deezer",
    "qobuz": "Qobuz",
    "amazon": "Amazon Music",
    "jellyfin": "Jellyfin",
    "listenbrainz": "ListenBrainz",
    "subsonic": "Navidrome / Subsonic",
    "lastfm": "Last.fm",
    "soundcloud": "SoundCloud",
    "beatport": "Beatport", "emby": "Emby", "plex": "Plex", "mopidy": "Mopidy", "lyrion": "Lyrion Music Server",
    "anghami": "Anghami", "qqmusic": "QQ Music",
    **{source: cls.name for source, cls in PUBLIC_PLAYLIST_TARGETS.items()},
}


def provider_label(provider_id):
    return _LABELS.get(provider_id, provider_id)


def external_url(provider_id, kind, item_id):
    """Stable first-party web URL for a provider playlist or track."""
    if provider_id in PUBLIC_PLAYLIST_TARGETS:
        raw_id = str(item_id)
        if kind != "playlist" or not PUBLIC_PLAYLIST_TARGETS[provider_id].id_pattern.fullmatch(raw_id):
            return ""
        if provider_id == "netease":
            return f"https://music.163.com/#/playlist?id={raw_id}"
        return (f"https://{_PUBLIC_PLAYLIST_HOSTS[provider_id]}/"
                f"{_PUBLIC_PLAYLIST_PREFIXES[provider_id]}{quote(raw_id, safe='/,=:')}")
    item_id = quote(str(item_id), safe="")
    routes = {
        "spotify": f"https://open.spotify.com/{kind}/{item_id}",
        "tidal": f"https://listen.tidal.com/{kind}/{item_id}",
        "qobuz": f"https://open.qobuz.com/{kind}/{item_id}",
        "deezer": f"https://www.deezer.com/{kind}/{item_id}",
        "amazon": f"https://music.amazon.com/{kind}s/{item_id}",
        "beatport": f"https://www.beatport.com/library/playlists/{item_id}" if kind == "playlist" else "",
        "anghami": f"https://play.anghami.com/{'song' if kind == 'track' else 'playlist'}/{item_id}",
        "qqmusic": f"https://i2.y.qq.com/a/{'song' if kind == 'track' else 'playlist'}/{item_id}",
        "apple": (
            f"https://music.apple.com/library/playlist/{item_id}"
            if kind == "playlist"
            else f"https://music.apple.com/song/{item_id}"
        ),
        "ytmusic": (
            f"https://music.youtube.com/playlist?list={item_id}"
            if kind == "playlist"
            else f"https://music.youtube.com/watch?v={item_id}"
        ),
    }
    return routes.get(provider_id, "")


def track_url(provider_id, track_id):
    """Web link for a resolved catalog id, or "" when there is nothing to link to
    (an unmatched cache entry, or a service with no track pages)."""
    if provider_id == "lastfm" and track_id:
        artist, sep, title = str(track_id).partition("\u241f")
        if sep and artist and title:
            return f"https://www.last.fm/music/{quote(artist, safe='')}/_/{quote(title, safe='')}"
        return ""
    return external_url(provider_id, "track", track_id) if track_id else ""
