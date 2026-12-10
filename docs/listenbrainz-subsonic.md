# ListenBrainz and Navidrome / Subsonic

## ListenBrainz loved recordings

Connect a public ListenBrainz profile from **Accounts** using its MusicBrainz username. SongMirror reads the profile's loved recordings without a user token. To receive favorites from TIDAL or another connected service, also enter your **User token** from [ListenBrainz settings](https://listenbrainz.org/settings/). SongMirror checks that the token belongs to the configured username before enabling writes. The same token enables [playlist writes](#listenbrainz-playlists).

Create a one-way sync and choose ListenBrainz as the source. Select its **Loved Recordings** collection under **Playlists**, include the destination accounts, then choose each destination's native favorites or a named playlist. Preview the sync before enabling writes. Subsequent runs reconcile the same collection, so unloving a recording can remove its mirror when removal mirroring is enabled.

The reader requests every page of positive feedback with metadata. A MusicBrainz recording MBID identifies a recording when available; otherwise its ListenBrainz recording MSID is retained. Titles and artist credits supply the metadata matching fallback because the feedback response does not guarantee an ISRC or duration. Missing metadata remains in the source and produces a warning containing its recording identifier; unsuccessful matches appear in the sync's missing results. Destination removals are held while any source recording lacks its title or artist, so a metadata failure cannot delete a previously matched copy. A failed or incomplete page stops the source read instead of returning an empty collection.

For a TIDAL → ListenBrainz sync, select TIDAL as the source, include the authorized ListenBrainz account, and select **Liked Tracks** on the Playlists step. ListenBrainz receives those tracks in its native **Loved Recordings** collection. Turn off regular playlist sync for a favorites-only job. Preview first; removal mirroring is optional and removes positive feedback with score 0, without submitting listening history or dislikes.

Incoming songs with recording MBIDs or MSIDs retain those identifiers. Otherwise SongMirror uses ListenBrainz's authenticated metadata lookup and checks the returned title, artist and recording version before accepting the recording MBID. Unmatched songs remain visible in missing results. A manual match accepts a MusicBrainz **recording** link, a recording MBID, or an explicit `msid:UUID`; album and artist links are rejected. Feedback writes require a confirmed JSON success response. Authentication, transport and malformed-response errors stop the pass instead of reporting an unconfirmed write as successful.

For environment-managed connections, set `LISTENBRAINZ_USER` and optionally `LISTENBRAINZ_TOKEN`. Additional accounts created in the UI keep their usernames, tokens and cache paths in separate profiles. Reconnecting with a blank saved token keeps it; changing the username clears the previous token unless a replacement is supplied. Disconnecting clears both fields.

Requests identify SongMirror with its version and project contact URL. Connection checks and pagination share a one-request-per-second budget across profiles and honor the API's rate-limit reset headers. If the API returns an HTML verification page, SongMirror tries the website's public Taste-page JSON route. That route returns at most 25 feedback entries, so its reported count must prove the entire collection was returned before SongMirror uses it. Larger collections still require the API; a truncated website response or failure on both routes stops the read with a retryable error. Rate limits do not trigger the website fallback.

## ListenBrainz playlists

ListenBrainz playlists can be the source or a destination of one-way syncs and transfers. Without a user token, SongMirror reads the profile's public playlists. With the token, it also reads private playlists and can create playlists, add recordings, and remove entries. The sync and transfer pickers offer a profile without a token only as a source.

ListenBrainz playlists contain MusicBrainz recordings. SongMirror keeps a source's recording MBID when one is present; otherwise it uses the metadata lookup described above. A recording known only by its ListenBrainz MSID cannot be added to a playlist, so it stays in the missing results for a manual match with a recording link or MBID. New playlists are private unless the create flow requests a public one, and a source description becomes the playlist annotation.

SongMirror lists the playlists that the profile created. Playlists created for you, such as weekly recommendations, and playlists where you are only a collaborator are not listed. Additions are appended in source order, one request per recording. A removal deletes the selected positions after a fresh read, so removing one copy of a repeated recording keeps the others. Every request uses the shared one-request-per-second budget, so a large first sync takes about one second per recording. Date-added order repair is not available.

## Navidrome and Subsonic-compatible servers

In **Accounts**, connect **Navidrome / Subsonic** with the server's base URL, username, and password. Include any reverse-proxy prefix, such as `https://music.example/navidrome`. A trailing `/rest` is also accepted. Docker must be able to reach that address; `localhost` inside the container refers to the container itself.

The connection supports browsing playlists, playlist sync and transfers in both directions, playlist names, descriptions and visibility, and **Starred Songs** as the native favorites collection. Only the owner can modify a playlist. SongMirror matches incoming tracks against files already present in the server's library; it does not download or upload missing audio. Unavailable recordings stay unresolved.

OpenSubsonic's optional ISRC and artist fields are retained when returned. Modern Navidrome supports the standard ISRC field, so SongMirror does not need its unofficial `/api/song` endpoint or a second authentication session. Servers without ISRCs use title, artist, duration and recording-version matching. Catalog searches can only find what the server indexes, including when an ISRC is present on the source.

An automatic search miss is retried on the next sync at least one hour after the last completed search. This gives the server time to index new files without repeating the same search on every pass. After indexing, you can delete an individual miss in **Mappings** to retry it on the next sync.

Playlist additions are appended in source order. Removals address selected positions after a fresh read, so removing one repeated song keeps its other occurrences. Incomplete playlist reads and provider error envelopes stop the operation. A new playlist's requested visibility is set explicitly because server defaults can differ. Saved manual matches for this provider use the server's song IDs.

During bidirectional or authoritative-group sync, a conflicting match can make an ordered repair unsafe. SongMirror then appends other successfully resolved tracks, including older tracks recovered through manual mappings, within the addition cap. Existing entries keep their order, and the disputed match remains deferred for correction in **Mappings**. These recovered tracks appear at the end instead of waiting indefinitely for an exact insertion position.

Environment-managed connections use `SUBSONIC_URL`, `SUBSONIC_USER`, and `SUBSONIC_PASSWORD`. Prefer HTTPS outside a trusted local network. The password is stored in the account's private settings, never returned to the browser, and used to generate a fresh salted authentication token for each request. Custom accounts keep their credentials and resolve caches separate.

## API references

- [ListenBrainz feedback API](https://listenbrainz.readthedocs.io/en/latest/users/api/recordings.html)
- [ListenBrainz playlist API](https://listenbrainz.readthedocs.io/en/latest/users/api/playlist.html)
- [ListenBrainz feedback identifiers and pagination](https://listenbrainz.readthedocs.io/en/latest/users/feedback-json.html)
- [ListenBrainz token validation](https://listenbrainz.readthedocs.io/en/latest/users/api/core.html#id19)
- [ListenBrainz recording metadata lookup](https://listenbrainz.readthedocs.io/en/latest/users/api/metadata.html)
- [ListenBrainz website Taste-page JSON handler](https://github.com/metabrainz/listenbrainz-server/blob/122b4f4d09e946e6518fbcb36b46bf5afbbda4fa/listenbrainz/webserver/views/user.py#L273)
- [OpenSubsonic song fields, including ISRC](https://opensubsonic.netlify.app/docs/responses/child/)
- [OpenSubsonic playlist updates](https://opensubsonic.netlify.app/docs/endpoints/updateplaylist/)
- [Navidrome's OpenSubsonic implementation tracker](https://github.com/navidrome/navidrome/issues/2695)
