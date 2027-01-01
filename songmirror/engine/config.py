"""Constants, environment helpers, and CLI parsing."""

import argparse
import os
import random
import re
import time
from dataclasses import dataclass, field

AMP = "https://amp-api.music.apple.com/v1"
REQUEST_TIMEOUT = 30

DEFAULT_INTERVAL = "15m"
DEFAULT_MAX_REMOVALS = 0
DEFAULT_MAX_ADDS = 200
DEFAULT_CACHE_FILE = "apple_resolve_cache.json"
DEFAULT_SONG_CACHE_FILE = "song_cache.db"
DEFAULT_STOREFRONT = "us"
DEFAULT_SPOTIFY_REDIRECT_URI = "http://127.0.0.1:8888/callback"
DEFAULT_SYNC_MODE = "oneway"                          # oneway | group | nway | merge
DEFAULT_PROVIDERS = "spotify,tidal,qobuz,deezer,amazon,apple,ytmusic"  # participating providers
DEFAULT_SYNC_SOURCE = "spotify"                       # one-way source of truth (any connected provider)
DEFAULT_SPOTIFY_CACHE_FILE = "spotify_resolve_cache.json"

# OAuth grant requested BOTH at connect time (the connector) and by the engine's
# per-pass client. They MUST stay identical: spotipy overwrites the cached token's
# stored scope with the requesting client's scope on every refresh, so a client
# that asked for a narrower set would silently strip the modify scopes from the
# cache and make the next N-way (writable) pass demand a reconnect.
SPOTIFY_SCOPE = ("playlist-read-private playlist-read-collaborative "
                 "playlist-modify-private playlist-modify-public "
                 "user-library-read user-library-modify")

# Token cache location when SPOTIFY_TOKEN_CACHE is unset. The connector writes it at
# connect time and the engine reads it every pass — they MUST resolve the same path,
# or a reconnect updates a file the engine never reads and its auth stays stale.
DEFAULT_SPOTIFY_TOKEN_CACHE = "data/spotify_token_cache"

# Which complete Spotify adapter to use. `cookie` routes library reads, playlist
# reads/writes, and catalog search through the signed-in web client and needs no
# developer app. `oauth` preserves the registered-app integration for existing
# installations. The Accounts wizard selects `cookie` when it stores ``sp_dc``.
DEFAULT_SPOTIFY_WRITE_BACKEND = "oauth"


def data_file_path(key, filename, data_dir=None):
    """Keep explicit paths and resolve default filenames under the configured data directory."""
    configured = os.getenv(key)
    if configured:
        return configured
    directory = data_dir or os.getenv("SONGMIRROR_DATA_DIR") or ""
    return os.path.join(directory, filename)


def cache_file_path(key, filename):
    """Keep old default caches available when the application directory changes."""
    path = data_file_path(key, filename)
    if os.getenv(key) or path == filename or os.path.exists(path) or not os.path.isfile(filename):
        return path
    from .resolve_cache import copy_legacy_cache

    try:
        copy_legacy_cache(filename, path)
    except PermissionError:
        # An existing native installation can still use its previous location.
        return filename
    return path


def song_archive_path(data_dir=None):
    return data_file_path("SONG_CACHE_FILE", DEFAULT_SONG_CACHE_FILE, data_dir)


def spotify_write_backend():
    return (os.getenv("SPOTIFY_WRITE_BACKEND") or DEFAULT_SPOTIFY_WRITE_BACKEND).strip().lower()


