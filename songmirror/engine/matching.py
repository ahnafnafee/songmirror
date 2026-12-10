"""Track identity and matching.

The hierarchy every cross-service music tool uses: a hard identifier (ISRC or a
cached link) first, then a fuzzy search scored against title/artist/duration.
The fuzzy layer is RapidFuzz `token_set_ratio` (order/subset/decoration
tolerant) plus Jaro-Winkler (short strings, transliteration near-misses), run
over both raw and romanized (anyascii) variants so different scripts match. The
performer, version, and duration gates prevent a similar title from outweighing
evidence that the candidate is a different recording.
"""

import math
import re
import unicodedata
from datetime import datetime, timezone

from anyascii import anyascii
from rapidfuzz import fuzz
from rapidfuzz.distance import JaroWinkler

FUZZY_THRESHOLD = 0.92
DURATION_TOLERANCE_MS = 2500
CATALOG_DURATION_TOLERANCE_MS = 5000

PAREN_FEAT_RE = re.compile(r"[\(\[]\s*(feat|featuring|ft|with)\b.*?[\)\]]", re.IGNORECASE)
TRAILING_FEAT_RE = re.compile(
    r"\s+(?:feat|featuring|ft)\.?\s+.*?(?=\s*[\(\[\{]|\s+[-–—]\s+|$)",
    re.IGNORECASE,
)
CATALOG_TAG = r"(?:(?:\d{4}\s+)?re-?master(?:ed)?(?:\s+\d{4})?|clean|explicit)"
BRACKETED_CATALOG_TAG_RE = re.compile(rf"[\(\[]\s*(?:{CATALOG_TAG})\s*[\)\]]", re.IGNORECASE)
TRAILING_CATALOG_TAG_RE = re.compile(rf"\s*[-–—]\s*(?:{CATALOG_TAG})\s*$", re.IGNORECASE)
FROM_RELEASE_RE = re.compile(
    r'''\s*(?:[-–—]\s*from|[\(\[]\s*from)\s+(?:"[^"]+"|'[^']+'|“[^”]+”|‘[^’]+’)\s*[\)\]]?\s*$''',
    re.IGNORECASE,
)
BONUS_TRACK_SUFFIX_RE = re.compile(
    r"(?:\s+[-–—/]\s*bonus\s+track|\s*[\(\[]\s*bonus\s+track\s*[\)\]])\s*$",
    re.IGNORECASE,
)
CREATIVE_VERSION_PATTERNS = (
    ("live", re.compile(r"\b(?:live|canli|ao vivo|en vivo)\b", re.IGNORECASE)),
    ("acoustic", re.compile(r"\b(?:acoustic|akustik|acustic[oa]|acoustique|unplugged|stripped)\b", re.IGNORECASE)),
    ("remix", re.compile(r"\b(?:remix|rework|mashup)\b", re.IGNORECASE)),
    ("dub", re.compile(r"\b(?:dub|dubbed)\b", re.IGNORECASE)),
    ("mix", re.compile(r"\bmix\b", re.IGNORECASE)),
    ("edit", re.compile(r"\bedit\b", re.IGNORECASE)),
    ("vip", re.compile(r"\bvip\b", re.IGNORECASE)),
    ("instrumental", re.compile(r"\binstrumental\b", re.IGNORECASE)),
    ("karaoke", re.compile(r"\bkaraoke\b", re.IGNORECASE)),
    ("piano", re.compile(r"\bpiano\b", re.IGNORECASE)),
    ("demo", re.compile(r"\bdemo\b", re.IGNORECASE)),
    ("session", re.compile(r"\bsession\b", re.IGNORECASE)),
    ("alternate-speed", re.compile(r"\b(?:sped up|slowed(?: down)?|nightcore)\b", re.IGNORECASE)),
    ("mix-format", re.compile(r"\b(?:mono|stereo)\b", re.IGNORECASE)),
    ("cover", re.compile(r"\bcover\b", re.IGNORECASE)),
    ("a-cappella", re.compile(r"\ba ?ca?pp?ella\b", re.IGNORECASE)),
    ("orchestral", re.compile(r"\b(?:orchestral|orchestra|symphonic)\b", re.IGNORECASE)),
    ("re-recording", re.compile(r"\bre ?record(?:ed|ing)\b", re.IGNORECASE)),
    ("reverb", re.compile(r"\breverb\b", re.IGNORECASE)),
    ("spatial", re.compile(r"\b(?:8d|binaural)\b", re.IGNORECASE)),
    ("solo", re.compile(r"\bsolo\b", re.IGNORECASE)),
    ("alternate", re.compile(r"\b(?:alternate|alternative)\b", re.IGNORECASE)),
)


