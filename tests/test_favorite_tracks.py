"""Provider contracts for native liked/favorite track collections.

Each test exercises the public ``MirrorTarget`` surface while replacing only
the provider transport.  The shared runner can therefore treat these seven
otherwise-different collections as one logical resource.
"""

from unittest.mock import Mock

import pytest
import requests

from songmirror.engine.config import SPOTIFY_SCOPE
from songmirror.engine.targets.base import TargetAuthError, TargetTransientError, TargetWriteUnavailableError
from songmirror.engine.targets.amazon_music import AmazonMusicTarget
from songmirror.engine.targets.apple import AppleMusicTarget
from songmirror.engine.targets.deezer import DeezerTarget
from songmirror.engine.targets.qobuz import QobuzTarget
from songmirror.engine.targets.spotify_target import SpotifyTarget
from songmirror.engine.targets.tidal import TidalTarget
from songmirror.engine.targets.ytmusic import YTMusicBrowserTarget


class _Response:
    def __init__(self, body=None):
        self._body = body or {}

    def json(self):
        return self._body


class _HttpResponse:
    def __init__(self, status_code, body=None, headers=None):
        self.status_code = status_code
        self._body = body if body is not None else {}
        self.text = "" if not body else str(body)
        self.headers = headers or {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise OSError(f"HTTP {self.status_code}")


def _spotify_track(track_id="spotify-1"):
    return {
        "id": track_id,
        "type": "track",
        "name": "Signal",
        "artists": [{"name": "Artist"}],
        "album": {"name": "Record", "images": []},
        "duration_ms": 123_000,
        "external_ids": {"isrc": "USAAA2600001"},
    }


def test_spotify_liked_songs_contract_uses_saved_track_api(monkeypatch):
    from songmirror.engine.targets import spotify_target

    class SpotifyAPI:
        def __init__(self):
            self.calls = []

        def current_user_saved_tracks(self, *, limit, offset):
            self.calls.append(("read", limit, offset))
            return {
                "items": [{"added_at": "2026-08-01T00:00:00Z", "track": _spotify_track()}],
                "next": None,
            }

        def current_user_saved_tracks_add(self, tracks):
            self.calls.append(("add", tracks))

        def current_user_saved_tracks_delete(self, tracks):
            self.calls.append(("remove", tracks))

    api = SpotifyAPI()
    target = SpotifyTarget(api, "cache.json")
    monkeypatch.setenv("SPOTIFY_WRITE_BACKEND", "oauth")
    monkeypatch.setattr(spotify_target, "polite_sleep", lambda _seconds: None)

    tracks = target.favorite_tracks()
    target.add_favorite_tracks(["spotify-2"])
    target.remove_favorite_track(tracks[0])

    assert target.favorite_tracks_name == "Liked Songs"
    assert tracks == [{
        "id": "spotify-1",
        "isrc": "USAAA2600001",
        "name": "Signal",
        "artists": ["Artist"],
        "album": "Record",
        "album_position": None,
        "duration_ms": 123_000,
        "added_at": "2026-08-01T00:00:00Z",
        "image": "",
    }]
    assert api.calls == [
        ("read", 50, 0),
        ("add", ["spotify-2"]),
        ("remove", ["spotify-1"]),
    ]
    assert "user-library-read" in SPOTIFY_SCOPE
    assert "user-library-modify" in SPOTIFY_SCOPE

    cookie_calls = []
    monkeypatch.setenv("SPOTIFY_WRITE_BACKEND", "cookie")
    monkeypatch.setattr(
        spotify_target.spotify_cookie,
        "favorite_tracks",
        lambda: cookie_calls.append(("read",)) or [_spotify_track("cookie-1")],
    )
    monkeypatch.setattr(
        spotify_target.spotify_cookie,
        "add_favorite_tracks",
        lambda ids: cookie_calls.append(("add", list(ids))),
    )
    monkeypatch.setattr(
        spotify_target.spotify_cookie,
        "remove_favorite_track",
        lambda track_id: cookie_calls.append(("remove", track_id)),
    )
    cookie_target = SpotifyTarget(None, "cookie-cache.json")
    cookie_tracks = cookie_target.favorite_tracks()
    cookie_target.add_favorite_tracks(["cookie-2"])
    cookie_target.remove_favorite_track(cookie_tracks[0])
    assert cookie_calls == [
        ("read",),
        ("add", ["cookie-2"]),
        ("remove", "cookie-1"),
    ]


def test_tidal_favorite_tracks_contract_uses_collection_relationship(monkeypatch):
    from songmirror.engine.targets import tidal

    target = TidalTarget.__new__(TidalTarget)
    target.country = "US"
    calls = []

    body = {
        "data": [{
            "type": "tracks",
            "id": "tidal-1",
            "meta": {"addedAt": "2026-08-02T00:00:00Z"},
        }],
        "included": [{
            "type": "tracks",
            "id": "tidal-1",
            "attributes": {
                "title": "Signal",
                "duration": "PT2M3S",
                "isrc": "USAAA2600001",
            },
            "relationships": {"artists": {"data": [{"type": "artists", "id": "artist-1"}]}},
        }, {
            "type": "artists",
            "id": "artist-1",
            "attributes": {"name": "Artist"},
        }],
    }

    def pages(path, params=None):
        calls.append(("GET", path, params, None))
        yield body

    def request(method, path, *, params=None, json_body=None):
        calls.append((method, path, params, json_body))
        return _Response()

    target._pages = pages
    target._request = request
    monkeypatch.setattr(tidal, "polite_sleep", lambda _seconds: None)

    tracks = target.favorite_tracks()
    target.add_favorite_tracks(["tidal-2"])
    target.remove_favorite_track(tracks[0])

    assert target.favorite_tracks_name == "Favorite Tracks"
    assert tracks[0]["id"] == "tidal-1"
    assert tracks[0]["added_at"] == "2026-08-02T00:00:00Z"
    assert tracks[0]["artists"] == ["Artist"]
    assert calls[0] == (
        "GET",
        "userCollectionTracks/me/relationships/items",
        {
            "sort": "-addedAt",
            "include": ["items", "items.artists", "items.albums", "items.albums.coverArt"],
        },
        None,
    )
    assert calls[1] == (
        "POST",
        "userCollectionTracks/me/relationships/items",
        None,
        {"data": [{"type": "tracks", "id": "tidal-2"}]},
    )
    assert calls[2] == (
        "DELETE",
        "userCollectionTracks/me/relationships/items",
        None,
        {"data": [{"type": "tracks", "id": "tidal-1"}]},
    )


def test_qobuz_favorite_tracks_contract_uses_favorites_api(monkeypatch):
    from songmirror.engine.targets import qobuz

    target = QobuzTarget.__new__(QobuzTarget)
    calls = []

    def request(method, endpoint, *, params=None):
        calls.append((method, endpoint, params))
        if method == "GET":
            return {"tracks": {"total": 1, "items": [{
                "id": 101,
                "title": "Signal",
                "duration": 123,
                "isrc": "USAAA2600001",
                "performer": {"name": "Artist"},
                "album": {"title": "Record"},
                "favorited_at": 1785542400,
            }]}}
        return {}

    target._request = request
    monkeypatch.setattr(qobuz, "polite_sleep", lambda _seconds: None)

    tracks = target.favorite_tracks()
    target.add_favorite_tracks(["102"])
    target.remove_favorite_track(tracks[0])

    assert target.favorite_tracks_name == "Favorite Tracks"
    assert tracks[0]["id"] == "101"
    assert tracks[0]["added_at"] == "1785542400"
    assert calls == [
        ("GET", "favorite/getUserFavorites", {"type": "tracks", "limit": 100, "offset": 0}),
        ("POST", "favorite/create", {"track_ids": "102"}),
        ("POST", "favorite/delete", {"track_ids": "101"}),
    ]


def test_deezer_favorite_tracks_contract_uses_pipe_favorites(monkeypatch):
    from songmirror.engine.targets import deezer

    class WebAPI:
        def __init__(self):
            self.calls = []

        def favorite_tracks(self):
            self.calls.append(("read",))
            return [{
                "id": "201",
                "title": "Signal",
                "duration": 123,
                "contributors": [{"name": "Artist"}],
                "album": {"displayTitle": "Record"},
                "time_add": "2026-08-03T00:00:00Z",
            }]

        def add_favorite_track(self, track_id):
            self.calls.append(("add", track_id))

        def remove_favorite_track(self, track_id):
            self.calls.append(("remove", track_id))

    web = WebAPI()
    target = DeezerTarget.__new__(DeezerTarget)
    target._web = web
    target._token = None
    monkeypatch.setattr(deezer, "polite_sleep", lambda _seconds: None)

    tracks = target.favorite_tracks()
    target.add_favorite_tracks(["202"])
    target.remove_favorite_track(tracks[0])

    assert target.favorite_tracks_name == "Favorite Tracks"
    assert tracks[0]["id"] == "201"
    assert tracks[0]["added_at"] == "2026-08-03T00:00:00Z"
    assert web.calls == [("read",), ("add", "202"), ("remove", "201")]


def test_amazon_music_likes_contract_uses_neutral_for_unlike(monkeypatch):
    from songmirror.engine.targets import amazon_music

    target = AmazonMusicTarget.__new__(AmazonMusicTarget)
    target._web = None
    calls = []

    def request(method, path, *, params=None, json_body=None):
        calls.append((method, path, params, json_body))
        if method == "GET":
            return {"data": {"user": {"tracks": {
                "edges": [{
                    "likeState": "LIKE",
                    "node": {"id": "amazon-1", "title": "Signal", "duration": 123},
                }, {
                    "likeState": "DISLIKE",
                    "node": {"id": "amazon-disliked", "title": "Not a like"},
                }],
                "pageInfo": {"hasNextPage": False},
            }}}}
        return {}

    target._request = request
    monkeypatch.setattr(amazon_music, "polite_sleep", lambda _seconds: None)

    tracks = target.favorite_tracks()
    target.add_favorite_tracks(["amazon-2"])
    target.validate_favorite_tracks(write=True, remove=False)
    with pytest.raises(TargetAuthError, match="exact unlike"):
        target.validate_favorite_tracks(write=True, remove=True)
    with pytest.raises(TargetAuthError, match="exact unlike"):
        target.remove_favorite_track(tracks[0])

    assert target.favorite_tracks_name == "My Likes"
    assert [track["id"] for track in tracks] == ["amazon-1"]
    assert calls == [
        ("GET", "me/tracks", {"limit": 100}, None),
        ("PUT", "me/tracks/amazon-2", None, {"likeState": "LIKE"}),
    ]

    class WebAPI:
        def __init__(self):
            self.calls = []

        def execute(self, operation, query, variables, *, mutation=False):
            self.calls.append((operation, variables, mutation))
            if mutation:
                return {"setTrackLikeState": {"__typename": "SetUserTrackLikeStateResponse"}}
            return {
                "user": {
                    "tracks": {
                        "edges": [{
                            "likeState": "LIKE",
                            "node": {"id": "web-amazon-1", "title": "Signal", "duration": 123},
                        }],
                        "pageInfo": {"hasNextPage": False},
                    },
                },
            }

    web = WebAPI()
    target._web = web
    web_tracks = target.favorite_tracks()
    target.add_favorite_tracks(["web-amazon-2"])
    target.remove_favorite_track(web_tracks[0])
    assert web.calls == [
        ("SongMirrorAmazonLikedTracks", {"cursor": None, "limit": 100}, False),
        (
            "SongMirrorAmazonSetTrackLikeState",
            {"trackId": "web-amazon-2", "likeState": "LIKE"},
            True,
        ),
        (
            "SongMirrorAmazonSetTrackLikeState",
            {"trackId": "web-amazon-1", "likeState": "NEUTRAL"},
            True,
        ),
    ]


def test_apple_music_favorite_songs_contract_uses_tagged_system_playlist(monkeypatch):
    from songmirror.engine.targets import apple

    target = AppleMusicTarget.__new__(AppleMusicTarget)
    favorite_playlist = {
        "id": "p.favorites",
        "attributes": {"name": "Favorite Songs", "tags": ["favorited"]},
    }
    track = {
        "id": "library-song-1",
        "attributes": {
            "name": "Signal",
            "artistName": "Artist",
            "durationInMillis": 123_000,
            "dateAdded": "2026-08-04T00:00:00Z",
            "playParams": {"catalogId": "apple-1"},
        },
    }

    favorite_calls = []

    def session_request(method, url, *, params=None, json=None, timeout=None):
        if url.endswith("/me/library/playlists"):
            playlist = {
                **favorite_playlist,
                "attributes": dict(favorite_playlist["attributes"]),
            }
            if (params or {}).get("extend") != "tags":
                playlist["attributes"].pop("tags")
            return _HttpResponse(200, {"data": [playlist]})
        if url.endswith("/p.favorites/tracks"):
            return _HttpResponse(200, {"data": [track]})
        favorite_calls.append((method, url, params))
        return _HttpResponse(202)

    target._session = type("S", (), {})()
    target._session.request = session_request
    monkeypatch.setattr(apple, "polite_sleep", lambda _seconds: None)
    monkeypatch.setattr(target, "_evict_catalog_id", lambda _cid: None)

    tracks = target.favorite_tracks()
    written = target.add_favorite_tracks(["apple-2"])
    target.remove_favorite_track(tracks[0])

    assert target.favorite_tracks_name == "Favorite Songs"
    assert tracks[0]["catalog_id"] == "apple-1"
    assert written == ["apple-2"]
    assert favorite_calls[0] == (
        "POST",
        "https://api.music.apple.com/v1/me/favorites",
        {"ids[songs]": "apple-2"},
    )
    assert favorite_calls[1] == (
        "DELETE",
        "https://api.music.apple.com/v1/me/favorites",
        {"ids[songs]": "apple-1"},
    )


def test_apple_music_favorites_write_404_is_a_capability_error(monkeypatch):
    from songmirror.engine.targets import apple

    target = AppleMusicTarget.__new__(AppleMusicTarget)
    target.tag = "apple"
    endpoint_404 = {
        "errors": [{"code": "40401", "title": "Path Not Found", "status": "404"}],
    }

    def session_request(method, url, *, params=None, json=None, timeout=None):
        return _HttpResponse(404, endpoint_404)

    target._session = type("S", (), {})()
    target._session.request = session_request
    monkeypatch.setattr(apple, "polite_sleep", lambda _seconds: None)
    monkeypatch.setattr(target, "_evict_catalog_id", lambda _cid: None)

    with pytest.raises(TargetWriteUnavailableError, match="404.*Favorite Songs"):
        target.add_favorite_tracks(["apple-2", "apple-3"])
    with pytest.raises(TargetWriteUnavailableError, match="playlist instead of Favorite Songs"):
        target.remove_favorite_track({"catalog_id": "apple-1"})


def test_apple_music_favorites_write_skips_per_song_resource_404(monkeypatch):
    from songmirror.engine.targets import apple

    target = AppleMusicTarget.__new__(AppleMusicTarget)
    target.tag = "apple"
    song_404 = {
        "errors": [{
            "title": "Resource Not Found",
            "detail": "Requested resource does not exist in the store.",
            "status": "404",
        }],
    }
    calls = []

    def session_request(method, url, *, params=None, json=None, timeout=None):
        song_id = (params or {}).get("ids[songs]")
        calls.append(song_id)
        if song_id == "apple-bad":
            return _HttpResponse(404, song_404)
        return _HttpResponse(202)

    target._session = type("S", (), {})()
    target._session.request = session_request
    monkeypatch.setattr(apple, "polite_sleep", lambda _seconds: None)
    evicted = []
    monkeypatch.setattr(target, "_evict_catalog_id", lambda cid: evicted.append(cid))

    written = target.add_favorite_tracks(["apple-ok", "apple-bad", "apple-ok-2"])

    assert written == ["apple-ok", "apple-ok-2"]
    assert evicted == ["apple-bad"]
    assert calls == ["apple-ok", "apple-bad", "apple-ok-2"]


@pytest.fixture
def apple_favorites(monkeypatch):
    from songmirror.engine.targets import apple

    target = AppleMusicTarget.__new__(AppleMusicTarget)
    target.tag = "apple"
    target._session = Mock()
    monkeypatch.setattr(apple, "polite_sleep", lambda _seconds: None)
    return target


@pytest.mark.parametrize("status", [400, 404])
def test_apple_rejected_unfavorite_reports_skipped(apple_favorites, status):
    target = apple_favorites
    target._session.request.return_value = _HttpResponse(status, {"errors": [{"title": "Resource Not Found"}]})
    assert target.resource_remove(target.favorite_tracks_resource(), {"catalog_id": "apple-1"}) is False
    target._session.request.assert_called_once()


def test_apple_unfavorite_without_catalog_id_reports_skipped(apple_favorites):
    target = apple_favorites
    assert target.resource_remove(target.favorite_tracks_resource(), {}) is False
    target._session.request.assert_not_called()


def test_apple_favorites_retry_rate_limit_once(apple_favorites, monkeypatch):
    from songmirror.engine.targets import apple

    target = apple_favorites
    waits = []
    monkeypatch.setattr(apple.time, "sleep", waits.append)
    limited = _HttpResponse(429, headers={"Retry-After": "7"})
    target._session.request.side_effect = [limited, _HttpResponse(202), limited, limited]
    assert target.add_favorite_tracks(["apple-1"]) == ["apple-1"]
    with pytest.raises(TargetTransientError) as error:
        target.remove_favorite_track({"catalog_id": "apple-2"})
    assert error.value.retry_after == 7
    assert len(waits) == 2 and all(wait >= 7 for wait in waits)
    assert target._session.request.call_count == 4


def test_apple_favorites_transport_failure_is_transient_without_replay(apple_favorites):
    target = apple_favorites
    target._session.request.side_effect = requests.ConnectionError("reset")
    with pytest.raises(TargetTransientError, match="transport failure"):
        target.add_favorite_tracks(["apple-1"])
    target._session.request.assert_called_once()


def test_youtube_music_liked_music_contract_uses_rating_api(monkeypatch):
    from songmirror.engine.targets import ytmusic

    class BrowserAPI:
        def __init__(self):
            self.calls = []

        def get_liked_songs(self, limit=None):
            self.calls.append(("read", limit))
            return {"tracks": [{
                "videoId": "yt-1",
                "title": "Signal",
                "artists": [{"name": "Artist"}],
                "duration_seconds": 123,
                "thumbnails": [],
            }]}

        def rate_song(self, video_id, rating):
            self.calls.append(("rate", video_id, rating))

    api = BrowserAPI()
    target = YTMusicBrowserTarget.__new__(YTMusicBrowserTarget)
    target._api = api
    monkeypatch.setattr(ytmusic, "polite_sleep", lambda _seconds: None)

    tracks = target.favorite_tracks()
    target.add_favorite_tracks(["yt-2"])
    target.remove_favorite_track(tracks[0])

    assert target.favorite_tracks_name == "Liked Music"
    assert tracks[0]["videoId"] == "yt-1"
    assert api.calls == [
        ("read", None),
        ("rate", "yt-2", "LIKE"),
        ("rate", "yt-1", "INDIFFERENT"),
    ]
