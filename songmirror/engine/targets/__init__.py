"""Mirror targets: the accounts a playlist is mirrored across.

Adding a provider (Deezer, Tidal, …) is deliberately local:
  1. Write `targets/<svc>.py` with a `MirrorTarget` subclass implementing the
     ~8 methods (see base.py). Carry ISRC in `playlist_tracks` if the API has
     it — that's what makes cross-provider matching reliable and free.
  2. Add one line to `_REGISTRY` below: `source -> builder(opts, sp) -> target|None`.
Everything else — one-way mirroring, N-way reconcile, canonical identity,
caching, safety rails — is provider-agnostic and needs no change.
"""

import os

from .amazon_music import AmazonMusicTarget
from .anghami import AnghamiTarget
from .anghami_web import AnghamiBrowserClient, AnghamiSessionClient, AnghamiWebTarget
from .apple import AppleMusicTarget
from .base import (
    MirrorTarget,
    TargetAuthError,
    TargetCapabilityError,
    TargetDirectoryIncompleteError,
    TargetTransientError,
    mirror_pair,
    reconcile,
)
from .beatport import BeatportTarget
from .deezer import DeezerTarget
from .emby import EmbyTarget
from .jellyfin import JellyfinTarget
from .lastfm import LastfmTarget
from .listenbrainz import ListenBrainzTarget
from .lyrion import LyrionTarget
from .mopidy import MopidyTarget
from .plex import PlexTarget
from .public_playlists import PUBLIC_PLAYLIST_TARGETS
from .qobuz import QobuzTarget
from .qqmusic import QQMusicTarget
from .soundcloud import SoundCloudTarget
from .spotify_target import SpotifyTarget
from .subsonic import SubsonicTarget
from .tidal import TidalTarget
from . import ytmusic

__all__ = ["AppleMusicTarget", "AmazonMusicTarget", "DeezerTarget", "JellyfinTarget", "LastfmTarget",
           "ListenBrainzTarget", "SubsonicTarget",
           "QobuzTarget",
           "SoundCloudTarget", "SpotifyTarget", "TidalTarget", "MirrorTarget", "TargetAuthError",
           "TargetCapabilityError",
           "TargetDirectoryIncompleteError", "TargetTransientError",
           "mirror_pair", "reconcile", "build_targets", "build_peers", "build_one", "is_peer",
           "target_class", "provider_ids", "supports_playlists", "playlists_for",
           "nway_order_candidates"]


def _apple(opts):
    from ..config import required_env
    from ..logs import log_note
    try:
        required_env("APPLE_BEARER_TOKEN")
        required_env("APPLE_USER_TOKEN")
        return AppleMusicTarget(opts.storefront, opts.cache_file)
    except RuntimeError as e:
        log_note(f"Apple Music skipped: {e}", tag="apple")
        return None


def _rest_provider(target_cls, label, **kwargs):
    """Build an env-configured REST peer, logging a clean skip when absent."""
    from ..logs import log_note
    try:
        return target_cls(**kwargs)
    except (RuntimeError, ValueError) as e:
        log_note(f"{label} skipped: {e}", tag=target_cls.tag)
        return None


def _anghami():
    token = os.getenv("ANGHAMI_SESSION_TOKEN")
    endpoint = os.getenv("ANGHAMI_BROWSER_ENDPOINT")
    if token or endpoint:
        try:
            client = AnghamiSessionClient(token) if token else AnghamiBrowserClient(endpoint)
            return AnghamiWebTarget(client)
        except ValueError:
            return None
    return _rest_provider(AnghamiTarget, "Anghami")


def _spotify(opts, sp, *, sync_peer=False, songs=None):
    """Build Spotify from OAuth or from a standalone signed-in web session."""
    if sp is None:
        from .. import spotify_cookie
        from ..config import spotify_write_backend

        if spotify_write_backend() == "cookie" and spotify_cookie.configured():
            pass
        else:
            from .. import spotify
            try:
                sp = spotify.client(writable=bool(getattr(opts, "execute", False) and sync_peer))
            except (RuntimeError, TargetAuthError):
                return None
    return SpotifyTarget(sp, opts.spotify_cache_file, sync_peer=sync_peer, songs=songs)


