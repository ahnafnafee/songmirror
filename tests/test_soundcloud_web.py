"""SoundCloud's browser backend and per-profile session selection."""

from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from songmirror import soundcloud, soundcloud_web
from songmirror.engine.config import parse_args
from songmirror.engine.targets import build_one
from songmirror.engine.targets.base import TargetAuthError, TargetCapabilityError, TargetTransientError
from songmirror.engine.targets.soundcloud import SoundCloudWebTarget
from songmirror.services.account_profiles import AccountProfileStore
from songmirror.services.settings import SettingsStore
from songmirror.soundcloud_renewal import parse_page_request
from songmirror.soundcloud_web import WEB_API, WEB_SESSION_FILENAME, SoundCloudWeb, parse_browser_request
from songmirror.web import create_app


BOOKMARK = "browser-client-id"


def pasted(token):
    return (
        f"curl '{WEB_API}/me/library/all?client_id={BOOKMARK}&limit=10' "
        f"-H 'authorization: OAuth {token}' -H 'cookie: unused=value' --compressed"
    )


def pasted_page(token):
    return f"curl 'https://soundcloud.com/you/sets' -b 'oauth_token={token}; sc_session=fixture'"


def track(identifier):
    return {"id": identifier, "title": f"Track {identifier}", "duration": 180_000,
            "publisher_metadata": {"artist": "Artist", "isrc": "USABC2600001"}}


def test_browser_request_keeps_only_the_session_and_client_id():
    assert parse_browser_request(pasted("token")) == {
        "authorization": "OAuth token", "client_id": BOOKMARK,
    }
    with pytest.raises(ValueError, match="SoundCloud"):
        parse_browser_request(pasted("token").replace(WEB_API, "https://example.org"))
    with pytest.raises(ValueError, match="client_id"):
        parse_browser_request(pasted("token").replace("&limit=10", "&client_id=second-key"))
    with pytest.raises(ValueError, match="authorization header"):
        parse_browser_request(pasted("token").replace("OAuth", "Bearer"))


def test_renewal_page_request_requires_soundcloud_and_stores_scoped_cookies():
    raw = "curl 'https://soundcloud.com/you/sets' -b 'oauth_token=old; sc_session=session; _ga=analytics; datadome=check'"
    cookies = parse_page_request(raw)
    assert [cookie["name"] for cookie in cookies] == ["oauth_token", "sc_session"]
    assert all(cookie["url"] == "https://soundcloud.com/" and cookie["secure"] for cookie in cookies)
    with pytest.raises(ValueError, match="document request"):
        parse_page_request(raw.replace("soundcloud.com", "other.test"))


def test_browser_refresh_retries_once_and_persists_rotated_token_for_other_readers(tmp_path, monkeypatch):
    session_file = tmp_path / WEB_SESSION_FILENAME
    session = {**parse_browser_request(pasted("old")), "user_id": "912", "renewal_cookies": [{"name": "fixture"}]}
    soundcloud.write_private(session_file, session)
    calls, renewals = [], []

    def renew(cookies, rejected, client_id):
        renewals.append((cookies, rejected, client_id))
        return "OAuth renewed", "renewed-client", [{"name": "updated-fixture"}]

    def send(method, url, *, authorization, body):
        path = urlsplit(url).path
        calls.append((method, path, authorization, parse_qs(urlsplit(url).query)["client_id"]))
        if authorization == "OAuth old":
            raise soundcloud.SoundCloudAuthError("expired")
        return {"id": 912, "username": "listener"} if path == "/me" else {"collection": []}

    monkeypatch.setattr(soundcloud_web, "_request", send)
    monkeypatch.setattr(soundcloud_web, "renew_on_site", renew)
    current = SoundCloudWeb(session_file=session_file)
    stale = SoundCloudWeb(session_file=session_file)
    assert list(current.collection("/me/library/all")) == []
    assert list(stale.collection("/me/library/all")) == []
    assert len(renewals) == 1
    assert [call[:3] for call in calls] == [
        ("GET", "/me/library/all", "OAuth old"), ("GET", "/me", "OAuth renewed"),
        ("GET", "/me/library/all", "OAuth renewed"), ("GET", "/me/library/all", "OAuth old"),
        ("GET", "/me/library/all", "OAuth renewed"),
    ]
    assert soundcloud.read_private(session_file)["renewal_cookies"] == [{"name": "updated-fixture"}]
    assert soundcloud.read_private(session_file)["client_id"] == "renewed-client"