def _added_at_epoch(value):
    """Normalize provider date-added values to Unix seconds when possible.

    Providers currently expose a mix of ISO-8601 strings and Unix timestamps
    (seconds or milliseconds). Comparing their raw strings puts, for example,
    every numeric timestamp before every ISO date regardless of chronology.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}", text):
        year = int(text)
        if 1 <= year <= 9999:
            return datetime(year, 1, 1, tzinfo=timezone.utc).timestamp()
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        timestamp = float(text)
        if not math.isfinite(timestamp):
            return None
        # Bring millisecond/microsecond/nanosecond values down to seconds. The
        # threshold is safely beyond any date a playlist API can return.
        while abs(timestamp) > 32_503_680_000:
            timestamp /= 1000
        return timestamp
    if text[-1:] in {"Z", "z"}:
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def track_addition_order_key(track, *, source_rank=0, playlist_position=0):
    """Oldest-first key with deterministic source-position fallback.

    A trustworthy date-added value is the best cross-provider chronology. If a
    provider does not expose one (Apple, Amazon, and YouTube currently do not),
    its playlist position is the only truthful order evidence available.
    """
    timestamp = _added_at_epoch(track.get("added_at"))
    if timestamp is None:
        return 1, source_rank, playlist_position, 0
    return 0, timestamp, source_rank, playlist_position


def tracks_oldest_first(tracks):
    """Return tracks in date-added order, preserving playlist order as fallback."""
    positioned = list(enumerate(tracks))
    positioned.sort(key=lambda item: track_addition_order_key(
        item[1], playlist_position=item[0]))
    return [track for _, track in positioned]


def normalize_text(value):
    """Unicode-aware: keeps letters/digits in ANY script (Cyrillic, CJK,
    Bengali, ...). A Latin-only character class silently empties non-Latin
    titles, which breaks matching and can delete real tracks.

    Casefolding can itself produce a decomposed sequence. Recompose that output
    before punctuation removal, and collapse the redundant combining dot from
    Turkish capital dotted I. Otherwise ``İki`` becomes ``i ki`` when the mark
    is mistaken for punctuation. Do not discard combining marks wholesale:
    doing so would conflate accent-distinct canonical keys in every language.
    """
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKC", str(value)).casefold()
    normalized = unicodedata.normalize("NFKC", normalized.replace("i\u0307", "i"))
    normalized = re.sub(r"[\W_]+", " ", normalized)
    return " ".join(normalized.split())


def normalize_isrc(value):
    """Canonical ISRC spelling across provider APIs and old cache entries.

    ISRC is case-insensitive and commonly rendered with optional punctuation
    (``GB-SMU-26-29433`` vs ``GBSMU2629433``). Canonical membership must not
    treat those presentation differences as different recordings.
    """
    return re.sub(r"[^A-Za-z0-9]+", "", str(value or "")).upper()


def normalize_canonical_id(value):
    """Normalize the ISRC portion of an ``i:`` identity; preserve other kinds."""
    canonical = str(value or "")
    if not canonical.startswith("i:"):
        return canonical
    isrc = normalize_isrc(canonical[2:])
    return f"i:{isrc}" if isrc else canonical


def _without_feature_credits(name):
    return TRAILING_FEAT_RE.sub("", PAREN_FEAT_RE.sub(" ", str(name or "")))


def loose_name(name):
    """Title with feat-clauses stripped — '(feat. X)' is the classic drift for
    the SAME song. Version qualifiers like (Live)/(Acoustic) are kept: those
    are different recordings — but the abbreviation 'ver' expands to 'version'
    so 'Twin Ver.' and 'Twin Version' agree token-for-token. Preserve titles
    made only of symbols so unrelated tracks never share an empty title key."""
    raw = str(name or "").strip()
    cleaned = normalize_text(_without_feature_credits(raw))
    cleaned = re.sub(r"\bver\b", "version", cleaned)
    return cleaned or normalize_text(raw) or raw.casefold()


def catalog_name(name):
    """A conservative title identity for destination-side duplicate guards.

    Providers often expose the same audio under a second catalog id with a
    remaster year, clean/explicit label, or soundtrack-release suffix. Those
    decorations are safe to ignore when artist and duration also agree. Creative
    qualifiers (remix, acoustic, live, piano, radio edit, etc.) deliberately
    remain, so genuinely different recordings never collapse merely by title.
    """
    cleaned = BONUS_TRACK_SUFFIX_RE.sub("", str(name or ""))
    while True:
        previous = cleaned
        cleaned = BRACKETED_CATALOG_TAG_RE.sub(" ", cleaned)
        cleaned = TRAILING_CATALOG_TAG_RE.sub(" ", cleaned)
        cleaned = FROM_RELEASE_RE.sub(" ", cleaned)
        if cleaned == previous:
            break
    normalized = loose_name(cleaned)
    markers = creative_version_markers(cleaned)
    if markers and markers != {"alternate-version"}:
        # Acoustic / Acoustic Version name the same variant. The compatibility
        # gate still compares named mixes, venues, and other version details.
        for _marker, pattern in CREATIVE_VERSION_PATTERNS:
            normalized = re.sub(rf"({pattern.pattern})\s+version\b", r"\1", normalized,
                                flags=re.IGNORECASE)
    return " ".join(normalized.split())


def creative_version_markers(name):
    """Recording-changing title qualifiers that must agree during fuzzy search.

    Search APIs regularly rank a live/acoustic/remix release above the ordinary
    studio track. Similar title/artist text (and occasionally similar duration)
    is not enough evidence to substitute one for the other. Generic "version"
    is used only when no more specific qualifier explains it, so "Piano
    Version" and "Piano" still describe the same creative variant.
    """
    normalized = romanized(loose_name(name))
    markers = {
        marker
        for marker, pattern in CREATIVE_VERSION_PATTERNS
        if pattern.search(normalized)
    }
    if not markers and re.search(r"\bversion\b", normalized):
        markers.add("alternate-version")
    return markers


def search_title_without_version(title):
    """Drop trailing recording qualifiers when constructing alternate queries."""
    while suffix := re.search(r"\s*(\([^()]*\)|\[[^\[\]]*\]|\s+[-–—]\s+[^-–—]+)$", title):
        base = title[:suffix.start()].strip()
        if not base or not creative_version_markers(suffix.group(1)):
            break
        title = base
    return title


def romanized(text):
    """ASCII romanization for cross-script matching (Камин->kamin, ত্রি->tri).
    Cyrillic / Bengali / Greek / Arabic romanize reliably; CJK yields a Chinese
    reading, so kanji/kana titles stay best-effort."""
    return normalize_text(anyascii(str(text or "")))


def featured_artists(name):
    """Explicit guest credits, independent of title-vs-artist API formatting."""
    credits = []
    for pattern in (PAREN_FEAT_RE, TRAILING_FEAT_RE):
        for match in pattern.finditer(str(name or "")):
            credit = re.sub(r"^[\s(\[]*(?:feat|featuring|ft|with)\b\.?\s*", "", match[0], flags=re.IGNORECASE)
            credit = credit.rstrip(")] ")
            credits.extend(part.strip() for part in re.split(r"\s*(?:,|&|\band\b)\s*", credit) if part.strip())
    return credits


def _has_credit(credit, artists):
    return f" {romanized(credit)} " in f" {romanized(artists)} "


def _credit_spelling(value):
    """Normalize an internal dollar used as S in a performer credit."""
    return re.sub(r"(?<=[A-Za-z])\$(?=[A-Za-z])", "s", str(value or ""))


def recording_version_signature(name):
    """Recording family plus named mix, venue, or version-number qualifiers.

    Token-set title similarity cannot distinguish two DJs' remixes or two
    concerts. Compare explicit qualifiers before fuzzy scoring, while allowing
    label spelling differences such as Acoustic Version / Akustik.
    """
    name = BONUS_TRACK_SUFFIX_RE.sub("", str(name or ""))
    markers = frozenset(creative_version_markers(name))
    details = set()
    for part in re.split(r"\s+[-–—]\s+|[()\[\]{}]", _without_feature_credits(name))[1:]:
        if not creative_version_markers(part):
            continue
        normalized = romanized(loose_name(part))
        for marker, pattern in CREATIVE_VERSION_PATTERNS:
            normalized = pattern.sub(marker, normalized)
        if markers != {"alternate-version"}:
            normalized = re.sub(r"\bversion\b", "", normalized)
        detail = " ".join(sorted(normalized.split()))
        if detail != " ".join(sorted(markers)):
            details.add(detail)
    return markers, frozenset(details)


def recording_versions_compatible(name, artists, cand_name, cand_artists):
    if recording_version_signature(name) != recording_version_signature(cand_name):
        return False
    features, cand_features = featured_artists(name), featured_artists(cand_name)
    if isinstance(artists, str):
        artists = [artists]
    if isinstance(cand_artists, str):
        cand_artists = [cand_artists]
    credits = _credit_spelling(" ".join([*(artists or []), *features]))
    cand_credits = _credit_spelling(" ".join([*(cand_artists or []), *cand_features]))
    return all(_has_credit(_credit_spelling(guest), cand_credits) for guest in features) and all(
        _has_credit(_credit_spelling(guest), credits) for guest in cand_features
    )


def track_artist(track):
    """Artist text for provider rows with either singular or plural credits."""
    return track.get("artist") or ", ".join(track.get("artists") or [])


def track_key(name, artist, *, stylized_credit=False):
    credits = str(artist or "")
    if stylized_credit:
        credits = _credit_spelling(credits)
    for guest in featured_artists(name):
        if stylized_credit:
            guest = _credit_spelling(guest)
        if not _has_credit(guest, credits):
            credits += " " + guest
    return f"{loose_name(name)}|{normalize_text(credits)}"


def _sim_strict(a, b):
    """0..1 similarity that PENALIZES extra words (token_sort) with a
    Jaro-Winkler floor for short strings / transliteration near-misses. Rejects
    different versions whose titles carry extra words when duration can't."""
    if not a or not b:
        return 0.0
    return max(fuzz.token_sort_ratio(a, b) / 100.0, JaroWinkler.normalized_similarity(a, b))


