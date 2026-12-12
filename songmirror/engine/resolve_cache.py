"""Read through sibling catalog caches and merge only profile-local edits."""

import datetime
import json
import math
import os
import shutil
import tempfile
import threading
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from .track_references import normalize_track_reference


MATCHING_CACHE_VERSION = 5
ORIGINAL_RETRY_DAYS = 30
_LOCK = threading.RLock()
_MISSING = object()


def _to_date(today=None):
    if today is None:
        return datetime.date.today()
    if isinstance(today, datetime.datetime):
        return today.date()
    if isinstance(today, datetime.date):
        return today
    return datetime.date.fromisoformat(str(today))


def _iso_date(today=None):
    return _to_date(today).isoformat()


def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError:
        return None


def original_lookup(cache, key, today=None):
    """Return ``(state, target_id)`` for an original-song fallback cache key.

    ``state`` is one of ``"hit"``, ``"rejected"``, ``"fresh-miss"``, or ``"search"``.
    """
    entry = (cache.get("original") or {}).get(key)
    if not isinstance(entry, dict):
        return "search", None
    if entry.get("rejected") is True:
        return "rejected", None
    target_id = original_id(entry)
    if target_id:
        return "hit", target_id
    checked = _parse_date(entry.get("checked"))
    retry_days = entry.get("retry_days")
    if isinstance(retry_days, bool) or not isinstance(retry_days, int) or not 1 <= retry_days <= ORIGINAL_RETRY_DAYS:
        retry_days = ORIGINAL_RETRY_DAYS
    # A date in the future (clock change, hand edit) never postpones the retry.
    if checked is not None and 0 <= (_to_date(today) - checked).days < retry_days:
        return "fresh-miss", None
    return "search", None


def original_id(entry):
    """The stored catalog id of an original entry, or None when absent or malformed."""
    if not isinstance(entry, dict):
        return None
    target_id = entry.get("id")
    if isinstance(target_id, bool) or not isinstance(target_id, (str, int)):
        return None
    target_id = str(target_id).strip()
    return target_id or None


def _original_wins(after, current):
    """Merge rule for one original entry: a rejection wins, then the newer
    check, then a hit over a miss from the same day."""
    after_rejected = isinstance(after, dict) and after.get("rejected") is True
    current_rejected = isinstance(current, dict) and current.get("rejected") is True
    if after_rejected != current_rejected:
        return after_rejected
    after_checked = _parse_date(after.get("checked") if isinstance(after, dict) else None) or datetime.date.min
    current_checked = _parse_date(current.get("checked") if isinstance(current, dict) else None) or datetime.date.min
    if after_checked != current_checked:
        return after_checked > current_checked
    return bool(original_id(after)) or not original_id(current)


def remember_original(cache, key, target_id, today=None, *, retry_days=None):
    """Store an original-song hit or miss and mark the cache dirty.

    ``retry_days`` shortens the wait before a miss is searched again (a search
    that returned nothing at all may have been a failed read).
    """
    original = cache.setdefault("original", {})
    entry = {
        "id": str(target_id) if target_id else None,
        "checked": _iso_date(today),
        "rejected": False,
    }
    if retry_days and not target_id:
        entry["retry_days"] = int(retry_days)
    original[key] = entry
    cache["dirty"] = True


def reject_original(cache, key, today=None):
    """Permanently reject original-song fallback for ``key`` on this account."""
    original = cache.setdefault("original", {})
    original[key] = {
        "id": None,
        "checked": _iso_date(today),
        "rejected": True,
    }
    cache["dirty"] = True


def _valid_upgrade(entry):
    """An upgrade-check entry: a checked date and a string id or None."""
    return (isinstance(entry, dict) and isinstance(entry.get("checked"), str)
            and (entry.get("id") is None or isinstance(entry["id"], str)))