def required_env(var_name):
    value = os.getenv(var_name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {var_name}")
    return value


def parse_interval(value):
    match = re.fullmatch(r"(\d+)\s*([smh]?)", str(value).strip().lower())
    if not match:
        raise ValueError(f"Invalid interval: {value!r} (use e.g. 900, 15m, 1h)")
    return int(match.group(1)) * {"s": 1, "m": 60, "h": 3600}[match.group(2) or "s"]


def polite_sleep(base):
    """Jittered pause between API calls — fixed-interval request trains are what
    rate limiters flag as robotic."""
    time.sleep(random.uniform(0.7 * base, 1.6 * base))


@dataclass
class Options:
    execute: bool
    loop: bool
    interval_s: int
    playlists: str
    max_removals: int
    max_adds: int
    download_dir: str
    storefront: str
    cache_file: str
    song_cache_file: str
    refresh_local: bool = False
    sync_mode: str = DEFAULT_SYNC_MODE
    providers: str = DEFAULT_PROVIDERS
    sync_source: str = DEFAULT_SYNC_SOURCE
    authorities: str = ""
    spotify_cache_file: str = DEFAULT_SPOTIFY_CACHE_FILE
    apply_large_removals: bool = False
    match_originals: bool = False
    release_days: int | None = None
    sync_playlists: bool = True
    liked_tracks: bool = False
    saved_albums: bool = False
    liked_routes: dict = field(default_factory=dict)
    # Web-created merge jobs resolve public URLs once and pass durable provider
    # playlist descriptors into the engine. These defaults keep CLI and every
    # stored pre-merge job byte-for-byte on the legacy execution paths.
    sources: list[dict] = field(default_factory=list)
    destination: dict | None = None
    removal_strategy: str = "append_only"
    sync_job_id: str = ""
    playlist_name_template: str = ""


def parse_args(argv=None):
    from .playlist_names import validate_playlist_name_template
    from .targets import provider_ids, target_class

    p = argparse.ArgumentParser(
        prog="songmirror",
        description="Mirror playlists across supported streaming services.",
    )
    p.add_argument("--execute", action="store_true", help="Apply changes to the targets (default: dry run).")
    p.add_argument("--loop", action="store_true", help="Run forever, sleeping --interval between passes.")
    p.add_argument("--interval", default=os.getenv("SYNC_INTERVAL", DEFAULT_INTERVAL),
                   help=f"Loop sleep, e.g. 900, 15m, 1h (default: {DEFAULT_INTERVAL}).")
    p.add_argument("--playlists", default=os.getenv("PLAYLISTS", ""),
                   help="Comma-separated playlist names to sync (default: every same-named pair).")
    p.add_argument("--playlist-name-template", default="", type=validate_playlist_name_template,
                   help="Destination name in one-way syncs, with {name} and {author} placeholders (default: source name).")
    p.add_argument("--max-removals", type=int, default=int(os.getenv("MAX_REMOVALS", DEFAULT_MAX_REMOVALS)),
                   help="Per-playlist removal cap per pass; more than this skips removals. 0 never propagates "
                        f"removals — a track gone from one service is kept everywhere else (default: {DEFAULT_MAX_REMOVALS}).")
    p.add_argument("--release-days", type=int,
                   help="Only add tracks released within the last N calendar days including today. "
                        "Skip unknown dates and retain existing tracks as they age.")
    p.add_argument("--max-adds", type=int, default=int(os.getenv("MAX_ADDS", DEFAULT_MAX_ADDS)),
                   help=f"Per-playlist additions cap per pass; the rest continue next pass (default: {DEFAULT_MAX_ADDS}).")
    p.add_argument("--apply-large-removals", action="store_true", default=os.getenv("APPLY_LARGE_REMOVALS") == "1",
                   help="Drain removals over --max-removals in batches across passes instead of holding "
                        "them back (default: held back for safety).")
    p.add_argument("--match-originals", action="store_true", default=os.getenv("MATCH_ORIGINALS") == "1",
                   help="When an exact version is missing on a target, fall back to the plain original "
                        "song by the same artist (default: off).")
    p.add_argument("--download-dir", default=os.getenv("DOWNLOAD_DIR", ""),
                   help="Also mirror the paired playlists to local audio files under this folder (requires --execute).")
    p.add_argument("--refresh-local", action="store_true",
                   help="Rebuild local M3U8s and separate covers, and update verified file times where supported. "
                        "Does not download audio or rewrite existing tags or embedded art.")
    p.add_argument("--storefront", default=os.getenv("APPLE_STOREFRONT") or DEFAULT_STOREFRONT,
                   help=f"Apple catalog storefront (default: {DEFAULT_STOREFRONT}).")
    p.add_argument("--cache-file",
                   help=f"ISRC/search resolution cache (default: {DEFAULT_CACHE_FILE}).")
    p.add_argument("--song-cache-file", default=song_archive_path(),
                   help=f"Ever-growing SQLite song archive (default: {DEFAULT_SONG_CACHE_FILE} "
                        "in SONGMIRROR_DATA_DIR or the working directory).")
    p.add_argument("--sync-mode", default=os.getenv("SYNC_MODE", DEFAULT_SYNC_MODE),
                   choices=("oneway", "group", "nway", "merge"),
                   help="oneway = one source; group = selected authorities feed mirrors; "
                        "nway = every provider is bidirectional; merge = web job with explicit playlists.")
    p.add_argument("--providers", default=os.getenv("PROVIDERS", DEFAULT_PROVIDERS),
                   help=f"Providers participating in sync, comma-separated (default: {DEFAULT_PROVIDERS}).")
    p.add_argument("--sync-source", default=os.getenv("SYNC_SOURCE", DEFAULT_SYNC_SOURCE),
                   choices=tuple(provider for provider in provider_ids()
                                 if target_class(provider).supports_playlist_library),
                   help=f"One-way source or group order authority (default: {DEFAULT_SYNC_SOURCE}).")
    p.add_argument("--authorities", default=os.getenv("SYNC_AUTHORITIES", ""),
                   help="Authoritative-group providers, comma-separated (group mode only).")
    p.add_argument("--spotify-cache-file",
                   help=f"Spotify resolution cache for N-way writes (default: {DEFAULT_SPOTIFY_CACHE_FILE}).")
    a = p.parse_args(argv)
    if a.playlist_name_template and a.sync_mode != "oneway":
        p.error("--playlist-name-template requires --sync-mode oneway")
    if a.cache_file is None:
        a.cache_file = cache_file_path("APPLE_CACHE_FILE", DEFAULT_CACHE_FILE)
    if a.spotify_cache_file is None:
        a.spotify_cache_file = cache_file_path("SPOTIFY_CACHE_FILE", DEFAULT_SPOTIFY_CACHE_FILE)

    if a.max_removals < 0:
        p.error("--max-removals must be >= 0")
    if a.release_days is not None and a.release_days < 1:
        p.error("--release-days must be >= 1")
    if a.max_adds < 1:
        p.error("--max-adds must be >= 1")
    if a.sync_mode == "group":
        providers = {part.strip() for part in a.providers.split(",") if part.strip()}
        authorities = {part.strip() for part in a.authorities.split(",") if part.strip()}
        if len(authorities) < 2:
            p.error("--sync-mode group needs at least two --authorities")
        if a.sync_source not in authorities:
            p.error("--sync-source must be one of --authorities in group mode")
        if not authorities <= providers:
            p.error("every --authorities entry must also appear in --providers")
    return Options(
        execute=a.execute, loop=a.loop, interval_s=parse_interval(a.interval), playlists=a.playlists,
        max_removals=a.max_removals, max_adds=a.max_adds, download_dir=a.download_dir,
        storefront=a.storefront, cache_file=a.cache_file, song_cache_file=a.song_cache_file,
        refresh_local=a.refresh_local, sync_mode=a.sync_mode, providers=a.providers,
        sync_source=a.sync_source, authorities=a.authorities,
        spotify_cache_file=a.spotify_cache_file,
        apply_large_removals=a.apply_large_removals,
        match_originals=a.match_originals, release_days=a.release_days,
        playlist_name_template=a.playlist_name_template,
    )
