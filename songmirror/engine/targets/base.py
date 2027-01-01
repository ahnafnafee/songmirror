"""The mirror target contract + the shared reconciliation algorithms.

A new service (Tidal, Deezer, ...) is added by subclassing `MirrorTarget` and
implementing ~8 small methods (carry ISRC in `playlist_tracks` if the API has
it). Both engines are provider-agnostic and unchanged by a new target:
`mirror_pair` (one-way, Spotify -> target) and `reconcile` (N-way bidirectional
across all peers, diffing each against a stored canonical snapshot). Diff,
resolve, cross-provider identity, ordering, safety rails, logging, and stats
all live here once.
"""

import datetime
import time
from collections import Counter
from dataclasses import dataclass

from .. import archive
from ..original_match import find_original
from ..resolve_cache import original_id, original_lookup, remember_original
from ..track_references import normalize_track_reference
from ..logs import (
    fmt_counts, fmt_secs, log_add, log_hold, log_miss, log_note, log_protected,
    log_remove, log_repair, log_section, log_summary, log_warn, paint,
)
from ..matching import (
    catalog_name, compute_diff, fuzzy_in, match_unresolved_removals,
    protect_removals, romanized,
    normalize_canonical_id, normalize_isrc, same_catalog_recording,
    recording_metadata_compatible, recording_performance_compatible, recording_version_signature,
    spotify_track_keys, track_addition_order_key, track_artist, track_key, tracks_oldest_first,
)

# A provider reading fewer than this fraction of the known baseline is treated
# as a broken read: its removals are ignored so one bad fetch can't cascade a
# mass-delete across every provider. ponytail: a blunt ratio, not per-provider
# count history — tighten if legitimate drift ever trips it.
COLLAPSE_FRACTION = 0.4


def _target_provider(target):
    """Catalog/protocol id, distinct from an account-bound archive identity."""
    return getattr(target, "provider", None) or target.source


@dataclass
class AddResult:
    """Separate new writes from requested tracks the provider already has."""

    written: list
    already_present: list


class TargetAuthError(RuntimeError):
    """Auth expired / rejected. Fatal for the pass — never a partial write."""


class TargetCapabilityError(RuntimeError):
    """Valid credentials lack a provider capability required by this action."""


class TargetWriteUnavailableError(TargetCapabilityError):
    """A provider's whole write endpoint refuses this account while reads work.

    Reconcile keeps reading such a peer and retries its owed writes each pass.
    Raise it only for endpoint-wide refusals, never for one unwritable item.
    """


class TargetDirectoryIncompleteError(RuntimeError):
    """A playlist directory was incomplete and cannot safely drive writes."""