def test_browser_renewal_rejects_a_different_user_without_saving(tmp_path, monkeypatch):
    session_file = tmp_path / WEB_SESSION_FILENAME
    initial = {**parse_browser_request(pasted("old")), "user_id": "912", "renewal_cookies": [{"name": "fixture"}]}
    soundcloud.write_private(session_file, initial)

    def send(_method, _url, *, authorization, body):
        if authorization == "OAuth old":
            raise soundcloud.SoundCloudAuthError("expired")
        return {"id": 555, "username": "another listener"}

    monkeypatch.setattr(soundcloud_web, "_request", send)
    monkeypatch.setattr(soundcloud_web, "renew_on_site",
                        lambda *_args: ("OAuth new", BOOKMARK, [{"name": "rotated"}]))
    with pytest.raises(soundcloud.SoundCloudAuthError, match="different account"):
        SoundCloudWeb(session_file=session_file).profile()
    assert soundcloud.read_private(session_file) == initial


@pytest.mark.parametrize("fail_first", [False, True])
def test_older_web_token_renews_before_use_and_can_retry_after_401(tmp_path, monkeypatch, fail_first):
    session_file = tmp_path / WEB_SESSION_FILENAME
    soundcloud.write_private(session_file, {
        **parse_browser_request(pasted("old")), "user_id": "912", "renewal_cookies": [{"name": "cookie"}],
        "captured_at": soundcloud_web.time.time() - 51 * 60,
    })
    events = []

    def renew(*_):
        events.append("renew")
        if fail_first and events == ["renew"]:
            raise soundcloud.SoundCloudTransient("temporary browser failure")
        return "OAuth new", BOOKMARK, [{"name": "cookie"}]

    def send(_method, _url, *, authorization, body):
        events.append(authorization)
        if authorization == "OAuth old":
            raise soundcloud.SoundCloudAuthError("expired")
        return {"id": 912, "username": "listener"}

    monkeypatch.setattr(soundcloud_web, "renew_on_site", renew)
    monkeypatch.setattr(soundcloud_web, "_request", send)
    assert SoundCloudWeb(session_file=session_file).profile()["id"] == 912
    prefix = ["renew", "OAuth old"] if fail_first else []
    assert events == [*prefix, "renew", "OAuth new", "OAuth new"]
    assert soundcloud.read_private(session_file)["authorization"] == "OAuth new"


def test_browser_verification_does_not_start_automatic_renewal(tmp_path, monkeypatch):
    session_file = tmp_path / WEB_SESSION_FILENAME
    soundcloud.write_private(session_file, {
        **parse_browser_request(pasted("old")), "user_id": "912", "renewal_cookies": [{"name": "fixture"}],
    })

    def challenge(*_args, **_kwargs):
        raise soundcloud_web.BrowserVerificationRequired("manual browser verification")

    def unexpected(*_args):
        pytest.fail("browser verification must be completed by the listener")

    monkeypatch.setattr(soundcloud_web, "_request", challenge)
    monkeypatch.setattr(soundcloud_web, "renew_on_site", unexpected)
    with pytest.raises(soundcloud_web.BrowserVerificationRequired, match="manual browser verification"):
        SoundCloudWeb(session_file=session_file).profile()