def _sim_loose(a, b):
    """0..1 token-set similarity: order-, subset- and decoration-tolerant. High
    when one string's tokens are a subset of the other (multi-artist credits,
    decorated video titles). Trusted for titles only with duration support."""
    if not a or not b:
        return 0.0
    return fuzz.token_set_ratio(a, b) / 100.0


def _name_variants(text):
    return {v for v in (loose_name(text), romanized(text)) if v}


def _best(sim, q_variants, c_variants):
    return max((sim(a, b) for a in q_variants for b in c_variants if a and b), default=0.0)


def _artist_variants(track):
    artists = track.get("artists") or ([track["artist"]] if track.get("artist") else [])
    joined = " ".join(str(artist) for artist in artists if artist)
    display = track.get("artist") or joined
    variants = {
        variant
        for variant in (
            normalize_text(joined),
            romanized(joined),
            normalize_text(display),
            romanized(display),
            normalize_text(_credit_spelling(joined)),
            romanized(_credit_spelling(joined)),
            normalize_text(_credit_spelling(display)),
            romanized(_credit_spelling(display)),
        )
        if variant
    }
    # Provider punctuation varies for compact stage names (AC/DC vs ACDC,
    # M|A|R|R|S vs MARRS). Keep the ordinary tokenized forms too so multi-artist
    # subset matching still behaves as before.
    variants.update(variant.replace(" ", "") for variant in list(variants))
    # "Treacherous Three" vs "The Treacherous Three": a leading
    # article alone must not push a correct performer under the threshold.
    variants.update(variant[4:] for variant in list(variants)
                    if variant.startswith("the ") and len(variant) > 4)
    return variants


