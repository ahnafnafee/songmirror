# Jellyfin connections and missing playlists

SongMirror supports Jellyfin 10.x and 12.x using the same `Authorization: MediaBrowser` header. Connection checks, playlist discovery, track counts, playlist inspection, and cover uploads all use this format. Existing server URLs, API keys, and optional user IDs continue to work; no version setting or replacement key is required for the upgrade.

Older SongMirror versions used `X-Emby-Token`. Jellyfin 12 disables legacy authorization by default, so those requests can receive HTTP 401 even when the key is valid. The old playlist browser also converted request failures into an empty list, which made this look like missing playlists. Update SongMirror, then refresh **Playlists**. You do not need to enable legacy authentication in Jellyfin.

If loading still fails, the playlist card now displays the error and offers **Retry**. Check the following settings in **Accounts → Jellyfin**:

1. The server URL must be reachable from SongMirror. With Docker, `localhost` refers to the SongMirror container; use the Jellyfin container name on a shared network, or the appropriate host address. Reverse-proxy base paths such as `/jellyfin` are retained, and pasted `/web/` or `/web/index.html` URLs are accepted.
2. The API key must still exist in Jellyfin's **Dashboard → API Keys**. A revoked key needs replacement; upgrading by itself does not require a new key.
3. If you entered a **User ID**, confirm it still identifies the intended Jellyfin user. It scopes playlist discovery and track counts to that user's access. Leave it empty for server-wide API-key browsing; playlist sync needs it.

Playlist discovery reads all result pages. A failed track-count request leaves that playlist visible with an unknown count, and a failed refresh preserves the previously saved list with an error notice. A successful response containing no playlists still shows the normal empty-library state. The local download mirror can also supply audio files and playlist covers.

## Playlist sync and transfers

Jellyfin can be the source or a destination of one-way syncs and transfers. First enter a **User ID** in **Accounts → Jellyfin**: Jellyfin assigns every playlist to a user, an API key has no user of its own, and the playlist API rejects reads without one. Enter the user name that **Dashboard → Users** lists, ignoring case, or that user's `userId` from the address bar. SongMirror looks the name up and saves the ID; an unknown name is rejected and the previous value is kept. Without a User ID the account still browses playlists, but the sync and transfer pickers do not offer it.

SongMirror matches incoming tracks against audio already in the server's library, using title, artist, duration, and recording version. Jellyfin does not expose ISRCs. SongMirror does not download or upload missing audio; unmatched songs stay in the missing results, where a Jellyfin item id can be saved as a manual match. New playlists are private unless the create flow asks for a public one, which Jellyfin shows to every user on the server. Jellyfin's playlist API has no description field, so descriptions are not copied.

Public playlists and read-only shares can supply tracks, but SongMirror checks the configured user's edit permission before offering a playlist as writable and checks it again before a mutation. An API key's server-wide access does not by itself establish that the selected user can edit a playlist. Jellyfin favorites are not supported as sync sources or native destinations; use regular playlists instead.

Additions are appended in source order, one request per track. Removals use the entry IDs returned by the server: Jellyfin 10.8 returns a separate ID for each copy, while newer versions identify every copy of a song with the same ID. On those newer servers, SongMirror refuses a partial duplicate removal before changing any entries, because deleting and restoring the retained copies can lose songs or change their order if a request fails or positional insertion is unsupported. Manage those repeated tracks in Jellyfin before retrying the sync. No copies are temporarily deleted and reinserted. Date-added order repair is not available, and transfers append in source order.

Playlists that Jellyfin reads from a playlist file, such as the download mirror's `.m3u8` files, are read-only to SongMirror. Jellyfin rewrites such a file on every change, and the download mirror regenerates its files on every pass. A sync whose playlist name matches only a file-backed playlist skips it with a warning. To sync that playlist into Jellyfin, rename one of the two, or use only the download mirror for it.

To reuse the same downloaded audio across multiple file-backed playlists, enable the [shared local music library](shared-local-library.md).

Open a Jellyfin playlist to inspect its tracks in SongMirror. The inspector reads metadata and ordered audio children through `/Items`, using the same server, API key, and optional User ID as the playlist browser. Tracks load progressively, and **Refresh** reads them again. Playlist edits and exports remain unavailable for Jellyfin; use **Open in Jellyfin** to manage the playlist on the server.

Compatibility is covered by protocol-level regression tests for the 10.8/10.11 and 12.0/12.1 authentication behavior, including legacy authentication disabled, plus the actual SongMirror connection and playlist API routes. These tests use mocked Jellyfin responses rather than live server installations. Playlist sync tests model 10.8 occurrence IDs, 10.11 and 12.x item-wide deletion, user edit permissions, incomplete entry IDs, failed restoration requests, and acknowledged deletions that did not change the playlist. The initial playlist adapter was checked against a live Jellyfin 12.2.0 server with a temporary playlist on 2026-11-07; the subsequent safety fixes were verified through these protocol tests.

Upstream references: [Jellyfin 12 authorization handling](https://github.com/jellyfin/jellyfin/blob/v12.0/Jellyfin.Server.Implementations/Security/AuthorizationContext.cs), [Jellyfin 10.11 authorization handling](https://github.com/jellyfin/jellyfin/blob/v10.11.11/Jellyfin.Server.Implementations/Security/AuthorizationContext.cs), [the upgrade-related API-key report](https://github.com/jellyfin/jellyfin/issues/17245), and [the playlist controller](https://github.com/jellyfin/jellyfin/blob/master/Jellyfin.Api/Controllers/PlaylistsController.cs).
