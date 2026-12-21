# Sync playlists to Beatport

Use a Beatport API v4 user access token with playlist read and write access. If you have an OAuth client, use its user authorization flow to obtain the access token. SongMirror does not issue or refresh Beatport tokens. When a token expires, replace it in Accounts or in your CLI environment.

1. In Accounts, add Beatport. Paste only the access token, without the Bearer prefix. Connect checks that it can read your playlist library. Beatport checks write access when you make your first change.
2. Connect SoundCloud or another source. Create a one-way sync, select the source and Beatport as the destination, and choose a playlist.
3. Preview the changes. SongMirror pairs playlists by name unless you select a specific destination. It searches the Beatport catalog for matching recordings. Tracks it cannot match stay unresolved. A SoundCloud upload or DJ set may have no Beatport equivalent.
4. Review removals before running the sync. The source controls membership, so tracks found only in the destination may be removed. Use a dedicated playlist if you want to keep your existing selections.

For CLI use, set BEATPORT_ACCESS_TOKEN in your private environment and configure SoundCloud. For a playlist named Friday, preview with

    uv run main.py --sync-mode oneway --sync-source soundcloud --providers soundcloud,beatport --playlists Friday

Add --execute after checking the preview. This integration synchronizes playlist entries only. It does not transfer audio files, purchases, or favorites.
