"""Read effective matches and edit each account's resolution cache from the UI.

Each provider caches how a source track resolved to a catalog id on its side.
Successful catalog matches from sibling accounts can fill missing or negative
local entries. Other misses remain cached until removed. Edits stay local, and
forgetting a mapping also excludes that key from sibling search fallback so it
does not immediately reappear. This store makes both visible and correctable
without hand-editing JSON on the server.

Keys are the engine's normalized `track_key` ("<loose name>|<normalized
artist>"), not the original display text, so rows are shown lower-cased and
stripped. That is what the cache actually holds; inventing prettier text would
mean showing something the matcher never sees.
"""

import os

from ..engine.config import parse_args
from ..engine.resolve_cache import original_id, reject_original
from ..engine.runner import load_cache, save_cache
from ..engine.targets import provider_ids, target_class
from ..engine.track_references import normalize_track_reference
from .playlist_links import provider_label, track_url

# Row kinds the UI can ask for.
KINDS = ("all", "manual", "unmatched", "original", "cd")


def _tier(bit_depth, sampling_rate, hires):
    """Classify one edition as "hires", "cd" or "unknown".

    An explicit `hires` flag wins over bit depth. Without a flag, a bit depth
    above 16 is hi-res and exactly 16 is CD. A sampling rate alone says nothing.
    """
    if hires is True:
        return "hires"
    if hires is False:
        return "cd"
    if isinstance(bit_depth, (int, float)) and not isinstance(bit_depth, bool):
        if bit_depth > 16:
            return "hires"
        if bit_depth == 16:
            return "cd"
    return "unknown"


def _quality_index(cache):
    """Map catalog id -> stored fields of the edition it points at.

    Joins the candidate lists the matcher cached under `isrc` back onto a stored
    id. Candidates with no bit depth, sampling rate or hires flag are left out,
    and `hires` stays True, False or None as stored.
    """
    index = {}
    for candidates in (cache.get("isrc") or {}).values():
        if not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            target_id = candidate.get("id")
            if target_id is None:
                continue
            bit_depth = candidate.get("bit_depth")
            sampling_rate = candidate.get("sampling_rate")
            hires = candidate.get("hires")
            if bit_depth is None and sampling_rate is None and hires is None:
                continue
            index[str(target_id)] = {
                "bit_depth": bit_depth,
                "sampling_rate": sampling_rate,
                "hires": hires if isinstance(hires, bool) else None,
            }
    return index


def _row_quality(cache, key, target_id, index):
    """Quality of the edition a row points at, or None when nothing is known.

    The record written when the key resolved is used while it still names the
    row's id; otherwise the id join over cached ISRC candidates answers.
    """
    record = (cache.get("quality") or {}).get(key)
    if isinstance(record, dict) and str(record.get("id")) == str(target_id):
        source = record
    else:
        source = index.get(str(target_id)) if target_id else None
    if source is None:
        return None
    bit_depth = source.get("bit_depth")
    sampling_rate = source.get("sampling_rate")
    hires = source.get("hires")
    hires = hires if isinstance(hires, bool) else None
    if bit_depth is None and sampling_rate is None and hires is None:
        return None
    quality = {
        "bit_depth": bit_depth,
        "sampling_rate": sampling_rate,
        "hires": hires,
        "tier": _tier(bit_depth, sampling_rate, hires),
    }
    if source is record:
        for field in ("via", "superseded_id", "album"):
            if record.get(field) is not None:
                quality[field] = record[field]
    return quality


def _effective_id(cache, key, target_id, original_hits):
    """The id a sync actually uses for a key: its upgrade (hi-res) id when one is cached.

    A manual mapping and an original-song row keep their own id, because the
    resolver lets those win over an upgrade.
    """
    if target_id is None or key in original_hits:
        return target_id
    if key in (cache.get("manual") or ()) and key in (cache.get("search") or {}):
        return target_id
    entry = (cache.get("upgrade") or {}).get(key)
    if isinstance(entry, dict) and entry.get("id"):
        return str(entry["id"])
    return target_id