def _artist_names(track):
    artists = track.get("artists") or track.get("artist") or []
    if isinstance(artists, str):
        artists = [artists]
    # Auto-generated channel placeholders convey no performer evidence. They
    # cannot validate a search result or contradict a previously proven ID.
    unavailable = {"", "release", "release topic", "unknown artist", "various artists"}
    return [str(artist).strip() for artist in artists
            if romanized(str(artist or "")) not in unavailable]


def _artist_similarity(track, candidate):
    """Compare complete performer credits, allowing a provider's primary credit.

    Token subsets make "AURORA Tribute Band" a perfect match for "AURORA".
    Split only credit separators, then compare whole names. When both sides
    expose joined credits, require a complete credit set to match, not just a
    common fragment of two different comma-containing band names.
    """
    names, candidates = _artist_names(track), _artist_names(candidate)
    tribute = re.compile(r"\b(?:tribute|karaoke|covers?|renditions?)\b")
    left_markers = set(tribute.findall(romanized(" ".join(names))))
    right_markers = set(tribute.findall(romanized(" ".join(candidates))))
    if left_markers != right_markers:
        return 0.0

    def split_credits(values):
        return [part.strip() for value in values
                for part in re.split(r"\s*(?:,|;|&|\b(?:feat|ft)\.?\s|\bfeaturing\s|\band\b|\bwith\b)\s*", value,
                                     flags=re.IGNORECASE) if part.strip()]

    def variants(values):
        out = {v for value in values for v in _artist_variants({"artist": value})}
        # Soundtrack brands may add "Music" to an otherwise complete multiword
        # credit ("League of Legends Music"). Do not shorten compact stage names.
        out.update(v.removesuffix(" music") for v in list(out)
                   if v.endswith(" music") and len(v.split()) >= 4)
        return out

    def similarity(left, right):
        return _best(lambda a, b: fuzz.token_sort_ratio(a, b) / 100.0, left, right)

    def all_credits(left, right):
        right_variants = variants(right)
        return min((similarity(variants([name]), right_variants) for name in left), default=0.0)

    left_parts, right_parts = split_credits(names), split_credits(candidates)
    if not left_parts or not right_parts:
        return 0.0
    # Fuzzy aggregate strings can hide one conflicting performer in a long
    # shared credit. Only exact formatting equivalence or a complete subset of
    # credited names is sufficient; a shared guest alone is not.
    if variants([" ".join(names)]) & variants([" ".join(candidates)]):
        return 1.0
    return max(
        all_credits(left_parts, right_parts),
        all_credits(right_parts, left_parts),
    )


