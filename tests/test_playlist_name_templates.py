from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from songmirror.engine import archive, runner
from songmirror.engine.config import parse_args
from songmirror.engine.targets.base import MirrorTarget
from songmirror.engine.targets.spotify_target import SpotifyTarget
from songmirror.services.playlists import PlaylistLink
from songmirror.services.settings import SettingsStore
from songmirror.web import create_app


class Destination(MirrorTarget):
    name = "Qobuz"
    source = tag = "qobuz"
    cache_file = None

    def __init__(self):
        self.playlists = {}
        self.created = []

    def list_playlists(self):
        return dict(self.playlists)

    def create(self, playlist):
        self.created.append(dict(playlist))
        result = {"name": playlist["name"], "id": f"new-{len(self.created)}"}
        self.playlists[result["name"].casefold()] = result
        return result


@pytest.fixture
def mirror(tmp_path, monkeypatch):
    source = SpotifyTarget.__new__(SpotifyTarget)
    source.cache_file = None
    destination = Destination()
    destination.cache_file = str(tmp_path / "resolve.json")
    mirrored = []

    def mirror_pair(target, tracks, playlist, dest, *args, **kwargs):
        mirrored.append((playlist["id"], dest["id"]))
        return {"clean": True, "target_count": 0}

    monkeypatch.setattr(runner, "mirror_pair", mirror_pair)
    songs = archive.connect(str(tmp_path / "songs.db"))

    def run(playlists, *, template="{author} - {name}", execute=True, links=None):
        opts = SimpleNamespace(execute=execute, playlist_name_template=template,
                               max_adds=200, max_removals=0, apply_large_removals=False)
        return runner.run_target(destination, playlists, lambda _: [], songs, opts, links=links, source=source)

    yield run, destination, mirrored
    songs.close()


def test_name_template_creates_and_reuses_destination(mirror):
    run, destination, mirrored = mirror
    original = {"name": "My {author} Mix", "id": "source-1", "description": "Keep it",
                "owner": {"id": "username", "display_name": "Display Name"}, "snapshot_id": "first"}
    destination.playlists[original["name"].casefold()] = {"id": "legacy", "name": original["name"]}

    assert run([original], execute=False)["created"] == 0
    assert destination.created == []
    assert run([original])["created"] == 1
    assert destination.created[0]["name"] == "username - My {author} Mix"
    assert destination.created[0]["description"] == "Keep it"
    assert original["name"] == "My {author} Mix"
    assert run([original])["skipped"] == 1
    assert run([{**original, "snapshot_id": "second"}])["created"] == 0
    assert mirrored == [("source-1", "new-1"), ("source-1", "new-1")]


def test_missing_author_falls_back_and_pairing_takes_priority(mirror):
    run, destination, mirrored = mirror
    destination.playlists["other name"] = {"id": "paired", "name": "Other name"}
    link = PlaylistLink(id="pair", name="Other name", members={"spotify": "s1", "qobuz": "paired"},
                        enabled=True, direction="oneway", source="spotify")
    playlists = [{"id": "s1", "name": "With owner", "owner": {"id": "alice"}}, {"id": "s2", "name": "No owner"}]

    assert run(playlists, links=[link])["created"] == 1
    assert destination.created[0]["name"] == "No owner"
    assert mirrored == [("s1", "paired"), ("s2", "new-1")]


def test_name_template_rejects_collisions_before_writing(mirror):
    run, destination, mirrored = mirror
    playlists = [{"id": "s1", "name": "One"}, {"id": "s2", "name": "Two"}]

    assert run(playlists, template="Same Name")["failed"] == 2
    assert destination.created == []
    assert mirrored == []


def test_name_template_round_trips_and_can_be_cleared(tmp_path):
    path = "/api/syncs"
    with TestClient(create_app(settings=SettingsStore(dir=tmp_path))) as client:
        created = client.post(path, json={"playlist_name_template": " {author} - {name} "})
        assert created.status_code == 200
        assert created.json()["playlist_name_template"] == "{author} - {name}"

    with TestClient(create_app(settings=SettingsStore(dir=tmp_path))) as client:
        job = client.get(path).json()[0]
        assert job["playlist_name_template"] == "{author} - {name}"
        job_path = f"{path}/{job['id']}"
        assert client.put(job_path, json={"playlist_name_template": "{name!r}"}).status_code == 422
        assert client.put(job_path, json={"mode": "nway"}).status_code == 422
        assert client.put(job_path, json={"playlist_name_template": ""}).json()["playlist_name_template"] == ""


def test_cli_name_template_is_opt_in():
    assert parse_args([]).playlist_name_template == ""
    assert parse_args(["--sync-mode", "oneway", "--playlist-name-template", "Copy of {name}"]).playlist_name_template == "Copy of {name}"
    with pytest.raises(SystemExit):
        parse_args(["--playlist-name-template", "{unknown}"])