class TargetTransientError(RuntimeError):
    """A retryable provider failure that must not let later writes overtake it."""

    def __init__(self, message, *, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class MirrorTarget:
    """Interface a mirror destination implements. See apple.py / ytmusic.py."""

    name = "target"       # human label, e.g. "Apple Music"
    tag = "target"        # short log tag, e.g. "apple"
    source = "target"     # archive source key, e.g. "apple"
    provider = ""          # catalog type when source is an account profile id
    archive_source = None  # account identity for target-internal archive reads
    cache_file = None     # this target's own resolution cache path (ids differ per service)
    # Hosted catalogs share track ids across accounts. Self-hosted libraries
    # can assign the same id to different recordings on different servers.
    catalog_ids_global = True
    # True only when the provider gives every physical playlist entry its own
    # durable id. The manual editor can then delete that exact occurrence
    # without rereading a thousand-track playlist to revalidate its position.
    stable_occurrence_ids = False
    # False only for a provider with no playlist concept at all (Last.fm). Such
    # a target is excluded from playlist mirroring and from N-way, but its
    # native favorites collection stays usable.
    supports_playlists = True
    supports_playlist_library = True
    supports_playlist_writes = True
    supports_favorites = True
    supports_saved_albums = True
    favorite_tracks_name = "Liked Tracks"
    favorite_tracks_id = "liked-tracks"

    def list_playlists(self):
        """{casefolded name: playlist} of editable-or-not library playlists."""
        raise NotImplementedError

    def _first_playlists_by_name(self, playlists):
        result = {}
        for playlist in playlists:
            key = (self.playlist_name(playlist) or "").strip().casefold()
            if key:
                result.setdefault(key, playlist)
        return result

    def is_editable(self, playlist):
        return True

    def create(self, sp_playlist):
        """Create a same-named playlist (name + description copied). Private
        unless an explicit create flow asked for public; see _create_public."""
        raise NotImplementedError

    @classmethod
    def creates_public_playlists(cls):
        """Whether create() can publish a playlist. Ask it under the account's
        activated profile: some providers decide it by their configured backend."""
        return False

    def _create_public(self, playlist):
        """The visibility an explicit create flow requested.

        Sync creation passes a raw source playlist, whose own sharing flag must
        never decide the mirror's, so only SongMirror's `_create_public` request
        counts. A request the account cannot honor fails before any write
        instead of quietly creating a private playlist.
        """
        public = playlist.get("_create_public") is True
        if public and not self.creates_public_playlists():
            raise TargetCapabilityError(
                f"{self.name} can't create public playlists from SongMirror. Create it "
                f"private, then change its visibility in {self.name}."
            )
        return public

    @classmethod
    def editable_details(cls):
        """The existing-playlist fields update_details() can change: a subset of
        {"name", "description", "public"}. Ask it under the account's activated
        profile: some providers decide it by their configured backend."""
        return frozenset()

    def update_details(self, playlist, changes):
        """Apply {name?, description?, public?} to an owned playlist. Callers
        pass only fields that editable_details() lists."""
        raise NotImplementedError

    def playlist_public(self, playlist):
        """True/False when the provider's playlist listing reports visibility,
        None when it does not."""
        return None

    def playlist_tracks(self, playlist):
        """Existing tracks as dicts with name/artist/duration_ms + an id."""
        raise NotImplementedError

    def playlist_tracks_for_download(self, playlist):
        """Return the track rows and, when available, the count from the same read."""
        return self.playlist_tracks(playlist), None

    def playlist_tracks_for_import(self, playlist, limit):
        """Stop paged reads at the import budget instead of materializing a library."""
        count = self.playlist_count(playlist)
        if isinstance(count, int) and count > limit:
            raise ValueError(f"too many tracks. Maximum is {limit} tracks per import")
        page_reader = getattr(self, "playlist_tracks_page", None)
        if page_reader is None:
            from itertools import islice
            rows = list(islice(self.playlist_tracks(playlist), limit + 1))
            if len(rows) > limit:
                raise ValueError(f"too many tracks. Maximum is {limit} tracks per import")
            return rows
        result, cursor, seen = [], None, set()
        while True:
            rows, next_cursor = page_reader(playlist, cursor=cursor)
            for row in rows:
                if len(result) >= limit:
                    raise ValueError(f"too many tracks. Maximum is {limit} tracks per import")
                result.append(row)
            if next_cursor is None:
                return result
            if not rows or next_cursor in seen:
                raise ValueError("Playlist pagination did not make progress")
            seen.add(next_cursor)
            cursor = next_cursor

    @staticmethod
    def is_favorite_tracks_resource(resource):
        return resource.get("_kind") == "liked_tracks"

    def favorite_tracks_resource(self):
        """Provider-owned, non-creatable liked/favorite track collection."""
        return {
            "id": self.favorite_tracks_id,
            "name": self.favorite_tracks_name,
            "description": "",
            "_kind": "liked_tracks",
        }

    def validate_favorite_tracks(self, *, write=False, remove=False):
        """Fail fast when auth cannot read or mutate the native collection."""
        if not self.supports_favorites:
            raise TargetCapabilityError(f"{self.name} does not support liked-track syncs.")

    def favorite_tracks(self):
        self.validate_favorite_tracks()
        raise NotImplementedError

    def add_favorite_tracks(self, target_ids):
        self.validate_favorite_tracks(write=True)
        raise NotImplementedError

    def remove_favorite_track(self, track):
        self.validate_favorite_tracks(write=True, remove=True)
        raise NotImplementedError

    def resource_tracks(self, resource):
        if self.is_favorite_tracks_resource(resource):
            return self.favorite_tracks()
        return self.playlist_tracks(resource)

    def resource_add(self, resource, target_ids):
        if self.is_favorite_tracks_resource(resource):
            return self.add_favorite_tracks(target_ids)
        return self.add(resource, target_ids)

    def resource_remove(self, resource, track):
        if self.is_favorite_tracks_resource(resource):
            return self.remove_favorite_track(track)
        return self.remove(resource, track)

    def resource_id(self, resource):
        if self.is_favorite_tracks_resource(resource):
            return self.favorite_tracks_id
        return self.playlist_id(resource)

    def resource_name(self, resource):
        if self.is_favorite_tracks_resource(resource):
            return self.favorite_tracks_name
        return self.playlist_name(resource)

    def resource_count(self, resource):
        if self.is_favorite_tracks_resource(resource):
            return resource.get("count")
        return self.playlist_count(resource)

    def resource_is_editable(self, resource):
        if self.is_favorite_tracks_resource(resource):
            return True
        return self.is_editable(resource)

    def track_id(self, track):
        """Stable id of an existing target track (for diffing / linking)."""
        raise NotImplementedError

    def membership_id(self, track):
        """Id proving an existing entry is in its playlist; defaults to track_id.

        Override only when an entry can lack a portable track id yet still be
        identifiable inside the account that holds it. This id answers "is the
        song already here"; it is never added, linked or sent to another account.
        """
        return self.track_id(track)

    def is_membership_only_id(self, target_id):
        """Whether an id can prove presence but can never be added or linked."""
        return False

    @classmethod
    def normalize_manual_track_id(cls, value):
        """Provider catalog id represented by a manually pasted id or link."""
        return normalize_track_reference(cls.provider or cls.source, value)

    def _cached_id(self, key, cache):
        value = cache["search"][key]
        if value is None:
            return None
        # Validate every explicit choice. Older automatic caches may also contain
        # pasted URLs, but ordinary machine-returned catalog ids need no parsing.
        if key in cache.get("manual", ()) or ":" in str(value) or "/" in str(value):
            normalized = self.normalize_manual_track_id(value)
            if not normalized:
                raise ValueError("The saved manual track reference is empty. Edit or delete the mapping.")
            if normalized != value:
                cache["search"][key] = normalized
                cache["dirty"] = True
            return normalized
        return value

    def manual_resolution(self, track, cache):
        artists = track.get("artists") or ([track["artist"]] if track.get("artist") else [])
        key = self.search_cache_key(track.get("name", ""), artists)
        if key in cache.get("manual", ()) and cache.get("search", {}).get(key):
            return self._cached_id(key, cache), "search"
        return None

    @staticmethod
    def search_cache_key(name, artists):
        """Key used to look up this provider's saved track resolutions."""
        return track_key(name, " ".join(artists))

    def occurrence_id(self, track):
        """Provider id for one physical playlist entry, when available."""
        for key in ("relationship_id", "playlistItemId", "setVideoId"):
            value = track.get(key)
            if value is not None and value != "":
                return str(value)
        return None

    def remove_occurrence(self, playlist, track_id, occurrence_id):
        """Delete one entry addressed by its provider-stable occurrence id."""
        return self.remove(playlist, {
            "id": track_id,
            "videoId": track_id,
            "relationship_id": occurrence_id,
            "playlistItemId": occurrence_id,
            "setVideoId": occurrence_id,
        })

    def playlist_count(self, playlist):
        """Current track count from list metadata (no API call), or None. Used
        to catch target-side edits when deciding a snapshot skip."""
        return None

    def hydrate_playlist_counts(self, playlists):
        """Optionally enrich browse rows whose list API omits cheap counts."""
        return playlists

    def bind_archive(self, songs):
        """Attach this worker's archive connection when a provider needs history."""

    def playlist_id(self, playlist):
        """Stable id of a library playlist, for explicit pairing lookups."""
        return playlist.get("id")

    def find_playlist(self, playlist_id):
        """A library playlist by its stable id, or None. Default scans the
        name-keyed list_playlists(); a provider whose list_playlists() dedupes by
        name (Spotify) overrides this to scan its full, un-deduped set so a followed
        playlist stays reachable by id."""
        wanted = str(playlist_id)
        return next((pl for pl in self.browse_playlists()
                     if str(self.playlist_id(pl)) == wanted), None)

    def fetch_playlist(self, playlist_id):
        """A playlist by id whether or not it is in this account's library.

        The pasted-link transfer source. Returns the provider-native playlist
        dict (the shape `playlist_page_reference` builds, carrying the real
        name, description and count), or None when the provider cannot read a
        playlist the account does not own. Callers try `find_playlist` first,
        so this only ever runs for an id the library does not have.
        """
        return None

    @classmethod
    def resolve_cache_path(cls, opts=None):
        """Where this target's resolution cache lives, or None when it has none.

        The single authority for the path: each target's own __init__ reads it
        from here, so the resolve-mappings UI opens exactly the file the engine
        writes instead of restating the environment lookup.
        """
        return None

    def browse_playlists(self):
        """All library playlists for the browse / transfer pickers, as a flat list
        (NOT name-deduped like list_playlists). Each dict may carry `_owned`
        (treated as True when absent). Override for a provider that also exposes
        followed / non-owned playlists — see SpotifyTarget. The browse layer reads
        name/id/count/image off these via the target's own accessors, so a new
        provider needs no change to services.playlists.browse."""
        return list(self.list_playlists().values())

    def playlist_name(self, playlist):
        """Display name of a library playlist (for transfers / labels)."""
        return playlist.get("name", "")

    def playlist_description(self, playlist):
        return playlist.get("description", "")

    def playlist_author(self, playlist):
        for key in ("owner", "creator", "author", "user"):
            value = playlist.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if isinstance(value, dict):
                for field in ("username", "login", "display_name", "name"):
                    label = value.get(field)
                    if isinstance(label, str) and label.strip():
                        return label.strip()
        return ""

    def prefetch(self, sp_tracks, cache, *, should_continue=None):
        """Optional batch work before resolving (Apple: bulk ISRC lookup)."""

    def native_isrc_map(self, cache):
        """{track_id: ISRC} this provider can supply out-of-band (e.g. from its
        own resolve cache) for reads that omit ISRC. Default: none. Overriding
        it lets a new provider unify on ISRC with no reconciler changes."""
        return {}

    def expected_ids(self, sp_tracks, links, cache):
        """{spotify_id: set(target_ids)} the track is known to correspond to."""
        return {t.get("id"): {links[t["id"]]} for t in sp_tracks if links.get(t.get("id"))}

    def resolve(self, sp_track, cache):
        """(target_id, method) for an unlinked track, or (None, None)."""
        raise NotImplementedError

    def search_candidates(self, query, *, limit=5):
        """Search for catalog candidates. Override in provider-specific targets.

        Returns normalized dicts with at least ``id``, ``name``, and ``artist``.
        Optional fields used by Create Playlist review: ``album``,
        ``duration_ms``, ``image``, ``external_url``, ``artists``, ``isrc``.
        """
        raise NotImplementedError

    def search_by_isrc(self, isrc):
        """Optional ISRC catalog lookup. Default: no provider-specific support."""
        return []

    def fetch_track(self, target_id):
        """Optional live metadata lookup for one catalog id. Default: unknown."""
        return None

    def validate_link(self, sp_track, target_id, cache):
        """Return a still-addable linked id, or None to fall through to resolve.

        Most provider ids are durable and use this default unchanged. A provider
        whose catalog ids expire can override it using freshly prefetched data.
        """
        return target_id, "link"

    def add(self, playlist, target_ids):
        """Append target_ids IN ORDER, one request per id (never batch).

        Return ``None`` when every requested id was written. A provider that
        can prove and quarantine a permanent per-track rejection may instead
        return the requested ids that were actually written, in order. An
        AddResult also identifies tracks confirmed as already present.
        """
        raise NotImplementedError

    def add_chronology_copies(self, playlist, target_ids):
        """Append temporary duplicate-capable copies for a chronology repair.

        Most playlist APIs allow duplicates by default. Providers whose normal
        add path deliberately suppresses them override this small seam while the
        reconciliation engine remains unaware of provider request details.
        """
        return self.add(playlist, target_ids)

    def replay_chronology(self, playlist, ordered_entries):
        """Repair relative date-added order for one recovered playlist suffix.

        ``ordered_entries`` is oldest-first ``(target_id, original)`` data, where
        ``original`` is ``(read_position, raw_track)`` for an already-present
        entry and ``None`` for a newly resolved track. Duplicate copies are
        staged before old entries are retired, so a failed add never removes the
        playlist's only copy. The actual historical timestamps cannot be set by
        provider APIs; replay preserves their relative order instead.

        Proven rejections of new tracks are returned through the accepted-id
        contract so callers can report them for review. A rejected copy of an
        existing entry still rolls back the replay and retains every original.
        """
        ordered_entries = list(ordered_entries)
        before = list(self.playlist_tracks(playlist))
        try:
            result = self.add_chronology_copies(
                playlist, [target_id for target_id, _original in ordered_entries]
            )
            confirmed, existing, rejected = _split_add_results(
                ordered_entries, result, lambda item: item[0]
            )
            rejected.extend(existing)  # Replaying an original requires a new copy.
            rejected_originals = [entry for entry in rejected if entry[1] is not None]
            if rejected_originals:
                labels = ", ".join(str(target_id) for target_id, _original in rejected_originals[:3])
                raise RuntimeError(
                    "provider rejected part of an ordered chronology replay"
                    + (f" ({labels})" if labels else "")
                )
        except Exception:
            # An adapter may have appended a prefix before surfacing a transient
            # failure. Best-effort rollback keeps the next pass from mistaking
            # that partial prefix for a completed repair.
            try:
                staged = self._chronology_entries_added_since(playlist, before)
                if staged:
                    rollback_playlist = dict(playlist)
                    rollback_playlist.pop("snapshot_id", None)
                    self.remove_occurrences(rollback_playlist, staged)
            except Exception as rollback_error:
                log_warn(
                    f"{self.name}: couldn't roll back an incomplete chronology replay "
                    f"({rollback_error!r}); the next sync will inspect the playlist again",
                    tag=self.tag,
                )
            raise

        originals = [original for _target_id, original in confirmed if original is not None]
        if originals:
            # Spotify positions remain valid after an append, but its pre-add
            # snapshot token does not. Other adapters simply ignore this field.
            removal_playlist = dict(playlist)
            removal_playlist.pop("snapshot_id", None)
            self.retire_chronology_originals(removal_playlist, originals)
        if result is not None:
            return [target_id for target_id, original in confirmed if original is None]

    def retire_chronology_originals(self, playlist, positioned):
        """Retire old suffix entries after every staged copy was confirmed."""
        self.remove_occurrences(playlist, positioned)

    def chronology_replay_write_cost(self, ordered_entries):
        """Timestamp-producing writes used by ``replay_chronology``.

        Entry-addressable providers only append the staged suffix. A provider
        whose remove call deletes every copy of a song must append the keeper
        again, so it would override this; Apple Music and Deezer instead opt out
        of the replay with ``replay_chronology = None``.
        """
        return len(ordered_entries)

    def _chronology_entries_added_since(self, playlist, before):
        """Locate copies appended by a failed staging pass for rollback."""
        after = list(self.playlist_tracks(playlist))
        if self.stable_occurrence_ids:
            if any(self.occurrence_id(track) is None for track in [*before, *after]):
                raise RuntimeError(
                    f"{self.name} returned incomplete occurrence ids; cannot safely identify staged copies"
                )
            old = Counter(
                occurrence_id for track in before
                if (occurrence_id := self.occurrence_id(track)) is not None
            )
            staged = []
            for position, track in enumerate(after):
                occurrence_id = self.occurrence_id(track)
                if occurrence_id is not None and old[occurrence_id] > 0:
                    old[occurrence_id] -= 1
                else:
                    staged.append((position, track))
            return staged

        old = Counter(
            str(track_id) for track in before
            if (track_id := self.track_id(track)) is not None
        )
        staged = []
        for position, track in enumerate(after):
            track_id = self.track_id(track)
            key = str(track_id) if track_id is not None else None
            if key is not None and old[key] > 0:
                old[key] -= 1
            else:
                staged.append((position, track))
        return staged

    def added_id(self, target_id):
        """Catalog id actually written for a resolved id.

        Most providers write the resolved id unchanged. A provider with
        replaceable catalog releases may repair an obsolete id during the
        mutation and report the replacement so the durable crosswalk follows
        what really landed.
        """
        return target_id

    def remove(self, playlist, track):
        """Remove one existing target track; False means a confirmed rejection.

        None remains the all-succeeded contract for existing providers.
        """
        raise NotImplementedError

    def remove_occurrences(self, playlist, positioned):
        """Remove specific physical entries, positioned = [(index, raw_track)] in
        playlist order — the duplicate-cleanup path, where only ONE copy of a
        song present multiple times may go. Default: per-entry remove(), which
        is entry-scoped on YT (playlist-item id / setVideoId). Spotify overrides
        with a position-addressed call (its remove() drops every occurrence of a
        uri); Apple overrides with delete-then-re-append (its DELETE addresses
        the library song, taking every copy with it).

        Return the number of selected entries successfully removed. Legacy
        overrides returning None confirm every requested entry. A permanent
        rejection may return fewer; auth and transient failures must raise.
        """
        removed = 0
        for _, raw in positioned:
            if self.remove(playlist, raw) is not False:
                removed += 1
        return removed


class ReadOnlyPlaylistTarget(MirrorTarget):
    supports_playlist_writes = False
    supports_favorites = supports_favorite_writes = supports_saved_albums = False
    replay_chronology = None

    def is_editable(self, playlist):
        return False

    def _reject_write(self, *_args):
        raise TargetCapabilityError(f"{self.name} only supports playlist reads.")

    create = add = remove = _reject_write


def _resource_call(target, method_name, playlist_method_name, resource, *args):
    """Use the collection-aware boundary while retaining lightweight test/providers."""
    method = getattr(target, method_name, None)
    if method is None:
        method = getattr(target, playlist_method_name)
    return method(resource, *args)


def _resource_id(target, resource):
    method = getattr(target, "resource_id", None)
    if method is not None:
        return method(resource)
    method = getattr(target, "playlist_id", None)
    return method(resource) if method is not None else resource.get("id")


def _split_add_results(additions, result, id_at):
    """Partition queued rows into new writes, existing tracks and rejections.

    ``None`` is the long-standing all-succeeded contract. A concrete sequence
    is a multiset of requested ids confirmed by a provider that deliberately
    skipped a proven permanent rejection. AddResult distinguishes previously
    present tracks from both outcomes.
    """
    if result is None:
        return list(additions), [], []
    existing_counts = Counter()
    if isinstance(result, AddResult):
        existing_counts.update(map(str, result.already_present))
        result = result.written
    confirmed_counts = Counter(str(target_id) for target_id in result)
    confirmed, existing, rejected = [], [], []
    for addition in additions:
        key = str(id_at(addition))
        if confirmed_counts[key] > 0:
            confirmed.append(addition)
            confirmed_counts[key] -= 1
        elif existing_counts[key] > 0:
            existing.append(addition)
            existing_counts[key] -= 1
        else:
            rejected.append(addition)
    return confirmed, existing, rejected


def _track_match_keys(track):
    """Exact title/artist keys for source or destination-shaped track rows."""
    artists = track.get("artists") or ([track["artist"]] if track.get("artist") else [""])
    keys = {track_key(track.get("name", ""), artist) for artist in artists}
    keys.add(track_key(track.get("name", ""), " ".join(artists)))
    return keys


def _ordered_current_matches(source_tracks, target_tracks, expected_by_source, target_id_of,
                             *, source_identity=None, trusted=frozenset()):
    """Match each ordered source row to the physical destination entry satisfying it.

    This deliberately uses the same hard-id/exact-key evidence as ``compute_diff``.
    The returned positions address the read-time destination snapshot and remain
    valid while replacement copies are appended to its end. ``trusted`` pairs
    (see ``compute_diff``) skip the recording compatibility check.
    """
    by_id, by_key = {}, {}
    for position, target_track in enumerate(target_tracks):
        target_id = target_id_of(target_track)
        if target_id is not None:
            by_id.setdefault(str(target_id), []).append(position)
        for key in _track_match_keys(target_track):
            by_key.setdefault(key, []).append(position)

    unused = set(range(len(target_tracks)))
    matches = {}
    # Exact recordings claim their entries first; a trusted original-song match
    # only takes an entry no exact source row claimed.
    for use_trusted in ((False, True) if trusted else (False,)):
        for source_track in source_tracks:
            if id(source_track) in matches:
                continue
            candidates = []
            identity = (
                source_identity(source_track)
                if source_identity is not None
                else source_track.get("id")
            )
            for expected_id in expected_by_source.get(identity, set()):
                candidates.extend(by_id.get(str(expected_id), ()))
            for key in _track_match_keys(source_track):
                candidates.extend(by_key.get(key, ()))
            position = next((candidate for candidate in sorted(set(candidates))
                             if candidate in unused
                             and (recording_metadata_compatible(source_track, target_tracks[candidate])
                                  or (use_trusted and (identity, str(target_id_of(target_tracks[candidate])))
                                      in trusted))), None)
            if position is None:
                continue
            unused.remove(position)
            raw = target_tracks[position]
            matches[id(source_track)] = (target_id_of(raw), (position, raw))
    return matches


def _chronology_replay_tail(ordered_keys, current_by_key, additions_by_key):
    """Oldest-first suffix to replay when a new row predates a current row."""
    rows = []
    for key in ordered_keys:
        if key in additions_by_key:
            rows.append((additions_by_key[key], None))
        elif key in current_by_key:
            rows.append(current_by_key[key])

    first_new = next((index for index, (_target_id, original) in enumerate(rows)
                      if original is None), None)
    if first_new is None or not any(original is not None for _target_id, original in rows[first_new + 1:]):
        return []
    return rows[first_new:]


def _fit_chronology_writes(ordered_keys, current_by_key, additions, addition_key,
                           max_writes, *, addition_target_id=lambda item: item[0],
                           replay_write_cost=len, can_replay=True, preserve_chronology=True,
                           order_evidence=None, position_evidence=None):
    """Fit new membership plus any required chronology suffix under one write cap."""
    additions = list(additions)
    if not can_replay:
        eligible = additions
        if preserve_chronology:
            positions = {key: position for position, key in enumerate(ordered_keys)}

            def predates(key, current_key):
                incoming = (order_evidence or {}).get(key)
                current = (order_evidence or {}).get(current_key)
                if incoming is None or current is None:
                    if order_evidence is None:
                        return positions.get(key, -1) < positions[current_key]
                    return None
                if incoming[0] == current[0] == 0:
                    # Equal dates are ties, regardless of provider rank.
                    return incoming[1] < current[1]
                if position_evidence is not None:
                    incoming_positions = position_evidence.get(key, {})
                    current_positions = position_evidence.get(current_key, {})
                    comparisons = {
                        incoming_positions[source] < current_positions[source]
                        for source in incoming_positions.keys() & current_positions.keys()
                    }
                    # Conflicting source orders do not establish chronology.
                    return comparisons.pop() if len(comparisons) == 1 else None
                # The key's first field partitions dated and undated entries
                # for deterministic sorting; it is not chronology evidence.
                # When either date is absent, compare positions only if they
                # come from the same source playlist.
                incoming_position = incoming[2:4] if incoming[0] == 0 else incoming[1:3]
                current_position = current[2:4] if current[0] == 0 else current[1:3]
                if incoming_position[0] == current_position[0]:
                    return incoming_position[1] < current_position[1]
                return None

            existing = [key for key in current_by_key if key in positions]

            def can_append(item):
                comparisons = [predates(addition_key(item), key) for key in existing]
                # At least one comparable entry must establish the cutoff.
                # Unrelated, undated entries cannot veto that evidence, nor
                # can an entirely unplaced recovery be assumed to be new.
                return not existing or (False in comparisons and True not in comparisons)

            # Replay-capable providers temporarily blocked by conflicting
            # identities must wait until the newer suffix is safe to replay.
            eligible = [item for item in additions if can_append(item)]
        selected = eligible[:max(0, max_writes)]
        return selected, [], len(additions) - len(selected), len(additions)

    full_by_key = {addition_key(item): addition_target_id(item) for item in additions}
    full_replay = _chronology_replay_tail(ordered_keys, current_by_key, full_by_key)
    selected = additions[:max(0, max_writes)]
    if any(original is not None and original[1].get("unavailable")
           for _target_id, original in full_replay):
        # A replay stages a new copy of every original. Append the additions
        # when a hidden original in the suffix may no longer be addable.
        return selected, [], len(additions) - len(selected), len(additions)

    full_cost = replay_write_cost(full_replay) if full_replay else len(additions)
    replay = []
    while selected:
        selected_by_key = {
            addition_key(item): addition_target_id(item) for item in selected
        }
        replay = _chronology_replay_tail(ordered_keys, current_by_key, selected_by_key)
        cost = replay_write_cost(replay) if replay else len(selected)
        if cost <= max_writes and all(target_id is not None for target_id, _original in replay):
            break
        selected.pop()
    if not selected:
        replay = []
    return selected, replay, len(additions) - len(selected), full_cost


def held_removals(target_name, playlist, tracks, max_removals, reason=None, *,
                  category=None, source=None, evidence=None):
    """What a cap kept, so a held-back count can be explained instead of merely
    reported. The reason travels with each record because the fix differs: a cap
    of zero means removal mirroring is off, anything else means the batch was
    larger than the sync allows."""
    reason = reason or ("removal mirroring is off for this sync" if max_removals == 0
                        else f"the batch was larger than this sync's cap of {max_removals}")
    out = []
    for track in tracks:
        row = {"target": target_name, "playlist": playlist,
               "track": track.get("name", ""), "artist": track_artist(track),
               "reason": reason}
        if category:
            row["category"] = category
        if source:
            row["source"] = source
        if evidence:
            row["evidence"] = evidence
        out.append(row)
    return out


def _recover_archived_links(songs, source_key, target, source_tracks, known):
    """Recover addable target ids from durable identity and recording history.

    A destination playlist can be deleted while the catalog entries SongMirror
    previously proved remain valid. Reusing those mappings avoids unnecessary
    provider search traffic (and is especially important while a catalog search
    route is throttled). Explicit recording conflicts in saved metadata reject
    a historical link, including one produced by an older matcher.
    """
    source_ids = [track.get("id") for track in source_tracks if track.get("id")]
    recovered = archive.get_identity_crosswalk(
        songs, source_key, target.source, source_ids)
    recovered = {source_id: target_id for source_id, target_id in recovered.items()
                 if source_id not in known and target_id}

    by_name, by_id = {}, {}
    for candidate in archive.get_song_history(songs, target.source):
        target_id = target.track_id(candidate) or candidate.get("_archive_id")
        if target_id:
            by_id.setdefault(str(target_id), candidate)
            by_name.setdefault(catalog_name(candidate.get("name", "")), []).append(
                (target_id, candidate))

    for track in source_tracks:
        if not track.get("id"):
            continue
        matches = [
            (target_id, candidate)
            for target_id, candidate in by_name.get(catalog_name(track.get("name", "")), [])
            if same_catalog_recording(track, candidate)
        ]
        if matches:
            # get_song_history is newest-first. same_catalog_recording is a
            # conservative title/artist/duration gate, so the freshest proven
            # catalog id is the best replacement-playlist candidate.
            # Fresh, conservative metadata evidence also repairs a stale direct
            # link or hard-identity candidate left by a deleted playlist.
            recovered[track["id"]] = matches[0][0]
    links = {**known, **recovered}
    for track in source_tracks:
        candidate = by_id.get(str(links.get(track.get("id"))))
        if candidate and not recording_metadata_compatible(track, candidate):
            links.pop(track["id"], None)
    return links


def _enrich_hard_isrcs(songs, source_key, source_tracks):
    """Fill missing source ISRCs from identities proven on earlier N-way reads."""
    identities = archive.get_identities(
        songs, source_key, [track.get("id") for track in source_tracks])
    enriched = []
    for track in source_tracks:
        if normalize_isrc(track.get("isrc")):
            enriched.append(track)
            continue
        canonical_id = identities.get(track.get("id"), "")
        isrc = normalize_isrc(canonical_id[2:]) if canonical_id.startswith("i:") else ""
        if not isrc:
            enriched.append(track)
            continue
        copy = dict(track)
        copy["isrc"] = isrc
        copy["_isrc_inferred"] = True
        enriched.append(copy)
    return enriched


def _search_cache_key(target, track):
    key_fn = getattr(target, "search_cache_key", None)
    name = str(track.get("name") or "")
    artists = track.get("artists")
    if isinstance(artists, str):
        artists = [artists]
    artists = [str(a) for a in (artists or []) if a] or (
        [str(track["artist"])] if track.get("artist") else [])
    if key_fn is not None:
        return key_fn(name, artists)
    return track_key(name, " ".join(artists))


def _unusable_track(track):
    return bool(
        track.get("unavailable")
        or (track.get("_raw") or {}).get("unavailable")
        or not str(track.get("name") or "").strip()
    )


def _original_for(target, track, cache, today, *, search=True, membership_only=None, label="", tag=None):
    """The plain original song's id for an unmatched track, or None.

    A manual match for the same key always wins, so it returns None then. A
    cached original is returned as is; a new catalog search runs only with
    ``search`` on, for a usable track whose key is due (see ``original_lookup``).
    Propagates TargetAuthError and TargetTransientError so callers defer in
    order without caching. Never stores membership-only ids.
    """
    if cache is None:
        return None
    key = _search_cache_key(target, track)
    if key in (cache.get("manual") or ()):
        return None
    state, cached_tid = original_lookup(cache, key, today)
    if state == "hit":
        if membership_only and membership_only(cached_tid):
            return None
        return cached_tid
    if not search or state != "search" or _unusable_track(track):
        return None
    report = {}
    try:
        tid = find_original(target, track, report=report)
    except (TargetAuthError, TargetTransientError):
        raise
    except NotImplementedError:
        return None
    except Exception as exc:
        log_warn(f"original fallback failed: {label or track.get('name', '')}: {exc!r}", tag=tag)
        return None
    if tid and membership_only and membership_only(tid):
        tid = None  # only proves an entry already present; remember the miss instead
    # Searches that returned nothing at all may have failed quietly (some
    # services answer an error with an empty list): try again tomorrow.
    retry_days = None if tid or report.get("saw_results") or not report.get("queried") else 1
    remember_original(cache, key, tid, today, retry_days=retry_days)
    return tid


def _uploads_by_original(cache):
    """{str(target id): [upload rows]} rebuilt from saved original hits."""
    out = {}
    for key, entry in ((cache or {}).get("original") or {}).items():
        target_id = original_id(entry)
        if not target_id or entry.get("rejected") is True or "|" not in key:
            continue
        name, _, artist = key.rpartition("|")
        out.setdefault(target_id, []).append({"name": name, "artists": [artist], "artist": artist})
    return out


def _forget_original(target, track, cache, today):
    """Turn a cached original hit for ``track`` into a miss (provider refused the id)."""
    if cache is None:
        return
    key = _search_cache_key(target, track)
    if original_lookup(cache, key, today)[0] == "hit":
        remember_original(cache, key, None, today)


def _release_window(items, days, today, tag):
    """Select additions by calendar date without changing membership or removal evidence."""
    kept = []
    outside = unknown = 0
    for key, track in items:
        value = str(track.get("release_date") or "").strip()
        try:
            # A partial year/month is not evidence of a specific release day.
            if len(value) == 10:
                released = datetime.date.fromisoformat(value)
            elif value[10:11] in ("T", " "):
                released = datetime.datetime.fromisoformat(value).date()
            else:
                raise ValueError
        except ValueError:
            unknown += 1
            continue
        if 0 <= (today - released).days < days:
            kept.append(key)
        else:
            outside += 1
    if outside or unknown:
        log_note(f"Release filter: skipped {outside} outside the last {days} day(s) "
                 f"and {unknown} with missing or incomplete release dates", tag=tag)
    return kept


def mirror_pair(target, sp_tracks, sp_playlist, tgt_playlist, cache, songs, *, execute, max_removals,
                max_adds, drain_removals=False, match_originals=False, should_continue=None,
                source_key="spotify", source_provider=None, source_name="Spotify", name=None,
                allow_empty_source=False, catalog_peers=None, check_key=None, today=None, release_days=None):
    """Reconcile one source→target playlist pair. Returns a stats dict; `clean`
    is True when everything applied with no guard tripped.

    With `catalog_peers` ({provider key: (peer, cache)}) and `check_key`, a
    removal applies only while every source the track came from still offers
    it; see `_sources_offer`.

    `source_key`/`source_name` identify the source of truth. The archive `links`
    table is anchored on Spotify ids (and load-bearing for N-way's identity), so
    it is only consulted/written when Spotify is the source; a non-Spotify source
    falls back to track-key matching + the target's own resolve cache, which
    compute_diff handles natively (the links only make it more precise)."""
    tag = target.tag
    name = name or sp_playlist.get("name", "?")
    started = time.monotonic()
    sp_tracks = _enrich_hard_isrcs(songs, source_key, sp_tracks)
    tgt_tracks = _resource_call(
        target, "resource_tracks", "playlist_tracks", tgt_playlist
    )
    log_section(name, f"{source_name} {len(sp_tracks)} tracks - {target.name} {len(tgt_tracks)} tracks", tag=tag)

    archive.upsert_many(songs, source_key, sp_tracks)
    archive.upsert_many(songs, target.source, tgt_tracks)
    archive.record_order(songs, name.strip().casefold(), target.source,
                         [[target.track_id(t), t.get("name", ""), track_artist(t)] for t in tgt_tracks])

    links = (archive.get_links(songs, target.source, [t.get("id") for t in sp_tracks])
             if (source_provider or source_key) == "spotify" else {})
    links = _recover_archived_links(
        songs, source_key, target, sp_tracks, links)
    target.prefetch(sp_tracks, cache)
    expected_by_source = {
        source_id: set(target_ids)
        for source_id, target_ids in target.expected_ids(sp_tracks, links, cache).items()
    }
    # Aggregate rows remember the physical ids supplied by every constituent
    # provider. A same-provider merge can therefore prove membership directly
    # instead of searching its own catalog, and a duplicate seen in several
    # sources can use whichever copy belongs to this destination.
    target_provider = getattr(target, "provider", None) or target.source
    for track in sp_tracks:
        provider_ids = track.get("_provider_ids") or {}
        direct_id = provider_ids.get(target.source)
        if direct_id is None:
            direct_id = provider_ids.get(target_provider)
        if direct_id is not None and track.get("id"):
            expected_by_source.setdefault(track["id"], set()).add(direct_id)
    # Membership may be provable where no portable track id exists (an Apple
    # entry of a delisted release); fakes and older adapters fall back.
    member_id = getattr(target, "membership_id", None) or target.track_id
    membership_only = getattr(target, "is_membership_only_id", None) or (lambda _target_id: False)
    pass_date = today or datetime.date.today()
    # A saved original-song match is a deliberate cross-version link: it counts
    # as this source track's expected id, and the version check is skipped for
    # that exact (source id, target id) pair ("trusted"). This holds whether or
    # not the option is on now, so switching it off never removes a song. Only
    # originals that are actually on the destination are seeded here; one that
    # is missing goes through the add loop below like any other track.
    present_by_str = {}
    for entry in tgt_tracks:
        if (target_id := member_id(entry)) is not None:
            present_by_str.setdefault(str(target_id), target_id)
    trusted = set()
    for track in sp_tracks:
        if not track.get("id"):
            continue
        orig_tid = _original_for(target, track, cache, pass_date, search=False,
                                 membership_only=membership_only)
        if orig_tid is not None and str(orig_tid) in present_by_str:
            expected_by_source.setdefault(track["id"], set()).add(present_by_str[str(orig_tid)])
            trusted.add((track["id"], str(orig_tid)))
    to_add, to_remove = compute_diff(
        sp_tracks, tgt_tracks, expected_by_source, member_id, trusted=trusted
    )
    filtered_out = []
    if release_days:
        eligible = _release_window(((track, track) for track in to_add), release_days, pass_date, tag)
        eligible_ids = {id(track) for track in eligible}
        filtered_out = [track for track in to_add if id(track) not in eligible_ids]
        to_add = eligible
    if to_add:
        log_note(f"resolving {len(to_add)} new track(s) on {target.name}...", tag=tag)

    # Resolve additions to target ids, preserving the oldest-first order.
    entries_by_id = {}
    for entry in tgt_tracks:
        if (target_id := member_id(entry)) is not None:
            entries_by_id.setdefault(str(target_id), []).append(entry)
    present = set(entries_by_id)
    additions, not_found, new_links, methods, disputed = [], [], {}, {}, []
    rejected_link_ids = set()
    originals_covered = 0
    covered_by_queued = {}  # str(target id) -> original-matched tracks relying on a queued add
    stopped_early = False
    deferred = 0
    for i, track in enumerate(to_add, 1):
        if should_continue and should_continue() != "run":
            stopped_early = True  # Pause/Stop — defer the rest; keep the pass "not clean" below
            break
        label = f"{track['name']} - {', '.join(track['artists'])}"
        tid = (track.get("_provider_ids") or {}).get(target.source)
        method = "source id" if tid else None
        if not tid:
            tid = links.get(track.get("id"))
            method = "link" if tid else None
        try:
            manual_resolver = getattr(target, "manual_resolution", None)
            manual = manual_resolver(track, cache) if manual_resolver else None
            if manual:
                # Apple can read a catalog song back under a library-only id.
                # Keep that local match when the chosen catalog recording is
                # independently confirmed. A different choice still takes effect.
                manual_already_present = (
                    membership_only(tid) and str(tid) in entries_by_id
                    and manual[0] in expected_by_source.get(track.get("id"), ())
                )
                if not manual_already_present:
                    tid, method = manual
            elif tid:
                validator = getattr(target, "validate_link", None)
                if validator:
                    tid, method = validator(track, tid, cache)
            if tid and membership_only(tid) and str(tid) not in present:
                # Such an id only proves an entry that is already here. This
                # resource lacks that entry, so resolve a catalog id instead.
                tid, method = None, None
            if not tid:
                is_unusable = (
                    track.get("unavailable")
                    or (track.get("_raw") or {}).get("unavailable")
                    or not str(track.get("name") or "").strip()
                )
                if not is_unusable:
                    tid, method = target.resolve(track, cache)
                    if tid and membership_only(tid) and str(tid) not in present:
                        tid, method = None, None
                    if not tid and match_originals and track.get("id"):
                        orig_tid = _original_for(
                            target, track, cache, pass_date, search=True,
                            membership_only=membership_only, label=label, tag=tag,
                        )
                        if orig_tid:
                            tid, method = orig_tid, "original"
        except TargetAuthError:
            raise
        except TargetTransientError as e:
            # The destination appends, so allowing a later source track to
            # pass a throttled one would permanently invert date-added
            # order. Apply only the resolved prefix and resume here later.
            stopped_early = True
            deferred += len(to_add) - i + 1
            retry = (f"; provider requested about {e.retry_after:g}s" if e.retry_after is not None else "")
            log_warn(
                f"resolve temporarily blocked at {label}: {e}{retry}; "
                f"deferring this track and {len(to_add) - i} later track(s) to preserve order",
                tag=tag,
            )
            break
        except Exception as e:
            log_warn(f"resolve failed: {label}: {e!r}", tag=tag)
            tid, method = None, None
        if len(to_add) > 25 and i % 25 == 0:
            log_note(f"  ...resolved {i}/{len(to_add)}", tag=tag)
        if not tid:
            not_found.append(track)
            continue
        existing = entries_by_id.get(str(tid), [])
        is_trusted = method == "original" or (track.get("id"), str(tid)) in trusted
        if existing and not is_trusted and not any(recording_metadata_compatible(track, entry) for entry in existing):
            # The matched entry's own metadata (a length over the tolerance, say)
            # rules out this source track, so the diff below would remove it while
            # "already present" skipped the add: a remove-and-re-add loop. The
            # source track stays unresolved and the entry is kept as uncertain.
            not_found.append(track)
            disputed.extend((entry, track) for entry in existing)
            continue
        if method == "original":
            # One copy of the original serves every upload of it. `present`
            # also holds ids queued earlier in this pass, so a second upload
            # (or the real song resolving to the same id) adds nothing more.
            tid_str = str(tid)
            tid = present_by_str.get(tid_str, tid)
            expected_by_source.setdefault(track["id"], set()).add(tid)
            trusted.add((track["id"], tid_str))
            if tid_str in present:
                originals_covered += 1
                if tid_str not in present_by_str:
                    covered_by_queued.setdefault(tid_str, []).append(track)
                continue
        elif track.get("id"):
            if not membership_only(tid):
                new_links[track["id"]] = tid
            # A resolver can prove that a source row is already present under a
            # destination id even when their displayed metadata differs. Carry
            # that same-pass evidence into both removal protection and the
            # chronology snapshot; otherwise the present row is omitted from a
            # recovered suffix and can wind up older than the repaired gap.
            expected_by_source.setdefault(track["id"], set()).add(tid)
        if str(tid) not in present:
            method = method or "search"
            additions.append((tid, label, method, track))
            present.add(str(tid))
            methods[method] = methods.get(method, 0) + 1
        else:
            # The real song outranks an upload that queued its original first:
            # the one addition now stands for the real song (as in reconcile).
            queued = next((i for i, item in enumerate(additions)
                           if str(item[0]) == str(tid) and item[2] == "original"), None)
            if queued is not None:
                upload = additions.pop(queued)[3]
                method = method or "search"
                # Written at the real song's place in source order, not the upload's.
                additions.append((tid, label, method, track))
                methods["original"] -= 1
                if not methods["original"]:
                    del methods["original"]
                methods[method] = methods.get(method, 0) + 1
                originals_covered += 1
                covered_by_queued.setdefault(str(tid), []).append(upload)
    # A provider miss can be provisional (catalog throttling, regional indexing,
    # or a temporarily stale search result). Do not mark the source snapshot
    # complete while anything is unresolved; a later scheduled pass must get a
    # chance to fill it even when Spotify itself has not changed.
    guard = stopped_early or bool(not_found)
    # Re-evaluate the destructive side with ids learned while resolving. The
    # original diff intentionally knew only durable/cache evidence, so without
    # this pass an existing metadata-drifted row could still be removed after
    # its identity had just been proven above.
    _unused_additions, to_remove = compute_diff(
        sp_tracks, tgt_tracks, expected_by_source, member_id, trusted=trusted
    )
    ordered_source = tracks_oldest_first(sp_tracks)
    current_by_source = _ordered_current_matches(
        ordered_source, tgt_tracks, expected_by_source, member_id, trusted=trusted
    )
    favorite_check = getattr(target, "is_favorite_tracks_resource", None)
    is_favorite_resource = (
        favorite_check(tgt_playlist) if favorite_check is not None
        else tgt_playlist.get("_kind") == "liked_tracks"
    )
    can_replay = callable(getattr(target, "replay_chronology", None)) and not is_favorite_resource
    replay_write_cost = getattr(target, "chronology_replay_write_cost", len)
    additions, chronology_replay, cap_deferred, full_write_cost = _fit_chronology_writes(
        [id(track) for track in ordered_source],
        current_by_source,
        additions,
        lambda item: id(item[3]),
        max_adds,
        replay_write_cost=replay_write_cost,
        can_replay=can_replay,
        preserve_chronology=can_replay,
        order_evidence={id(track): track_addition_order_key(track, playlist_position=position)
                        for position, track in enumerate(ordered_source)},
    )
    chronology_replayed = sum(1 for _target_id, original in chronology_replay
                              if original is not None)
    if cap_deferred:
        deferred += cap_deferred
        guard = True
        if full_write_cost > max_adds and can_replay:
            log_warn(
                f"preserving Recently Added order would require {full_write_cost} ordered writes; "
                f"--max-adds={max_adds}, deferring {cap_deferred} addition(s)",
                tag=tag,
            )
        else:
            log_warn(
                f"{len(additions) + cap_deferred} additions exceed --max-adds={max_adds}; "
                f"deferring {cap_deferred} to next pass",
                tag=tag,
            )
    if chronology_replay:
        log_note(
            f"replaying {chronology_replayed} newer track(s) after {len(additions)} recovered "
            "addition(s) to preserve Recently Added order",
            tag=tag,
        )
    methods = {}
    for _tid, _label, method, _track in additions:
        methods[method] = methods.get(method, 0) + 1

    removals, uncertain_matches = match_unresolved_removals(to_remove, not_found + filtered_out)
    disputed_ids = {id(entry) for entry, _track in disputed}
    uncertain_matches += [pair for pair in disputed if any(pair[0] is track for track in removals)]
    removals = [track for track in removals if id(track) not in disputed_ids]
    held = [existing for existing, _unresolved in uncertain_matches]
    removals_skipped, held_back = 0, []
    incomplete_metadata = any(
        track.get("_metadata_incomplete")
        or (track.get("_raw") or {}).get("_metadata_incomplete")
        or track.get("unavailable")
        or (track.get("_raw") or {}).get("unavailable")
        for track in sp_tracks
    )
    empty_source = not sp_tracks and tgt_tracks and not allow_empty_source
    catalog_checks, delisted, delisted_from = None, [], set()
    if catalog_peers and check_key and max_removals > 0 and not (
            incomplete_metadata or empty_source):
        # A mirror track loses its source match when the user deletes it there,
        # or when the source catalog drops it. Only the first is a removal. A
        # saved answer is reused while the track stays a removal candidate.
        saved = archive.get_catalog_checks(songs, check_key, target.source)
        contributors = (_contributors_by_key(songs, source_key)
                        if len(catalog_peers) > 1 and removals else {})
        catalog_checks, offered_removals, unverified = {}, [], []
        uploads_by_original = _uploads_by_original(cache)
        for track in removals:
            raw_ref = target.track_id(track)
            ref = None if raw_ref is None else str(raw_ref)
            uploads = uploads_by_original.get(ref)
            offered = saved.get(ref)
            if offered is False and uploads:
                offered = None  # an answer saved about the original itself; ask again below
            if offered is None:
                offered, refused_by = _sources_offer(track, catalog_peers, contributors)
                if offered is not True and uploads:
                    # An original stands in for the upload(s) it replaced, and
                    # the source may never have had the original itself: ask
                    # about those uploads instead.
                    answers = [_sources_offer(probe, catalog_peers, contributors) for probe in uploads]
                    refused_by = set().union(*(names for _offered, names in answers))
                    offered = (False if any(o is False for o, _n in answers)
                               else None if any(o is None for o, _n in answers) else True)
                if offered is False:
                    delisted.append(track)
                    delisted_from.update(refused_by)
            if offered is None:
                unverified.append(track)
                continue
            if ref is not None:
                catalog_checks[ref] = offered
            if offered:
                offered_removals.append(track)
        removals = offered_removals
        if unverified:
            log_warn(f"could not check {len(unverified)} track(s) against the {source_name} catalog; "
                     "holding their removal this pass", tag=tag)
            removals_skipped, guard = removals_skipped + len(unverified), True
        if delisted:
            log_note(f"{name}: {len(delisted)} track(s) left {', '.join(sorted(delisted_from))} because "
                     f"the catalog no longer offers them; keeping them on {target.name}", tag=tag)
    if incomplete_metadata and removals:
        log_warn(
            "source recordings have incomplete metadata; holding destination removals this pass",
            tag=tag,
        )
        removals_skipped, removals, guard = len(removals), [], True
    elif empty_source:
        log_warn(f"{source_name} returned 0 tracks but {target.name} has {len(tgt_tracks)}; skipping all removals this pass", tag=tag)
        removals, guard = [], True
    elif len(removals) > max_removals:
        if max_removals == 0:
            log_warn(f"{len(removals)} removals detected; removal mirroring is off "
                     "(max removals = 0) — kept everywhere, raise the cap on this sync to apply", tag=tag)
            held_back = held_removals(target.name, name, removals, max_removals)
            removals_skipped, removals, guard = len(removals), [], True
        elif drain_removals:
            log_warn(f"draining removals — applying {max_removals} now, {len(removals) - max_removals} next pass", tag=tag)
            removals, guard = removals[:max_removals], True
        else:
            log_warn(f"{len(removals)} removals exceed --max-removals={max_removals}; held back "
                     "(enable 'apply large removals' on this sync to drain them)", tag=tag)
            held_back = held_removals(target.name, name, removals, max_removals)
            removals_skipped, removals, guard = len(removals), [], True

    if execute:
        if additions or removals:
            # Invalidate before the first provider write: a batched/ordered add
            # can partially land before a transient exception. A cached ledger
            # must never survive with the pre-write contents in that case.
            playlist_id = _resource_id(target, tgt_playlist)
            if playlist_id is not None:
                archive.invalidate_playlist_detail_cache(
                    songs, target.source, playlist_id
                )
        if additions:
            if chronology_replay:
                result = target.replay_chronology(tgt_playlist, chronology_replay)
            else:
                result = _resource_call(
                    target,
                    "resource_add",
                    "add",
                    tgt_playlist,
                    [tid for tid, _, _, _ in additions],
                )
            additions, existing, rejected = _split_add_results(additions, result, lambda item: item[0])
            if rejected:
                rejected_tracks = [track for _tid, _label, _method, track in rejected]
                rejected_target_ids = {str(tid) for tid, _label, _method, _track in rejected}
                rejected_source_ids = {
                    source_id for source_id, target_id in new_links.items()
                    if str(target_id) in rejected_target_ids
                }
                rejected_track_ids = {
                    track.get("id") for track in rejected_tracks if track.get("id")
                }
                not_found.extend(rejected_tracks)
                not_found.extend(
                    track for track in to_add
                    if track.get("id") in rejected_source_ids
                    and track.get("id") not in rejected_track_ids
                )
                # An original the provider refuses must not stay a cached hit
                # (it would be retried and hold removals on every pass), and the
                # uploads that relied on that queued copy are missing too.
                for rejected_tid, _label, rejected_method, rejected_track in rejected:
                    relying = covered_by_queued.pop(str(rejected_tid), [])
                    originals_covered -= len(relying)
                    not_found.extend(relying)
                    for track in relying + ([rejected_track] if rejected_method == "original" else []):
                        _forget_original(target, track, cache, pass_date)
                guard = True
                for source_id in rejected_source_ids:
                    new_links.pop(source_id, None)
                    rejected_link_ids.add(source_id)
                if removals:
                    held.extend(removals)
                    removals = []
            if existing or rejected:
                methods = {}
                for _tid, _label, method, _track in additions:
                    methods[method] = methods.get(method, 0) + 1

    for _, label, method, _track in additions:
        log_add(f"{label}  {paint('(' + method + ')', 'grey')}", dry=not execute, tag=tag)
    for track in removals:
        log_remove(f"{track['name']} - {track_artist(track)}", dry=not execute, tag=tag)
    for track in held:
        log_hold(f"kept (no {target.name} match for its {source_name} twin): "
                 f"{track['name']} - {track_artist(track)}", tag=tag)
    for track in not_found:
        log_miss(f"not on {target.name}: {track['name']} - {', '.join(track['artists'])}", tag=tag)

    applied_removals = []
    if execute:
        if (source_provider or source_key) == "spotify":
            actual_id = getattr(target, "added_id", lambda target_id: target_id)
            archive.delete_links(songs, target.source, rejected_link_ids)
            archive.set_links(
                songs,
                target.source,
                {source_id: actual_id(target_id)
                 for source_id, target_id in new_links.items()},
            )
        for track in removals:
            outcome = _resource_call(target, "resource_remove", "remove", tgt_playlist, track)
            if outcome is not False:
                applied_removals.append(track)
            else:
                removals_skipped += 1
                guard = True
    elif (source_provider or source_key) == "spotify":
        # A dry run may still warm proven cross-provider mappings, but there is
        # no write-time provider repair to account for.
        archive.set_links(songs, target.source, new_links)

    executed_removals = applied_removals if execute else removals
    if execute and catalog_checks is not None:
        removed_refs = {str(target.track_id(track)) for track in executed_removals}
        archive.set_catalog_checks(songs, check_key, target.source, {
            ref: offered for ref, offered in catalog_checks.items() if ref not in removed_refs})
    originals_added = methods.get("original", 0)
    via = ", ".join(f"{n} {m}" for m, n in sorted(methods.items(), key=lambda kv: -kv[1]))
    counts = fmt_counts(
        len(additions), len(executed_removals), len(not_found), len(held), deferred,
        originals=originals_added,
    )
    log_summary(
        f"{name}: {counts}  {paint('in ' + fmt_secs(time.monotonic() - started), 'grey')}"
        + (paint(f"  via {via}", "grey") if via else ""),
        tag=tag,
    )
    change_diagnostics = []
    if delisted:
        change_diagnostics.append({
            "category": "unavailable_on_provider", "playlist": name,
            "provider": ", ".join(sorted(delisted_from)), "count": len(delisted),
            "evidence": f"left this provider, whose catalog no longer offers it; kept on {target.name}",
        })
    for existing, unresolved in uncertain_matches:
        existing_name = existing.get("name") or str(target.track_id(existing) or "")
        existing_artist = track_artist(existing)
        unresolved_artist = track_artist(unresolved)
        change_diagnostics.append({
            "category": "uncertain_match",
            "playlist": name,
            "provider": target.name,
            "count": 1,
            "evidence": (
                f'kept "{existing_name}"{f" — {existing_artist}" if existing_artist else ""}; '
                f'unresolved source track "{unresolved.get("name", "")}" — {unresolved_artist}'
            ),
        })
    return {
        "clean": execute and not guard, "added": len(additions), "removed": len(executed_removals),
        "missing": len(not_found), "held": len(held), "deferred": deferred,
        "originals": originals_added, "originals_covered": originals_covered,
        "uncertain_matches": len(uncertain_matches),
        "chronology_replayed": chronology_replayed,
        "removals_skipped": removals_skipped, "held_removals": held_back,
        "change_diagnostics": change_diagnostics,
        "target_count": len(tgt_tracks) + len(additions) - len(executed_removals),
    }


# --------------------------------------------------------------------------- #
# N-way bidirectional reconcile (SYNC_MODE=nway). Diffs every provider against
# a stored canonical snapshot so a change on ANY provider propagates to all.
# --------------------------------------------------------------------------- #

def _normalize(track, source):
    """Common cross-provider shape, keeping the raw provider dict for removal
    (which needs the relationship_id / playlistItem id / uri)."""
    artists = track.get("artists") or ([track["artist"]] if track.get("artist") else [""])
    return {
        "name": track.get("name", ""),
        "artists": artists,
        "artist": track.get("artist") or ", ".join(a for a in artists if a),
        "duration_ms": track.get("duration_ms"),
        "isrc": normalize_isrc(track.get("isrc")) or None,
        "added_at": track.get("added_at") or "",
        **({"release_date": track["release_date"]} if track.get("release_date") else {}),
        "_raw": track,
        "_source": source,
    }


def _entry_cids(target, tracks, songs, cache, key2isrc, rebindings=None, remember=False,
                learned_out=None):
    """[(canonical_id, normalized track), ...] — one per PHYSICAL entry, in
    playlist order (so a duplicate copy yields a repeated canonical id).

    Canonical precedence: direct/provider-native ISRC -> explicit reverse link
    to Spotify (and its ISRC) -> same-playlist cross-peer track_key inference -> the
    identity this same entry earned on an earlier pass -> track_key.
    Getting the same song onto ONE canonical id across providers is the crux, so
    ISRC is pulled from wherever each provider exposes it. The cookie-only
    Spotify read has no ISRC, while Apple and the other catalog peers often do;
    ``key2isrc`` is therefore built from every peer before this function runs.
    It rescues any remaining entry whose normalized keys agree, and the later
    alias fold handles conservative fuzzy metadata differences.

    The remembered identity is what makes a physical entry's id STICKY. Every
    softer step above reads provider metadata, and that metadata is mutable:
    YouTube's youtubei playlist read alternates, for one unchanging video,
    between the track's artist and its auto-generated "<artist> - Topic" channel,
    sometimes the generic "Release - Topic", which names no artist at all. Each
    flip re-keys the entry from its ISRC down to a fuzzy key, which the merge
    cannot tell apart from the user deleting the song. A provider-proven hard id
    computed now wins and refreshes the memory, so a wrong binding self-corrects
    on the next good read. Same-playlist key inference may seed an unbound entry
    but cannot overwrite proven memory; the memory otherwise covers for a read
    too degraded to derive one."""
    ids = [target.track_id(t) for t in tracks]
    known = {tid: normalize_canonical_id(cid)
             for tid, cid in archive.get_identities(songs, target.source, ids).items()}
    rev = ({} if _target_provider(target) == "spotify"
           else archive.get_reverse_links(songs, target.source, ids))
    # A remembered Spotify identity still names that exact catalog entry even
    # if its resolve-cache link was later evicted. Upgrade it through the same
    # ISRC evidence as a live reverse link instead of splitting one recording.
    spotify_ids = set(rev.values()) | {cid[2:] for cid in known.values() if cid.startswith("s:")}
    archive_sources = getattr(target, "archive_sources", None)
    spotify_sources = tuple(
        archive_sources("spotify") if callable(archive_sources) else ("spotify",)
    )
    sp_snapshots = {}
    for source in spotify_sources:
        for tid, snapshot in archive.get_snapshots(songs, source, spotify_ids).items():
            sp_snapshots.setdefault(tid, []).append(snapshot)
    if spotify_ids:
        sp_isrc = archive.get_isrcs_from_sources(
            songs, spotify_sources, spotify_ids
        )
    else:
        sp_isrc = {}
    references = archive.get_identity_snapshots(songs, spotify_sources, known.values())
    id2isrc = target.native_isrc_map(cache)  # provider-supplied track_id -> ISRC (Apple, future providers)
    history = {
        tid: {normalize_canonical_id(cid) for cid in canonical_ids}
        for tid, canonical_ids in archive.get_identity_history(
            songs, target.source, ids).items()
    }
    for tid, cid in known.items():
        history.setdefault(tid, set()).add(cid)
    out, learned = [], {}
    for playlist_position, t in enumerate(tracks):
        norm = _normalize(t, _target_provider(target))
        norm["_playlist_position"] = playlist_position
        tid = target.track_id(t)
        # The joined credit is the most specific key, so it decides first; the
        # per-artist variants are only a fallback for a peer that credits a
        # subset, or transliterates a name differently.
        keys = [track_key(norm["name"], norm["artist"]), *sorted(spotify_track_keys(norm))]
        direct_isrc = normalize_isrc(norm["isrc"])
        native_isrc = normalize_isrc(id2isrc.get(tid))
        inferred_candidates = {
            isrc for key_ in keys for isrc, candidate in key2isrc.get(key_, [])
            if recording_metadata_compatible(norm, candidate)
        }
        inferred_isrc = next(iter(inferred_candidates)) if len(inferred_candidates) == 1 else ""
        previous = known.get(tid)
        sp_id = rev.get(tid) or (previous[2:] if previous and previous.startswith("s:") else None)
        linked_isrc = normalize_isrc(sp_isrc.get(sp_id)) if sp_id else ""
        if direct_isrc:
            cid, provenance = f"i:{direct_isrc}", "direct"
        elif native_isrc:
            cid, provenance = f"i:{native_isrc}", "native"
        elif sp_id:
            cid = f"i:{linked_isrc}" if linked_isrc else f"s:{sp_id}"
            provenance = "reverse"
        elif inferred_isrc:
            cid, provenance = f"i:{inferred_isrc}", "inferred"
        else:
            cid, provenance = f"k:{track_key(norm['name'], norm['artist'])}", "soft"
        historical = sp_snapshots.get(sp_id, []) if sp_id else references.get(previous, [])
        if (not direct_isrc and not native_isrc and historical
                and not any(recording_performance_compatible(norm, ref) for ref in historical)):
            # Do not turn rejection of a stale binding into a synthetic user
            # deletion. Retain its baseline identity but mark the read untrusted
            # until native evidence can migrate it or its mapping is corrected.
            norm["_identity_conflict"] = True
            out.append((previous or cid, norm))
            continue
        if cid.startswith("k:"):
            cid = previous or cid           # yield to whatever this entry already earned
        elif tid and previous != cid:
            if previous and not previous.startswith("k:") and provenance == "inferred":
                # A metadata-key inference can seed an unbound entry, but it is
                # not provider proof and cannot replace an established hard id.
                cid = previous
            else:
                learned[tid] = cid          # only hard ids are worth remembering
        # Track identity is provider-global but playlist baselines are scoped.
        # Replay every retained hard transition so each playlist containing the
        # stable physical id can repair its own OLD -> current baseline, even if
        # another playlist already updated track_identity to the current value.
        trusted = provenance in {"direct", "native", "reverse"}
        remembered = previous and cid == previous and not cid.startswith("k:")
        if tid and rebindings is not None and not cid.startswith("k:") and (trusted or remembered):
            for old in history.get(tid, set()):
                if old != cid and not old.startswith("k:"):
                    rebindings.setdefault(old, set()).add(cid)
        out.append((cid, norm))
    if learned_out is not None:
        learned_out.update(learned)
    if remember:
        archive.set_identities(songs, target.source, learned)
    return out


def _canonicalize(target, tracks, songs, cache, key2isrc):
    """{canonical_id: normalized track} for one provider's current tracks —
    first occurrence wins, so duplicate copies collapse to one membership."""
    out = {}
    for cid, norm in _entry_cids(target, tracks, songs, cache, key2isrc):
        out.setdefault(cid, norm)
    return out


def _unify_aliases(canon):
    """{alias_cid: winner_cid} — fold fuzzy-key (k:) canonicals into the hard
    (i:/s:) — or first k: — identity of the same song across providers.

    The same song canonicalizes differently per provider whenever hard ids are
    missing and the metadata is provider-flavored: decorated titles ("(Official
    Audio)"), partial or embellished artist credits ("Woodkid" vs "Woodkid,
    Arcane, League of Legends Music"). Left split, every alias is its own
    `desired` member that other providers appear to lack — re-added via search
    as a duplicate each pass — and a flip between aliases reads as a user
    deletion. Matching: any exact spotify_track_keys overlap, else the same
    composite-key fuzzy tolerance the one-way removal guard trusts. Hard ids
    never merge with each other — two ISRCs are two recordings. Explicit
    recording qualifiers must agree even when the fuzzy title is a subset.

    `canon` values may be {cid: norm} dicts OR per-entry (cid, norm) sequences.
    Per-entry is strictly better: one identity often spans several releases with
    DIFFERENT titles ("Song" + "Song (From ...)"), and an alias may match only
    the copy a dict fold would have dropped."""
    keysets, versions, recordings = {}, {}, {}
    for by_cid in canon.values():
        pairs = by_cid.items() if hasattr(by_cid, "items") else by_cid
        for cid, norm in pairs:
            keysets.setdefault(cid, set()).update(spotify_track_keys(norm))
            versions.setdefault(cid, set()).add(recording_version_signature(norm.get("name")))
            recordings.setdefault(cid, []).append(norm)
    soft = sorted(cid for cid in keysets if cid.startswith("k:"))
    if not soft:
        return {}
    hard = sorted((cid for cid in keysets if not cid.startswith("k:")),
                  key=lambda c: (not c.startswith("i:"), c))  # prefer an ISRC winner
    by_key = {}
    for cid in hard:
        for k in keysets[cid]:
            by_key.setdefault(k, []).append(cid)
    # For the fuzzy comparison, the "name|artist" separator must become a space
    # (left in, it fuses different neighbor tokens on each side — "legends|woodkid"
    # vs "legends|arcane" — and blocks matches on mere credit reordering), and a
    # romanized variant joins each side so cross-script copies of one song match.
    def _variants(k):
        k = k.replace("|", " ")
        return {k, romanized(k)}

    flat = {cid: set().union(*(_variants(k) for k in ks)) for cid, ks in keysets.items()}

    def compatible(left, right):
        return versions[left] == versions[right] and all(
            recording_metadata_compatible(a, b)
            for a in recordings[left] for b in recordings[right]
        )

    alias, anchors = {}, []  # anchors: surviving k: ids (matched pairwise, never chained)
    for cid in soft:
        qs = _variants(cid[2:])
        winner = next((h for k in sorted(keysets[cid]) for h in by_key.get(k, [])
                       if compatible(cid, h)), None)
        if not winner:
            winner = next((h for h in hard if any(fuzzy_in(q, flat[h]) for q in qs)
                           and compatible(cid, h)), None)
        if not winner:
            winner = next((a for a in anchors
                           if (keysets[cid] & keysets[a] or any(fuzzy_in(q, flat[a]) for q in qs))
                           and compatible(cid, a)), None)
        if winner:
            alias[cid] = winner
        else:
            anchors.append(cid)
    return alias


def _merge(prev, cur, collapsed, authority_sources=None):
    """Pure delta merge over PER-PROVIDER state. prev, cur: {source:
    set(canonical_id)} — each provider's membership after the last clean pass
    and now. collapsed: sources whose read is untrusted (skipped this pass).
    Returns (desired, {source: (add_ids, remove_ids)}). When
    ``authority_sources`` is supplied, only those providers may change desired
    membership; every other current set is a destination-only mirror.

    A canonical is REMOVED only when it leaves a provider that actually had it
    (prev[src] - cur[src]) — so a track that merely can't be matched on a
    service (never in that service's prev) is never mistaken for a deletion.
    Concurrent additions on initialized peers win over removals. Membership on
    a peer absent from `prev` is bootstrap state, not a user addition, so it
    joins the initial union but cannot resurrect an established removal."""
    contributors = set(cur) if authority_sources is None else set(authority_sources)
    adds, bootstrap, removes = set(), set(), set()
    for src, ids in cur.items():
        if src in collapsed or src not in contributors:
            continue  # untrusted read contributes neither adds nor removes
        if src not in prev:
            bootstrap |= ids
            continue
        adds |= ids - prev[src]
        removes |= prev[src] - ids
    removes -= adds
    previous_authority_sets = [ids for src, ids in prev.items() if src in contributors]
    union_prev = set().union(*previous_authority_sets) if previous_authority_sets else set()
    desired = (union_prev | adds | bootstrap) - removes
    plan = {src: (desired - ids, ids - desired) for src, ids in cur.items()}
    return desired, plan


def _without(state, hidden):
    return {src: ids - hidden.get(src, set()) for src, ids in state.items()}


def _addition_order_by_cid(peers, per_entry, prev, cur, collapsed, alias,
                           authority_sources=None):
    """Choose deterministic ordering evidence from each track's origin peer.

    Reconcile membership is intentionally set-based, so plan iteration cannot
    carry playlist order. Prefer entries newly seen on an initialized peer (or
    every entry on a bootstrap peer); for backlog repair, fall back to any
    trusted current peer. Date-added wins when present, otherwise peer rank and
    the entry's source-playlist position preserve a stable order.
    """
    contributors = ({peer.source for peer in peers} if authority_sources is None
                    else set(authority_sources))
    source_rank = {peer.source: rank for rank, peer in enumerate(peers)}
    all_evidence, origin_evidence = {}, {}
    for peer in peers:
        source = peer.source
        if source in collapsed:
            continue
        introduced = cur[source] - prev.get(source, set())
        for raw_cid, norm in per_entry[source]:
            cid = alias.get(raw_cid, raw_cid)
            order = track_addition_order_key(
                norm,
                source_rank=source_rank[source],
                playlist_position=norm.get("_playlist_position", 0),
            )
            all_evidence.setdefault(cid, []).append(order)
            if source in contributors and cid in introduced:
                origin_evidence.setdefault(cid, []).append(order)
    return {
        cid: min(origin_evidence.get(cid) or evidence)
        for cid, evidence in all_evidence.items()
    }


def _contributors_by_key(songs, source_key):
    """{title|artist key: provider keys} from the archived source snapshots.

    A merged row records the providers it came from in ``_provider_ids``, and
    its last archived copy survives after it leaves the union.
    """
    index = {}
    for track in archive.get_song_history(songs, source_key):
        providers = set(track.get("_provider_ids") or ())
        artists = track.get("artists") or [track.get("artist") or ""]
        for key in spotify_track_keys({"name": track.get("name") or "", "artists": artists}):
            index.setdefault(key, set()).update(providers)
    return index


def _sources_offer(track, catalog_peers, contributors):
    """(offered, refusing peer names) across the sources a track came from.

    A track is a removal only when every source it came from still offers it.
    A source that no longer offers it did not delete it, so the track stays
    (False). Otherwise an unanswered check holds the removal (None). When the
    archive does not know the sources, every source is asked.
    """
    artists = track.get("artists") or [track.get("artist") or ""]
    keys = spotify_track_keys({"name": track.get("name") or "", "artists": artists})
    known = set().union(*(contributors.get(key, set()) for key in keys)) & set(catalog_peers)
    answers = [(peer, _catalog_offers(peer, track, cache))
               for provider, (peer, cache) in sorted(catalog_peers.items())
               if not known or provider in known]
    refused = {peer.name for peer, offered in answers if offered is False}
    if refused:
        return False, refused
    if any(offered is None for _peer, offered in answers):
        return None, set()
    return True, set()


def _catalog_offers(peer, norm, cache):
    """Whether this provider's catalog still offers a song that left its playlist.

    True means a user removed an available song, so the absence is a deletion.
    False means the catalog no longer finds it, as with a delisted song, so the
    absence is not a deletion. None means the check failed and proves nothing.
    A provider with neither catalog search nor resolve cannot be asked, so its
    absences stay plain deletions (True) instead of being held forever.
    This asks only whether the catalog has the same title and artist (or ISRC):
    ``norm`` may come from another provider whose duration differs from this
    provider's copy, which a resolve match would reject. The search bypasses the
    resolve cache, whose old match may name a delisted id, while a manual
    mapping stays authoritative.
    """
    if norm is None:
        return True  # no provider still has it, so there is nothing to protect
    manual = getattr(peer, "manual_resolution", None)
    if manual is not None and cache is not None and manual(norm, cache):
        return True
    title = norm.get("name") or ""
    artists = norm.get("artists") or [norm.get("artist") or ""]
    wanted = spotify_track_keys({"name": title, "artists": artists})
    isrc = normalize_isrc(norm.get("isrc"))
    try:
        searched = True
        try:
            for query in dict.fromkeys([f"{title} {artists[0]}".strip(), title]):
                for candidate in peer.search_candidates(query, limit=20):
                    candidate_artists = candidate.get("artists") or [candidate.get("artist") or ""]
                    keys = spotify_track_keys({"name": candidate.get("name") or "", "artists": candidate_artists})
                    if keys & wanted or (isrc and normalize_isrc(candidate.get("isrc")) == isrc):
                        return True
        except (AttributeError, NotImplementedError):
            searched = False
        # A search miss is weak evidence: a catalog can rank an offered song
        # past its first page. The provider's own resolver, with its own query
        # strategy, gets a fresh chance before the song is called delisted.
        if not callable(getattr(peer, "resolve", None)):
            return not searched
        fresh = {"isrc": {}, "search": {}, "manual": set(), "dirty": False}
        prefetch = getattr(peer, "prefetch", None)
        if callable(prefetch):
            prefetch([norm], fresh)
        try:
            target_id, _method = peer.resolve(norm, fresh)
        except NotImplementedError:
            return not searched
        return bool(target_id)
    except TargetAuthError:
        raise
    except Exception as exc:
        log_warn(f"{peer.name}: could not check whether {norm.get('name', '')} is still offered: {exc!r}",
                 tag=peer.tag)
        return None


def reconcile_state_key(name, *, link_key=None, authority_sources=None):
    """Stable baseline namespace for one logical reconciliation policy."""
    logical_key = link_key or name.casefold()
    if authority_sources is None:
        return logical_key
    authority_key = ",".join(sorted(set(authority_sources)))
    return f"group:{authority_key}:{logical_key}"


def _archive_sources_for_peer(peer):
    """Archive namespaces that can identify a catalog entry for ``peer``."""
    sources = [peer.source]
    archive_sources = getattr(peer, "archive_sources", None)
    if callable(archive_sources) and getattr(peer, "catalog_ids_global", True):
        for alt in archive_sources(_target_provider(peer)):
            if alt and alt not in sources:
                sources.append(alt)
    return sources


def _partition_reconcile_rows(songs, peer, provider_rows):
    """Return usable rows by position, identified hidden rows, and an unknown count."""
    rows = dict(enumerate(provider_rows))
    hidden_rows = [
        (position, track)
        for position, track in rows.items()
        if not isinstance(track, dict)
        or not str(track.get("name") or "").strip()
        or track.get("unavailable")
    ]
    if not hidden_rows:
        return rows, [], 0

    hidden_ids = list(dict.fromkeys(
        tid for _, track in hidden_rows
        if isinstance(track, dict) and (tid := peer.track_id(track))
    ))
    snapshots, known_cids = {}, {}
    if songs is not None and hidden_ids:
        sources = _archive_sources_for_peer(peer)
        remaining = list(hidden_ids)
        for src in sources:
            if not remaining:
                break
            snapshots.update(archive.get_snapshots(songs, src, remaining))
            remaining = [tid for tid in remaining if tid not in snapshots]
        for src in sources:
            if not remaining:
                break
            found = archive.get_identities(songs, src, remaining)
            for tid, cid in found.items():
                known_cids.setdefault(tid, normalize_canonical_id(cid))
            remaining = [tid for tid in remaining if tid not in known_cids]

    preserved_hidden = []
    unidentified_hidden = 0
    for position, track in hidden_rows:
        tid = peer.track_id(track) if isinstance(track, dict) else None
        if tid and tid in snapshots:
            snapshot = snapshots[tid]
            # The archive is keyed by catalog track, so occurrence IDs and
            # dates belong exclusively to the current playlist response.
            rows[position] = {
                **track,
                **{field: snapshot[field] for field in (
                    "name", "artist", "artists", "album", "album_position",
                    "duration_ms", "isrc", "image",
                ) if field in snapshot},
                "unavailable": True,
            }
            continue

        del rows[position]
        if tid and tid in known_cids:
            preserved_hidden.append((position, known_cids[tid], {**track, "unavailable": True}))
        else:
            unidentified_hidden += 1
    return rows, preserved_hidden, unidentified_hidden


def reconcile(peers, name, playlists, caches, songs, *, execute, max_removals, max_adds,
              drain_removals=False, match_originals=False, should_continue=None, link_key=None,
              authority_sources=None, today=None, release_days=None):
    """Reconcile one logical playlist across provider peers.

    playlists: {source: playlist dict}; caches: {source: resolution cache}.
    With ``authority_sources=None``, every peer contributes changes (N-way).
    Otherwise only those providers contribute membership and all remaining
    peers are mirrors. The first pass under a new authority set establishes a
    separate baseline and refuses destructive writes.
    `link_key`, when given (explicit pairing), addresses the canonical snapshot
    state so differently-named paired playlists share one logical identity;
    otherwise the casefolded display name is used (implicit same-name pairing).
    Returns a stats dict; `clean` is True when every side applied with no guard
    tripped. Held changes retain removal evidence while recording newly observed
    membership, so an old addition cannot override a later user deletion."""
    authorities = None if authority_sources is None else frozenset(authority_sources)
    peer_sources = {p.source for p in peers}
    if authorities is not None:
        if len(authorities) < 2:
            raise ValueError("authoritative reconciliation needs at least two authorities")
        missing_authorities = authorities - peer_sources
        if missing_authorities:
            raise ValueError(
                "authoritative reconciliation is missing peers: "
                + ", ".join(sorted(missing_authorities))
            )
    key = reconcile_state_key(name, link_key=link_key, authority_sources=authorities)
    started = time.monotonic()
    peer_names = {p.source: p.name for p in peers}
    diagnostics = []
    identity_changes = 0
    read_anomalies = 0
    initialized = {p.source for p in peers if archive.has_playlist_state(songs, key, p.source)}
    physical_playlist_ids = {}
    replaced_sources = set()
    for p in peers:
        physical_id = _resource_id(p, playlists[p.source])
        if physical_id is None:
            continue
        physical_id = str(physical_id)
        physical_playlist_ids[p.source] = physical_id
        previous_physical_id = archive.get_playlist_physical_id(songs, key, p.source)
        if p.source in initialized and previous_physical_id and previous_physical_id != physical_id:
            replaced_sources.add(p.source)
            diagnostics.append({
                "category": "playlist_recreated", "playlist": name, "provider": p.name,
                "count": 1,
                "evidence": (
                    f"provider playlist id changed from {previous_physical_id} to {physical_id}; "
                    "this side is re-establishing its baseline"
                ),
            })
            log_note(
                f"{name}: {p.name} playlist was recreated ({previous_physical_id} -> {physical_id}); "
                "re-establishing that baseline",
                tag=p.tag,
            )
    initialized -= replaced_sources
    # Missing keys deliberately mean "bootstrap peer" to _merge. Keeping an
    # initialized empty set in the mapping is why playlist_state_meta exists.
    prev = {p.source: {normalize_canonical_id(cid) for cid in
                       archive.get_playlist_state(songs, key, p.source)}
            for p in peers if p.source in initialized}

    canon = {}         # source -> {canonical_id: normalized track}
    per_entry = {}     # source -> [(canonical_id, norm)] for EVERY physical entry
    rebindings = {}    # source -> old hard id -> new hard ids for stable physical entries
    learned_identities = {}  # source -> physical id -> newly proven hard canonical id
    present = {}       # source -> set of ALL current target ids (not canonical-deduped)
    key2isrc = {}      # track_key -> [(ISRC, metadata)], retaining conflicting recordings for validation
    positioned_by_source = {}
    preserved_hidden_by_source = {}
    unidentified_hidden_by_source = {}
    unreadable = {}
    for p in peers:
        try:
            provider_rows = _resource_call(
                p, "resource_tracks", "playlist_tracks", playlists[p.source]
            )
            if enrich := getattr(p, "enrich_isrcs", None):
                enrich(provider_rows, should_continue=should_continue)
        except Exception as e:
            # Only a mirror can be skipped. Every N-way peer contributes
            # membership, as does an authority, so losing one of those reads
            # loses information the pass needs and must still fail closed.
            if authorities is None or p.source in authorities:
                raise
            unreadable[p.source] = f"{p.name} mirror read failed: {e}"
            positioned_by_source[p.source] = {}
            preserved_hidden_by_source[p.source] = []
            unidentified_hidden_by_source[p.source] = 0
            present[p.source] = set()
            log_warn(f"{p.name}/{name}: playlist read failed ({e!r}); "
                     "syncing the other providers without it", tag=p.tag)
            continue
        positioned, preserved_hidden, unidentified_hidden = _partition_reconcile_rows(
            songs, p, provider_rows
        )
        if unidentified_hidden:
            log_warn(
                f"{p.name}/{name}: ignored {unidentified_hidden} malformed playlist "
                f"entr{'y' if unidentified_hidden == 1 else 'ies'} without a usable title",
                tag=p.tag,
            )
        positioned_by_source[p.source] = positioned
        raw = positioned.values()
        preserved_hidden_by_source[p.source] = preserved_hidden
        unidentified_hidden_by_source[p.source] = unidentified_hidden
        archive.upsert_many(songs, p.source, raw)
        archive.record_order(songs, key, p.source,
                             [[p.track_id(t), t.get("name", ""),
                               t.get("artist") or ", ".join(t.get("artists") or [])] for t in raw])
        present[p.source] = (
            {p.track_id(t) for t in raw if p.track_id(t)}
            | {p.track_id(t) for _position, _cid, t in preserved_hidden if p.track_id(t)}
        )

    # Read every peer before assigning identities. Tracks still missing native
    # ISRCs can learn them from exact title/artist keys in this same snapshot,
    # without making peer ordering part of correctness.
    for p in peers:
        native = p.native_isrc_map(caches[p.source])
        for track in positioned_by_source[p.source].values():
            norm = _normalize(track, _target_provider(p))
            isrc = normalize_isrc(norm.get("isrc") or native.get(p.track_id(track)))
            if isrc:
                for key_ in spotify_track_keys(norm):
                    key2isrc.setdefault(key_, []).append((isrc, norm))

    for p in peers:
        positioned = positioned_by_source[p.source]
        changes, learned = {}, {}
        entries = _entry_cids(
            p, positioned.values(), songs, caches[p.source], key2isrc,
            rebindings=changes, remember=False, learned_out=learned)
        for position, (_cid, norm) in zip(positioned, entries, strict=True):
            norm["_playlist_position"] = position
        for position, hidden_cid, hidden_track in preserved_hidden_by_source[p.source]:
            norm = _normalize(hidden_track, _target_provider(p))
            norm["_playlist_position"] = position
            norm["_hidden_placeholder"] = True
            entries.append((hidden_cid, norm))
        per_entry[p.source] = entries
        if changes:
            rebindings[p.source] = changes
        if learned:
            learned_identities[p.source] = learned
        fold = {}
        for cid, norm in per_entry[p.source]:
            fold.setdefault(cid, norm)  # first occurrence wins (dedupe within a provider)
        canon[p.source] = fold

    # One identity per song: fold provider-flavored aliases together BEFORE any
    # membership math, and map the stored baseline through the same table so a
    # retired alias is never mistaken for a deletion. Unification sees every
    # PHYSICAL entry's keys — an identity spanning differently-titled releases
    # must expose all of their names for aliases to land on.
    conflicting_sources = {
        source: sum(bool(norm.get("_identity_conflict")) for _cid, norm in entries)
        for source, entries in per_entry.items()
        if any(norm.get("_identity_conflict") for _cid, norm in entries)
    }
    alias = _unify_aliases({src: [(cid, norm) for cid, norm in entries
                                if not norm.get("_identity_conflict")
                                and not norm.get("_hidden_placeholder")]
                            for src, entries in per_entry.items()})
    conflicting_cids = {alias.get(cid, cid) for entries in per_entry.values()
                        for cid, norm in entries if norm.get("_identity_conflict")}
    # An entry with only a soft key (an ISRC-less Spotify read, say) reaches a
    # hard id only through the copy it folds into. Remember that id, as an
    # inferred ISRC is remembered, so deleting the other copy reads as an
    # absence there instead of turning this entry into a "new" song. It only
    # seeds an entry with no identity; proven ids still replace it.
    for p in peers:
        for raw_cid, norm in per_entry[p.source]:
            hard = alias.get(raw_cid, raw_cid)
            tid = p.track_id(norm["_raw"])
            if tid and raw_cid.startswith("k:") and not hard.startswith("k:"):
                learned_identities.setdefault(p.source, {}).setdefault(tid, hard)
    if alias:
        for src, by_cid in canon.items():
            merged = {}
            for cid, norm in by_cid.items():
                merged.setdefault(alias.get(cid, cid), norm)
            canon[src] = merged
        prev = {src: {alias.get(cid, cid) for cid in ids} for src, ids in prev.items()}
    checks = {
        p.source: {alias.get(cid, cid): offered for cid, offered in
                   ((normalize_canonical_id(raw), offered)
                    for raw, offered in archive.get_catalog_checks(songs, key, p.source).items())}
        for p in peers
    }
    unavailable = {src: {cid for cid, offered in found.items() if not offered}
                   for src, found in checks.items()}
    offered_deletions = {src: {cid for cid, offered in found.items() if offered}
                         for src, found in checks.items()}
    newly_unavailable = {}
    # Destination membership indexes retain the current canonical id, not just
    # a yes/no match. If an existing entry satisfies a planned add, that exact
    # entry must be protected from removal later in the same provider pass.
    present_cids_by_key = {}
    present_recordings, present_cids_by_tid = {}, {}
    for p in peers:
        src, by_key, by_name, by_tid = p.source, {}, {}, {}
        for cid, norm in per_entry[src]:
            cid = alias.get(cid, cid)
            if not norm.get("_hidden_placeholder"):
                for track_match_key in spotify_track_keys(norm):
                    by_key.setdefault(track_match_key, set()).add(cid)
                by_name.setdefault(catalog_name(norm["name"]), []).append((cid, norm))
            tid = p.track_id(norm["_raw"])
            if tid:
                by_tid.setdefault(tid, set()).add(cid)
        present_cids_by_key[src] = by_key
        present_recordings[src] = by_name
        present_cids_by_tid[src] = by_tid
    cur = {src: set(m) for src, m in canon.items()}

    repr_ = {}  # canonical_id -> representative track (peers are ordered spotify-first for ISRC-rich reprs)
    for p in peers:
        for cid, norm in canon[p.source].items():
            if not norm.get("_identity_conflict") and not norm.get("_hidden_placeholder"):
                repr_.setdefault(cid, norm)

    collapsed = set(unreadable)
    read_failures = []
    for source, count in conflicting_sources.items():
        read_anomalies += count
        diagnostics.append({
            "category": "conflicting_identity", "playlist": name,
            "provider": peer_names.get(source, source), "count": count,
            "evidence": "historical matches conflict with current performer or duration; those recordings are held",
        })
        log_warn(f"{name}: {source} has {count} historical recording conflict(s); "
                 "holding those recordings until their identities can be verified", tag="sync")
    for source, reason in unreadable.items():
        read_anomalies += 1
        read_failures.append({"playlist": name, "error": reason})
        diagnostics.append({
            "category": "mirror_read_failed", "playlist": name,
            "provider": peer_names.get(source, source), "count": 1,
            "evidence": "the provider playlist could not be read; changes ignored",
        })
    for p in peers:
        if p.source in collapsed:
            continue
        base = prev.get(p.source, set())
        if base and (not cur[p.source] or len(cur[p.source]) < COLLAPSE_FRACTION * len(base)):
            collapsed.add(p.source)
            read_anomalies += 1
            diagnostics.append({
                "category": "incomplete_read", "playlist": name, "provider": p.name,
                "count": max(0, len(base) - len(cur[p.source])),
                "evidence": f"read {len(cur[p.source])} of {len(base)} baseline identities; changes ignored",
            })
            log_warn(f"{name}: {p.name} read {len(cur[p.source])} vs baseline {len(base)} — "
                     "ignoring its removals this pass", tag=p.tag)

    # A stable provider track id changing hard identity is a correction to that
    # source's history, not evidence that the user removed one entry and added
    # another. Apply only unambiguous, retired, provider-proven transitions from
    # trusted reads. Persist the repaired baseline and newly learned identities
    # atomically, after every provider read has succeeded.
    retired_by_source = {}
    related = {}
    for src, changes in rebindings.items():
        if src in collapsed:
            continue
        retired = {old: news for old, news in changes.items()
                   if old in prev.get(src, set()) and old not in cur[src]}
        retired_by_source[src] = retired
        # Another track can still supply the old ID after this track changes.
        # That transition connects conflicts even though it cannot repair a baseline.
        for old, news in changes.items():
            related.setdefault(old, set()).update(news)
            for cid in news:
                related.setdefault(cid, set()).add(old)
        splits = [old for old, news in retired.items() if len(news) > 1]
        if splits:
            conflicting_cids.update(splits)
            read_anomalies += len(splits)
            diagnostics.append({
                "category": "ambiguous_identity", "playlist": name,
                "provider": peer_names.get(src, src), "count": len(splits),
                "evidence": "a retired identity has multiple current recordings; their membership is held",
            })
            choices = sum(len(retired[old]) for old in splits)
            log_warn(
                f"{name}: {src} exposed {len(splits)} ambiguous stable identity split(s) "
                f"across {choices} candidates - holding the affected recordings",
                tag="sync",
            )

    # Resolve the affected IDs across all peers before applying any repairs.
    # A transition on another peer can share an endpoint with a split.
    pending = list(conflicting_cids)
    while pending:
        for cid in related.get(pending.pop(), ()):
            if cid not in conflicting_cids:
                conflicting_cids.add(cid)
                pending.append(cid)

    baseline_repairs = {}
    for src, retired in retired_by_source.items():
        remap = {old: next(iter(news)) for old, news in retired.items()
                 if old not in conflicting_cids}
        if remap:
            prev[src] = {remap.get(cid, cid) for cid in prev[src]}
            baseline_repairs[src] = prev[src]
            count = len(remap)
            identity_changes += count
            diagnostics.append({
                "category": "identity_migration", "playlist": name,
                "provider": peer_names.get(src, src), "count": count,
                "evidence": "the provider track ID stayed the same while its canonical metadata changed",
            })
            log_repair(
                f"{name}: repaired {count} stable {peer_names.get(src, src)} track identit{'y' if count == 1 else 'ies'}",
                tag=next((p.tag for p in peers if p.source == src), "sync"),
                data={"classification": "identity_migration", "count": count,
                      "playlist": name, "provider": src},
            )
    if execute:
        trusted_learning = {src: {tid: cid for tid, cid in mapping.items() if cid not in conflicting_cids}
                            for src, mapping in learned_identities.items()
                            if src not in collapsed}
        if baseline_repairs or trusted_learning:
            archive.set_reconcile_identities(
                songs, key, baseline_repairs, trusted_learning,
                preserve_pending=conflicting_cids)

    # A single successful snapshot is still not enough evidence that a missing
    # member was intentionally deleted: a provider can return a small partial
    # page without tripping the gross-collapse ratio. On the first trusted
    # observation, retain the id in effective_cur so it neither propagates a
    # removal nor gets re-added to the apparently missing source. Only the same
    # source-local absence retained from a prior executing pass is confirmed.
    missing_by_source, first_seen_removals, confirmed_removals = {}, {}, {}
    effective_cur = {src: set(ids) for src, ids in cur.items()}
    confirmation_sources = initialized if authorities is None else initialized & authorities
    held_unidentified = False
    for src in confirmation_sources:
        if src in collapsed or src not in cur:
            continue
        pending = {
            alias.get(normalize_canonical_id(cid), normalize_canonical_id(cid))
            for cid in archive.get_pending_removals(songs, key, src)
        }
        missing = prev.get(src, set()) - cur[src] - conflicting_cids
        if missing and unidentified_hidden_by_source.get(src):
            effective_cur[src] |= missing
            held_unidentified = True
            read_anomalies += len(missing)
            hidden_count = unidentified_hidden_by_source[src]
            diagnostics.append({
                "category": "hidden_unidentified", "playlist": name,
                "provider": peer_names.get(src, src), "count": len(missing),
                "evidence": (
                    f"{hidden_count} hidden or unnamed entr{'y' if hidden_count == 1 else 'ies'} "
                    "could not be identified; removals from this provider are held"
                ),
            })
            log_warn(
                f"{peer_names.get(src, src)}/{name}: holding {len(missing)} removal(s) because "
                f"{hidden_count} hidden entr{'y' if hidden_count == 1 else 'ies'} could not be identified",
                tag=next((p.tag for p in peers if p.source == src), "sync"),
            )
            continue
        first_seen = missing - pending
        confirmed = missing & pending
        # A confirmed absence is a deletion only if this provider still offers
        # the song. A delisted song leaves this provider's baseline instead, so
        # the other providers keep it. An unanswered check stays pending, and a
        # saved answer is reused while the removal stays held. With removals off
        # nothing is deleted anyway, so no catalog is asked.
        peer = next(p for p in peers if p.source == src)
        delisted, unverified = set(), set()
        for cid in sorted(confirmed) if max_removals > 0 else ():
            offered = (True if cid in offered_deletions[src]
                       else _catalog_offers(peer, repr_.get(cid), caches[src]))
            if offered is False:
                delisted.add(cid)
            elif offered is None:
                unverified.add(cid)
            else:
                offered_deletions[src].add(cid)
        confirmed -= delisted | unverified
        first_seen |= unverified
        if delisted:
            missing -= delisted
            prev[src] = prev[src] - delisted
            newly_unavailable[src] = delisted
            diagnostics.append({
                "category": "unavailable_on_provider", "playlist": name,
                "provider": peer_names.get(src, src), "count": len(delisted),
                "evidence": "left this provider, whose catalog no longer offers it; kept on the other providers",
            })
            log_note(
                f"{name}: {len(delisted)} song(s) left {peer_names.get(src, src)} because its catalog "
                "no longer offers them; keeping them on the other providers",
                tag=peer.tag,
            )
        missing_by_source[src] = missing
        first_seen_removals[src] = first_seen
        confirmed_removals[src] = confirmed
        effective_cur[src] |= first_seen
        if first_seen:
            diagnostics.append({
                "category": "unconfirmed_absence", "playlist": name,
                "provider": peer_names.get(src, src), "count": len(first_seen),
                "evidence": "missing from one trusted snapshot; a second trusted snapshot is required",
            })
        if confirmed:
            diagnostics.append({
                "category": "confirmed_absence", "playlist": name,
                "provider": peer_names.get(src, src), "count": len(confirmed),
                "evidence": "missing from two consecutive trusted snapshots on this provider",
            })

    # Removals a write-unavailable peer still owes are on it physically but not
    # in its baseline. They are not that peer's additions: hide them from the
    # merge, then put them back into its removal plan unless they are desired.
    owed_removals = {
        src: {alias.get(normalize_canonical_id(cid), normalize_canonical_id(cid))
              for cid in archive.get_owed_removals(songs, key, src)} & cur[src]
        for src in peer_sources}
    _, unconfirmed_plan = _merge(prev, _without(cur, owed_removals), collapsed, authorities)
    desired, plan = _merge(prev, _without(effective_cur, owed_removals), collapsed, authorities)
    for owed_plan in (plan, unconfirmed_plan):
        for src, owed in owed_removals.items():
            if owed and src in owed_plan:
                adds, removes = owed_plan[src]
                owed_plan[src] = (adds - cur[src], removes | (owed - desired))
    # A suspect historical binding is neither a user addition nor a deletion.
    # Freeze only the disputed recordings, preserving unrelated synchronization
    # and their exact previous membership until stronger identity evidence arrives.
    desired |= conflicting_cids
    plan = {src: (adds - conflicting_cids, removes - conflicting_cids)
            for src, (adds, removes) in plan.items()}
    unconfirmed_plan = {src: (adds - conflicting_cids, removes - conflicting_cids)
                       for src, (adds, removes) in unconfirmed_plan.items()}
    for src, ids in newly_unavailable.items():
        unavailable[src] = unavailable[src] | ids
    # Never ask a provider to add back a song its own catalog dropped.
    plan = {src: (adds - unavailable[src], removes) for src, (adds, removes) in plan.items()}
    unconfirmed_plan = {src: (adds - unavailable[src], removes)
                        for src, (adds, removes) in unconfirmed_plan.items()}
    # Songs already in the logical playlist at the last trusted baseline. One a
    # provider has never matched is a standing gap, not a replacement in flight.
    contributors = peer_sources if authorities is None else authorities
    previous_members = set().union(*(ids for src, ids in prev.items() if src in contributors))
    addition_order = _addition_order_by_cid(
        peers, per_entry, prev, cur, collapsed, alias, authorities)
    # Keep shared authority positions even when a track's preferred ordering
    # key uses a date from another service. This lets an undated Apple addition
    # be compared with a shared track whose best timestamp came from Spotify.
    position_evidence = {}
    for peer in peers:
        if peer.source in collapsed or (authorities is not None and peer.source not in authorities):
            continue
        for raw_cid, norm in per_entry[peer.source]:
            if norm.get("_identity_conflict") or norm.get("_hidden_placeholder"):
                continue
            cid = alias.get(raw_cid, raw_cid)
            position_evidence.setdefault(cid, {}).setdefault(
                peer.source, norm.get("_playlist_position", 0))
    desired_recordings = {}
    for cid in desired:
        norm = repr_.get(cid)
        if norm:
            desired_recordings.setdefault(catalog_name(norm["name"]), []).append((cid, norm))
    log_section(name, " / ".join(f"{p.name} {len(cur[p.source])}" for p in peers), tag="sync")

    awaiting_confirmation = sum(len(ids) for ids in first_seen_removals.values())
    confirmed_absence_count = sum(len(ids) for ids in confirmed_removals.values())
    authority_bootstrap = authorities is not None and bool(authorities - initialized)
    pass_date = today or datetime.date.today()
    stats = {"clean": execute and not collapsed and not conflicting_cids
                      and not awaiting_confirmation and not authority_bootstrap
                      and not held_unidentified,
             "added": 0, "removed": 0, "missing": 0,
             "originals": 0, "originals_covered": 0,
             "held": 0, "uncertain_matches": 0, "chronology_replayed": 0,
             "deferred": 0, "removals_skipped": 0, "held_removals": [],
             "identity_changes": identity_changes,
             "unconfirmed_absences": awaiting_confirmation,
             "confirmed_absences": confirmed_absence_count,
             "read_anomalies": read_anomalies,
             "failed": len(read_failures), "failures": read_failures,
             "change_diagnostics": diagnostics}
    baseline_blocked = bool(awaiting_confirmation or authority_bootstrap or held_unidentified)
    if authority_bootstrap:
        initializing = ", ".join(sorted(peer_names.get(src, src) for src in authorities - initialized))
        diagnostics.append({
            "category": "authority_baseline", "playlist": name,
            "provider": initializing, "count": len(authorities - initialized),
            "evidence": "the authority set has no trusted baseline yet; destructive writes wait for the next pass",
        })
        log_note(
            f"{name}: establishing authoritative baseline for {initializing}; removals are held this pass",
            tag="sync",
        )
    if awaiting_confirmation:
        # Report actual destination removals held, deduplicated when several
        # sources first report the same absence. The detail is what lets the UI
        # explain that this is confirmation—not a cap or fuzzy-match problem.
        held_ops = {}
        first_seen_ids = set().union(*first_seen_removals.values())
        sources_by_cid = {}
        for src, ids in first_seen_removals.items():
            for cid in ids:
                sources_by_cid.setdefault(cid, []).append(peer_names.get(src, src))
        for peer in peers:
            for cid in unconfirmed_plan[peer.source][1] & first_seen_ids:
                norm = canon[peer.source].get(cid) or repr_.get(cid)
                if norm:
                    held_ops.setdefault((peer.source, cid), (peer, norm))
        reason = (
            "the source-side deletion was seen on only one complete pass; "
            "SongMirror requires the same absence on a second complete pass"
        )
        for (_, cid), (peer, norm) in held_ops.items():
            source = ", ".join(sorted(sources_by_cid.get(cid, [])))
            stats["held_removals"] += held_removals(
                peer.name, name, [norm], max_removals, reason=reason,
                category="unconfirmed_absence", source=source,
                evidence="one trusted snapshot; two are required")
        stats["removals_skipped"] += len(held_ops)
        held_by_target = {}
        for (source, _), (peer, _) in held_ops.items():
            held_by_target.setdefault(source, [peer, 0])[1] += 1
        for peer, count in held_by_target.values():
            log_protected(
                f"{peer.name}/{name}: protected {count} change{'s' if count != 1 else ''} pending deletion confirmation",
                tag=peer.tag,
                data={"classification": "unconfirmed_absence", "count": count,
                      "playlist": name, "provider": peer.source},
            )
        log_warn(
            f"{name}: held {len(held_ops)} removal(s) while {awaiting_confirmation} "
            "source absence(s) await a second complete pass",
            tag="sync",
        )
    interrupted = False       # a Pause/Stop mid-pass -> freeze the baseline too (partial advance is unsafe)
    new_links = {p.source: {} for p in peers}
    rejected_link_ids = {p.source: set() for p in peers}
    new_state = {}   # source -> canonical membership to persist (only when the baseline is safe)
    applied_removals = {}  # source -> canonical ids this pass itself removed successfully

    unwritable = set()  # peers whose writes failed this pass; their reads stay trusted

    def record_peer_failure(peer, reason):
        stats["clean"] = False
        stats["failed"] += 1
        stats["failures"].append({"playlist": name, "error": reason})
        log_warn(f"{name}: {reason}", tag=peer.tag)

    def record_unwritable_peer(peer, reason):
        # Not an untrusted read: every peer still commits what it observed, and
        # this peer's skipped removals are stored as owed so they retry.
        unwritable.add(peer.source)
        record_peer_failure(peer, reason)

    def record_mirror_auth_failure(peer, exc):
        if authorities is None or peer.source in authorities:
            raise exc
        collapsed.add(peer.source)  # retain baseline evidence until the mirror can rejoin
        record_peer_failure(peer, f"{peer.name} mirror session unavailable: {exc}")

    for p in peers:
        if should_continue and should_continue() != "run":
            interrupted = True  # Pause/Stop — skip the remaining providers this pass
            stats["clean"] = False
            break
        if p.source in collapsed:
            continue  # untrusted read: don't write to it this pass (guards adds too, not just removes)
        add_ids, remove_ids = plan[p.source]
        filtered_out = []
        if release_days:
            # Keep unrepresented IDs for the usual incomplete-read guard.
            represented = add_ids & repr_.keys()
            eligible = _release_window(
                ((cid, repr_[cid]) for cid in represented), release_days, pass_date, p.tag)
            filtered_out = [repr_[cid] for cid in represented.difference(eligible)]
            add_ids = (add_ids - represented) | set(eligible)
        cache = caches[p.source]
        is_mirror = authorities is not None and p.source not in authorities
        membership_only = getattr(p, "is_membership_only_id", None) or (lambda _target_id: False)
        originally_present = set(present[p.source])
        present_by_str = {str(present_tid): present_tid for present_tid in originally_present}
        queued_by_tid, queued_by_key = {}, {}   # queued_by_tid: tid -> (cid, norm, method)
        current_candidates_by_cid = {}
        resolved_aliases = {}
        chronology_collision = False
        protected_remove_ids = set()   # current entries that explicitly satisfy a desired add
        add_blockers = set()
        originals_covered = 0
        # Original-song claims on entries already present. They yield to every
        # normal claim on the same entry, so they are kept apart until then.
        original_candidates_by_cid = {}
        covered_by_queued = {}  # tid -> norms whose original relies on a queued add

        # ADD: resolve each missing canonical id to this provider's track id.
        add_items = sorted(
            ((cid, repr_[cid]) for cid in add_ids if cid in repr_),
            key=lambda item: (
                addition_order.get(
                    item[0],
                    track_addition_order_key(
                        item[1],
                        source_rank=len(peers),
                        playlist_position=item[1].get("_playlist_position", 0),
                    ),
                ),
                item[0],
            ),
        )
        unrepresented = len(add_ids) - len(add_items)
        if unrepresented:
            add_blockers.add("missing source metadata")
            log_warn(f"{p.name}/{name}: {unrepresented} additions lack a trusted current source read; "
                     "deferring them", tag=p.tag)
        try:
            p.prefetch([norm for _, norm in add_items], cache)
        except TargetAuthError as e:
            record_mirror_auth_failure(p, e)
            continue
        except Exception as e:
            log_warn(f"{p.name} prefetch failed: {e!r}", tag=p.tag)
        additions, not_found = [], []
        deferred = 0
        for add_index, (cid, norm) in enumerate(add_items, 1):
            if should_continue and should_continue() != "run":
                interrupted = True  # Pause/Stop — defer this provider's remaining adds
                add_blockers.add("the sync was interrupted")
                break
            norm_keys = spotify_track_keys(norm)
            current_key_matches = set().union(*(
                present_cids_by_key[p.source].get(match_key, set()) for match_key in norm_keys
            )) if norm_keys else set()
            matching_entries = [
                (alias.get(current_cid, current_cid), current_norm)
                for current_cid, current_norm in per_entry[p.source]
                if alias.get(current_cid, current_cid) in current_key_matches
                and norm_keys & spotify_track_keys(current_norm)
                and recording_metadata_compatible(norm, current_norm)
            ]
            if matching_entries:
                protected_remove_ids |= {current_cid for current_cid, _ in matching_entries}
                current_candidates_by_cid[cid] = [
                    (
                        p.track_id(current_norm["_raw"]),
                        (
                            current_norm.get("_playlist_position", 0),
                            current_norm["_raw"],
                        ),
                    )
                    for current_cid, current_norm in matching_entries
                ]
                continue  # song already on the provider under a different id — no dupe, and no wasted search
            queued_key_matches = [item for match_key in norm_keys
                                  for item in queued_by_key.get(match_key, [])]
            if any(same_catalog_recording(norm, candidate)
                   for _, candidate in queued_key_matches):
                continue  # an equivalent recording is already queued this pass
            variants = present_recordings[p.source].get(catalog_name(norm["name"]), [])
            matches = [(current_cid, candidate) for current_cid, candidate in variants
                       if same_catalog_recording(norm, candidate)]
            if matches:
                protected_remove_ids |= {current_cid for current_cid, _ in matches if current_cid}
                if any(current_cid is None for current_cid, _ in matches):
                    continue  # queued catalog variant, not a physical occurrence to replay
                current_candidates_by_cid[cid] = [
                    (
                        p.track_id(candidate["_raw"]),
                        (
                            candidate.get("_playlist_position", 0),
                            candidate["_raw"],
                        ),
                    )
                    for _current_cid, candidate in matches
                ]
                continue  # same audio under a remaster/clean/release-decorated catalog entry
            try:
                tid, method = p.resolve(norm, cache)
                if not tid and is_mirror:
                    # With the option off, a saved original is still honoured
                    # while it is on the mirror, so nothing is removed; it is
                    # never added anew.
                    orig_tid = _original_for(
                        p, norm, cache, pass_date, search=match_originals,
                        membership_only=membership_only,
                        label=f"{norm.get('name', '')} - {norm.get('artist', '')}", tag=p.tag,
                    )
                    if orig_tid is not None:
                        orig_tid = present_by_str.get(str(orig_tid), orig_tid)
                        # Protect one already on the mirror; add a new one only
                        # for a usable row with the option on.
                        if orig_tid in originally_present or (match_originals and not _unusable_track(norm)):
                            tid, method = orig_tid, "original"
            except TargetAuthError as e:
                record_mirror_auth_failure(p, e)
                break
            except TargetTransientError as e:
                deferred += len(add_items) - add_index + 1
                add_blockers.add("the provider temporarily blocked ordered resolution")
                retry = (f"; provider requested about {e.retry_after:g}s"
                         if e.retry_after is not None else "")
                log_warn(
                    f"{p.name}/{name}: resolve temporarily blocked at {norm['name']}: {e}{retry}; "
                    f"deferring it and {len(add_items) - add_index} later track(s) to preserve order",
                    tag=p.tag,
                )
                break
            except Exception as e:
                log_warn(f"resolve failed on {p.name}: {norm['name']}: {e!r}", tag=p.tag)
                tid, method = None, None
            if not tid:
                not_found.append(norm)
                # Holding removals protects a replacement whose new version is
                # unmatched. A song this provider never had and that predates
                # the baseline is no replacement, and blocking on it would hold
                # every deletion toward this provider forever.
                standing_gap = (p.source in prev and cid not in prev[p.source]
                                and cid in previous_members)
                if not standing_gap:
                    add_blockers.add("one or more additions could not be matched")
                continue
            if tid in originally_present:
                current_cids = present_cids_by_tid[p.source].get(tid, set())
                protected_remove_ids |= current_cids
                if method == "original":
                    if any(current_cid in desired for current_cid in current_cids):
                        originals_covered += 1  # the entry already stands for a desired track
                    else:
                        original_candidates_by_cid[cid] = [
                            (
                                tid,
                                (
                                    current_norm.get("_playlist_position", 0),
                                    current_norm["_raw"],
                                ),
                            )
                            for _current_cid, current_norm in per_entry[p.source]
                            if p.track_id(current_norm["_raw"]) == tid
                        ]
                    continue
                # A provider may localize a title. Its own ISRC can still
                # identify a desired release with a matching representative.
                equivalent_entries = []
                for current_cid, current_norm in per_entry[p.source]:
                    if (p.track_id(current_norm["_raw"]) != tid
                            or not recording_metadata_compatible(norm, current_norm)):
                        continue
                    if alias.get(current_cid, current_cid) == cid or same_catalog_recording(norm, current_norm):
                        equivalent_entries.append(current_norm)
                    elif (current_cid in desired and current_cid not in conflicting_cids
                          and current_cid == "i:" + (current_norm.get("isrc") or "")
                          and same_catalog_recording(norm, repr_.get(current_cid, {}))):
                        resolved_aliases.setdefault(cid, set()).add(current_norm["_playlist_position"])
                        equivalent_entries.append(current_norm)
                equivalent = bool(equivalent_entries)
                if not equivalent:
                    add_blockers.add("a resolved addition collided with a different current track")
                    chronology_collision = True
                    deferred += 1
                    log_warn(
                        f"{p.name}/{name}: deferring {norm['name']} - {norm['artist']}: "
                        "its catalog match belongs to a different current track",
                        tag=p.tag,
                    )
                else:
                    current_candidates_by_cid[cid] = [
                        (
                            tid,
                            (
                                current_norm.get("_playlist_position", 0),
                                current_norm["_raw"],
                            ),
                        )
                        for current_norm in equivalent_entries
                    ]
                    # Shared membership is not proof of a permanent identity link.
                    if cid not in resolved_aliases and norm["_source"] == "spotify" and norm["_raw"].get("id"):
                        new_links[p.source][norm["_raw"]["id"]] = tid
                continue  # resolved to a track already present (belt-and-suspenders with the key guard)
            if tid in queued_by_tid:
                queued_cid, queued_norm, queued_method = queued_by_tid[tid]
                if method == "original":
                    originals_covered += 1  # one copy serves every upload of the song
                    covered_by_queued.setdefault(tid, []).append(norm)
                    continue
                if queued_method == "original":
                    # The real song outranks an upload that queued its original
                    # first: the one addition now stands for the real song.
                    index = next(i for i, item in enumerate(additions) if item[1] == tid)
                    del additions[index]
                    # Written at the real song's place in source order, not the upload's.
                    additions.append((cid, tid, method or "search", norm))
                    queued_by_tid[tid] = (cid, norm, method or "search")
                    for match_key in norm_keys:
                        queued_by_key.setdefault(match_key, []).append((cid, norm))
                    originals_covered += 1
                    covered_by_queued.setdefault(tid, []).append(queued_norm)
                    continue
                if queued_cid != cid and not same_catalog_recording(norm, queued_norm):
                    add_blockers.add("multiple additions resolved to one catalog track")
                continue
            queued_by_tid[tid] = (cid, norm, method or "search")
            for match_key in norm_keys:
                queued_by_key.setdefault(match_key, []).append((cid, norm))
            present_recordings[p.source].setdefault(catalog_name(norm["name"]), []).append((None, norm))
            additions.append((cid, tid, method or "search", norm))

        if p.source in collapsed:
            continue

        order_evidence = {
            cid: addition_order.get(
                cid,
                track_addition_order_key(
                    repr_.get(cid, {}),
                    source_rank=len(peers),
                    playlist_position=repr_.get(cid, {}).get("_playlist_position", 0),
                ),
            )
            for cid in desired
        }
        ordered_desired = sorted(desired, key=lambda cid: (order_evidence[cid], cid))
        current_by_cid = {}
        for current_cid, current_norm in per_entry[p.source]:
            current_cid = alias.get(current_cid, current_cid)
            if current_cid not in desired or current_cid in current_by_cid:
                continue
            current_by_cid[current_cid] = (
                p.track_id(current_norm["_raw"]),
                (current_norm.get("_playlist_position", 0), current_norm["_raw"]),
            )
        # A physical occurrence may cover several release IDs for membership,
        # but must appear only once in chronology and in the saved baseline.
        # Compare every claimant, since duration tolerance is not transitive.
        by_position = {norm["_playlist_position"]: norm for _, norm in per_entry[p.source]}
        claims = {
            original[0]: [repr_.get(cid, {})]
            for cid, (_target_id, original) in current_by_cid.items()
        }
        for cid, candidates in current_candidates_by_cid.items():
            if cid in current_by_cid:
                continue
            candidate = next(
                (item for item in candidates if item[1][0] not in claims),
                None,
            )
            if candidate is not None:
                current_by_cid[cid] = candidate
                claims[candidate[1][0]] = [repr_[cid]]
                continue
            shared = next((
                claims[position] for _, (position, _) in candidates
                if (position in resolved_aliases.get(cid, ())
                    or same_catalog_recording(repr_[cid], by_position[position]))
                and all(same_catalog_recording(repr_[cid], other) for other in claims[position])
            ), None)
            if shared is not None:
                shared.append(repr_[cid])
                continue
            chronology_collision = True
            deferred += 1
            add_blockers.add("one current occurrence matched multiple desired tracks")
            log_warn(
                f"{p.name}/{name}: deferring {repr_[cid]['name']} - {repr_[cid]['artist']}: "
                "one current occurrence matched multiple distinct recordings",
                tag=p.tag,
            )
        # Original-song claims take only entries no normal match claimed; an
        # upload whose original is already claimed is served by that entry.
        for cid, candidates in original_candidates_by_cid.items():
            candidate = None if cid in current_by_cid else next(
                (item for item in candidates if item[1][0] not in claims),
                None,
            )
            if candidate is not None:
                current_by_cid[cid] = candidate
                claims[candidate[1][0]] = []
            else:
                originals_covered += 1
        favorite_check = getattr(p, "is_favorite_tracks_resource", None)
        resource = playlists[p.source]
        is_favorite_resource = (
            favorite_check(resource) if favorite_check is not None
            else resource.get("_kind") == "liked_tracks"
        )
        supports_replay = callable(getattr(p, "replay_chronology", None)) and not is_favorite_resource
        can_replay = supports_replay and not chronology_collision and not (cur[p.source] & conflicting_cids)
        replay_write_cost = getattr(p, "chronology_replay_write_cost", len)
        # A disputed match must not deadlock unrelated, resolved recoveries.
        # When replay is unsafe, append those additions without touching any
        # existing occurrence. The conflicting match and removal guards remain
        # in force; only exact insertion order yields to membership progress.
        additions, chronology_replay, cap_deferred, full_write_cost = _fit_chronology_writes(
            ordered_desired,
            current_by_cid,
            additions,
            lambda item: item[0],
            max_adds,
            addition_target_id=lambda item: item[1],
            replay_write_cost=replay_write_cost,
            can_replay=can_replay,
            preserve_chronology=can_replay,
            order_evidence=order_evidence,
            position_evidence=position_evidence,
        )
        chronology_replayed = sum(1 for _target_id, original in chronology_replay
                                  if original is not None)
        if supports_replay and not can_replay and additions:
            log_warn(
                f"{p.name}/{name}: conflicting matches prevent an ordered repair; "
                f"appending {len(additions)} resolved addition(s) without reordering existing tracks",
                tag=p.tag,
            )
        if cap_deferred:
            deferred += cap_deferred
            if full_write_cost > max_adds and can_replay:
                log_warn(
                    f"{p.name}/{name}: preserving Recently Added order would require "
                    f"{full_write_cost} ordered writes; --max-adds={max_adds}, "
                    f"deferring {cap_deferred} addition(s)",
                    tag=p.tag,
                )
            else:
                log_warn(
                    f"{p.name}/{name}: {len(additions) + cap_deferred} additions exceed "
                    f"--max-adds={max_adds}; deferring {cap_deferred}",
                    tag=p.tag,
                )
            add_blockers.add("replacement additions exceeded the ordered write cap")
        if chronology_replay:
            log_note(
                f"{p.name}/{name}: replaying {chronology_replayed} newer track(s) after "
                f"{len(additions)} recovered addition(s) to preserve Recently Added order",
                tag=p.tag,
            )
        existing = []
        if execute and additions:
            try:
                if chronology_replay:
                    result = p.replay_chronology(playlists[p.source], chronology_replay)
                else:
                    result = _resource_call(
                        p,
                        "resource_add",
                        "add",
                        playlists[p.source],
                        [target_id for _cid, target_id, _method, _norm in additions],
                    )
            except TargetAuthError as e:
                record_mirror_auth_failure(p, e)
                continue
            except TargetWriteUnavailableError as e:
                # Its read still feeds the other peers; only its writes stop.
                record_unwritable_peer(p, f"{p.name} is read-only this pass: {e}")
                continue
            additions, existing, rejected = _split_add_results(additions, result, lambda item: item[1])
            if rejected:
                rejected_norms = [norm for _cid, _tid, _method, norm in rejected]
                not_found.extend(rejected_norms)
                # A refused original must not stay a cached hit, and uploads
                # served by that queued copy are missing as well.
                for _cid, rejected_tid, rejected_method, rejected_norm in rejected:
                    relying = covered_by_queued.pop(rejected_tid, [])
                    originals_covered -= len(relying)
                    not_found.extend(relying)
                    for item in relying + ([rejected_norm] if rejected_method == "original" else []):
                        _forget_original(p, item, cache, pass_date)
                add_blockers.add("the provider rejected one or more catalog matches")
                # A refused original never had a link of its own, so the saved
                # link to the exact recording stays.
                rejected_link_ids[p.source].update(
                    norm["_raw"]["id"] for _cid, _tid, method, norm in rejected
                    if method != "original" and norm["_source"] == "spotify" and norm["_raw"].get("id")
                )
        for _, tid, method, norm in additions + existing:
            if method != "original" and norm["_source"] == "spotify" and norm["_raw"].get("id"):
                new_links[p.source][norm["_raw"]["id"]] = tid
        provider_add_incomplete = bool(add_blockers)
        if provider_add_incomplete:
            baseline_blocked, stats["clean"] = True, False

        # REMOVE: canonical ids that left the set. If a different desired hard id
        # is the same safe catalog recording, the addition guard above treats it
        # as already present; suppress the obsolete-alias removal symmetrically
        # or the guard itself would delete the destination's existing copy.
        remove_pairs = []
        for cid in remove_ids:
            if cid in protected_remove_ids:
                continue
            # effective_cur contains first-observation tombstones solely to
            # suppress writes. Another source's confirmed removal can still put
            # one in this plan even though it is not physically present here.
            norm = canon[p.source].get(cid)
            if not norm:
                continue
            equivalents = desired_recordings.get(catalog_name(norm["name"]), [])
            if any(other != cid and same_catalog_recording(norm, candidate)
                   for other, candidate in equivalents):
                continue
            remove_pairs.append((cid, norm))
        safe, held = protect_removals([n for _, n in remove_pairs], not_found + filtered_out)
        if authority_bootstrap:
            held = [norm for _, norm in remove_pairs]
            safe = []
            if held:
                stats["removals_skipped"] += len(held)
                stats["held_removals"] += held_removals(
                    p.name, name, held, max_removals,
                    reason="the authoritative group is establishing its first trusted baseline",
                    category="authority_baseline",
                    source=", ".join(sorted(peer_names.get(src, src) for src in authorities)),
                    evidence="destructive writes begin only after every authority has one complete baseline",
                )
                log_warn(
                    f"{p.name}/{name}: held {len(held)} removals while the authoritative baseline is established",
                    tag=p.tag,
                )
        elif provider_add_incomplete:
            # Removals are the destructive half of a replacement transaction.
            # If any desired addition is unresolved, deferred, or interrupted,
            # keep every current entry until the complete add plan can succeed.
            held = [norm for _, norm in remove_pairs]
            safe = []
            if held:
                reason = "; ".join(sorted(add_blockers))
                diagnostics.append({
                    "category": "replacement_blocked", "playlist": name,
                    "provider": p.name, "count": len(held),
                    "evidence": reason,
                })
                log_warn(f"{p.name}/{name}: held {len(held)} removals because {reason}", tag=p.tag)
                stats["removals_skipped"] += len(held)
                stats["held_removals"] += held_removals(
                    p.name, name, held, max_removals,
                    reason=f"replacement additions were incomplete: {reason}",
                    category="replacement_blocked",
                    evidence="the replacement was not fully resolved and applied")
        elif len(safe) > max_removals:
            # Cap hit: freezing the baseline is what keeps a
            # held-back / mid-drain removal from being resurrected via union_prev.
            baseline_blocked, stats["clean"] = True, False
            if max_removals == 0:
                count = len(safe)
                diagnostics.append({
                    "category": "confirmed_removal_disabled", "playlist": name,
                    "provider": p.name, "count": count,
                    "evidence": "the absence was confirmed, but removal mirroring is disabled",
                })
                log_warn(f"{p.name}/{name}: {len(safe)} removals detected; removal mirroring is off "
                         "(max removals = 0) — kept everywhere, raise the cap on this sync to apply", tag=p.tag)
                stats["removals_skipped"] += len(safe)
                stats["held_removals"] += held_removals(
                    p.name, name, safe, max_removals,
                    category="confirmed_removal_disabled",
                    evidence="two trusted source snapshots confirmed the absence")
                log_protected(
                    f"{p.name}/{name}: kept {count} confirmed removal candidate{'s' if count != 1 else ''}; mirroring is off",
                    tag=p.tag,
                    data={"classification": "confirmed_removal_disabled", "count": count,
                          "playlist": name, "provider": p.source},
                )
                safe = []
            elif drain_removals:
                log_warn(f"{p.name}/{name}: draining removals — applying {max_removals} now, "
                         f"{len(safe) - max_removals} next pass", tag=p.tag)
                safe = safe[:max_removals]
            else:
                count = len(safe)
                diagnostics.append({
                    "category": "removal_cap", "playlist": name,
                    "provider": p.name, "count": count,
                    "evidence": f"the confirmed batch exceeded the configured cap of {max_removals}",
                })
                log_warn(f"{p.name}/{name}: {len(safe)} removals exceed --max-removals={max_removals}; "
                         "held back (enable 'apply large removals' on this sync to drain them)", tag=p.tag)
                stats["removals_skipped"] += len(safe)
                stats["held_removals"] += held_removals(
                    p.name, name, safe, max_removals, category="removal_cap",
                    evidence="two trusted source snapshots confirmed the absence")
                log_protected(
                    f"{p.name}/{name}: protected {count} confirmed removal candidate{'s' if count != 1 else ''} over the cap",
                    tag=p.tag,
                    data={"classification": "removal_cap", "count": count,
                          "playlist": name, "provider": p.source},
                )
                safe = []
        if held:
            # A held removal keeps its deletion evidence for the next pass. A
            # baseline that advanced here would let union_prev restore the
            # deleted song to the provider where the user removed it.
            baseline_blocked, stats["clean"] = True, False
        safe_ids = {id(n) for n in safe}
        removed_cids = {cid for cid, n in remove_pairs if id(n) in safe_ids}

        for _, tid, method, norm in additions:
            log_add(f"{p.name}: {norm['name']} - {norm['artist']}  {paint('(' + method + ')', 'grey')}",
                    dry=not execute, tag=p.tag)
        for norm in safe:
            log_remove(f"{p.name}: {norm['name']} - {norm['artist']}", dry=not execute, tag=p.tag)
        hold_reason = ("authoritative baseline" if authority_bootstrap else
                       "replacement additions incomplete" if provider_add_incomplete else
                       "no re-add match")
        if held and not provider_add_incomplete and not authority_bootstrap:
            stats["uncertain_matches"] += len(held)
            diagnostics.append({
                "category": "uncertain_match", "playlist": name,
                "provider": p.name, "count": len(held),
                "evidence": "a similar destination track had no safe source-side replacement match",
            })
        for norm in held:
            log_protected(
                f"{p.name}: kept ({hold_reason}): {norm['name']} - {norm['artist']}", tag=p.tag,
                data={"classification": ("authority_baseline" if authority_bootstrap else
                                         "replacement_blocked" if provider_add_incomplete else
                                         "uncertain_match"),
                      "count": 1, "playlist": name, "provider": p.source},
            )
        for norm in not_found:
            log_miss(f"not on {p.name}: {norm['name']} - {', '.join(norm['artists'])}", tag=p.tag)

        actually_removed_cids = set()
        actually_removed_count = 0
        if execute:
            norm_cids = {}
            for cid, norm in remove_pairs:
                if id(norm) in safe_ids:
                    norm_cids.setdefault(id(norm), []).append(cid)
            for norm in safe:
                try:
                    outcome = _resource_call(
                        p,
                        "resource_remove",
                        "remove",
                        playlists[p.source],
                        norm["_raw"],
                    )
                except TargetAuthError as e:
                    record_mirror_auth_failure(p, e)
                    break
                except TargetWriteUnavailableError as e:
                    record_unwritable_peer(p, f"{p.name} is read-only this pass: {e}")
                    break
                if outcome is not False:
                    actually_removed_cids.update(norm_cids.get(id(norm), []))
                    actually_removed_count += 1
                else:
                    baseline_blocked = True
                    stats["clean"] = False
                    stats["removals_skipped"] += 1
            if actually_removed_cids:
                applied_removals[p.source] = actually_removed_cids
        else:
            actually_removed_cids = removed_cids
            actually_removed_count = len(safe)

        # This provider's membership after the pass = what it has now, minus what
        # we removed. Added tracks re-materialize (under their own canonical) on
        # the next read — recording only what's actually present avoids a stale
        # snapshot ever triggering a phantom removal.
        new_state[p.source] = cur[p.source] - actually_removed_cids

        stats["added"] += len(additions)
        stats["originals"] += sum(1 for _cid, _tid, method, _norm in additions if method == "original")
        stats["originals_covered"] += originals_covered
        stats["chronology_replayed"] += chronology_replayed
        stats["removed"] += actually_removed_count
        stats["missing"] += len(not_found) + unrepresented
        stats["held"] += len(held)
        stats["deferred"] += deferred

    if execute:
        for p in peers:
            archive.delete_links(songs, p.source, rejected_link_ids[p.source])
            archive.set_links(songs, p.source, new_links[p.source])
        # A held change must retain previous membership as removal evidence,
        # but cannot prevent us from remembering tracks actually observed now.
        # Otherwise an old addition on another authority wins over a later user
        # deletion forever. Only observed membership is added: unresolved or
        # newly written matches still need a provider read before entering state.
        if not collapsed and not interrupted:
            owed_updates = {}
            for p in peers:
                src = p.source
                present = cur[src] - applied_removals.get(src, set())
                still_owed = present if src in unwritable else owed_removals[src] & present
                owed_updates[src] = still_owed - desired
                if src in unwritable:
                    new_state[src] = present
            persist = new_state if not baseline_blocked else {
                src: prev.get(src, set()) | ids for src, ids in new_state.items()}
            persist = {src: ids - owed_updates.get(src, set()) for src, ids in persist.items()}
            pending_sources = initialized if authorities is None else initialized & authorities
            pending_updates = (
                {src: missing_by_source.get(src, set()) | applied_removals.get(src, set())
                 for src in pending_sources}
                if baseline_blocked else
                {src: set() for src in pending_sources}
            )
            if conflicting_cids:
                persist = {src: (ids - conflicting_cids) | (prev.get(src, set()) & conflicting_cids)
                           for src, ids in persist.items()}
                for src in pending_updates:
                    pending_updates[src] |= (
                        archive.get_pending_removals(songs, key, src) & conflicting_cids)
            # A delisting answer lasts until the song is back on its provider or
            # gone everywhere; a deletion answer lasts while that removal is pending.
            catalog_checks = {
                src: {**{cid: True for cid in offered_deletions[src]
                         if cid in pending_updates.get(src, ())},
                      **{cid: False for cid in ids if cid not in cur[src] and cid in desired}}
                for src, ids in unavailable.items()}
            archive.commit_reconcile_membership(
                songs, key, persist, pending_updates, physical_playlist_ids, catalog_checks,
                owed_updates)
            if baseline_blocked:
                for src in persist.keys() - initialized:
                    label = next((p.name for p in peers if p.source == src), src)
                    log_note(f"{name}: initialized {label} baseline despite held changes", tag="sync")

    counts = fmt_counts(
        stats["added"], stats["removed"], stats["missing"], stats["held"], stats["deferred"],
        originals=stats["originals"],
    )
    log_summary(f"{name}: {counts}  {paint('in ' + fmt_secs(time.monotonic() - started), 'grey')}", tag="sync")
    return stats