def _isrc_hits(cache, original_hits):
    """Map key -> catalog id for keys resolved through ISRC.

    Those never write `search`, so only their quality record lists them. A
    cached search miss for the same key does not hide it: the ISRC path runs
    first, so it is the match a sync actually uses. The same holds for an ISRC
    record recorded after an older automatic search pick (not a manual one);
    a reissue of that very pick is the search match's upgrade, not an ISRC hit.
    """
    search = cache.get("search") or {}
    manual = cache.get("manual") or ()

    def derived(key, record):
        if not search.get(key):
            return True
        if key in manual:
            return False
        via = record.get("via")
        return via == "isrc" or (
            via == "reissue" and str(record.get("superseded_id")) != str(search[key]))

    return {
        key: str(record["id"])
        for key, record in (cache.get("quality") or {}).items()
        if isinstance(record, dict) and record.get("id")
        and key not in original_hits and derived(key, record)
    }


def _row_target(cache, key, original_hits, isrc_hits):
    """The id a row shows for a key: original, then ISRC hit, then the search pick.

    One place decides it so the summary tally counts the tier of the row it shows.
    """
    if key in original_hits:
        return original_hits[key]
    if key in isrc_hits:
        return isrc_hits[key]
    return cache["search"].get(key)


def _quality_tally(cache, matched):
    """Counts for the summary line, from `(key, target_id)` pairs."""
    index = _quality_index(cache)
    tally = {"hires": 0, "cd": 0, "unknown": 0}
    for key, target_id in matched:
        quality = _row_quality(cache, key, target_id, index)
        tally[quality["tier"] if quality else "unknown"] += 1
    return tally


def _original_hits(cache):
    """Map key -> catalog id for active (non-rejected, non-manual, non-matched) originals."""
    search = cache.get("search") or {}
    manual = cache.get("manual") or ()
    out = {}
    for key, entry in (cache.get("original") or {}).items():
        if key in manual or search.get(key):
            continue
        target_id = original_id(entry)
        if target_id and entry.get("rejected") is not True:
            out[key] = target_id
    return out


def _original_only_misses(cache):
    """Keys whose only record is a non-rejected original miss (no ``search``
    entry, as after a throttled exact search). They list as "no match" rows."""
    search = cache.get("search") or {}
    return {
        key for key, entry in (cache.get("original") or {}).items()
        if key not in search and isinstance(entry, dict)
        and entry.get("rejected") is not True and not original_id(entry)
    }


class ResolveCacheError(RuntimeError):
    """A resolve-cache request that cannot be served, with user-facing copy."""


class ResolveCacheBusy(ResolveCacheError):
    """A write refused because a sync pass owns the cache right now."""


def _split_key(key):
    """("name", "artist") for a stored key.

    A key carries exactly one separator, because both halves are built by
    `normalize_text`, which turns every non-word character into a space. A
    legacy key that predates that guarantee keeps its extra separator in the
    artist rather than losing it.
    """
    name, _, artist = str(key).partition("|")
    return name, artist


