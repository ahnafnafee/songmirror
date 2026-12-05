"""Strict opt-in matching rules to find the plain original song for unmatched uploads.

Default SongMirror matching stays strict; this module runs only when a sync
explicitly opts in and normal resolution finds no match. Every rule here errs
toward leaving a song missing: exact titles, the same credited artist, and no
other recording (live, acoustic, remix, cover act, karaoke...). The word lists
are meant to grow; they already carry a few non-English entries.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re
import unicodedata

# Words that mark a version. In a source title they are removed only inside
# brackets, as a whole dash part, or as a trailing run - never mid-title, so
# "Video Games" or "Live Forever" stay intact.
VER = (
    r"slowed|slow|reverb(?:ed)?|sped\s*up|speed\s*up|nightcore|remix(?:ed)?|rmx|re-?edit|edit|"
    r"mix|version|ver\.|live|acoustic|akustik|cover|8d|bass\s*boost(?:ed)?|boosted|lyrics?|"
    r"official|video|audio|visuali[sz]er|klip|prod\.?|mashup|bootleg|vip|extended|"
    r"instrumental|enstr[uü]mantal|karaoke|remaster(?:ed)?|tiktok|trend|hq|hd|4k|lo-?fi|"
    r"music|m[uü]zik|clip|full|altyaz[iı]l[iı]|s[oö]zleri|canl[iı]|piyano|versiyon|versi[oó]n|directo|en\s*vivo|explicit|loop|master(?:ed)?"
)
VER_RE = re.compile(rf"\b(?:{VER})\b", re.I)
JOIN = r"[\s+&,/|x\-–—:]"
# Atomic digit run (\d+(?!\d)) avoids catastrophic regex backtracking on long numbers.
ONLY_VER = re.compile(rf"^(?:{JOIN}|\b(?:{VER})\b|\d+(?!\d))*$", re.I)

# Only unmistakable version words are cut from the end of a title without brackets
# ("Bad Karma slowed + reverb"); "Take It Slow", "Sweet Music", "Let Me Live" stay whole.
TAIL = r"slowed|sped\s*up|speed\s*up|nightcore|reverb(?:ed)?|8d|bass\s*boost(?:ed)?"
TAIL_VER = re.compile(rf"(?:(?:\s*[+&,/|\-–—]\s*|\s+x\s+|\s+)\b(?:{TAIL})\b)+[\s+&,/|x\-–—]*$", re.I)

# A dash part or bracket starting with one of these is version text ("slowed reverb rain").
STRONG_START = re.compile(
    r"^(?:slowed|sped\s*up|speed\s*up|nightcore|reverb(?:ed)?|8d|bass\s*boost(?:ed)?)\b",
    re.I,
)
# Explicit version labels that can follow a name, as in "(Illenium Remix)".
NAMED_VERSION = re.compile(r"\b(?:remix(?:ed)?|rmx|cover)\s*$", re.I)
BRACKETS = re.compile(r"[\(\[\{]([^\)\]\}]*)[\)\]\}]")
FEAT = re.compile(r"\s+(?:ft\.?|feat\.?|featuring)\s+.*$", re.I)
FEAT_IN = re.compile(r"^\s*(?:ft\.?|feat\.?|featuring|with)\b", re.I)

# A candidate is the original only when every bracket / dash suffix of its title
# is one of these (remaster, radio edit, feat. credit, film source...).
OK_TAG = re.compile(
    r"^\s*(?:(?:\d{4}\s*)?(?:digital(?:ly)?\s*)?remaster(?:ed)?(?:\s*\d{4})?(?:\s*version)?|"
    r"radio\s*edit|single\s*(?:version|edit)?|album\s*version|original\s*(?:mix|version)|"
    r"explicit|clean|mono|stereo|bonus\s*track|"
    r"(?:feat\.?|ft\.?|featuring|with)\b.*|(?:music\s+)?from\b.*|.*soundtrack.*)\s*$",
    re.I,
)
# A credit / source suffix that still names another recording ("From Live Aid").
OTHER_REC = re.compile(
    r"\b(?:live|canl[iı]|acoustic|akustik|remix|directo|en\s*vivo|unplugged|session|"
    r"piano|piyano|orchestral|orchestra|symphon\w*|sessions?|strings|stripped|version|versiyon|"
    r"instrumental|karaoke|slowed|sped|reverb|cover|demo)\b",
    re.I,
)
PLAIN_VERSION = re.compile(
    r"^\s*(?:(?:\d{4}\s*)?(?:digital(?:ly)?\s*)?remaster(?:ed)?(?:\s*\d{4})?\s*version|"
    r"album\s*version|single\s*version|original\s*version)\s*$",
    re.I,
)

# Credit lists ("BEGE & Reynmen", "Kleo x Segah ft. Motive") split on these. Not on
# "and" / "ve": they belong to band names ("Mor ve Ötesi").
FEATURE_CREDIT = r"\b(?:(?:feat|ft)\b\.?|featuring\b)"
ARTIST_SPLIT = re.compile(
    rf"\s+-\s+|\s*(?:,|&|\+|/|;|{FEATURE_CREDIT}|\s+x\s+|\bwith\b|\bvs\b\.?)\s*",
    re.I,
)
# The source channel artist is one name ("Earth, Wind & Fire", "Simon & Garfunkel"):
# split only on feat./with.
YT_ARTIST_SPLIT = re.compile(rf"\s*(?:{FEATURE_CREDIT}|\bwith\b)\s*", re.I)

# Instrumental and karaoke labels describe distinct recording kinds.
INSTR_TAG = re.compile(
    r"\b(?:(?P<instrumental>instrumental|enstr[uü]mantal)|(?P<karaoke>karaoke)|"
    r"(?P<backing_track>backing\s*track)|(?P<beat>beat))\b",
    re.I,
)
GENERIC = {
    "the",
    "dj",
    "mc",
    "lil",
    "big",
    "young",
    "official",
    "music",
    "band",
    "orchestra",
    "records",
    "tv",
    "channel",
    "topic",
    "lyrics",
    "beats",
    "de",
    "la",
    "el",
    "los",
    "le",
}
FAKE_ARTIST = re.compile(
    r"\b(?:tribute|karaoke|cover(?:s)?|lullaby|lullabies|in\s+the\s+style\s+of|"
    r"made\s+famous|piano|string\s+quartet|hits|[sş]ark[iı]lar[iı]|t[uü]rk[uü]ler[iı]|orkestra\w*|orchestra|"
    r"instrumental|enstr[uü]mantal|music\s*box|ensemble|all\s*stars|players)\b",
    re.I,
)
LIVE_VENUE = r"(?:(?:at|in|from)\b|@)"
LIVE_AT_SIGN = re.compile(r"\blive\s+@\s*", re.I)
LIVE_ALBUM = re.compile(
    rf"\blive\s+{LIVE_VENUE}|\b(?:unplugged|en\s+vivo|canl[iı]|karaoke|tribute|"
    r"in\s+concert|sessions?|konser\w*)\b"
    # An album called just "Live", or one marked "(Live)" / "- Live". Not a
    # leading "Live" alone: "Live Through This" is a studio album.
    r"|^\s*live\s*$|[\(\[]\s*live\s*[\)\]]|\s[-–—]\s*live\s*$",
    re.I,
)
YT_NOISE = {
    "the",
    "official",
    "music",
    "band",
    "trio",
    "quartet",
    "group",
    "tv",
    "channel",
    "topic",
    "vevo",
}
CHANNEL_NOISE = re.compile(r"\s*(?:-\s*topic|\bvevo|\bofficial)\s*$", re.I)


@dataclass(frozen=True)
class OriginalQuery:
    """One search query and the candidate checks to run against its results."""

    query: str
    checks: tuple[tuple[str, str, str, bool], ...]
    need: frozenset[str] = frozenset()


def ok_tag(tag: str) -> bool:
    """Return True if a candidate suffix is an allowed plain/credit/remaster tag."""
    return bool(PLAIN_VERSION.match(tag)) or (bool(OK_TAG.match(tag)) and not OTHER_REC.search(tag))


def norm(text: str) -> str:
    """Normalize text for exact original-song comparison."""
    s = re.sub(r"[\'’`´]", "", str(text or "")).replace("ı", "i").replace("İ", "i")
    s = unicodedata.normalize("NFKD", LIVE_AT_SIGN.sub("live at ", s))
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(s.split())


def parse_title(title: str) -> tuple[str, str, str]:
    """Split a source title into ``(core, full, tags)``.

    ``core`` has version text removed from brackets, whole dash parts and the
    trailing run; ``full`` keeps the trailing run (for titles that genuinely end
    in a variant word); ``tags`` holds the removed version text.
    """
    tags: list[str] = []

    def drop_bracket(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        if (
            FEAT_IN.search(inner)
            or not inner
            or (ONLY_VER.fullmatch(inner) and VER_RE.search(inner))
            or NAMED_VERSION.search(inner)
            or STRONG_START.match(inner)
            or re.match(rf"(?:live|canl[iı])\s+{LIVE_VENUE}", inner, re.I)
        ):
            tags.append(inner)
            return " "
        return m.group(0)

    t = BRACKETS.sub(drop_bracket, str(title or ""))
    t = re.sub(r"[\(\[\{][^\)\]\}]*$", " ", t)  # unclosed bracket at the end
    parts = [p for p in re.split(r"\s+[-–—|]\s+|\s+//\s+", t) if p.strip()]
    keep: list[str] = []
    for p in parts:
        if len(parts) > 1 and ((ONLY_VER.match(p.strip()) and VER_RE.search(p)) or STRONG_START.match(p.strip())):
            tags.append(p)
        else:
            keep.append(FEAT.sub("", p).strip())
    t = " - ".join(k for k in keep if k) if keep else FEAT.sub("", t)
    full = " ".join(t.split()).strip(" -+&,")
    core = full
    m = TAIL_VER.search(core)
    if m and m.start() > 0:
        tags.append(core[m.start() :])
        core = core[: m.start()]
    core = re.sub(r"\s+[+&x,]\s*$", "", core).strip(" -+&,")
    return (core or full), full, " ".join(tags)


def yt_tags(name: str) -> set[str]:
    """Normalized bracket texts and dash parts of a source title (its own suffixes)."""
    text = str(name or "")
    out = {norm(m.group(1)) for m in BRACKETS.finditer(text)}
    out |= {norm(p) for p in re.split(r"\s+[-–—|]\s+|\s+//\s+", BRACKETS.sub(" ", text))}
    out.add(norm(parse_title(text)[2]))
    return {t for t in out if t}


def cand_parse(name: str) -> tuple[str, str, list[str]]:
    """Parse a target candidate title into ``(core, kept, tags)``.

    ``core`` is the first dash part without brackets; ``kept`` removes only
    allowed tags while retaining title brackets; ``tags`` collects all bracket
    and dash suffixes.
    """
    text = str(name or "")
    tags: list[str] = []
    kept = text
    for m in BRACKETS.finditer(text):
        tags.append(m.group(1))
        if ok_tag(m.group(1)):
            kept = kept.replace(m.group(0), " ")
    parts = [p.strip() for p in re.split(r"\s+[-–—]\s+", BRACKETS.sub(" ", text)) if p.strip()]
    tags += parts[1:]
    for p in parts[1:]:
        if ok_tag(p):
            kept = re.sub(r"\s+[-–—]\s+" + re.escape(p), " ", kept)
    core = " ".join((parts[0] if parts else text).split())
    return core, " ".join(kept.split()), tags


def artist_parts(artist: str, *, yt: bool = False) -> list[str]:
    """Split credited artist names; source channel side splits only on feat./with."""
    s = str(artist or "")
    if yt:
        s = CHANNEL_NOISE.sub("", s)
    splitter = YT_ARTIST_SPLIT if yt else ARTIST_SPLIT
    out = [norm(p) for p in splitter.split(BRACKETS.sub(" ", s)) if norm(p)]
    out += [norm(p) for m in BRACKETS.finditer(s) for p in ARTIST_SPLIT.split(m.group(1)) if norm(p)]
    return out


def _one_slip(a: str, b: str) -> bool:
    """One word differs by one letter, same length, in a word of 7+ letters."""
    aw, bw = a.split(), b.split()
    if len(aw) != len(bw):
        return False
    diff = [(x, y) for x, y in zip(aw, bw) if x != y]
    return (
        len(diff) == 1
        and len(diff[0][0]) == len(diff[0][1]) >= 7
        and sum(p != q for p, q in zip(*diff[0])) == 1
    )


def _name_eq(w: str, g: str) -> bool:
    return w.replace(" ", "") == g.replace(" ", "") or _one_slip(w, g)


def same_artist(want: str, got: str, *, credit: bool = False) -> bool:
    """Return True when ``got`` is the same real artist as ``want``."""
    if FAKE_ARTIST.search(str(got or "")):
        return False
    return _same_artist(want, got, credit=credit)


def _same_artist(want: str, got: str, *, credit: bool = False) -> bool:
    if norm(want) and norm(want).replace(" ", "") == norm(got).replace(" ", "") != "":
        return True
    wants = artist_parts(want, yt=not credit)
    gots = artist_parts(got)
    hits: set[str] = set()
    for w in wants:
        for g in gots:
            ok = _name_eq(w, g)
            if not ok:
                ws, gs = set(w.split()), set(g.split())
                small = ws if len(ws) <= len(gs) else gs
                ok = (ws <= gs or (gs <= ws and ws - gs <= YT_NOISE)) and len(
                    [x for x in small if len(x) >= 3 and x not in GENERIC]
                ) >= 2
            if ok:
                hits.add(w)
    if not hits:
        return False
    if not credit or len(wants) == 1:
        return True
    return len(hits) >= 2 or any(len(h.split()) >= 2 for h in hits)


def _title_eq(a: str, b: str) -> bool:
    """Exact normalized title equality (``pt`` == ``part``), no fuzzy matching."""
    a_norm, b_norm = (re.sub(r"\bpt\b", "part", x) for x in (a, b))
    return bool(a_norm) and a_norm == b_norm


def same_title(yt_forms: Iterable[str], c_core: str, c_kept: str) -> bool:
    """Return True when any source title form matches the candidate core or kept form."""
    ys: set[str] = set()
    for y in yt_forms:
        if y:
            ys.add(norm(y))
            ys.add(norm(BRACKETS.sub(lambda m: " " if ok_tag(m.group(1)) else m.group(0), y)))
    cs = {norm(c_core), norm(c_kept)}
    return any(_title_eq(y, c) for y in ys for c in cs)


def _candidate_artist(candidate: dict) -> str:
    artist = candidate.get("artist")
    if artist:
        return str(artist)
    artists = candidate.get("artists")
    if isinstance(artists, list):
        names = [a.get("name", "") if isinstance(a, dict) else str(a) for a in artists]
        return ", ".join(n for n in names if n)
    return ""


def _instrumental_kinds(tag: str) -> frozenset[str]:
    return frozenset(m.lastgroup for m in INSTR_TAG.finditer(tag))


def _instrumental_tag(tag: str, need: frozenset[str]) -> bool:
    """Match the requested recording kind with only plain version words."""
    if not need or _instrumental_kinds(tag) != need:
        return False
    rest = re.sub(r"\b(?:version|ver)\b\.?", " ", INSTR_TAG.sub(" ", tag), flags=re.I)
    rest = re.sub(r"[\s\-–—:/+&,]+", " ", rest).strip()
    return not rest or ok_tag(rest)


def _same_live_recording(album: str, own: set[str]) -> bool:
    """A live album is acceptable only when the upload names that same show."""
    album_words = f" {norm(album)} "
    # A bare "(Live)" names no show, so it never vouches for a live album.
    return any(f" {t} " in album_words for t in own if t and t != "live" and LIVE_ALBUM.search(t))


def pick_original(
    core: str,
    full: str,
    artist: str,
    candidates: Iterable[dict],
    *,
    yt_name: str = "",
    credit: bool = False,
    need: frozenset[str] = frozenset(),
) -> dict | None:
    """Pick the best plain-original candidate matching ``(core/full, artist)``."""
    own = yt_tags(yt_name) if yt_name else set()
    tiers: dict[tuple[int, int, int], dict] = {}
    for c in candidates or ():
        c_core, c_kept, tags = cand_parse(c.get("name", ""))
        instrumental_tags = {t for t in tags if _instrumental_tag(t, need)}
        if need and not instrumental_tags:
            continue
        if not all(ok_tag(t) or norm(t) in own or t in instrumental_tags for t in tags):
            continue
        c_artist = _candidate_artist(c)
        if not same_artist(artist, c_artist, credit=credit):
            continue
        album = str(c.get("album") or "")
        if LIVE_ALBUM.search(album) and not _same_live_recording(album, own):
            continue
        exact = norm(c_artist) in {norm(artist)} | set(artist_parts(artist, yt=not credit))
        for rank, forms in ((0, (full,)), (1, (core,))):
            if same_title(forms, c_core, c_kept):
                tiers.setdefault((rank, 0 if exact else 1, 1 if tags else 0), c)
                break
    return tiers[min(tiers)] if tiers else None


def _names_artist(text: str, artist: str) -> bool:
    """Whether ``text`` is the channel artist's own name (noise words ignored)."""
    wanted = {norm(p).replace(" ", "") for p in artist_parts(artist, yt=True)} | {norm(artist).replace(" ", "")}
    return norm(text).replace(" ", "") in wanted


