# Shared local music library

Set `LOCAL_MIRROR_LAYOUT=shared` in the startup environment or local `.env`. Start with a fresh download directory and enable local downloads on the sync jobs whose playlists you want to mirror.

Add `<DOWNLOAD_DIR>/SongMirror Shared Library` as a Jellyfin **Music** library path. It contains one `Audio/` tree and an `.m3u8` file for each mirrored playlist. Playlist entries use relative paths, so Jellyfin and SongMirror can mount the same files at different paths.

- The mirror reuses audio when a catalog track ID or compatible ISRC identifies the same recording. Ambiguous recordings may occupy separate files. Acquisition and placement failures use a per-track retry delay from five minutes up to six hours. When a retry is due, the mirror refreshes its lookup of `LOCAL_LIBRARY_DIR` before falling back to spotDL. Use only local files and download sources you are authorized to copy.
- A failed download or a reached deadline leaves the resolved entries in the M3U8, including valid references to tracks still in the source. Known ghosts and local uploads are skipped. Unavailable tracks with an existing verified file can keep that reference. The last M3U8 survives failed or incomplete source reads. Spotify's public web fallback can omit rows without identifying them, so an unexplained count shortfall also keeps the last M3U8.
- Playlist updates remove references and keep all shared audio, including files with no remaining playlist references. Unreferenced files still use disk space and can appear in Jellyfin's music library. Deleting a source playlist or disabling its job keeps its last M3U8. SongMirror owns the shared output tree and uses its state file to keep M3U8 filenames and audio paths stable across runs.
- Each M3U8 preserves date-added order and honors `LOCAL_MIRROR_ORDER=oldest`. Tracks without reliable dates follow dated tracks in source order. Shared audio retains its tags and file timestamps, so Jellyfin's Date Modified sort cannot represent a playlist's added dates. `--refresh-local` rebuilds M3U8 entries from available shared files without downloading or retagging.
- The default layout is one folder per playlist. Existing copies are kept when you opt in. For an existing Jellyfin setup, index the shared output tree separately from any legacy copies.

## Empty playlists in Jellyfin 12.4.0

Jellyfin 12.4.0 can keep showing the last track after a mirrored M3U8 becomes empty, even after a library scan or a full metadata refresh. The M3U8 contains zero track references, and the audio remains available in the shared library. Jellyfin skips updating playlist membership when its file provider returns zero tracks. [Jellyfin 12.4 source](https://github.com/jellyfin/jellyfin/blob/83d0d0e7f76e23e2e085c8ff67d28b772d35967d/MediaBrowser.Providers/Playlists/PlaylistItemsProvider.cs#L93-L98)

## Storage and permissions

Use a writable filesystem with working file locks, atomic replacement for managed files, and either hard links or an atomic rename that refuses an existing destination. Linux can fall back to exclusive rename on supported SMB/CIFS and other NAS mounts. Windows uses its exclusive rename. Shares that offer neither operation cannot publish new files safely. Check cross-host locking on the actual share before running writers on multiple hosts. A single SongMirror writer with Jellyfin read-only is suitable when share locks are local to the host.

SongMirror creates audio with owner write and ordinary read permissions, restricted by its umask and the destination ACL or mount permissions. For a separately configured Jellyfin user, grant read access to the files and traversal access to the directories through the shared group, ACL, or mount settings. SongMirror preserves source audio and modification times.

If a generated M3U8 loses its SongMirror ownership marker after an external edit, move or rename that file and rerun the mirror. Reserve write access to the managed output for SongMirror. External edits to existing files should take place between runs.

The next run reclaims interrupted staging files and private work directories whose ownership records still match. Staging files without records from older builds, or whose filesystem identity changed after a remount, stay in place for operator review.