class ResolveCacheStore:
    """Effective resolution caches as an editable table, one file per account."""

    def __init__(self, settings, sync=None, profiles=None):
        self._settings = settings
        # Consulted only to refuse writes while a pass holds the cache in memory.
        self._sync = sync
        self._profiles = profiles

    def _provider(self, identity):
        return self._profiles.provider_of(identity) if self._profiles else identity

    # -- paths -----------------------------------------------------------------
    def _path(self, provider_id):
        """Where a provider's cache lives, or None when it has no cache at all.

        Read through the target class so this opens exactly the file the engine
        writes, including any operator override of its environment variable.
        """
        provider = self._provider(provider_id)
        cls = target_class(provider)
        if cls is None:
            return None
        if self._profiles is None:
            self._settings.apply_to_env()
            return cls.resolve_cache_path(parse_args([]))
        return self._profiles.resolve_cache_path(provider_id)

    def _cache(self, provider_id, path):
        fallbacks = self._profiles.cache_fallback_files(provider_id, path) if self._profiles else ()
        return load_cache(path, fallbacks=fallbacks, provider=self._provider(provider_id))

    def _load(self, provider_id):
        path = self._path(provider_id)
        if path is None:
            raise ResolveCacheError(
                f"{provider_label(self._provider(provider_id))} does not keep a resolve cache.")
        return path, self._cache(provider_id, path)

    # -- reads -----------------------------------------------------------------
    def providers(self):
        """One row per provider whose cache file exists, with its counts.

        A provider that has never resolved anything has no file and is left out,
        so the page shows the services actually in use rather than seven tabs of
        zeroes.
        """
        out = []
        identities = (
            [profile.id for profile in self._profiles.list()]
            if self._profiles else provider_ids()
        )
        for provider_id in identities:
            path = self._path(provider_id)
            if path is None:
                continue
            cache = self._cache(provider_id, path)
            original_hits = _original_hits(cache)
            isrc_hits = _isrc_hits(cache, original_hits)
            if (not os.path.exists(path) and not cache["search"] and not cache["isrc"]
                    and not original_hits and not isrc_hits):
                continue
            search = cache["search"]
            all_keys = (search.keys() | original_hits.keys() | isrc_hits.keys()
                        | (_original_only_misses(cache) - isrc_hits.keys()))
            matched = [
                (key, _effective_id(
                    cache, key, _row_target(cache, key, original_hits, isrc_hits), original_hits))
                for key in all_keys
            ]
            row = {
                "id": provider_id,
                "name": (
                    self._profiles.display_name(
                        provider_id, provider_label(self._provider(provider_id))
                    )
                    if self._profiles else provider_label(provider_id)
                ),
                "total": len(all_keys),
                "manual": sum(1 for key in cache["manual"] if key in search),
                "unmatched": sum(
                    1 for key in all_keys
                    if not search.get(key) and key not in original_hits and key not in isrc_hits
                ),
                "original": len(original_hits),
                "quality": _quality_tally(cache, [pair for pair in matched if pair[1]]),
            }
            if self._profiles is not None:
                row["provider"] = self._provider(provider_id)
            out.append(row)
        return out

    def entries(self, provider_id, *, query="", kind="all", offset=0, limit=50):
        """One page of `{total, entries}` for a provider, filtered and searched.

        Paged here rather than in the browser because a live cache runs to a few
        thousand rows per provider.
        """
        if kind not in KINDS:
            raise ResolveCacheError(f"Unknown filter '{kind}'.")
        _path, cache = self._load(provider_id)
        original_hits = _original_hits(cache)
        isrc_hits = _isrc_hits(cache, original_hits)
        index = _quality_index(cache)
        needle = str(query or "").strip().casefold()
        rows = []
        for key in (cache["search"].keys() | original_hits.keys() | isrc_hits.keys()
                    | (_original_only_misses(cache) - isrc_hits.keys())):
            manual = key in cache["manual"] and key in cache["search"]
            original = key in original_hits
            is_isrc = key in isrc_hits
            target_id = _row_target(cache, key, original_hits, isrc_hits)
            target_id = _effective_id(cache, key, target_id, original_hits)
            resolved = _row_quality(cache, key, target_id, index) if target_id else None
            if kind == "manual" and not manual:
                continue
            if kind == "original" and not original:
                continue
            if kind == "unmatched" and target_id:
                continue
            if kind == "cd" and (resolved is None or resolved["tier"] != "cd"):
                continue
            if needle and needle not in key.casefold() and needle not in str(target_id or "").casefold():
                continue
            name, artist = _split_key(key)
            error = None
            if manual and target_id:
                try:
                    normalize_track_reference(self._provider(provider_id), target_id)
                except ValueError as exc:
                    error = str(exc)
            row = {
                "key": key,
                "name": name,
                "artist": artist,
                "target_id": "" if target_id is None else str(target_id),
                "manual": manual,
                "original": original,
                "url": "" if error else track_url(self._provider(provider_id), target_id),
            }
            if is_isrc:
                row["isrc"] = True
            if error:
                row["validation_error"] = error
            if resolved is not None:
                row["quality"] = resolved
            rows.append(row)
        rows.sort(key=lambda row: (row["name"], row["artist"]))
        offset = max(0, int(offset))
        limit = max(1, min(int(limit), 200))
        return {"total": len(rows), "entries": rows[offset:offset + limit]}

    # -- writes ----------------------------------------------------------------
    def _guard(self):
        """Refuse a write while a sync pass is running.

        Keep interactive edits out of an active pass rather than queueing them
        behind a sync that can run for many minutes. Merge-on-save also protects
        these edits from concurrent writers in another process.
        """
        if self._sync is not None and self._sync.status().get("running"):
            raise ResolveCacheBusy(
                "A sync is running and owns the resolve caches. Try again once it finishes.")

    def set(self, provider_id, key, target_id):
        """Point a key at a catalog id by hand, and record that a person chose it."""
        self._guard()
        path, cache = self._load(provider_id)
        original_hits = _original_hits(cache)
        if (key not in cache["search"] and key not in original_hits
                and key not in _original_only_misses(cache) and key not in _isrc_hits(cache, original_hits)):
            raise ResolveCacheError("That mapping is no longer in the cache. Refresh the list.")
        provider = self._provider(provider_id)
        cls = target_class(provider)
        try:
            normalized = cls.normalize_manual_track_id(target_id)
        except ValueError as exc:
            raise ResolveCacheError(str(exc)) from exc
        if not normalized:
            raise ResolveCacheError(
                f"Paste a {provider_label(provider)} track link or id.")
        cache["search"][key] = normalized
        cache["manual"].add(key)
        (cache.get("quality") or {}).pop(key, None)  # it described the automatic pick
        entry = (cache.get("original") or {}).get(key)
        if entry is not None and not (isinstance(entry, dict) and entry.get("rejected") is True):
            del cache["original"][key]  # a rejection outlives the hand-set match
        cache["dirty"] = True
        save_cache(path, cache, manual_keys={key})
        name, artist = _split_key(key)
        return {
            "key": key,
            "name": name,
            "artist": artist,
            "target_id": normalized,
            "manual": True,
            "original": False,
            "url": track_url(provider, normalized),
        }

    def delete(self, provider_id, key):
        """Forget a mapping so the next pass resolves the track again.

        An original-song row is rejected instead: that fallback is never
        searched or added again for this account.
        """
        self._guard()
        path, cache = self._load(provider_id)
        if key in _isrc_hits(cache, _original_hits(cache)):
            record = cache["quality"].pop(key)
            (cache.get("upgrade") or {}).pop(key, None)
            base = record.get("base")
            ids = {str(record[name]) for name in ("id", "superseded_id") if record.get(name)}
            if isinstance(base, dict) and base.get("id"):
                ids.add(str(base["id"]))
            for code, candidates in list(cache["isrc"].items()):
                if any(isinstance(item, dict) and str(item.get("id")) in ids for item in candidates or ()):
                    del cache["isrc"][code]  # else the next sync rebuilds the row from it
            cache["search"].pop(key, None)
            cache["dirty"] = True
            save_cache(path, cache)
            return {"ok": True}
        if key in _original_hits(cache):
            reject_original(cache, key)
            (cache.get("upgrade") or {}).pop(key, None)
            # Keep the key listed, as "no match", so clearing no-match entries
            # can still send it back to an exact search.
            cache["search"].setdefault(key, None)
            save_cache(path, cache)
            return {"ok": True}
        if key in _original_only_misses(cache):
            del cache["original"][key]  # searched again on the next pass
            (cache.get("upgrade") or {}).pop(key, None)
            cache["dirty"] = True
            save_cache(path, cache)
            return {"ok": True}
        if key not in cache["search"]:
            return {"ok": False}
        del cache["search"][key]
        cache["manual"].discard(key)
        (cache.get("quality") or {}).pop(key, None)
        (cache.get("upgrade") or {}).pop(key, None)
        # A stale original hidden behind this mapping must not take its place;
        # a rejection stays.
        entry = (cache.get("original") or {}).get(key)
        if entry is not None and not (isinstance(entry, dict) and entry.get("rejected") is True):
            del cache["original"][key]
        if cache.get("_fallbacks", (None, ()))[1]:
            cache["shared_exclusions"].add(key)
        cache["dirty"] = True
        save_cache(path, cache)
        return {"ok": True}

    def clear_unmatched(self, provider_id):
        """Drop every "searched, found nothing" entry for one provider.

        These are the entries that make a miss permanent, and a live cache holds
        thousands of them, so removing them one row at a time is not an option.

        Both negative caches go: the `search` misses the table lists, and the
        empty ISRC lookups, which are just as sticky and block the far more
        accurate ISRC path from ever being retried. Non-rejected original misses
        are also dropped, while original hits and rejections stay intact.
        """
        self._guard()
        path, cache = self._load(provider_id)
        original_hits = _original_hits(cache)
        stale = [key for key, value in cache["search"].items() if not value and key not in original_hits]
        for key in stale:
            del cache["search"][key]
            cache["manual"].discard(key)
        stale_isrc = [key for key, value in cache["isrc"].items() if not value]
        for key in stale_isrc:
            del cache["isrc"][key]
        stale_original = [
            key
            for key, entry in (cache.get("original") or {}).items()
            if not isinstance(entry, dict)
            or (entry.get("rejected") is not True and not original_id(entry))
        ]
        for key in stale_original:
            del cache["original"][key]
        if stale or stale_isrc or stale_original:
            cache["dirty"] = True
            save_cache(path, cache)
        # A key cleared from either negative cache counts once.
        return {"removed": len(set(stale) | set(stale_original)), "removed_isrc": len(stale_isrc)}