def test_browser_session_is_isolated_and_switches_back_to_existing_oauth(
    tmp_path, monkeypatch,
):
    for key in ("SOUNDCLOUD_CLIENT_ID", "SOUNDCLOUD_CLIENT_SECRET", "SOUNDCLOUD_TOKEN_FILE",
                "SOUNDCLOUD_WEB_SESSION_FILE", "SOUNDCLOUD_PREFER_BROWSER"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("songmirror.web.load_dotenv", lambda: False)
    settings = SettingsStore(tmp_path)
    profiles = AccountProfileStore(settings, providers=["soundcloud"])
    second = profiles.create("soundcloud", "Browser listener")

    def request(method, url, *, authorization, body):
        assert method == "GET" and urlsplit(url).path == "/me"
        if authorization == "OAuth expired":
            raise soundcloud.SoundCloudAuthError("SoundCloud authorization has expired")
        user_id = 1 if authorization == "OAuth correct" else 2
        return {"id": user_id, "username": "listener"}

    monkeypatch.setattr(soundcloud_web, "_request", request)
    with TestClient(create_app(settings=settings, account_profiles=profiles)) as client:
        route = f"/api/accounts/{second.id}/soundcloud/browser"
        assert client.post(route, json={"headers": pasted("correct")}).json()["state"] == "error"
        assert client.post(route, json={"headers": pasted("expired"), "page_request": pasted_page("expired")}).json()["state"] == "error"
        res = client.post(route, json={"headers": pasted("correct"), "page_request": pasted_page("correct")}).json()
        assert res["state"] == "connected"
        assert res["capabilities"]["library_write"]
        rows = {account["id"]: account for account in client.get("/api/accounts").json()}
        assert rows[second.id]["browser_mode"] is True
        assert rows[second.id]["browser_renewable"] is True
        assert rows[second.id]["browser_session_updated_at"] > 0
        assert rows["profile_default_soundcloud"]["state"] == "unconfigured"
        assert "correct" not in str(rows)

        options = parse_args([])
        options.account_profiles = profiles
        assert isinstance(build_one(second.id, options)._target, SoundCloudWebTarget)
        assert build_one("soundcloud", options) is None
        session_file = profiles.profile_dir(second.id) / WEB_SESSION_FILENAME
        assert soundcloud.read_private(session_file)["user_id"] == "1"
        assert client.post(route, json={"headers": pasted("another"), "page_request": pasted_page("another")}).json()["state"] == "error"
        assert soundcloud.read_private(session_file)["authorization"] == "OAuth correct"

        oauth_file = profiles.profile_dir(second.id) / soundcloud.TOKEN_FILENAME
        soundcloud.write_private(oauth_file, {"refresh_token": "existing-oauth"})
        assert client.delete(route).json()["state"] == "unconfigured"
        assert not session_file.exists()
        assert soundcloud.read_private(oauth_file)["refresh_token"] == "existing-oauth"


def test_web_library_reads_and_membership_writes(monkeypatch):
    playlist_path = WEB_API + "/playlists/15"
    writes = []
    members = [1, 2, 1]
    incomplete = False

    def request(method, url, *, authorization, body):
        assert authorization == "OAuth token"
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        params = {name: values[0] for name, values in query.items()}
        assert params["client_id"] == BOOKMARK
        url = parsed._replace(query="").geturl()
        if method == "GET" and url == WEB_API + "/me/library/all":
            if params.get("offset"):
                return {"collection": [{"type": "playlist-like", "playlist": {
                    "id": 16, "title": "Liked",
                }}]}
            return {"collection": [{"type": "playlist", "playlist": {
                "id": 15, "title": "Owned",
            }}], "next_href": WEB_API + "/me/library/all?offset=50&client_id=returned-id"}
        if method == "GET" and url == playlist_path:
            assert params["representation"] == "full"
            return {"track_count": len(members),
                    "tracks": [{"id": n} for n in (members[:-1] if incomplete else members)]}
        if method == "GET" and url == WEB_API + "/tracks":
            return [track(int(n)) for n in reversed(params["ids"].split(","))]
        if method == "GET" and url == WEB_API + "/search/tracks":
            return {"collection": [track(3)]}
        if method == "POST" and url == WEB_API + "/playlists":
            playlist = body["playlist"]
            assert playlist == {"title": "New", "description": "Notes", "sharing": "private", "tracks": []}
            return {**playlist, "id": 17}
        assert method == "PUT" and url == playlist_path
        replacement = body["playlist"]["tracks"]
        assert all(isinstance(n, int) for n in replacement)
        writes.append(replacement)
        members[:] = replacement
        return {"track_count": len(members)}

    monkeypatch.setattr(soundcloud_web, "_request", request)
    target = SoundCloudWebTarget(SoundCloudWeb(parse_browser_request(pasted("token"))))
    owned, liked = target.browse_playlists()
    assert list(target.list_playlists()) == ["owned"]
    assert not target.is_editable(liked)
    hydrated = target.playlist_tracks(owned)
    assert [row["id"] for row in hydrated] == ["soundcloud:tracks:1", "soundcloud:tracks:2", "soundcloud:tracks:1"]
    assert hydrated[0]["artist"] == "Artist" and hydrated[0]["isrc"] == "USABC2600001"
    assert target.search_candidates("Artist Track 3")[0]["name"] == "Track 3"
    assert target.playlist_id(target.create({"name": "New", "description": "Notes"})) == "soundcloud:playlists:17"
    target.add(owned, ["soundcloud:tracks:3"])
    target.remove(owned, {"id": "soundcloud:tracks:1"})
    assert writes == [[1, 2, 1, 3], [2, 1, 3]]
    with pytest.raises(TargetCapabilityError):
        target.add(liked, ["soundcloud:tracks:3"])
    incomplete = True
    with pytest.raises(TargetTransientError, match="incomplete"):
        target.add(owned, ["soundcloud:tracks:4"])
    assert len(writes) == 2


def test_browser_transport_respects_retry_after_and_pagination_origin(monkeypatch):
    calls = []

    def request(request, *, timeout):
        assert request.headers["Authorization"] == "OAuth token"
        calls.append(request.full_url)
        raise HTTPError(request.full_url, 429, "Too Many Requests", {"Retry-After": "13"}, BytesIO())

    monkeypatch.setattr(soundcloud_web._WEB_OPENER, "open", request)
    web = SoundCloudWeb(parse_browser_request(pasted("token")))
    target = SoundCloudWebTarget(web)
    with pytest.raises(TargetTransientError) as error:
        target.browse_playlists()
    assert error.value.retry_after == 13
    with pytest.raises(soundcloud.SoundCloudTransient, match="page URL"):
        web.request("GET", "https://example.org/me/library/all")
    assert [urlsplit(url).path for url in calls] == ["/me/library/all"]


@pytest.mark.parametrize(("body", "error", "message"), [
    (b'{"url":"https://geo.captcha-delivery.com/captcha/?challenge=example"}',
     TargetAuthError, "SoundCloud requested browser verification"),
    (b'{"url":"https://example.org/captcha/"}', soundcloud.SoundCloudError, "HTTP 403"),
    (b'{"url":7}', soundcloud.SoundCloudError, "HTTP 403"),
    (b'', soundcloud.SoundCloudError, "HTTP 403"),
])
def test_browser_write_classifies_verification_without_following_it(monkeypatch, body, error, message):
    calls = []

    def request(request, *, timeout):
        calls.append((request.get_method(), urlsplit(request.full_url).hostname))
        raise HTTPError(request.full_url, 403, "Forbidden", {}, BytesIO(body))

    monkeypatch.setattr(soundcloud_web._WEB_OPENER, "open", request)
    target = SoundCloudWebTarget(SoundCloudWeb(parse_browser_request(pasted("token"))))
    with pytest.raises(error, match=message) as caught:
        target.create({"name": "Private test"})
    assert "captcha-delivery" not in str(caught.value)
    assert "challenge=example" not in str(caught.value)
    assert calls == [("POST", "api-v2.soundcloud.com")]