def _read(path):
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        data = {}
    # A corrupt file must remain available for recovery, not become an empty
    # cache that the next successful playlist silently writes over.
    manual = set(data.get("manual") or [])
    migrate = bool(data) and data.get("matching_version") != MATCHING_CACHE_VERSION
    search = data.get("search", {})
    original = data.get("original", {})
    if not isinstance(search, dict) or not isinstance(data.get("isrc", {}), dict):
        raise ValueError("Resolution cache search and ISRC data must be objects")
    if not isinstance(original, dict):
        raise ValueError("Resolution cache original data must be an object")
    quality = data.get("quality", {})
    if not isinstance(quality, dict):
        quality = {}  # display-only data must never stop a sync
    upgrade = data.get("upgrade", {})
    if not isinstance(upgrade, dict):
        upgrade = {}
    upgrade = {key: entry for key, entry in upgrade.items() if _valid_upgrade(entry)}
    if migrate:
        # A saved original can stand for a different recording in a playlist.
        # Keep that membership evidence when ordinary search results expire.
        original = {
            key: entry
            for key, entry in original.items()
            if isinstance(entry, dict) and (entry.get("rejected") is True or original_id(entry))
        }
    return {
        "isrc": {} if migrate else data.get("isrc", {}),
        "quality": {} if migrate else quality,
        "upgrade": {} if migrate else upgrade,
        "search": {key: value for key, value in search.items() if key in manual} if migrate else search,
        "manual": manual,
        "shared_exclusions": set(data.get("shared_exclusions") or []),
        "original": original,
        "dirty": migrate,
    }


def _snapshot(cache):
    return deepcopy(
        {key: cache.get(key, set() if key in ("manual", "shared_exclusions") else {})
         for key in ("isrc", "search", "manual", "shared_exclusions", "original", "quality", "upgrade")}
    )


def _catalog_id(provider, value):
    try:
        return normalize_track_reference(provider, value) or None
    except (ValueError, TypeError):
        return None


def _inherit_matches(cache):
    """Overlay positive catalog evidence without copying it into this account.

    Local choices win. Sibling manual choices outrank sibling automatic ones,
    but disagreement within the winning tier is ignored. Negative results and
    account-local identifiers never become shared evidence.
    """
    provider, paths = cache.get("_fallbacks", (None, ()))
    if not provider or not paths:
        return
    siblings = []
    for path in paths:
        try:
            siblings.append(_read(path))
        except (OSError, ValueError, TypeError, AttributeError):
            # A damaged donor is not an empty primary cache to repair/replace.
            continue
    keys = set().union(*(sibling["search"] for sibling in siblings))
    for key in keys:
        if (cache["search"].get(key) or key in cache["manual"]
                or key in cache["shared_exclusions"]):
            continue
        manual, automatic = set(), set()
        for sibling in siblings:
            found = _catalog_id(provider, sibling["search"].get(key))
            if found:
                (manual if key in sibling["manual"] else automatic).add(found)
        choices = manual or automatic
        if len(choices) == 1:
            cache["search"][key] = next(iter(choices))
            if manual:
                cache["manual"].add(key)
    shared_isrc = {}
    for sibling in siblings:
        for isrc, candidates in sibling["isrc"].items():
            if cache["isrc"].get(isrc) or not isinstance(candidates, list):
                continue
            inherited = shared_isrc.setdefault(isrc, {})
            for candidate in candidates:
                if not isinstance(candidate, dict) or any(
                    not isinstance(candidate.get(field), str) or not candidate[field].strip()
                    for field in ("name", "artist")
                ):
                    continue
                artists = candidate.get("artists")
                if artists is not None and (
                    not isinstance(artists, (str, list))
                    or (isinstance(artists, list) and any(not isinstance(artist, str) for artist in artists))
                ):
                    continue
                duration = candidate.get("duration_ms")
                try:
                    invalid_duration = duration is not None and (
                        isinstance(duration, bool) or not isinstance(duration, (int, float))
                        or not math.isfinite(duration) or duration < 0
                    )
                except OverflowError:
                    invalid_duration = True
                if invalid_duration:
                    continue
                found = _catalog_id(provider, candidate.get("id"))
                if found:
                    inherited.setdefault(found, {**candidate, "id": found})
    cache["isrc"].update({isrc: list(candidates.values()) for isrc, candidates in shared_isrc.items() if candidates})