def recording_metadata_compatible(track, candidate, *, compare_artists=True):
    """Reject explicit recording conflicts, including on ID and archive paths.

    Missing metadata cannot disprove a hard identifier. Known performer or
    length disagreements can: older automatic mappings are not independent
    evidence that overrides the provider's actual recording metadata.
    """
    if not recording_versions_compatible(
        track.get("name"), track.get("artists") or track.get("artist"),
        candidate.get("name"), candidate.get("artists") or candidate.get("artist"),
    ):
        return False
    return recording_performance_compatible(track, candidate, compare_artists=compare_artists)


def recording_performance_compatible(track, candidate, *, compare_artists=True):
    """Whether usable performer and duration evidence can describe the same audio.

    Historical hard identities tolerate mutable version labels, but must not
    equate a different performer or a materially different recording length.
    """
    if compare_artists and _artist_names(track) and _artist_names(candidate) and _artist_similarity(track, candidate) < FUZZY_THRESHOLD:
        return False
    duration, candidate_duration = track.get("duration_ms"), candidate.get("duration_ms")
    if duration is not None and candidate_duration is not None:
        if duration > 0 and candidate_duration > 0:
            return abs(duration - candidate_duration) <= CATALOG_DURATION_TOLERANCE_MS
    return True


def fuzzy_in(key, keys, threshold=FUZZY_THRESHOLD):
    # ponytail: O(len(keys)) scan per unmatched track; fine for playlist-sized
    # sets, index it if someone mirrors a 50k-track monster.
    return any(_sim_loose(key, k) >= threshold for k in keys)