# source -> builder(opts, sp) -> a ready MirrorTarget, or None when unconfigured.
# Registry order is presentation order only: reconciliation reads every peer and
# seeds all native ISRCs before it canonicalizes any provider.
# `sp` (the Spotify client) is only needed by legacy OAuth Spotify mode.
_REGISTRY = {
    "spotify": lambda opts, sp, sync_peer=False, songs=None: _spotify(
        opts, sp, sync_peer=sync_peer, songs=songs),
    "tidal": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(
        TidalTarget, "TIDAL", songs=songs),
    "qobuz": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(QobuzTarget, "Qobuz"),
    "deezer": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(DeezerTarget, "Deezer"),
    "amazon": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(AmazonMusicTarget, "Amazon Music"),
    "apple": lambda opts, sp, sync_peer=False, songs=None: _apple(opts),
    "ytmusic": lambda opts, sp, sync_peer=False, songs=None: ytmusic.build(),
    "soundcloud": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(
        SoundCloudTarget.account_target_class(), "SoundCloud"),
    "beatport": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(BeatportTarget, "Beatport"),
    "lastfm": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(
        LastfmTarget, "Last.fm"),
    "listenbrainz": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(
        ListenBrainzTarget, "ListenBrainz"),
    "subsonic": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(
        SubsonicTarget, "Navidrome / Subsonic"),
    "jellyfin": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(
        JellyfinTarget, "Jellyfin"),
    "emby": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(EmbyTarget, "Emby"),
    "plex": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(PlexTarget, "Plex"),
    "mopidy": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(MopidyTarget, "Mopidy"),
    "lyrion": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(LyrionTarget, "Lyrion Music Server"),
    "anghami": lambda opts, sp, sync_peer=False, songs=None: _anghami(),
    "qqmusic": lambda opts, sp, sync_peer=False, songs=None: _rest_provider(QQMusicTarget, "QQ Music"),
    **{provider: (lambda opts, sp, sync_peer=False, songs=None, cls=target: cls())
       for provider, target in PUBLIC_PLAYLIST_TARGETS.items()},
}
# ISRC-rich providers first: they seed cross-provider identity for the rest.
# History sources come last because their reads may carry no ISRC, so their
# metadata matching must not pre-empt a provider with catalog identity.
_SOURCE_ORDER = ["spotify", "tidal", "qobuz", "deezer", "amazon", "apple", "ytmusic",
                 "soundcloud", "beatport", "anghami", "qqmusic", "subsonic", "jellyfin", "emby", "plex",
                 "mopidy", "lyrion", *PUBLIC_PLAYLIST_TARGETS, "lastfm", "listenbrainz"]

# The same providers as _REGISTRY, by class rather than by builder, for the
# class-level facts a caller needs WITHOUT credentials (where the resolution
# cache lives, how a pasted track id is normalized). test_targets_accessors
# asserts the two stay in step. The YT browser backend subclasses YTMusicTarget
# and inherits both, so one entry covers both YT modes.
_CLASSES = {
    "spotify": SpotifyTarget,
    "tidal": TidalTarget,
    "qobuz": QobuzTarget,
    "deezer": DeezerTarget,
    "amazon": AmazonMusicTarget,
    "apple": AppleMusicTarget,
    "ytmusic": ytmusic.YTMusicTarget,
    "soundcloud": SoundCloudTarget,
    "beatport": BeatportTarget,
    "lastfm": LastfmTarget,
    "listenbrainz": ListenBrainzTarget,
    "subsonic": SubsonicTarget,
    "jellyfin": JellyfinTarget,
    "emby": EmbyTarget,
    "plex": PlexTarget,
    "mopidy": MopidyTarget,
    "lyrion": LyrionTarget,
    "anghami": AnghamiWebTarget,
    "qqmusic": QQMusicTarget,
    **PUBLIC_PLAYLIST_TARGETS,
}


