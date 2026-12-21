"""Beatport v4 catalog and the authenticated user's playlists."""

import os
import re

from ..matching import normalize_isrc
from .music_server import MusicApi, MusicServerTarget, counted_pages, integer, rows
from .provider_utils import source_playlist_details, title_with_version


def _id(value):
    number = integer(value)
    if not number:
        raise ValueError("Expected a positive Beatport ID.")
    return str(number)


def _playlist(item):
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError("Beatport returned an unnamed playlist.")
    return {"id": _id(item.get("id")), "name": name, "count": integer(item.get("track_count", item.get("count")))}


def _duration(item):
    millis = integer(item.get("length_ms"))
    if millis is not None:
        return millis
    match = re.fullmatch(r"(?:(\d+):)?(\d+):([0-5]\d)", str(item.get("length")))
    if match:
        hours, minutes, seconds = map(int, match.groups("0"))
        return (hours * 3600 + minutes * 60 + seconds) * 1000
    return None


def _track(item):
    if not isinstance(item, dict) or not item.get("name"):
        raise RuntimeError("Beatport returned incomplete track metadata.")
    credits = rows(item.get("artists"), "Beatport returned invalid artist credits.")
    artists = [artist["name"] for artist in credits if artist.get("name")]
    # Beatport labels even the unmodified recording as Original Mix.
    mix = item.get("mix_name") or ""
    title = item["name"] if mix.casefold() == "original mix" else title_with_version(item["name"], mix)
    return {
        "id": _id(item.get("id")), "name": title, "artists": artists, "artist": ", ".join(artists),
        "duration_ms": _duration(item), "isrc": normalize_isrc(item.get("isrc")) or None,
        **({"release_date": date} if (date := item.get("new_release_date") or item.get("publish_date")) else {}),
        "album": (item.get("release") or {}).get("name", ""),
    }


class BeatportTarget(MusicServerTarget):
    name = "Beatport"
    tag = source = "beatport"
    catalog_ids_global = True
    stable_occurrence_ids = True

    def __init__(self, config=None, *, session=None):
        config = os.environ if config is None else config
        token = (config.get("BEATPORT_ACCESS_TOKEN") or "").strip()
        if not token:
            raise RuntimeError("Beatport is not configured.")
        if not token.isascii() or not token.isprintable() or " " in token:
            raise ValueError("Enter the Beatport access token without the Bearer prefix.")
        self._api = MusicApi(self.name, "https://api.beatport.com/v4", session=session,
                             headers={"Authorization": f"Bearer {token}"})
        self.cache_file = self.resolve_cache_path()

    def validate_connection(self):
        body = self._api.request("GET", "/my/playlists/", params={"per_page": 1})
        rows(body.get("results"), "Beatport did not return a playlist library.")
        return True

    def _collection(self, path):
        page = 0

        def fetch(_offset):
            nonlocal page
            page += 1
            body = self._api.request("GET", path, params={"page": page, "per_page": 100})
            if str(body.get("page", page)).split("/")[0] != str(page):
                raise RuntimeError("Beatport returned an unexpected page.")
            return body.get("results"), body.get("count")

        items = counted_pages(fetch, self.name)
        if len({_id(item.get("id")) for item in items}) != len(items):
            raise RuntimeError("Beatport returned repeated entries across pages.")
        return items

    def browse_playlists(self):
        return [_playlist(item) for item in self._collection("/my/playlists/")]

    def create(self, sp_playlist):
        self._create_public(sp_playlist)
        name, _ = source_playlist_details(sp_playlist)
        created = self._api.request("POST", "/my/playlists/", json={"name": name})
        return _playlist({"name": name, **created})

    @staticmethod
    def _entries(playlist):
        return f"/my/playlists/{_id(playlist['id'])}/tracks/"

    def playlist_tracks(self, playlist):
        tracks = []
        for item in self._collection(self._entries(playlist)):
            # A membership has its own ID, distinct from the catalog recording.
            track = _track(item.get("track"))
            track["playlistItemId"] = _id(item["id"])
            track["added_at"] = item.get("created_date") or item.get("created") or ""
            tracks.append(track)
        return tracks

    def search_candidates(self, query, *, limit=5):
        body = self._api.request("GET", "/catalog/search/",
                                 params={"q": query, "type": "tracks", "per_page": min(limit, 100)})
        return [_track(item) for item in rows(body.get("tracks"), "Invalid Beatport search results.")[:limit]]

    def fetch_track(self, target_id):
        body = self._api.request("GET", f"/catalog/tracks/{_id(target_id)}/", missing=True)
        return _track(body) if body is not None else None

    def add(self, playlist, target_ids):
        for target_id in target_ids:
            self._api.request("POST", self._entries(playlist), json={"track_id": int(_id(target_id))},
                              expect_json=False)

    def remove(self, playlist, track):
        entry = _id(track.get("playlistItemId"))
        self._api.request("DELETE", f"{self._entries(playlist)}{entry}/", expect_json=False)