def score_candidate(name, artists, duration_ms, cand_name, cand_artist, cand_duration_ms):
    """(score in 0..1, acceptable) for a search-result candidate vs the wanted
    track — the fuzzy fallback when no ISRC/link resolves it."""
    wanted = {"name": name, "artists": artists, "duration_ms": duration_ms}
    candidate = {"name": cand_name, "artist": cand_artist, "duration_ms": cand_duration_ms}
    if not recording_metadata_compatible(wanted, candidate):
        return 0.0, False
    if isinstance(artists, str):
        artists = [artists]
    q_names, c_names = _name_variants(name), _name_variants(cand_name)
    name_strict = _best(_sim_strict, q_names, c_names)
    name_loose = _best(_sim_loose, q_names, c_names)

    artist_sim = _artist_similarity(wanted, candidate)

    if duration_ms is not None and cand_duration_ms is not None:
        delta = abs(duration_ms - cand_duration_ms)
        duration_score = max(0.0, 1.0 - delta / (DURATION_TOLERANCE_MS * 4))
        duration_close = delta <= DURATION_TOLERANCE_MS
    else:
        duration_score, duration_close = 0.5, False

    name_sim = max(name_strict, name_loose) if duration_close else name_strict
    score = 0.45 * name_sim + 0.35 * artist_sim + 0.20 * duration_score
    strong = duration_close and name_sim >= 0.78 and artist_sim >= FUZZY_THRESHOLD
    fuzzy = name_strict >= 0.88 and artist_sim >= FUZZY_THRESHOLD
    # Reuse same_catalog_recording's rule for search results: a
    # remaster-year / clean / explicit catalog decoration with the same artist
    # and a near-identical length is the same audio ("Plush (2017 Remaster)").
    catalog = (
        duration_ms is not None and cand_duration_ms is not None
        and abs(duration_ms - cand_duration_ms) <= CATALOG_DURATION_TOLERANCE_MS
        and artist_sim >= FUZZY_THRESHOLD
        and bool(catalog_name(name)) and catalog_name(name) == catalog_name(cand_name)
    )
    return score, (strong or fuzzy or catalog)


def spotify_track_keys(track):
    credits = [*track["artists"], " ".join(track["artists"])]
    # Keep existing cache/search keys while adding a cross-provider spelling
    # alias: Asap Rocky and A$AP Rocky must not create separate playlist copies.
    keys = {track_key(track["name"], artist) for artist in credits}
    keys.update(track_key(track["name"], artist, stylized_credit=True) for artist in credits)
    return keys


def same_catalog_recording(track, candidate):
    """Whether two provider entries are safely interchangeable recordings.

    This is intentionally narrower than search matching: exact catalog-normalized
    title, strongly overlapping artist credits, and (when both providers expose
    it) near-identical duration. It catches alternate catalog releases without
    treating an acoustic/live/remix/version as the ordinary track.
    """
    if not recording_metadata_compatible(track, candidate):
        return False
    wanted = catalog_name(track.get("name"))
    existing = catalog_name(candidate.get("name"))
    if not wanted or wanted != existing:
        return False

    artist_sim = _artist_similarity(track, candidate)
    if artist_sim < FUZZY_THRESHOLD:
        return False

    duration = track.get("duration_ms")
    candidate_duration = candidate.get("duration_ms")
    if duration is not None and candidate_duration is not None:
        return abs(duration - candidate_duration) <= CATALOG_DURATION_TOLERANCE_MS
    return True


def same_unresolved_recording(source_track, existing_track, threshold=0.8):
    """Whether an unresolved source item can safely protect an existing copy.

    This guard intentionally favors retention, but title and artist evidence
    must be evaluated independently. Comparing one combined ``title|artist``
    string lets a shared title and one common artist token outweigh a different
    performer (for example, two unrelated songs named "Bad Blood"). Duration,
    when both providers expose it, must also agree closely.
    """
    if not recording_versions_compatible(
        source_track.get("name"), source_track.get("artists") or source_track.get("artist"),
        existing_track.get("name"), existing_track.get("artists") or existing_track.get("artist"),
    ):
        return False

    title_similarity = _best(
        _sim_loose,
        _name_variants(source_track.get("name")),
        _name_variants(existing_track.get("name")),
    )
    if title_similarity < threshold:
        return False
    if _artist_similarity(source_track, existing_track) < FUZZY_THRESHOLD:
        return False

    source_duration = source_track.get("duration_ms")
    existing_duration = existing_track.get("duration_ms")
    if source_duration is not None and existing_duration is not None:
        return abs(source_duration - existing_duration) <= CATALOG_DURATION_TOLERANCE_MS
    return True