def provider_ids():
    """Every sync/transfer provider id, in presentation order."""
    return tuple(_SOURCE_ORDER)


def supports_playlists(provider_id):
    """Whether this provider has playlists at all. The single authority is the
    target class, so nothing here restates the list.

    A class may expose this as a callable rather than a constant when the answer
    depends on the active account's configuration.
    """
    target = _CLASSES.get(provider_id)
    if target is None:
        return True
    declared = getattr(target, "supports_playlists", True)
    return bool(declared() if callable(declared) else declared)


def playlists_for(identity, opts=None):
    """`supports_playlists` for one participant, asked with its profile active.

    The class-level answer can depend on that account's own stored settings
    and settings reach the mature adapters through the profile environment. Asking
    outside the profile therefore answers about whatever happened to be in the
    process environment instead of about this account.
    """
    profiles = _profiles(opts) if opts is not None else None
    if profiles is None or profiles.resolve(identity) is None:
        return supports_playlists(identity)
    with profiles.activate(identity):
        return supports_playlists(profiles.provider_of(identity))


def _writable(identity, opts):
    """Whether this participant belongs in a mirror-target or peer list.

    A provider with no playlists would only produce capability errors on an
    otherwise healthy playlist pass, so it is excluded. It is still kept for a
    liked-tracks job, because its native favorites collection is writable and
    that sync runs through the same per-target loop.
    """
    profiles = _profiles(opts)
    provider = profiles.provider_of(identity) if profiles is not None else identity
    cls = _CLASSES.get(provider)
    if playlists_for(identity, opts) and playlist_writes_for(identity, profiles):
        return True
    return bool(getattr(opts, "liked_tracks", False)) and bool(
        getattr(cls, "supports_favorite_writes", True)
    )


def supports_playlist_writes(provider_id):
    """Whether the provider has a playlist write protocol, independent of its connection."""
    return getattr(_CLASSES.get(provider_id), "supports_playlist_writes", True) is not False


def playlist_writes_for(identity, profiles=None):
    provider = profiles.provider_of(identity) if profiles is not None else identity
    configured = getattr(_CLASSES.get(provider), "playlist_writes_configured", None)
    if configured is None:
        return supports_playlist_writes(provider)
    if profiles is not None and profiles.resolve(identity) is not None:
        with profiles.activate(identity):
            return configured()
    return configured()


def writable_target(target):
    """Check the configured target, including server features discovered at runtime."""
    return bool(getattr(target, "supports_playlist_writes", True))


def _writable_peer(target, identity, opts, loved_tracks):
    from ..logs import log_warn

    if target is None:
        return False
    try:
        if writable_target(target):
            return True
    except RuntimeError as exc:
        log_warn(f"{target.name} could not check playlist writes: {exc}", tag=target.tag)
        return False
    _announce_playlistless(identity, opts, loved_tracks)
    return False


def _announce_playlistless(identity, opts, loved_tracks):
    """Say why a job's participant cannot be mirrored to, rather than dropping
    it in silence. A provider left out with no note reads as a sync that
    quietly does nothing, so every exclusion is one warn event in the live feed.
    """
    from ..logs import log_warn

    profiles = _profiles(opts)
    provider = profiles.provider_of(identity) if profiles is not None else identity
    cls = _CLASSES.get(provider)
    if cls is None:
        return
    note = getattr(cls, "no_playlists_note", None)
    label = (profiles.display_name(identity, cls.name)
             if profiles is not None else cls.name)
    still = " Its loved tracks still sync." if loved_tracks and cls.supports_favorite_writes else ""
    log_warn(
        f"{label} was left out of this pass: {note or 'playlist writes are unavailable.'}{still}",
        tag=provider,
    )


