# Match the original song when an exact upload is missing

Playlists synced from YouTube often include fan uploads, slowed or reverb edits, sped up or nightcore versions, and covers that do not exist on Apple Music, Spotify, or other catalogs. A new opt-in per-sync toggle lets SongMirror fall back to the plain original song by the same artist instead of leaving those tracks permanently missing, while keeping default matching strict.

## What changed

- **Per-sync opt-in toggle (off by default):** Enable **Match the original song when this exact version is missing** in the Sync wizard (or pass `--match-originals` / `MATCH_ORIGINALS=1` in the CLI). Applies to one-way syncs, merge destinations, and non-authoritative mirrors in authoritative groups so originals never flow back to authorities.
- **Strict original-song rules:** Strips only explicit version tags (slowed, reverb, sped up, nightcore, cover, etc.), requires an exact title match and the same real artist, rejects lookalike/tribute artists and other recordings (live, acoustic, remix, piano), and keeps instrumental uploads matched only to the same artist's instrumental.
- **Stable across passes:** Accepted originals are stored in their own per-account `original` cache section (never shared between sibling accounts) and stay stable on later passes without being re-added, held, or reported missing, even if the toggle is switched back off.
- **Review and undo in Mappings:** Original matches appear with an **Original** badge and an **Original song** filter. Editing turns a row into a normal hand-set mapping; deleting rejects that original fallback permanently for that account.