def original_queries(name: str, artist: str) -> list[OriginalQuery]:
    """Build the ordered query plan for finding the original song."""
    core, full, tags = parse_title(name)
    if not core:
        return []
    need = _instrumental_kinds(tags)
    artist_str = str(artist or "").strip()

    splits = []
    if " - " in core:
        a, _, t = core.partition(" - ")
        fa, _, ft = full.partition(" - ")
        splits = [(t, ft or t, a, True), (a, fa or a, t, False)]
    # Only use the channel artist for a shortened title if the other side
    # names that artist. Otherwise a split needs a matching catalog credit.
    credited_splits = [split for split in splits if _names_artist(split[2], artist_str)]
    first_checks = [(core, full, artist_str, False)] + [
        (title, full_title, artist_str, False) for title, full_title, _, _ in credited_splits
    ]

    plan: list[OriginalQuery] = []
    if artist_str:
        plan.append(
            OriginalQuery(
                query=f"{core} {artist_str}",
                checks=tuple(first_checks),
                need=need,
            )
        )

    if not splits:
        if artist_str:
            plan.append(
                OriginalQuery(
                    query=core,
                    checks=((core, full, artist_str, False),),
                    need=need,
                )
            )
        return plan

    # When one side names the channel artist, do not search the reversed
    # interpretation. On a fan channel, the catalog can confirm an embedded credit.
    for st, stf, sa, title_only in credited_splits or splits:
        plan.append(
            OriginalQuery(
                query=f"{st} {sa}",
                checks=((st, stf, sa, True),),
                need=need,
            )
        )
        if title_only:
            plan.append(
                OriginalQuery(
                    query=st,
                    checks=((st, stf, sa, True),),
                    need=need,
                )
            )
    return plan