def target_provider(target, default=None):
    """Underlying provider type for an account-bound or legacy target."""
    return getattr(target, "provider", None) or getattr(target, "source", None) or default


class AccountBoundTarget:
    """Bind an existing provider target to one independently-authenticated account.

    ``source`` is the engine's durable identity/archive namespace, so it is the
    profile id. ``provider`` is the protocol/catalog type used by matching.
    Calls enter the profile runtime because mature adapters still read some
    credentials through their inherited environment interface.
    """

    def __init__(self, target, profile, profiles):
        self._target = target
        self._profiles = profiles
        self.account_id = profile.id
        self.is_default_account = profile.is_default
        self.profile_label = profile.label
        self.provider = target.source
        self.source = profile.id
        self.archive_source = profile.id
        target.archive_source = profile.id
        self.tag = profile.id
        self.name = profiles.display_name(profile.id, target.name)
        self.cache_file = target.cache_file

    def activate(self):
        return self._profiles.activate(self.account_id)

    def profile_value(self, key, default=None):
        return self._profiles.settings_for(self.account_id).get(key, default)

    def cache_fallback_files(self):
        return self._profiles.cache_fallback_files(self.account_id, self.cache_file)

    def archive_sources(self, provider):
        """Every account namespace that can hold this provider's catalog ids."""
        return tuple(
            profile.id for profile in self._profiles.list()
            if profile.provider == provider
        )

    def __getattr__(self, name):
        value = getattr(self._target, name)
        if not callable(value):
            return value

        def scoped(*args, **kwargs):
            with self.activate():
                return value(*args, **kwargs)

        return scoped


def _profiles(opts):
    return getattr(opts, "account_profiles", None)


def profile_removed(identity, opts):
    """A saved profile reference can outlive the account it belonged to."""
    profiles = _profiles(opts)
    if profiles is None or not identity:
        return False
    profile = profiles.resolve(identity)
    return profile is None or profile.show_in_accounts is False


def _identity_parts(identity, opts):
    profiles = _profiles(opts)
    if profiles is None:
        return identity, None, None
    profile = profiles.resolve(identity)
    if profile is None or profile.show_in_accounts is False:
        return None, None, profiles
    return profile.provider, profile, profiles


def _participant_ids(opts):
    profiles = _profiles(opts)
    raw = [part.strip() for part in (opts.providers or "").split(",") if part.strip()]
    if profiles is None:
        return raw or list(_SOURCE_ORDER)
    if raw:
        return list(dict.fromkeys(profiles.canonical_id(part) for part in raw
                                  if not profile_removed(part, opts)))
    return [profile.id for profile in profiles.list()
            if profile.provider in _REGISTRY and profile.show_in_accounts is not False]


def target_class(provider_id):
    """A provider's MirrorTarget subclass, or None. Unlike build_one this needs
    no configured account, so it answers class-level questions for a service the
    user has not connected."""
    return _CLASSES.get(provider_id)


def nway_order_candidates(opts):
    """Provider ids to try for N-way order authority, in preference order.

    The caller still decides whether a candidate is configured. Empty
    ``opts.providers`` therefore expands to every known provider rather than
    assuming Spotify is available. Spotify keeps priority when it can be built,
    followed by the job's former source when it participates, then registry
    source order.
    """
    profiles = _profiles(opts)
    # A read-only source can never hold order authority: the role requires the
    # holder to be a writable peer.
    participants = [
        identity for identity in _participant_ids(opts)
        if _writable(identity, opts) and (
            not getattr(opts, "sync_playlists", True) or playlists_for(identity, opts)
        )
    ]
    if profiles is None:
        preferred = ("spotify", getattr(opts, "sync_source", None))
    else:
        spotify = next(
            (identity for identity in participants if profiles.provider_of(identity) == "spotify"),
            None,
        )
        preferred = (spotify, profiles.canonical_id(getattr(opts, "sync_source", None)))
    return tuple(dict.fromkeys(
        src for src in (*preferred, *participants) if src and src in participants
    ))


