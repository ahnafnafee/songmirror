<div align="center"><a name="readme-top"></a>

<img src="../.github/assets/mark.png" alt="" height="72">

# SongMirror user guide

**Keep your playlists in sync.**<br>
Self-host scheduled syncs, copy a playlist once, or keep a local music mirror for Jellyfin. Free and open source.

[![Run with Docker][docker-start-badge]](#quick-start)
[![GHCR][registry-badge]][registry-link]

[Guided installs](#guided-install) · [Supported services](#supported-services) · [Features](#features) · [Screenshots](#screenshots) · [Website][website-link]

<!-- LANGUAGE NAVIGATION -->
<p align="center"><a href="../README.md" lang="en">English</a> · <a href="i18n/README.ar.md" lang="ar" dir="rtl">العربية</a> · <a href="i18n/README.tr.md" lang="tr">Türkçe</a> · <a href="i18n/README.es.md" lang="es">Español</a> · <a href="i18n/README.zh.md" lang="zh">简体中文</a> · <a href="i18n/README.fr.md" lang="fr">Français</a> · <a href="i18n/README.pt.md" lang="pt">Português</a> · <a href="i18n/README.de.md" lang="de">Deutsch</a> · <a href="i18n/README.ja.md" lang="ja">日本語</a> · <a href="i18n/README.hi.md" lang="hi">हिन्दी</a> · <a href="i18n/README.bn.md" lang="bn">বাংলা</a> · <a href="i18n/README.id.md" lang="id">Bahasa Indonesia</a> · <a href="i18n/README.ko.md" lang="ko">한국어</a> · <a href="i18n/README.it.md" lang="it">Italiano</a> · <a href="i18n/README.vi.md" lang="vi">Tiếng Việt</a></p>
<!-- /LANGUAGE NAVIGATION -->

<a href="#screenshots"><img src="../.github/assets/songmirror-preview.webp" alt="SongMirror — Dashboard · Playlists" width="100%"></a>

[![CI][ci-shield]][ci-link]
[![MIT][license-shield]](../LICENSE)
[![Star on GitHub][stars-shield]][stars-link]

</div>

<details>
<summary><kbd>Table of contents</kbd></summary>

- [🚀 Quick Start](#quick-start)
  - [Guided installs](#guided-install)
  - [App language](#app-language)
- [Supported services](#supported-services)
- [✨ Features](#features)
- [📸 Screenshots](#screenshots)
- [🐳 Always running: Docker](#always-running-docker)
- [⚙️ How it works](#how-it-works)
  - [Matching](#matching)
  - [Multi-source merge sync](#multi-source-merge-sync)
  - [Authoritative groups](#authoritative-groups)
  - [Bidirectional (N-way) sync](#bidirectional-n-way-sync)
- [📦 Playlist metadata backups](#playlist-metadata-backups)
- [💿 Local download mirror (Jellyfin)](#local-download-mirror-jellyfin)
- [🔌 Connecting each service](#connecting-each-service)
  - [Credential renewal](#credential-renewal)
  - [Spotify](#spotify)
  - [TIDAL](#tidal)
  - [Qobuz](#qobuz)
  - [Deezer](#deezer)
  - [Amazon Music](#amazon-music)
  - [Apple Music](#apple-music)
  - [YouTube Music](#youtube-music)
  - [SoundCloud](#soundcloud)
  - [Last.fm](#lastfm)
- [🖥️ Headless CLI](#headless-cli)
- [🛡️ Safety rails](#safety-rails)
- [🗃️ Caching &amp; song archive](#caching-song-archive)
  - [Resolve mappings](#resolve-mappings)
- [🧱 Project layout](#project-layout)
- [🩺 Troubleshooting](#troubleshooting)
- [📄 License](#license)


</details>

<a id="quick-start"></a>

## 🚀 Quick Start

The fastest way to run it is Docker — Compose pulls the published image, serves the web UI, and runs your syncs on schedule.

For a persistent installation with automatic restarts:

**Linux / macOS**

```bash
script=$(curl -fsSL https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts/install.sh) && sh -c "$script" sh latest
```

**Windows PowerShell**

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts/install.ps1))) latest
```

For a specific release, replace `latest` with its version, for example `0.2.9`. Run subsequent Docker Compose commands from the installation directory with `cd songmirror`.

Open **http://localhost:8888**. In **Accounts**, connect the services you use. Choose **Transfers** for a one-time copy, or **Sync** to keep playlists updated on a schedule. Each feature page has a **Start tour** button that highlights the controls step by step.

Or try the public GHCR image directly without cloning the repository:

```bash
docker run --rm -d --name songmirror -p 127.0.0.1:8888:8080 ghcr.io/ahnafnafee/songmirror:latest
```

Then open **`http://localhost:8888`** and connect your services in the browser. The Compose setup needs **no `.env` to start**. Music service settings entered in the web app are saved under `./data`.

The direct `docker run` option is disposable: `docker stop songmirror` removes the container and its configuration. Use Compose for a durable installation with persistent credentials, caches, and downloads, or see the **[container image guide](docker-image.md)** for tags and digest pinning.

Prefer running it without Docker?

```bash
git clone https://github.com/ahnafnafee/songmirror.git
cd songmirror
uv sync
uv run uvicorn songmirror.web:app --host 0.0.0.0 --port 8080   # then open http://127.0.0.1:8080
```

> Requires [`uv`](https://docs.astral.sh/uv/) (Python 3.13+). For the local download mirror, also `uv tool install spotdl` and have `ffmpeg` on PATH.

To require a username and password for this instance, open **Settings → General → Owner sign-in** and choose **Set up sign-in**. Use the one-time setup code from the server startup logs.

<a id="guided-install"></a>

### Guided installs

| | |
| --- | --- |
| [Render](https://render.com/deploy?repo=https://github.com/ahnafnafee/songmirror) | Managed hosting with a persistent disk. Set an owner username and password in the installer. Render charges for compute and storage. |
| [CapRover](https://songmirror.ahnafnafee.dev/deploy/caprover.yml) | In One-Click Apps → Template, paste the template, set the owner credentials, and enable HTTPS after deploying. |
| [Portainer](https://songmirror.ahnafnafee.dev/deploy/portainer.yml) | On Docker Standalone, add a stack, upload the file, and set the owner credentials and host address in its environment. |

<a id="app-language"></a>

### App language

SongMirror supports English, Arabic, Turkish, Spanish, Simplified Chinese, French, Portuguese, German, Japanese, Hindi, Bengali, Indonesian, Korean, Italian, and Vietnamese. On first launch, it uses the first supported language in your browser's language preferences, including regional variants, and falls back to English. Change the language at **Settings → General → Language**; your choice is saved in this browser and survives reloads. Choose **Automatic (browser)** to follow your browser preferences again. Arabic uses a right-to-left interface. Playlist names, artist names, provider names, credentials, and diagnostic logs keep their original values.

> [!NOTE]
> **Web app + headless CLI, one engine.** Click through a browser UI to connect services, build syncs, and transfer playlists — or run it `.env` + cron style. Both drive the same sync core.

<a id="supported-services"></a>

## Supported services

Open **Accounts → Add account** and search for a service. Select it to open setup, name the account profile, and follow the connection guide.

| Service | Sync and transfer support |
| --- | --- |
| [Spotify](https://open.spotify.com/) | Playlists and favorites |
| [TIDAL](https://tidal.com/) | Playlists and favorites |
| [Qobuz](https://play.qobuz.com/) | Playlists and favorites |
| [Deezer](https://www.deezer.com/) | Playlists and favorites |
| [Amazon Music](https://music.amazon.com/) | Playlists and favorites |
| [Apple Music](https://music.apple.com/) | Playlists and favorites |
| [YouTube Music](https://music.youtube.com/) | Playlists and favorites |
| [SoundCloud](https://soundcloud.com/) | Playlists |
| [Last.fm](https://www.last.fm/) | Loved tracks, top tracks, and scrobbles. Authorize writes to loved tracks. |
| [ListenBrainz](https://listenbrainz.org/) | Playlists and loved recordings. A user token enables writes. |
| [Navidrome](https://www.navidrome.org/) / [Subsonic](https://www.subsonic.org/) | Playlists and favorites |
| [Jellyfin](https://jellyfin.org/) | Server playlists. Provide a user ID to sync or transfer. |
| [Anghami](https://play.anghami.com/), [Audiomack](https://audiomack.com/), [Gaana](https://gaana.com/), [JioSaavn](https://www.jiosaavn.com/) | Signed-in profiles read private playlists, create private playlists, and add or remove tracks in playlists you own. |
| [Emby](https://emby.media/), [Plex](https://www.plex.tv/media-server-downloads/), [Mopidy](https://mopidy.com/), [Lyrion Music Server](https://lyrion.org/) | Read and edit playlists using music already indexed by your server. Plex smart playlists are sources only. Mopidy needs a writable playlist backend, and Lyrion needs a configured playlist folder. |
| [QQ Music](https://y.qq.com/), [LINE MUSIC](https://music.line.me/), [Pandora](https://www.pandora.com/), [Naver Vibe](https://vibe.naver.com/), and [NetEase Cloud Music](https://music.163.com/) | Use public playlist links or the signed-in library as a source. Public links work in Transfers and multi-source merge sync. |

LiveOne, MOOV, and Yandex Music are pending verification. See the [playlist adapter guide](music-service-adapters.md) for setup details and test results.

<a id="features"></a>

## ✨ Features

SongMirror keeps your playlists identical everywhere without manual re-adding, one-by-one copying, or a paid cloud service holding your library. It is **cross-platform, self-hosted, and open source**.

- 🔁 **True mirroring, not append-only** — adds _and_ removals. Choose a source of truth (Spotify by default) and the others follow it.
- ⇆ **Authoritative groups** — trust two or more services (for example Spotify + Apple Music) while every other selected service remains a destination-only mirror.
- ⇄ **Bidirectional N-way sync** — an add or removal on _any_ connected service propagates to all the others, echo-free, behind removal guards.
- ⇉ **Multi-source merge sync** — schedule the deduplicated union of library playlists and public playlist URLs into one destination, without saving or following the public lists.
- ♥ **Liked and favorite tracks** — sync a service's built-in liked collection across compatible accounts, either into the destination's own favorites or a new named playlist.
- 🎯 **ISRC-accurate matching** — exact recording identity where available, with Unicode-aware fuzzy title/artist/duration fallbacks (feat-credit drift, "- 2015 Remaster" suffixes, non-Latin scripts, video-only uploads — all handled). An optional per-sync **Match the original song when this exact version is missing** toggle (off by default, or `--match-originals` / `MATCH_ORIGINALS=1` in the CLI) falls back to the plain original song by the same artist in one-way and merge syncs, and in group syncs only toward mirror (receiving-only) services, when a fan upload, slowed/sped-up edit, or cover is missing from the destination.
- 🎛️ **Multiple named syncs** — set up as many independent syncs as you like, each with its own services, playlists, schedule, and safety caps.
- ↪️ **One-off transfers** — copy between services or two accounts on the same service, including complete YouTube video playlists. YouTube Music playlists appear first, followed by video playlists; choose a playlist you own as the destination. Pause, resume, or stop a copy and review unmatched tracks. Cached playlists appear immediately on return while they refresh in the background.
- **Transfer audit history** — review completed, failed, stopped, and interrupted attempts with confirmed counts and a status trail. Filter by playlist, status, account, service, or date. History is saved in the app data volume and survives container replacement. [History and recovery](transfer-history.md).
- **Guides on every feature page** — quick instructions and optional tours highlight each control. Hide all guides in **Settings → General → Show feature guides**. Theme, language, guide visibility, playlist layout, and sorting are remembered in this browser; account settings and transfer history live in the persistent app data directory.
- 🕒 **Append or preserve order** — copies land at the end of the destination by default, fast and additive. Switch on **Preserve Recently Added order** to rewrite the tracks after the oldest new one so date-added order matches the source.
- 🔗 **Transfer from a link** — paste a public playlist URL from any connected service and copy it straight across. No need to save or follow it first.
- 🌐 **Followed playlists** — sync and transfer playlists you follow but don't own, not just ones you created.
- 📦 **Scheduled metadata backups** — archive an account's entire playlist library on its own schedule under persistent app data, with JSON/XML, retention limits, and visible success/failure history. One-off downloads and import-ready Soundiiz JSON remain available too.
- 📻 **Last.fm**: sync your Loved Tracks, Top Tracks (six periods), and Recent Scrobbles out to any connected service, and once you authorize the account, sync other services' liked tracks back **into** Last.fm loves. Playlist sync to Last.fm is not supported. ListenBrainz loved recordings and playlists, Navidrome/Subsonic playlists and favorites, and Jellyfin playlists are also supported; see [setup](listenbrainz-subsonic.md) and [Jellyfin](jellyfin-compatibility.md).
- 💿 **Local download mirror**: keep offline audio, one folder per playlist in **Jellyfin's** `AlbumArtist/Album` layout, with covers and an auto-updated `.m3u8`. Point it at an existing music library and matching tracks are copied in **at their original quality** (a FLAC stays a FLAC), with downloads filling only the gaps.
- 🛡️ **Safety rails** — dry-run by default, per-pass add/removal caps, net-loss protection, empty-snapshot guard, fail-closed on expired tokens.
- 🗃️ **Ever-growing song archive** — every track ever seen is recorded in a local SQLite database (name, artist, album, ISRC, raw metadata, first/last seen).
- 🧭 **Editable match history** — browse, correct, and delete every cached track match per service from the **Mappings** page, including opt-in **Original** song matches and the "no match" results that would otherwise stay unmatched forever.
- 🐳 **Runs anywhere** — one `docker compose up -d` for the browser app, or plain CLI + cron / Task Scheduler.

Open **Activity** from the left sidebar to follow the current sync, download completed run logs, or browse an audit log of settings updates, account additions, transfer requests, and other changes. Both views keep seven days by default. Change the retention window under **Settings → General → Activity history**. Logs start recording after you install the update.

> [!IMPORTANT]
> **Self-hosted and private by design.** Keep the web port on a trusted network. Enable [owner sign-in](profile-auth.md) to protect access to your playlists, connected accounts, and sync settings.

<a id="screenshots"></a>

## Screenshots

<table>
  <tr>
    <td width="50%" valign="top"><strong>Dashboard</strong><br><a href="../.github/assets/dashboard.png"><img src="../.github/assets/dashboard.png" alt="Dashboard" width="680"></a></td>
    <td width="50%" valign="top"><strong>Accounts</strong><br><a href="../.github/assets/accounts.png"><img src="../.github/assets/accounts.png" alt="Accounts" width="680"></a></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Sync</strong><br><a href="../.github/assets/sync-wizard.png"><img src="../.github/assets/sync-wizard.png" alt="Sync" width="680"></a></td>
    <td width="50%" valign="top"><strong>Playlists</strong><br><a href="../.github/assets/playlists.png"><img src="../.github/assets/playlists.png" alt="Playlists" width="680"></a></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Transfers</strong><br><a href="../.github/assets/transfers.png"><img src="../.github/assets/transfers.png" alt="Transfers" width="680"></a></td>
    <td width="50%" valign="top"><strong>Transfer history</strong><br><a href="../.github/assets/transfer-history.png"><img src="../.github/assets/transfer-history.png" alt="Transfer history" width="680"></a></td>
  </tr>
</table>

<details>
<summary>Watch the demo</summary>

<a href="../.github/assets/songmirror-demo.mp4"><img src="../.github/assets/songmirror-demo.gif" alt="Watch the demo" width="100%"></a>

[Watch in 1080p](../.github/assets/songmirror-demo.mp4)

</details>

<a id="always-running-docker"></a>

## 🐳 Always running: Docker

The Docker container is the recommended deployment: it serves the web UI, runs your syncs on their schedules, and restarts with the host. Compose pulls **`ghcr.io/ahnafnafee/songmirror:latest`**, runs it as **`songmirror`**, and persists all auth + caches in `./data`.

```bash
mkdir -p data downloads
docker compose up -d             # pull the published image + start in the background
# open http://localhost:8888 and connect your services + create syncs in the browser
docker compose logs -f           # watch it work
```

For installations tracking `latest`, run `docker compose up -d --pull always`. See the **[container image guide](docker-image.md)** for tags, digest pinning, direct pulls, verification, updates, and rollback.

**No `.env` is needed to start** — everything is configured in the browser and saved under `./data`. OAuth, partner-token, and API-key setup all live on the Accounts page; each wizard explains the service-specific prerequisites and exact callback URI. Then build your syncs on the Sync page.

Compose binds to loopback by default. For trusted-LAN access, set `SONGMIRROR_BIND_ADDRESS=0.0.0.0` in `.env` and open SongMirror at `http://<server>:8888`. The default Spotify connection uses a pasted `sp_dc` web session. If you use the developer-app OAuth fallback behind Docker or a reverse proxy, set the browser-visible base URL in `.env`:

```dotenv
SPOTIFY_AUTH_MODE=oauth
SPOTIFY_CLIENT_ID=your-client-id
SPOTIFY_CLIENT_SECRET=your-client-secret
SONGMIRROR_PUBLIC_URL=https://music.example.com
```

SongMirror will then advertise `https://music.example.com/oauth/spotify/callback`; register that exact URI in the Spotify app dashboard and recreate the container with `docker compose up -d --force-recreate`. A reverse-proxy base path is supported too (for example, `https://example.com/songmirror`). [Spotify requires HTTPS](https://developer.spotify.com/documentation/web-api/concepts/redirect_uri) for every non-loopback redirect; plain HTTP is accepted only with literal loopback addresses such as `127.0.0.1`, not a LAN IP or `localhost`.

| | |
| --- | --- |
| **Image** | `ghcr.io/ahnafnafee/songmirror:latest` supports AMD64 and ARM64. Each build is also published with a commit-specific `sha-...` tag; Git tags such as `v1.2.3` additionally publish `1.2.3`, `1.2`, and `1`. Use the [container image guide](docker-image.md) to pin an immutable digest. |
| **Port** | The UI is published on host **8888** (the `8888:8080` mapping in `docker-compose.yml`; change the host side if it clashes). Keep this HTTP port private. Use an HTTPS reverse proxy for remote access. |
| **Persistence** | `./data` holds credentials, tokens, caches, the song archive, and scheduled playlist snapshots under `playlist_backups/`. Back it up to keep your setup and archives across rebuilds. |
| **Downloads** | Set `DOWNLOAD_DIR` (in `.env` or your shell) to your host music dir (e.g. `F:\Torrent\Music`); compose bind-mounts it to `/music`. From Docker, set `JELLYFIN_URL` to `http://host.docker.internal:8096`. |
| **Expired sessions** | Renewable sessions recover on the next scheduled or manual pass. TIDAL web-player sessions renew from the captured refresh token; Qobuz and Apple Music tokens must still be re-pasted when rejected. No restart is needed. |

<a id="how-it-works"></a>

## ⚙️ How it works

Every pass, for each selected playlist name that exists on the source:

1. Snapshot the source playlist (tracks, ISRCs, added-at dates).
2. Reconcile the same-named playlist on every selected, connected target concurrently through that service's account-authorized playlist API.
3. Missing tracks are resolved (cached links → ISRC → scored search) and appended oldest-first; tracks gone from the source are removed behind guards.
4. Optionally, [spotDL](https://github.com/spotDL/spotify-downloader) syncs a local audio folder per playlist.

The default source of truth is Spotify, but **one-way mode is provider-agnostic** — any connected playlist peer can be the source instead.

To mirror one specific playlist to another, whatever their names, save a **One-way** pairing under **Playlists → Pairings**: choose the source account and its playlist, then the destination playlist. Every one-way job with that source and destination uses the pairing instead of name matching. The job finds both playlists by their saved IDs, so renaming either one, or keeping another playlist with the same name, does not break the link. When you filter the job by playlist name, enter the pairing name or the source playlist's current name.

<a id="matching"></a>

### Matching

Same hierarchy the cross-service tools use ([TuneLink](https://tommcfarlin.com/case-study-tunelink-matching-music-ai/), MusicBrainz): **hard identifier → search → fuzzy score**.

1. **Cached link** — once a source track is matched to a target's catalog id / video id, that link is stored and reused (immune to title drift).
2. **ISRC** — exact recording identity where the service exposes it.
3. **Scored search** — [RapidFuzz](https://rapidfuzz.com/) `token_set_ratio` + Jaro-Winkler, over both the raw and **romanized** ([anyascii](https://github.com/anyascii/anyascii)) title and artist, anchored by duration. This handles, without hardcoding:
   - **Multi-artist credits** — one service lists every feature, another lists the primary (`Arijit Singh, Ved Sharma, …` ↔ `Arijit Singh`).
   - **Title decoration** — `(feat. …)`, `- 2015 Remaster`, `(From "…")`, extra "Official Music Video" suffixes.
   - **Transliteration** — Cyrillic / Bengali / Greek / Arabic (`Камин` ↔ `Kamin`, `নেশার বোঝা` ↔ `Neshar Bojha`).
   - **Video-only tracks** — YouTube search falls back to the `videos` filter for indie/OST tracks that live on YT only as uploads.

The **duration anchor** unlocks the looser title match, so a different version (`Runaway - Piano Version`) or a wrong-artist cover isn't accepted when its length disagrees. Tracks with no confident match are reported and skipped.

### Filter additions by release date

In a track sync's safety settings, enter **Release window (days)** or pass
`--release-days 14` on the CLI. A value of 14 includes today and the previous
13 calendar days on the machine running SongMirror. Leave the field blank or
omit the flag to include every release.

The filter applies to new playlist and liked-track additions before the additions
cap. It uses the source's track or album release date, never the date you added
the track. Future releases, incomplete dates (including year-only dates) and
unknown dates are skipped and counted in the log. Some providers or sign-in
methods return no full dates, so check a preview before enabling a schedule.
There are no external metadata requests.

Tracks that age out stay on the destination. Removal mirroring still checks
the full source membership. Saved albums and the separate local download
mirror are unaffected.

<a id="multi-source-merge-sync"></a>

### Multi-source merge sync

A **Merge sources** job combines one or more explicit playlists into one chosen destination. Each source can come from a connected account's library or a pasted public provider URL; the latter is resolved to a provider and playlist id once, so the playlist does not need to be saved or followed and scheduled runs do not replay an arbitrary URL.

- **One membership union** — all constituents are read before the destination is reconciled. Shared ISRCs are one recording; without an ISRC, exact/conservative title, artist, version, and duration evidence deduplicates overlaps.
- **Deterministic order** — source descriptor priority first, then the order returned by each source playlist. The first occurrence owns the destination position and display metadata; later copies only enrich missing identity metadata.
- **Union-safe removals**: a destination track can be removed only when a complete pass finds it absent from every constituent source. A failed, truncated, malformed, unavailable, or unknowably empty source disables every removal for that pass, while safe additions from readable sources may continue. Even then, a track stays while any source it came from no longer offers it, because a delisting is not a deletion.
- **Append-only by default** — leave **Remove tracks absent from every source** off to keep all destination-only tracks. Turning it on opts into the normal per-pass removal cap after the complete-read guard passes.

Merge jobs currently target one provider playlist; the separate local download/Jellyfin mirror is not available for an aggregate job.

<a id="authoritative-groups"></a>

### Authoritative groups

Use an **authoritative group** when you actively curate the same logical playlist on two or more services, but want every other selected service to follow them. A typical setup is **Spotify + Apple Music as authorities**, with TIDAL, Qobuz, Deezer, Amazon Music, and YouTube Music as mirrors.

- **Membership comes only from authorities** — a track added on Spotify or Apple Music propagates to the other authority and every mirror. A track added only on a mirror is drift; it is never imported back into the authorities.
- **One order authority** — choose which authority supplies playlist names and the ordering of additions. The other authorities still contribute membership changes.
- **Confirmed removals propagate from either authority** — an absence must appear in two consecutive complete reads before it can delete anything. A simultaneous authority-side addition wins over a removal.
- **Mirrors never get a vote** — deleting a track from a mirror repairs that mirror; it does not delete the track from Spotify or Apple Music.
- **Safe first pass** — every authority set has its own baseline. Its first successful pass may add missing tracks, but holds all removals until a later pass proves the baseline is stable.
- **Fail closed** — if any authority is disconnected, unreadable, or its playlist cannot be opened/created, that logical playlist is skipped instead of silently falling back to fewer authorities.

Removal writes remain opt-in and capped. Enable **Mirror removals** for the job (or set `MAX_REMOVALS` in headless mode) if mirrors should be pruned to match the authoritative set.

<a id="bidirectional-n-way-sync"></a>

### Bidirectional (N-way) sync

By default one provider is the source of truth and edits flow one way. In **N-way mode** every selected provider is a peer: add or remove a track on any one and the change propagates to the others.

For differently named playlists, save a **Bidirectional (N-way)** pairing under **Playlists → Pairings** and include both accounts in a bidirectional job. When you filter the job by playlist name, enter the pairing name or any of its playlists' names. SongMirror remembers the playlist IDs after creation, so renaming a playlist keeps it paired. A one-way pairing runs only in a one-way job with the same source.

Bidirectional sync is impossible statelessly, so each logical playlist's canonical membership is snapshotted after every clean pass. Each pass diffs every provider against that snapshot, unions the changes, and reconciles everyone to the result:

- **Echo-free** — a propagated add becomes part of the snapshot, so it's never bounced back.
- **Add-wins** on conflict — losing a song is worse than keeping an extra one.
- **Read-collapse guard** — if a provider suddenly reads far fewer tracks than the baseline (a transient API hiccup), it's skipped that pass so one bad read can't cascade a mass-delete.
- **Same rails as one-way** — per-pass `MAX_ADDS` / `MAX_REMOVALS` caps and net-loss protection hold on every write side.
- **Removals are opt-in**: `MAX_REMOVALS` defaults to 0, so a track deleted on one provider is kept on the others and only logged. Set a cap (or turn on **Sync removals** in the UI) to propagate deletions. A deletion propagates only after two consecutive complete reads confirm it.
- **Delisting is not deletion**: before a deletion propagates, SongMirror checks that the provider still offers the track. A track that left because the provider's catalog dropped it (a licensing takedown, for example) stays on the others, and SongMirror never tries to add it back to that provider.
- **One sync, not two opposite ones**: two one-way syncs that copy into each other bring back every deletion. The sync wizard warns about such a pair and suggests one Bidirectional sync instead.

> **Always dry-run first.** Run without `--execute` (or use **Preview** in the UI) and read the plan — it prints every proposed add/remove on every provider before anything is written.

<a id="liked-and-favorite-tracks"></a>

### Liked and favorite tracks

On a sync's **Playlists** step, select the source service's built-in liked collection. SongMirror then asks where it should go on every selected destination: directly into that service's own liked/favorite collection, or into a new playlist whose suggested name you can edit. A new selection is liked-only; turn on **Also sync every regular playlist** or pick individual playlists to include both.

This works across Spotify **Liked Songs**, TIDAL/Qobuz/Deezer **Favorite Tracks**, Amazon Music **My Likes**, Apple Music **Favorite Songs**, and YouTube Music **Liked Music**. The same one-way, authoritative-group, and N-way reconciliation paths and safety caps apply. As with ordinary playlists, removal writes remain off by default until **Mirror removals** is enabled.

TIDAL's signed-in web-player grant handles both ordinary playlists and native **Favorite Tracks** when it carries `r_usr` and `w_usr`. Capturing the complete sign-in token response gives SongMirror the refresh token as well as the short-lived Bearer, so the session can renew automatically.

Some of these integrations use the providers' first-party web interfaces and can change without notice; the [feasibility assessment](design/2026-09-01-liked-tracks-sync-feasibility.md) records the API and distribution constraints for each provider.

<a id="playlist-metadata-backups"></a>

## 📦 Playlist metadata backups

Backups do not require a second provider or a sync job:

- On **Settings → Playlist backups**, use **Add backup** at the top to add a connected account. Choose JSON or XML, then select a frequency such as daily or weekly. Custom intervals use a number and a unit. **Keep backups** offers retention presets, a custom count, or **All backups**.
- Backups default to `data/playlist_backups/<account-profile-id>/` (or `/data/playlist_backups/<account-profile-id>/` in Docker). Click **Backup folder** for the built-in folder picker, or choose **Enter path manually**. A custom folder still gets a separate subfolder for each account. **Use default backup folder** restores the default. Changing locations affects future backups; old files stay where they are. Retention and **Download latest** apply to the selected location. Removing a schedule never deletes saved files.
- **Settings → Downloads & Jellyfin → Download folder** uses the same built-in picker and manual entry. Choose a folder accessible to your Jellyfin library. Downloads follow each opted-in sync's schedule on the Sync tab. The picker displays configured host paths (for example, `F:\Torrent\Music`) while retaining their Docker mapping (`/music`) internally. Existing download mounts are unchanged. Additional host folders must first be shared as Docker bind mounts; choosing an unmounted folder shows an error and leaves the current setting unchanged.

- The same Settings card shows the next run, stored snapshot count, last successful file and counts, and the most recent failure. **Back up now** queues a safe on-demand run; **Download latest** retrieves the newest persisted snapshot.
- On the **Playlists** page, use **Export** on a service card to download every playlist from that service in one versioned JSON or XML file.
- Open a playlist to export only that playlist. Its **Soundiiz** option follows [Soundiiz's documented JSON import shape](https://soundiiz.com/data/fileExamples/playlistExport.json), so the downloaded track list can be uploaded through Soundiiz's **Import Playlist → From File** flow.
- SongMirror JSON/XML preserves playlist order and names plus provider track/occurrence IDs, available ISRCs, artists, albums, album track positions, durations, added dates, artwork links, and unavailable-entry markers. ID-less catalog ghosts remain in the backup instead of disappearing. Files contain no cookies, tokens, request headers, previews, or streaming-file URLs.

Manual exports are downloaded by the browser to the device running the UI. Scheduled exports use the existing application-data volume, so no second host path or container mount is required. Backup reads queue behind syncs and transfers instead of accessing provider clients concurrently. The `schema_version` field lets future releases evolve the lossless format without making old snapshots ambiguous.

<a id="built-in-folder-picker"></a>

### Built-in folder picker

Click a folder field or **Browse…** to open the built-in picker. Use **Locations**, clickable breadcrumbs, **Back**, **Forward**, and **Up one folder** to navigate. Click a folder to select it; double-click, press Enter, or use its arrow to open it. Search filters the current folder. **Enter a folder path** accepts a full address. **Select folder** updates the draft; save the settings or schedule to apply it. Cancel leaves the draft unchanged. No desktop helper or additional process is required.

**New folder** creates a named subfolder in the currently open location, then opens it. Existing items are never overwritten. Cancelling name entry creates nothing; cancelling the picker after creation leaves the new folder on disk. Your saved backup or download location changes only after selecting and saving. In Docker, the picker explains which paths are shared and shows both the container path and its configured computer path when available.

<a id="local-download-mirror-jellyfin"></a>

## 💿 Local download mirror (Jellyfin)

Keep an offline audio copy of each synced playlist, one folder per playlist, via [spotDL](https://github.com/spotDL/spotify-downloader). The layout is **Jellyfin-ready** — point a Jellyfin music library at the download dir and both the tracks and the playlists appear:

```text
<DOWNLOAD_DIR>/
  <Playlist>/
    <Playlist>.m3u8          # auto-(re)generated; Jellyfin imports it as a playlist
    cover.jpg                # the source playlist cover, highest resolution
    <AlbumArtist>/
      <Album>/
        Artists - Title.mp3  # tagged + cover art embedded
```

Enable it by setting `DOWNLOAD_DIR` and installing spotDL + ffmpeg:

```bash
uv tool install spotdl       # isolated CLI; or: pipx install spotdl
# ffmpeg required: winget install ffmpeg   (or: spotdl --download-ffmpeg)
```

- **Incremental** — after the first full download, the mirror fetches newly added tracks and retries acquisition errors. An interrupted run resumes in its reserved folder. The official source API must confirm an unchanged playlist revision and complete membership before files can be removed. Native and cookie-only reads currently lack that proof. If a verified removal fails, the file and its retry mapping are kept. The M3U8 can omit the file while it is confirmed absent from the source and unused by current tracks. Legacy folders without a reliable ownership binding stay separate. The old LOCAL_MIRROR_VERBOSE option has been removed. Logs show progress and errors without echoing raw downloader output.
- **Local `.m3u8` order** — Spotify uses newest-first date ordering by default (set `LOCAL_MIRROR_ORDER=oldest` to flip). Native playlists follow source order and retain repeated entries. They list only tracks currently in the source. Audio from tracks that have left the playlist stays on disk. Run `uv run main.py --refresh-local` to rebuild M3U8s and separate cover files. Existing audio, tags and embedded art are left intact. Refresh updates an owned Spotify file’s modification time only when it can verify the open file and save its updated ownership facts. SongMirror changes file times only through the verified open file, including on native Windows, and never by following a path. If a platform cannot date an open file, refresh logs a note and leaves existing times alone. A new acquisition whose source date cannot be applied and verified is not published and stays pending for retry.
- **Playlist covers in Jellyfin** — Jellyfin ignores a cover file next to an m3u, so set `JELLYFIN_URL` + `JELLYFIN_API_KEY` and each pass uploads the real playlist cover via the Jellyfin API.
- **Jellyfin playlist sync**: Jellyfin playlists imported from these `.m3u8` files stay read-only to sync, so a sync that targets the same name skips that playlist. To sync other playlists into Jellyfin itself, see [Jellyfin](jellyfin-compatibility.md).
- **Source selection** — the mirror reads whichever service the sync uses as its source. Spotify playlists are downloaded by catalog URL. Every other source (including Last.fm) is searched by artist and title. When both lengths are known, a file more than 15 seconds away from the requested length is not used. An existing file stays on disk, and the track remains pending for retry.
- **Your own library first (real FLAC)**: point `LOCAL_LIBRARY_DIR` at an existing music tree and each track found there is **copied into the playlist folder in its original format**, so a library FLAC stays a FLAC. Only the tracks with no local match fall through to spotDL. Matching is ISRC tag first, then title plus artist, using the same rules as the sync engine. SongMirror copies audio from your library into private staging. It backfills missing tags and embedded art and applies Spotify’s added-at timestamp before publishing the copy. It does not link directly to or rewrite your library originals. Empty means off.
- **Audio quality of the spotDL fallback**: that path sources from YouTube, so without a YT Music **Premium** cookie the ceiling is roughly 128 to 160 kbps. `LOCAL_MIRROR_FORMAT=opus` keeps YouTube's native stream without an mp3 re-encode, and a Premium cookie (`LOCAL_MIRROR_COOKIE_FILE`) unlocks 256 kbps AAC. Selecting `flac` changes the output container but cannot turn a lossy source into lossless audio. For genuine lossless, use `LOCAL_LIBRARY_DIR`.

**Upgrade and rollback.** Stop the writer and back up the download root and its matching DOWNLOAD_STATE_FILE together. Run a normal pass after upgrading to verify the managed folders and exports. Refresh alone does not create a new export for unbound legacy folders. Keep the visible path stable when moving storage, or start with a separate root and state file and leave the old media and state together. Matching a file already on disk does not grant permission to delete it. To roll back, restore the paired pre-upgrade backup at the original paths, or run the older writer with a separate empty root and state file.

**Files retained for safety.** If a file no longer matches its saved ownership record, SongMirror keeps both the audio and the pending removal. The local log reports skipped removals due to unverifiable ownership. Check for moved or replaced files or storage that changes file timestamps. SMB/CIFS compatibility for the local mirror is unqualified. On a tested QNAP share, file timestamps changed after successful writes even though the audio bytes and file identity stayed the same. This can erase Spotify’s historical file timestamp and leave obsolete audio on disk.

**Local publication.** SongMirror writes new audio to a non-media staging filename, then publishes the completed file without replacing an existing path. Qualified POSIX paths require hard links on the destination filesystem. Native Windows uses same-volume no-replace rename. If the operation is unavailable, existing files and state are kept and the acquisition remains retryable. Filesystems that previously accepted a direct copy can require a supported local volume now. Use a new download root with its own state file if the existing volume cannot publish safely. Keep the old media and state together for rollback.

An interrupted copy can leave a non-media staging file. A complete file published just before interruption can be verified and reused on retry without granting deletion ownership. Legacy files marked incomplete are still excluded from exports and may be retained next to recovered audio.

SongMirror does not automate FLAC extraction from a streaming catalog. Any new audio source must first clear the bar set in `docs/monochrome-flac-assessment.md`: a provider-published, versioned download or export endpoint, user-scoped authorization, explicit permanent-copy rights, documented territory, expiry and offline-use rules, and no DRM or access-control bypass. Use the local mirror only for content you own or are otherwise authorized to copy.

<a id="connecting-each-service"></a>

## 🔌 Connecting each service

In the web app, the **Accounts** page walks you through each service and shows the exact values to paste. Nothing is proxied through a third party.

<a id="credential-renewal"></a>

### Credential renewal

SongMirror refreshes credentials **just in time**, not with a separate token-refresh timer. Every manual or scheduled sync pass validates the connectors it uses and renews supported access tokens before the first request (or once after an authentication rejection). It is normal for a short-lived access token to expire between passes—the durable refresh token or renewal cookie is what matters. The Accounts page validates status when it loads or regains focus, but it is not the background keep-alive; enabled sync schedules are.

| Service | Renewal behavior |
| --- | --- |
| **Spotify** | The default connection mints a web-player access token from the saved `sp_dc` cookie on demand and retries with a new token after a `401`; the underlying signed-in session can still be revoked. Legacy developer-app OAuth remains supported for existing installs. |
| **TIDAL** | The imported web-player access token renews automatically through `auth.tidal.com` using the refresh token from the sign-in response. SongMirror keeps the existing refresh token when a response omits it and persists a rotated token when TIDAL returns one. Logout or revocation still requires a fresh capture. |
| **Qobuz** | The pasted `X-User-Auth-Token` is used until Qobuz rejects it, then must be captured again. |
| **Deezer** | The short-lived Pipe JWT renews automatically from the saved `refresh-token` before use and once after a `401/403`; rotated renewal state is persisted. |
| **Amazon Music** | The web access token renews through `/pandaToken` using the captured browser user agent, referer, and allowlisted cookies. The current `POST config.json?skipToken=false` flow bootstraps device context when needed, and rotated cookies are persisted. Logout, security changes, or server-side revocation still require a fresh capture. |
| **Apple Music** | The pasted Bearer and Media-User-Token cannot be renewed by SongMirror and must be captured again after rejection. |
| **YouTube Music** | Data API OAuth refreshes automatically within 60 seconds of expiry. Browser mode attempts Google's cookie rotation whenever a sync target is built; an already-expired browser session must be exported again. |
| **Last.fm** | Paste a fresh request when a browser session expires. In API mode, reconnect if the saved authorization is revoked. |
| **Jellyfin** | The API key has no access-token refresh cycle; replace it only if it is revoked or deleted. |

<a id="spotify"></a>

### Spotify

1. Sign in at <https://open.spotify.com>.
2. Open browser DevTools (`F12`) → **Application** (Chrome/Edge) or **Storage** (Firefox) → **Cookies** → `https://open.spotify.com`.
3. Copy the value of the `sp_dc` cookie and paste it into Accounts → Spotify.

That single signed-in web session handles library browsing, playlist reads and writes, and catalog search. It does not require a Spotify developer app, API key, or Premium account. Treat `sp_dc` like a password: SongMirror stores it in its private data directory, but the integration uses Spotify's internal web-player operations and can need maintenance if Spotify changes them. Existing developer-app OAuth credentials remain a compatible fallback.

<a id="tidal"></a>

### TIDAL

1. Open [TIDAL's web player](https://listen.tidal.com), open DevTools → **Network**, and enable **Preserve log**.
2. Sign out and sign back in, then filter the Network list for `oauth2/token`.
3. Select the successful `auth.tidal.com/v1/oauth2/token` request. In **Payload** (Chrome/Edge) or **Request** (Firefox), copy the `client_id` form value into SongMirror's **Web-player client ID** field.
4. Open the request's **Response** tab and copy its complete JSON into **Web-player token response**. It should include both `access_token` and `refresh_token`.
5. Connect. SongMirror immediately exercises the refresh grant and refuses to report success if that client ID cannot renew it.

The OAuth client ID is request metadata and is not the numeric `cid` claim inside TIDAL's access token. SongMirror extracts only the access token, refresh token, client ID, scopes, expiry, and catalog country; unrelated response data is discarded. It renews just before expiry and once after an authentication rejection through `https://auth.tidal.com/v1/oauth2/token`, preserving refresh-token rotation. The older OpenAPI request-header paste remains compatible, but because it contains no refresh token it still needs to be re-pasted after expiry. Only catalog metadata and the signed-in user's playlists are used—playback assets stay outside this integration.

<a id="qobuz"></a>

### Qobuz

Sign in at <https://play.qobuz.com>, open DevTools → **Network**, and filter for `api.json/0.2`. Choose any request containing `X-App-Id` and `X-User-Auth-Token`—including an authenticated `album/story` request—then copy its request headers or copy it as cURL and paste it into the wizard. SongMirror persists only those two values, sends them using the same header-based flow as the web player, and discards cookies and unrelated browser metadata. No business API approval or user id is required; existing partner credentials remain a compatible environment fallback.

The adapter uses catalog search and playlist endpoints only—it does not request stream or file URLs.

<a id="deezer"></a>

### Deezer

Sign in at <https://www.deezer.com>, open DevTools → **Network**, and reload the page. Filter for `auth.deezer.com/login/renew`, copy that request's headers (or copy it as cURL), and paste it into the renewal field. Firefox may instead copy the request cookies as a bare semicolon-delimited block; that shape is accepted too. SongMirror retains only the dedicated `refresh-token` cookie and uses it to renew Deezer's short-lived Pipe JWT automatically. You may also paste a current `pipe.deezer.com/api` request as an immediate bootstrap, but it is not required when renewal is configured. Playlist additions and removals both use the renewable Pipe session; no `arl` cookie is needed. Existing developer OAuth tokens remain a compatible environment fallback.

<a id="amazon-music"></a>

### Amazon Music

No developer approval is required for the default connector. It uses the same authenticated GraphQL and token-renewal routes as the Amazon Music web player:

1. Sign in at the Amazon Music site for your account's marketplace and open DevTools → **Network**.
2. Reload the page, filter for `config.json`, and select the signed-in request. (`pandaToken` works too when it appears, but it is not required.)
3. Choose **Copy request headers** or **Copy as cURL**, then paste it into the renewal field. Keep the complete `User-Agent`, `Referer`, and `Cookie` headers so SongMirror can replay the same browser context.
4. If the signed-in `config.json` **Response** contains an `accessToken`, you can paste it into the optional bootstrap field. Leave the field blank when the response only contains device details. SongMirror can fetch device context using the renewal request.

SongMirror derives the same `AmznMusic` authorization value locally and refreshes it through the captured marketplace's `/pandaToken` before expiry or once after an authentication rejection. During connection it uses the current browser-style config request when device context is needed, requires `/pandaToken` to mint an access token, and rejects the connection if Amazon revokes the renewal authentication cookie. It stores only the browser user agent, language, Music referer, the Amazon authentication/session cookies present in the captured request, and limited Music-client device context; analytics, experiment, AWS-console, CSRF, and other unrelated browser data are discarded. Those retained cookies are still sensitive, so keep SongMirror private on your LAN. A logout, password/security change, or Amazon-side revocation can still require one fresh capture.

Supported marketplace sites: `amazon.com`, `amazon.co.uk`, `amazon.de`, `amazon.fr`, `amazon.it`, `amazon.es`, `amazon.co.jp`, `amazon.ca`, `amazon.com.au`, `amazon.com.br`, `amazon.com.mx`, `amazon.in`, `amazon.ae`, `amazon.sa`, and `amazon.eg`. Choose the site where your account is signed in; SongMirror's interface language does not select the marketplace.

This is an unsupported first-party web-client interface and Amazon can change it without notice. The documented [Amazon Music Web API](https://developer.amazon.com/docs/music/API_web_overview.html) is still a closed beta; approved partner credentials remain an optional fallback when configured through environment variables.

<a id="apple-music"></a>

### Apple Music

No Apple Developer account needed — two headers from `music.apple.com` are enough. Open <https://music.apple.com>, sign in, open DevTools → **Network**, play a song, filter for `amp-api.music.apple.com`, and from any request's headers copy:

- `authorization: Bearer eyJ...` → **Bearer token** (the `eyJ...` part, without `Bearer `)
- `media-user-token: ...` → **User token** (full value)

The connect wizard lets you paste the raw headers and parses the values for you. Tokens last months; re-paste them on the Accounts page when they expire.

An Apple ID without an active Apple Music subscription can still connect in **Catalog-only** mode. In that mode, paste a public Apple Music playlist link on Transfers to copy it into another connected service. Apple library browsing, scheduled syncing, and using Apple Music as a transfer destination still require the paid CloudLibrary privilege; SongMirror shows those operations as unavailable instead of treating the valid catalog credentials as expired.

<a id="youtube-music"></a>

### YouTube Music

Talks to the **official [YouTube Data API v3](https://developers.google.com/youtube/v3)**, whose OAuth refresh token is durable and survives restarts.

1. In the [Google Cloud console](https://console.cloud.google.com), create a project, enable **YouTube Data API v3**, and create an OAuth client of type **TVs and Limited Input devices**.
2. **Testing** works for development: add your Google account as a test user on the **OAuth consent screen**, then reconnect when its refresh token expires after seven days. **In production** is optional for longer unattended use; see [Google's token expiration rules](https://developers.google.com/identity/protocols/oauth2#expiration).
3. In the app, paste the client ID + secret and complete the on-screen device code.

> **Quota**: the Data API allows 10,000 units/day (a search costs 100, an add/remove 50). Steady-state upkeep is cheap; a big first-time backlog can hit the cap and resume the next day.

To move playlists between Google accounts, connect both accounts for private lists or paste a public playlist link with just the destination connected. Browser mode includes regular YouTube video playlists and reads every page. For a long copy, use **No-quota mode**; the Data API connection still has a daily quota. If YouTube requests a channel, complete channel setup with the destination account, then retry. Follow the [account transfer guide](youtube-account-transfers.md).

<a id="soundcloud"></a>

### SoundCloud

Connect in **Accounts → SoundCloud**. Use **No-quota mode** to connect a signed-in browser session, or use OAuth with a server-configured application. You can browse and copy playlists, and sync changes to playlists you own. [Connection guide](provider-application-credentials.md)

On `soundcloud.com/you/sets`, copy both the `/me/library/all` Network request and the `you/sets` page request as cURL (bash). The browser may label the page request Doc or Document. The page request lets SongMirror attempt to renew the session. If SoundCloud asks for browser verification, complete it in the browser and reconnect. Other destinations in an authoritative group can continue when SoundCloud is a mirror.

<a id="lastfm"></a>

### Last.fm

Last.fm playlist sync is not supported, so it is never a playlist destination. It contributes **listening history** as read-only collections, and its **Loved Tracks** is a liked-tracks collection like every other provider's, which becomes writable once you authorize the account.

For keyless access, open **Accounts → Last.fm → No-quota mode** and paste the home page request from your signed-in browser. The Docker image includes Chromium. For a native install, install Playwright's Chromium and provide a graphical display. Paste a fresh request when the browser session expires.

For API access, use the deployment's shared application credentials when configured, or connect with your own key as described below.

1. Create an API account at <https://www.last.fm/api/account/create>. Note both the **API key** and the **shared secret**.
2. In Accounts → Last.fm, paste both, then click through the Last.fm authorization page.

There are two credential levels, and the second is what unlocks writing:

| You provide | You get |
| --- | --- |
| API key + username | public reads of that profile |
| + shared secret + authorization | **private** reads, plus loving and unloving tracks |

Authorization is a one-time browser round trip: SongMirror sends you to Last.fm, you approve the app, and the returned token is exchanged for a **session key with an infinite lifetime**. Unlike every pasted credential in the table above, it never needs re-capturing. Revoke it from your Last.fm settings.

What that exposes:

| Collection | Contents |
| --- | --- |
| **Loved Tracks** | the liked-tracks collection. Readable always; **writable** once authorized, so your Spotify/TIDAL/Apple liked tracks can sync *into* Last.fm |
| **Top Tracks (7 days … all time)** | six ranked read-only collections, one per Last.fm period |
| **Recent Scrobbles** | the play feed, minus the currently-playing row |

Three limits worth knowing before you rely on it:

- **No ISRC.** The `user.*` endpoints return artist and track names only, so Last.fm tracks match by name rather than on catalog identity. Expect the occasional wrong-version match that an ISRC-carrying provider would have avoided. Before loving a track, SongMirror asks `track.getInfo` for Last.fm's canonical spelling, so a near-miss title does not create a second loved entry.
- **Ranked collections are undated.** Top Tracks has no per-track timestamp, so those tracks sync as undated and cannot drive date-added ordering.
- **Playlist routes do not apply.** A liked-tracks sync *into* Last.fm must use the native route. There is no playlist for the "create a named playlist" route to write to.

Without the shared secret, the profile you point at must have its loved and top tracks public.

<a id="headless-cli"></a>

## 🖥️ Headless CLI

Prefer `.env` + cron / Task Scheduler? The same engine runs headless.

```bash
uv sync
cp .env.example .env            # fill in credentials
uv run main.py                  # dry run — prints every add/remove it *would* do
uv run main.py --execute        # apply for real
```

Useful flags:

```bash
uv run main.py --execute --playlists "Aurora,Chill"   # only these pairs
uv run main.py --execute --loop --interval 15m        # run forever
uv run main.py --execute --max-removals 100           # one-off larger cleanup
uv run main.py --execute --sync-mode group --sync-source spotify \
  --authorities spotify,apple --providers spotify,apple,tidal,ytmusic
```

Key env vars (see `.env.example`): the credentials for whichever providers you use, `PLAYLISTS`, `SYNC_INTERVAL`, `MAX_ADDS` / `MAX_REMOVALS`, `DOWNLOAD_DIR`, `SYNC_MODE`, `SYNC_SOURCE`, `SYNC_AUTHORITIES`, and `PROVIDERS`.

<a id="safety-rails"></a>

## 🛡️ Safety rails

Removals are destructive, so they're guarded:

- **Dry run is the default** — nothing changes without `--execute` (or the UI's real-sync action).
- If the source returns 0 tracks for a playlist the target shows as non-empty, removals are skipped that pass (a transient API failure can't empty a playlist).
- **Removals are off by default** — `MAX_REMOVALS=0` holds every removal back (logged, never applied), so a licensing takedown on one platform can't cascade a deletion to the rest. Opt in per sync with the "Mirror removals" toggle (or set `MAX_REMOVALS`), and even then more pending removals than the cap in one pass → all skipped and logged.
- **A delisting never deletes**: with removals on, a track that leaves a playlist is removed from the other services only while the catalog it left still offers it. A track that catalog does not offer, such as one pulled for licensing, stays on the other services. In a one-way sync this also keeps a track added only to a mirror when the source does not offer it. Each answer is saved, so a held removal is checked once instead of on every pass.
- `MAX_ADDS` limits every timestamp-producing write in a **sync** pass, including chronology repair. If an older recovered match needs a larger suffix replay than the cap allows, SongMirror defers it to the next pass rather than making it appear newest or causing a giant provider burst. A **one-off transfer** has no next pass, so it never defers: it copies every requested track, appending in source order unless you switch on "Preserve Recently Added order" for that transfer, which spends whatever the repair costs.
- A chronology repair stages a duplicate copy before retiring the original. Apple Music and Deezer skip the repair entirely and always append: neither has a positional insert, their delete takes every copy of a song, and their reads can trail their own writes, so a repair can drop a song or, when a delete fails after staging, leave a duplicate of every newer track behind. The transfer form greys its order switch out there and says why.
- **Net-loss protection** — a target-side track resembling a source track that has no match on that service is held, not deleted.
- Any provider authentication failure aborts that provider's pass immediately — no partial deletes on expired tokens.
- A merge job must finish every constituent source read before deleting from its destination; any partial/failed source snapshot forces that pass into append-only behavior.

<a id="caching-song-archive"></a>

## 🗃️ Caching &amp; song archive

Everything resolvable is cached so steady-state passes are near-instant: per-service resolve caches (ISRC + search, including misses), a `snapshot_id`-keyed track-list cache, hard identifier links in SQLite, and a per-pair snapshot-skip (`unchanged since last clean sync`).

Every pass also archives the metadata of every track it sees into `song_cache.db` — a SQLite file that only ever grows. Removed tracks stay archived with name, artist, album, duration, ISRC, raw snapshot JSON, and first/last-seen timestamps:

```bash
sqlite3 song_cache.db "SELECT name, artist, album, first_seen FROM songs ORDER BY first_seen DESC LIMIT 20"
```

<a id="resolve-mappings"></a>

### Resolve mappings

Each service keeps its own resolve cache, mapping a normalized `title|artist` key to the catalog id it matched on
that service. A match is reused, and so is a **"no match"** result, which avoids repeating failed searches
until the entry is cleared or a successful sibling match becomes available.

Accounts on the same provider also reuse successful catalog matches from sibling
profiles when their own entry is missing or unmatched. Local matches take
precedence, conflicting sibling choices are ignored, and authentication stays
separate. Forgetting a mapping excludes that key from sibling fallback for the
selected account, so it can be looked up again. Server-local catalogs keep their
matches isolated.

The **Mappings** page in the web UI exposes those caches directly, per service:

- search the whole cache by title, artist, or resolved id
- filter to entries **set by hand** (a match you chose in the transfer conflict editor), **Original song** matches (marked with an **Original** badge when an opt-in sync fell back to the plain original), or **no match** entries
- correct a wrong id by pasting the right track's link (which turns an **Original** match into a normal hand-set mapping), or delete a mapping so the next pass looks it up again — deleting an **Original** row rejects that fallback permanently for this account (the song then shows as **no match**; clear no-match entries to look for the exact version again)
- clear every "no match" entry for a service in one action, so a batch of failed lookups gets another try (this also clears non-rejected original-song misses while keeping accepted originals and rejections)

When a cleared miss resolves later, Spotify, YouTube Music, TIDAL, Amazon Music, Apple Music, Qobuz, and
Navidrome/Subsonic append the recovered song. It appears as recently added. Rewriting newer entries on these
services would create duplicates if a later deletion failed. The transfer form disables **Preserve Recently Added order** for these
destinations. On destinations that support order repair, SongMirror can replay the newer entries in source order.
Native liked/favorite collections sync membership only.

Edits are refused with a clear message while a sync is running, because a pass holds the cache in memory for its
whole duration and would overwrite them on completion.

<a id="project-layout"></a>

## 🧱 Project layout

CLI entry: `uv run main.py` (thin shim) or `python -m songmirror`. Web entry: `songmirror.web:app`.

```text
songmirror/
  engine/       # provider-agnostic sync core (no web deps): runner, matching, targets/, spotify, downloads, archive
  services/     # stateful services over the engine: accounts/ connectors, syncs, sync_service, transfers, playlists, settings
  web/          # FastAPI app: thin HTTP/SSE over services/ (routers/)
frontend/       # React + Vite SPA (built and served by the API in production)
```

**Adding another service**: subclass `MirrorTarget`, implement ~8 methods, add its builder to `engine/targets`' `_REGISTRY` and its class to `_CLASSES`, and add a matching `Connector` under `services/accounts`. All reconciliation — diff, ordering, safety rails, logging, snapshot-skip — is inherited.

<a id="troubleshooting"></a>

## 🩺 Troubleshooting

- **`Missing required environment variable`** — fill in `.env` (CLI) or connect the service in the UI.
- **TIDAL reports `Expired`** — sign out and back in at `listen.tidal.com`, then paste both the `client_id` from the `oauth2/token` request payload and its complete Response JSON in Accounts. A copied OpenAPI request has only the short-lived Bearer and cannot renew.
- **TIDAL reports HTTP 429** — this is a temporary rate limit, not an expired sign-in. SongMirror honors the provider retry delay and caches account health checks instead of repeatedly probing the API.
- **Qobuz or Apple reports `Expired` / `401` / `403`** — these pasted sessions have no renewable secret; capture a fresh signed-in request or token in Accounts.
- **Apple liked-track sync reports `404` on `/v1/me/favorites`**: Apple refused the favorites write endpoint for this account or token even though the session is valid. SongMirror treats Apple Favorite Songs as read-only for that pass: Apple likes still sync to the other services, Apple receives no adds or removals, and the pass reports the reason. To write likes to Apple, edit the sync and send Apple Music liked tracks to a new playlist instead of Favorite Songs on the **Playlists** step. Re-capturing `APPLE_BEARER_TOKEN` / `APPLE_USER_TOKEN` from music.apple.com may also help.
- **TIDAL says the token lacks liked-track access** — capture a fresh signed-in web-player token response carrying `r_usr` and `w_usr`.
- **Deezer renewal fails** — capture a fresh `auth.deezer.com/login/renew` request (or its `refresh-token` cookie). A current Pipe Bearer alone is only a temporary bootstrap.
- **Amazon Music renewal fails** — capture a fresh signed-in `POST /config.json?skipToken=false` request with its complete `User-Agent`, `Referer`, and `Cookie` headers. The response JSON is optional.
- **YouTube Music browser mode expires** — export fresh browser request headers. For the most durable unattended setup, use Data API OAuth with an in-production consent screen.
- **Spotify reports Expired** — sign in again at `open.spotify.com` and paste a fresh `sp_dc` cookie in Accounts.
- **A playlist isn't syncing** — confirm it's in the sync's playlist scope and exists on the source (targets are auto-created on a real pass).

<a id="license"></a>

## 📄 License

Copyright © 2026 [Ahnaf An Nafee](https://github.com/ahnafnafee).<br/>
This project is [MIT](../LICENSE) licensed.

[Star on GitHub][stars-link] · [Back to top](#readme-top)

<!-- LINK GROUP -->

[docker-start-badge]: https://img.shields.io/badge/Docker-CE4512?logo=docker&logoColor=white&style=for-the-badge
[registry-badge]: https://img.shields.io/badge/GHCR-27221F?logo=github&logoColor=white&style=for-the-badge
[registry-link]: https://github.com/ahnafnafee/songmirror/pkgs/container/songmirror
[ci-shield]: https://img.shields.io/github/actions/workflow/status/ahnafnafee/songmirror/ci.yml?branch=main&label=CI&style=flat-square
[ci-link]: https://github.com/ahnafnafee/songmirror/actions/workflows/ci.yml
[license-shield]: https://img.shields.io/badge/license-MIT-CE4512?style=flat-square
[stars-shield]: https://img.shields.io/github/stars/ahnafnafee/songmirror?style=flat-square
[stars-link]: https://github.com/ahnafnafee/songmirror/stargazers
[website-link]: https://songmirror.ahnafnafee.dev/