def _track_artist_text(track: dict) -> str:
    artists = track.get("artists")
    if isinstance(artists, str):
        return artists.strip()
    if artists:
        return " ".join(str(a).strip() for a in artists if str(a).strip())
    return str(track.get("artist") or "").strip()


def find_original(target, track: dict, *, limit: int = 10, report: dict | None = None) -> str | None:
    """Search ``target`` for the plain original song corresponding to ``track``.

    ``report["saw_results"]`` tells whether any search returned anything at
    all. A catalog search for a title and artist nearly always returns some
    songs, so none at all more likely means a failed read than a real miss.
    """
    name = str(track.get("name") or "")
    artist = _track_artist_text(track)
    if report is not None:
        report["saw_results"] = False
        report["queried"] = False
    for oq in original_queries(name, artist):
        results = target.search_candidates(oq.query, limit=limit) or []
        if report is not None:
            report["queried"] = True
        if results and report is not None:
            report["saw_results"] = True
        # A candidate the service marks unplayable can never be the answer.
        valid = [c for c in results
                 if isinstance(c, dict) and c.get("id") and c.get("is_playable") is not False]
        if not valid:
            continue
        for t_core, t_full, want_artist, credit in oq.checks:
            picked = pick_original(
                t_core,
                t_full,
                want_artist,
                valid,
                yt_name=name,
                credit=credit,
                need=oq.need,
            )
            if picked is not None:
                return str(picked["id"])
    return None