def compute_diff(sp_tracks, target_tracks, expected_by_sp, target_id_of, threshold=FUZZY_THRESHOLD,
                 trusted=frozenset(), superseded=None, replacements=None):
    """Set diff shared by every target.

    expected_by_sp: {spotify_track_id: set(target_ids)} the Spotify track is
    known to correspond to (cached links + ISRC candidates). target_id_of(t):
    the target's stable id for one of its existing tracks.

    to_add: Spotify tracks with no matching id and no exact title|artist key on
    the target, sorted by added_at ascending so the newest lands last.
    to_remove: target tracks whose id isn't expected and whose key has no exact
    or fuzzy Spotify match (fuzzy applies only to this destructive side, as the
    guard against a metadata mismatch deleting a real track).
    trusted: {(source track id, str(target id))} pairs accepted on purpose
    across versions (an original-song match); those skip the recording
    compatibility check, for that exact pair only.
    superseded: {source track id: set(str target ids)} entries a target has
    deliberately replaced with a better edition. They never satisfy that source
    track by title key, and stop being protected by it once its replacement
    (a non-empty expected set) is already on the target.
    replacements: {source track id: set(str target ids)} the replacement ids of
    superseded tracks. When given, a superseded entry is only retired once one
    of those ids is present in the track's expected set; other expected ids
    (an original-song match) neither retire it nor stop the track being added.
    """
    superseded = superseded or {}
    target_by_id, target_by_key = {}, {}
    for track in target_tracks:
        if target_id_of(track):
            target_by_id.setdefault(target_id_of(track), []).append(track)
        target_by_key.setdefault(track_key(track["name"], track_artist(track)), []).append(track)

    def compatible(source, target):
        return recording_metadata_compatible(source, target)

    expected_all = set()
    sp_by_version = {}
    to_add = []
    for tr in sp_tracks:
        tr_id = tr.get("id")
        expected = expected_by_sp.get(tr_id) or set()
        expected = {
            tid for tid in expected
            if any(
                (tr_id, str(tid)) in trusted or compatible(tr, target)
                for target in target_by_id.get(tid, [])
            )
        }
        expected_all |= expected
        keys = spotify_track_keys(tr)
        version = recording_version_signature(tr.get("name"))
        replaced = {str(x) for x in superseded.get(tr_id) or ()}
        replacement_present = bool(expected)
        if replaced and replacements is not None:
            replacement_present = bool(
                {str(t) for t in expected} & replacements.get(tr_id, set()))
        sp_by_version.setdefault(version, []).append(
            (keys, tr, replaced if replacement_present else frozenset()))
        if expected and (replacement_present or not replaced):
            continue
        if any(compatible(tr, target) for key in keys for target in target_by_key.get(key, [])
               if not replaced or str(target_id_of(target)) not in replaced):
            continue
        to_add.append(tr)
    to_add = tracks_oldest_first(to_add)

    to_remove = []
    for t in target_tracks:
        tid = target_id_of(t)
        if tid and tid in expected_all:
            continue
        key = track_key(t["name"], track_artist(t))
        sources = sp_by_version.get(
            recording_version_signature(t.get("name")), []
        )
        if any((key in keys or fuzzy_in(key, keys, threshold)) and compatible(source, t)
               and not (blocked and str(tid) in blocked)
               for keys, source, blocked in sources):
            continue
        to_remove.append(t)
    return to_add, to_remove


def match_unresolved_removals(to_remove, not_found_tracks, threshold=0.8):
    """Return safe removals and the unresolved source match protecting each hold."""
    safe, protected = [], []
    for track in to_remove:
        source_match = next(
            (
                source_track
                for source_track in not_found_tracks
                if same_unresolved_recording(source_track, track, threshold)
            ),
            None,
        )
        if source_match is not None:
            protected.append((track, source_match))
        else:
            safe.append(track)
    return safe, protected


def protect_removals(to_remove, not_found_tracks, threshold=0.8):
    """Split removals into (safe, held): a target track resembling a Spotify
    track that has NO match on that service must not be deleted — that would
    drop the song with no replacement. The title threshold is deliberately
    loose because wrongly holding leaves an extra track while wrongly deleting
    loses music; artist and duration evidence are still checked independently."""
    safe, protected = match_unresolved_removals(
        to_remove, not_found_tracks, threshold
    )
    return safe, [track for track, _source_match in protected]