def build_targets(opts, sp=None):
    """One-way mirror targets this run: every opted-in provider except the source
    (opts.sync_source). An empty opts.providers means every configured provider
    (the same 'empty = all' convention as opts.playlists, and what the UI shows).
    `sp` (the Spotify client) is only needed when the source is a non-Spotify
    provider, so Spotify itself becomes a writable target."""
    profiles = _profiles(opts)
    source = getattr(opts, "sync_source", None) or "spotify"
    if profiles is not None:
        source = profiles.canonical_id(source)
    loved_tracks = bool(getattr(opts, "liked_tracks", False))
    targets = []
    for identity in _participant_ids(opts):
        if identity == source:
            continue
        if not _writable(identity, opts):
            if getattr(opts, "providers", None):
                _announce_playlistless(identity, opts, loved_tracks)
            continue
        target = build_one(identity, opts, sp, sync_peer=True)
        if _writable_peer(target, identity, opts, loved_tracks):
            targets.append(target)
    return targets


def build_one(provider_id, opts, sp=None, *, sync_peer=False, songs=None):
    """Construct a single provider by id (None if unknown/unconfigured). Used by
    the web layer to browse or transfer one specific service."""
    resolved_provider, profile, profiles = _identity_parts(provider_id, opts)
    builder = _REGISTRY.get(resolved_provider)
    if builder is None:
        return None
    if profile is None:
        # Preserve the historical two-argument builder interface for direct
        # callers and tests. Extended kwargs belong to peer construction only.
        return builder(opts, sp) if not sync_peer and songs is None else builder(
            opts, sp, sync_peer=sync_peer, songs=songs
        )
    with profiles.activate(profile.id):
        # Apple and Spotify inherited their cache/storefront values through the
        # parsed CLI Options object rather than reading them in their constructor.
        # Give those adapters a profile-local copy without mutating the job.
        import copy
        import os

        profile_opts = copy.copy(opts)
        if profile.provider == "spotify":
            profile_opts.spotify_cache_file = os.getenv(
                "SPOTIFY_CACHE_FILE", profile_opts.spotify_cache_file
            )
        elif profile.provider == "apple":
            profile_opts.cache_file = os.getenv("APPLE_CACHE_FILE", profile_opts.cache_file)
            profile_opts.storefront = os.getenv("APPLE_STOREFRONT") or profile_opts.storefront
        target = builder(profile_opts, None, sync_peer=sync_peer, songs=songs)
    return AccountBoundTarget(target, profile, profiles) if target is not None else None


def is_peer(provider_id, opts=None):
    """Whether a registered provider exposes playlists for sync or transfer reads."""
    profiles = _profiles(opts) if opts is not None else None
    provider = profiles.provider_of(provider_id) if profiles is not None else provider_id
    return provider in _REGISTRY and playlists_for(provider_id, opts)


def build_peers(opts, sp, songs=None):
    """N-way peer nodes, limited to opts.providers and to what's configured, in
    ISRC-rich-first order. An empty opts.providers means every configured provider
    (matching the UI, which shows every connected peer when none are explicitly
    chosen) — so a job saved without touching the Services step still syncs rather
    than silently finding zero peers. Needs the Spotify client for the Spotify peer.
    `songs` (the archive conn) backs the Spotify peer's persistent ISRC cache."""
    loved_tracks = bool(getattr(opts, "liked_tracks", False))
    peers = []
    for identity in _participant_ids(opts):
        if not _writable(identity, opts):
            if getattr(opts, "providers", None):
                _announce_playlistless(identity, opts, loved_tracks)
            continue
        peer = build_one(identity, opts, sp, sync_peer=True, songs=songs)
        if _writable_peer(peer, identity, opts, loved_tracks):
            peers.append(peer)
    return peers