def load_cache(cache_file, *, fallbacks=(), provider=None):
    """Load matches and remember the baseline so saves can apply only edits.

    Matching-version upgrades discard automatic results and ISRC candidates,
    while preserving the search keys explicitly chosen by the user. The display-only
    edition quality records and reissue-upgrade checks are discarded with them
    and never inherited. Original
    hits and user rejections also survive upgrades. Original misses can retry
    with the new rules. Originals are never inherited from sibling caches.
    """
    with _LOCK:
        cache = _read(cache_file)
        cache["_local_baseline"] = _snapshot(cache)
        cache["_fallbacks"] = (provider, tuple(path for path in fallbacks
            if Path(path).resolve() != Path(cache_file).resolve()))
        _inherit_matches(cache)
    cache["_baseline"] = _snapshot(cache)
    return cache


def load_target_cache(target):
    """Use the selected profile's cache with safe same-provider fallbacks."""
    fallback_paths = getattr(target, "cache_fallback_files", None)
    paths = fallback_paths() if callable(fallback_paths) and getattr(target, "catalog_ids_global", True) else ()
    return load_cache(target.cache_file, fallbacks=paths,
                      provider=getattr(target, "provider", None) or getattr(target, "source", None))


@contextmanager
def _writer_lock(path):
    """Serialize the read/merge/replace across threads and CLI/server processes."""
    with _LOCK, open(str(path) + ".lock", "a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0, os.SEEK_END)
            if not lock.tell():
                lock.write(b"\0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _search_state(cache, key):
    return cache["search"].get(key, _MISSING), key in cache.get("manual", ())


def copy_legacy_cache(source, destination):
    """Seed a missing default cache without exposing partial data or replacing edits."""
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _writer_lock(path):
        if path.exists():
            return
        name = None
        try:
            with open(source, "rb") as original, tempfile.NamedTemporaryFile(
                dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False
            ) as temporary:
                name = temporary.name
                shutil.copyfileobj(original, temporary)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(name, path)
        finally:
            if name is not None:
                Path(name).unlink(missing_ok=True)


def save_cache(cache_file, cache, *, manual_keys=()):
    """Merge this snapshot's changes into current disk data and replace atomically.

    Unchanged entries never overwrite newer values or revive deleted mappings.
    Explicit manual edits beat concurrent matches. Worker normalization of an
    existing manual choice still requires an unchanged baseline. Deletions apply only while
    the disk entry still matches the baseline, preserving concurrent corrections.
    A caller without a baseline can contribute entries, but cannot delete history.
    Original-song entries merge per key: a rejection wins, then the later
    check date, then a hit over a miss from the same day; a non-rejected
    original never overwrites a hand-set match saved meanwhile. Edition quality
    records and reissue-upgrade checks merge per key like ISRC candidates and
    are written only when present. A key's quality record travels with its
    upgrade check: when this save's upgrade change is applied so is its quality,
    and when the upgrade loses to a concurrent write the quality is dropped too.
    """
    if not cache.get("dirty", False):
        return
    path = Path(cache_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    manual_keys = set(manual_keys)
    baseline = cache.get(
        "_baseline",
        {"search": {}, "isrc": {}, "manual": set(), "shared_exclusions": set(), "original": {},
         "quality": {}, "upgrade": {}},
    )
    local_baseline = cache.get("_local_baseline", baseline)
    with _writer_lock(path):
        merged = _read(path)
        for key in baseline["search"].keys() | cache["search"].keys():
            before = _search_state(baseline, key)
            local_before = _search_state(local_baseline, key)
            after = _search_state(cache, key)
            current = _search_state(merged, key)
            if after == before and key not in manual_keys:
                continue
            value, manual = after
            if value is _MISSING:
                if current == local_before:
                    merged["search"].pop(key, None)
                    merged["manual"].discard(key)
            elif (manual and key in manual_keys) or (current == local_before and (manual or not current[1])):
                merged["search"][key] = value
                if manual:
                    merged["manual"].add(key)
                else:
                    merged["manual"].discard(key)

        for key in baseline["isrc"].keys() | cache["isrc"].keys():
            before = baseline["isrc"].get(key, _MISSING)
            after = cache["isrc"].get(key, _MISSING)
            if after == before or merged["isrc"].get(key, _MISSING) != local_baseline["isrc"].get(key, _MISSING):
                continue
            if after is _MISSING:
                merged["isrc"].pop(key, None)
            else:
                merged["isrc"][key] = after

        base_upgrade = baseline.get("upgrade", {})
        local_upgrade = local_baseline.get("upgrade", {})
        after_upgrade = cache.get("upgrade", {})
        upgrade_applied = {}
        for key in base_upgrade.keys() | after_upgrade.keys():
            before = base_upgrade.get(key, _MISSING)
            after = after_upgrade.get(key, _MISSING)
            if after == before:
                continue
            upgrade_applied[key] = merged["upgrade"].get(key, _MISSING) == local_upgrade.get(key, _MISSING)
            if not upgrade_applied[key]:
                continue
            if after is _MISSING:
                merged["upgrade"].pop(key, None)
            else:
                merged["upgrade"][key] = after

        base_quality = baseline.get("quality", {})
        local_quality = local_baseline.get("quality", {})
        after_quality = cache.get("quality", {})
        for key in base_quality.keys() | after_quality.keys():
            before = base_quality.get(key, _MISSING)
            after = after_quality.get(key, _MISSING)
            if after == before:
                continue
            paired = upgrade_applied.get(key)  # the quality record travels with its upgrade verdict
            if paired is False or (paired is None
                                   and merged["quality"].get(key, _MISSING) != local_quality.get(key, _MISSING)):
                continue
            if after is _MISSING:
                merged["quality"].pop(key, None)
            else:
                merged["quality"][key] = after

        before_excluded = baseline.get("shared_exclusions", set())
        after_excluded = cache.get("shared_exclusions", set())
        merged["shared_exclusions"] |= after_excluded - before_excluded
        merged["shared_exclusions"] -= before_excluded - after_excluded

        before_original = baseline.get("original", {})
        local_before_original = local_baseline.get("original", {})
        after_original = cache.get("original", {})
        for key in before_original.keys() | after_original.keys():
            before = before_original.get(key, _MISSING)
            after = after_original.get(key, _MISSING)
            if after == before:
                continue
            current = merged["original"].get(key, _MISSING)
            if after is _MISSING:
                if current == local_before_original.get(key, _MISSING):
                    merged["original"].pop(key, None)
            elif (key in merged["manual"] and merged["search"].get(key)
                  and not (isinstance(after, dict) and after.get("rejected") is True)):
                continue  # a hand-set match saved meanwhile outranks this original
            elif (current is _MISSING or current == local_before_original.get(key, _MISSING)
                  or _original_wins(after, current)):
                # Unchanged on disk since this cache loaded: this edit stands (a
                # same-day refusal must replace the hit). Otherwise rank them.
                merged["original"][key] = after

        payload = {
            "matching_version": MATCHING_CACHE_VERSION,
            "isrc": merged["isrc"], "search": merged["search"],
            "manual": sorted(merged["manual"]),
        }
        if merged["quality"]:
            payload["quality"] = merged["quality"]
        if merged["upgrade"]:
            payload["upgrade"] = merged["upgrade"]
        if merged["shared_exclusions"]:
            payload["shared_exclusions"] = sorted(merged["shared_exclusions"])
        if merged["original"]:
            payload["original"] = merged["original"]
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=path.name + ".", suffix=".tmp", delete=False) as stream:
                temporary = stream.name
                json.dump(payload, stream, indent=1)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None and os.path.exists(temporary):
                os.unlink(temporary)
        cache.update(merged)
        cache["dirty"] = False
        cache["_local_baseline"] = _snapshot(cache)
        _inherit_matches(cache)
        cache["_baseline"] = _snapshot(cache)
