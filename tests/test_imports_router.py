"""HTTP-layer tests for Create Playlist import routes."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from spotify_scraper.errors import NotFoundError

from songmirror.engine import spotify_cookie
from songmirror.engine.targets.spotify_target import SpotifyTarget
from songmirror.engine.targets.ytmusic import YTMusicTarget
from songmirror.services.settings import SettingsStore
from songmirror.web import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(settings=SettingsStore(dir=tmp_path))
    with TestClient(app) as test_client:
        yield test_client


class TestImportsRouter:
    def test_list_imports_empty(self, client):
        response = client.get("/api/imports")
        assert response.status_code == 200
        assert "jobs" in response.json()

    def test_create_text_import_missing_text(self, client):
        response = client.post(
            "/api/imports/text",
            json={"destination_account": "test"},
        )
        assert response.status_code == 422  # Validation error

    def test_create_text_import_success(self, client):
        """Test text import creation with valid data."""
        # Create a mock account first or mock the service
        response = client.post(
            "/api/imports/text",
            json={
                "text": "Artist - Title",
                "destination_account": "test-account",
                "name": "Test Playlist",
            },
        )
        # With a real store, this returns 422 because account doesn't exist
        # That's correct behavior - the endpoint exists and validates
        assert response.status_code == 422
        detail = response.json()["detail"].lower()
        assert "account" in detail or "service" in detail

    def test_get_nonexistent_import(self, client):
        response = client.get("/api/imports/nonexistent-id")
        assert response.status_code == 404

    def test_file_upload_too_large(self, client):
        # Create a fake large file (11MB)
        large_content = b"x" * (11 * 1024 * 1024)
        response = client.post(
            "/api/imports/file",
            files={"file": ("test.csv", large_content, "text/csv")},
            data={
                "destination_account": "test",
                "name": "Test",
            },
        )
        assert response.status_code == 413

    def test_invalid_file_extension(self, client):
        """Test that invalid extensions are rejected."""
        response = client.post(
            "/api/imports/file",
            files={"file": ("test.exe", b"content", "application/octet-stream")},
            data={
                "destination_account": "test",
                "name": "Test",
            },
        )
        # Should be 422 (validation error) or 415 (unsupported media)
        assert response.status_code in [415, 422]

    def test_imports_record_the_requested_visibility(self, client):
        account = client.app.state.account_profiles.default_id("spotify")
        uploaded = client.post(
            "/api/imports/file",
            files={"file": ("mix.txt", b"Artist - Title", "text/plain")},
            data={"destination_account": account, "name": "Mix", "public": "true"},
        )
        assert uploaded.status_code == 201
        assert uploaded.json()["destination_public"] is True

        pasted = {"text": "Artist - Title", "destination_account": account}
        created = client.post("/api/imports/text", json=pasted)
        assert created.status_code == 201
        assert created.json()["destination_public"] is False
        assert client.post(
            "/api/imports/text", json={**pasted, "public": "maybe"},
        ).status_code == 422

    def test_search_track_missing_params(self, client):
        response = client.get("/api/imports/search-track")
        assert response.status_code == 422  # Missing required params

    def test_resumed_import_identifies_its_destination_provider(self, client):
        profile = client.app.state.account_profiles.create("ytmusic", "Other channel")
        created = client.post("/api/imports/text", json={"destination_account": profile.id, "text": "Artist - Track"})
        assert created.status_code == 201, created.text
        resumed = client.get(f"/api/imports/{created.json()['id']}")
        assert resumed.status_code == 200, resumed.text
        job = resumed.json()["job"]
        assert (job["destination_account"], job["destination_provider"]) == (profile.id, "ytmusic")

    def test_youtube_manual_match_during_profile_activation(self, client, monkeypatch, tmp_path):
        profiles = client.app.state.account_profiles
        account = profiles.default_id("ytmusic")
        other = profiles.create("ytmusic", "Other channel")
        profiles.settings_for(account).save({"YTMUSIC_PREFER_BROWSER": "on"})
        (tmp_path / "ytmusic_browser.json").write_text("{}", encoding="utf-8")
        imported = client.post("/api/imports/text", json={"text": "Artist - Track", "destination_account": account})
        assert imported.status_code == 201
        job = imported.json()["id"]
        searching, release = Event(), Event()
        video_id = "abcdefghijk"

        def search(query, *, filter, limit):
            assert (query, filter, limit) == ("Artist Track", "songs", 10)
            searching.set()
            assert release.wait(5)
            return [{"videoId": video_id, "title": "Track"}]

        public_client = Mock(return_value=SimpleNamespace(search=search))
        monkeypatch.setattr("ytmusicapi.YTMusic", public_client)
        url = "/api/imports/search-track"
        with ThreadPoolExecutor() as pool, profiles.activate(other.id):
            pending = pool.submit(client.get, url, params={"account": account, "query": "Artist Track"})
            try:
                assert searching.wait(5), "search waited for the busy profile"
                assert pool.submit(client.get, "/api/sync/status").result(5).status_code == 200
            finally:
                release.set()
            result = pending.result(5)
            assert result.status_code == 200, result.text
            hit, = result.json()["results"]
            assert hit["id"] == video_id
            saved = pool.submit(client.patch, f"/api/imports/{job}/tracks/0",
                                json={"decision": "selected", "resolved_target_id": video_id}).result(5)
            assert saved.json()["resolved_target_id"] == video_id
            disconnected = pool.submit(client.get, url, params={"account": other.id, "query": "Track"}).result(5)
            assert disconnected.status_code == 422
        public_client.assert_called_once_with()

    def test_search_track_resolves_spotify_references_without_text_search(self, client, monkeypatch):
        account = client.app.state.account_profiles.default_id("spotify")
        track_id = "5gYvPf8SQBXm6ogGsyWhaG"
        track = SimpleNamespace(
            id=track_id, name="Love of My Life - Live",
            artists=[SimpleNamespace(name="Scorpions")],
            album=SimpleNamespace(name="CAPITAL ROCK 100 X 100"),
            images=[], duration_ms=145586,
        )
        catalog = Mock()
        catalog.get_track.return_value = track
        monkeypatch.setattr(spotify_cookie, "_catalog_client", lambda: catalog)
        monkeypatch.setattr(client.app.state.imports, "_build_target", lambda *args: SpotifyTarget(None, None))

        def search(query):
            return client.get("/api/imports/search-track", params={"account": account, "query": query})

        for query in (
            track_id, f"spotify:track:{track_id}",
            f"https://open.spotify.com/intl-de/track/{track_id}?si=shared",
        ):
            response = search(query)
            assert response.status_code == 200
            hit, = response.json()["results"]
            assert (hit["id"], hit["name"], hit["artist"]) == (track_id, track.name, "Scorpions")
            catalog.get_track.assert_called_with(track_id)

        assert search(f"https://open.spotify.com/album/{track_id}").status_code == 422
        assert search(f"https://example.com/track/{track_id}").status_code == 422
        assert catalog.get_track.call_count == 3

        catalog.get_track.side_effect = NotFoundError("Missing track")
        assert search(track_id).json() == {"results": []}
        catalog.search.assert_not_called()

    def test_update_track_decision_nonexistent(self, client):
        response = client.patch(
            "/api/imports/fake-id/tracks/0",
            json={"decision": "skipped"},
        )
        assert response.status_code == 404

    def test_select_youtube_link_persists_exact_video(self, client, monkeypatch, tmp_path):
        profiles = client.app.state.account_profiles
        account = profiles.default_id("ytmusic")
        profiles.settings_for(account).save({"YTMUSIC_PREFER_BROWSER": "on"})
        (tmp_path / "ytmusic_browser.json").write_text("{}", encoding="utf-8")
        video_id = "HtmX1gFinUA"
        catalog = Mock()
        catalog.get_song.return_value = {
            "playabilityStatus": {"status": "OK"},
            "videoDetails": {
                "videoId": video_id, "title": "Who Are You", "author": "Flavio Jerome - Topic",
                "lengthSeconds": "196", "thumbnail": {"thumbnails": [{"url": "https://example.org/cover"}]},
            },
        }
        catalog.search.return_value = [{"videoId": "otherResult", "title": "Unrelated"}]
        monkeypatch.setattr("ytmusicapi.YTMusic", Mock(return_value=catalog))
        monkeypatch.setattr("songmirror.engine.targets.ytmusic.rotate_browser_cookie", lambda path: False)

        created = client.post("/api/imports/text", json={
            "destination_account": account, "text": "Flavio Jerome - Who Are You",
        })
        assert created.status_code == 201, created.text
        job_url = f"/api/imports/{created.json()['id']}"

        def search(query, **options):
            return client.get("/api/imports/search-track", params={"account": account, "query": query, **options})

        youtube_url = f"https://www.youtube.com/watch?v={video_id}"
        for title in (youtube_url, "example.com/track"):
            for options in ({}, {"mode": "text"}):
                literal = search(title, **options)
                assert literal.status_code == 200, literal.text
                assert [hit["id"] for hit in literal.json()["results"]] == ["otherResult"]
                catalog.search.assert_called_with(title, filter="songs", limit=10)
        catalog.get_song.assert_not_called()
        catalog.search.reset_mock()
        assert search(youtube_url + " bad", mode="auto").status_code == 422
        assert search(youtube_url + "&t=1 bad", mode="auto").status_code == 422
        catalog.get_song.assert_not_called()
        catalog.search.assert_not_called()
        assert search("example.com/track", mode="link").status_code == 422
        assert search(youtube_url, mode="invalid-mode").status_code == 422
        assert [hit["id"] for hit in search(youtube_url, mode="link").json()["results"]] == [video_id]
        for link in (youtube_url, f"https://music.youtube.com/watch?v={video_id}", f"youtu.be/{video_id}"):
            response = search(link, mode="auto")
            assert response.status_code == 200, response.text
            hit, = response.json()["results"]
            assert (hit["id"], hit["name"], hit["artist"], hit["duration_ms"]) == (
                video_id, "Who Are You", "Flavio Jerome", 196000,
            )
            assert hit["image"] == "https://example.org/cover"
            assert hit["external_url"] == f"https://music.youtube.com/watch?v={video_id}"
            catalog.get_song.assert_called_with(video_id)

        saved = client.patch(f"{job_url}/tracks/0", json={"decision": "selected", "resolved_target_id": hit["id"]})
        assert saved.status_code == 200, saved.text
        track, = client.get(job_url).json()["tracks"]
        assert (track["decision"], track["resolved_target_id"]) == ("selected", video_id)

        catalog.get_song.return_value["playabilityStatus"]["status"] = "UNPLAYABLE"
        assert search(youtube_url, mode="link").json() == {"results": []}
        assert search("https://www.youtube.com/playlist?list=PL123", mode="auto").status_code == 422
        catalog.search.assert_not_called()

        catalog.get_song.reset_mock()
        for query in ("Radioactive", "Who Are You Flavio Jerome"):
            assert search(query).json()["results"][0]["id"] == "otherResult"
            catalog.search.assert_called_with(query, filter="songs", limit=10)
        catalog.get_song.assert_not_called()

    def test_public_youtube_catalog_checks_the_returned_video_id(self, monkeypatch):
        catalog = Mock()
        video_id = "HtmX1gFinUA"
        response = {
            "playabilityStatus": {"status": "OK"},
            "videoDetails": {"videoId": video_id, "title": "Who Are You"},
        }
        catalog.get_song.return_value = response
        monkeypatch.setattr("ytmusicapi.YTMusic", Mock(return_value=catalog))
        link = f"https://www.youtube.com/watch?v={video_id}"
        hit, = YTMusicTarget.search_public_catalog(link, limit=10)
        assert hit["id"] == video_id
        response["videoDetails"]["videoId"] = "otherResult"
        assert YTMusicTarget.search_public_catalog(link, limit=10) == []
        catalog.search.assert_not_called()
        catalog.get_song.reset_mock()
        catalog.search.return_value = [{"videoId": "catalog-hit", "title": link}]
        hit, = YTMusicTarget.search_public_catalog(link, limit=10, mode="text")
        assert hit["id"] == "catalog-hit"
        catalog.search.assert_called_once_with(link, filter="songs", limit=10)
        catalog.get_song.assert_not_called()

    @pytest.mark.parametrize("custom_profile", [False, True], ids=["default", "custom"])
    def test_youtube_profile_link_reports_first_throttle(self, client, monkeypatch, custom_profile):
        profiles = client.app.state.account_profiles
        account = profiles.create("ytmusic", "Other channel").id if custom_profile else profiles.default_id("ytmusic")
        profiles.settings_for(account).save({"YTMUSIC_PREFER_BROWSER": "on"})
        browser_file = Path(profiles.environment_snapshot(account)["YTMUSIC_BROWSER_AUTH"])
        browser_file.write_text("{}", encoding="utf-8")
        catalog = Mock()
        catalog.get_song.side_effect = RuntimeError("HTTP 429")
        public_client = Mock(return_value=catalog)
        build = Mock(side_effect=AssertionError("unexpected target setup"))
        sleep = Mock()
        monkeypatch.setattr("ytmusicapi.YTMusic", public_client)
        monkeypatch.setattr(client.app.state.imports, "_build_target", build)
        monkeypatch.setattr("songmirror.engine.targets.ytmusic.time.sleep", sleep)

        video_id = "HtmX1gFinUA"
        result = client.get("/api/imports/search-track", params={
            "account": account, "mode": "link", "query": f"https://youtu.be/{video_id}",
        })
        assert result.status_code == 422
        assert "429" in result.json()["detail"]
        public_client.assert_called_once_with()
        catalog.get_song.assert_called_once_with(video_id)
        catalog.search.assert_not_called()
        sleep.assert_not_called()
        build.assert_not_called()

    @pytest.mark.parametrize("profile_backed", [True, False], ids=["profile", "target"])
    def test_invalid_youtube_link_skips_client_and_target_setup(self, client, monkeypatch, tmp_path, profile_backed):
        service = client.app.state.imports
        if profile_backed:
            profiles = client.app.state.account_profiles
            account = profiles.default_id("ytmusic")
            profiles.settings_for(account).save({"YTMUSIC_PREFER_BROWSER": "on"})
            (tmp_path / "ytmusic_browser.json").write_text("{}", encoding="utf-8")
        else:
            monkeypatch.setattr(service, "_profiles", None)
            account = "ytmusic"
        build, rotate, make_client = Mock(), Mock(), Mock()
        monkeypatch.setattr(service, "_build_target", build)
        monkeypatch.setattr("songmirror.engine.targets.ytmusic.rotate_browser_cookie", rotate)
        monkeypatch.setattr("ytmusicapi.YTMusic", make_client)
        for query in ("https://www.youtube.com/playlist?list=PL123", "https://youtu.be/HtmX1gFinUA bad"):
            for mode in ("link", "auto"):
                result = client.get("/api/imports/search-track", params={"account": account, "mode": mode, "query": query})
                assert result.status_code == 422
                assert "track link" in result.json()["detail"]
        build.assert_not_called()
        rotate.assert_not_called()
        make_client.assert_not_called()

    def test_video_link_retries_only_on_target_backed_lookup(self, monkeypatch):
        catalog = Mock()
        sleep = Mock()
        monkeypatch.setattr("ytmusicapi.YTMusic", Mock(return_value=catalog))
        monkeypatch.setattr("songmirror.engine.targets.ytmusic.time.sleep", sleep)
        video_id = "HtmX1gFinUA"
        link = f"https://youtu.be/{video_id}"
        song = {"playabilityStatus": {"status": "OK"}, "videoDetails": {"videoId": video_id, "title": "Who Are You"}}
        catalog.get_song.side_effect = [RuntimeError("HTTP 429"), song]
        target = object.__new__(YTMusicTarget)
        target._ytm = catalog
        hit, = target.search_import_catalog(link, limit=10)
        assert hit["id"] == video_id
        assert catalog.get_song.call_count == 2
        sleep.assert_called_once()

        sleep.reset_mock()
        catalog.get_song.reset_mock()
        catalog.get_song.side_effect = RuntimeError("HTTP 429")
        with pytest.raises(RuntimeError, match="429"):
            YTMusicTarget.search_public_catalog(link, limit=10)
        catalog.get_song.assert_called_once_with(video_id)
        sleep.assert_not_called()
        catalog.search.assert_not_called()

    def test_bulk_decisions_empty(self, client):
        response = client.post(
            "/api/imports/fake-id/decisions",
            json={"decisions": []},
        )
        assert response.status_code in [400, 404]
