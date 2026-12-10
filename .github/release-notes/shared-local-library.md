# Shared local music library for Jellyfin

Set `LOCAL_MIRROR_LAYOUT=shared` to keep one copy of each identified recording in the local download mirror. Each mirrored playlist gets its own M3U8 with its own track order. Removing a track from a playlist keeps the audio in the library, even after its final playlist reference. The default per-playlist layout remains available.
