"""SyncService serializes passes and records outcomes (per named job)."""

import asyncio
import sqlite3
import time
from contextlib import closing

from songmirror.engine.config import parse_args

from songmirror.engine.runner import _archive_connection
from songmirror.services.events import EventBus
from songmirror.services.settings import SettingsStore
from songmirror.services.syncs import SyncJob, SyncStore


def _svc(tmp_path, bus, *, history=None):
    import songmirror.services.sync_service as m

    store = SyncStore(dir=tmp_path)
    job = store.upsert(SyncJob(name="J"))
    return m.SyncService(SettingsStore(dir=tmp_path), bus, store, history=history), job.id


def test_sync_uses_existing_song_archive_in_configured_data_dir(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.chdir(app_dir)
    monkeypatch.setenv("SONGMIRROR_DATA_DIR", str(data_dir))
    monkeypatch.delenv("SONG_CACHE_FILE", raising=False)
    path = data_dir / "song_cache.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE existing_data (id INTEGER)")
        db.execute("INSERT INTO existing_data VALUES (42)")

    service, job_id = _svc(data_dir, EventBus())
    opts = service._opts_for(service._syncs.get(job_id), execute=True)
    assert opts.song_cache_file == str(path)
    with closing(_archive_connection(opts.song_cache_file)) as db:
        assert db.execute("SELECT id FROM existing_data").fetchone() == (42,)
    assert not (app_dir / path.name).exists()


def test_song_archive_path_respects_explicit_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("SONGMIRROR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SONG_CACHE_FILE", "explicit.db")
    assert parse_args([]).song_cache_file == "explicit.db"
    assert parse_args(["--song-cache-file", "cli.db"]).song_cache_file == "cli.db"

    monkeypatch.delenv("SONGMIRROR_DATA_DIR")
    monkeypatch.delenv("SONG_CACHE_FILE")
    assert parse_args([]).song_cache_file == "song_cache.db"


def test_group_authorities_reach_engine_options(tmp_path):
    from songmirror.services.sync_service import SyncService

    service = SyncService(SettingsStore(dir=tmp_path), EventBus(), SyncStore(dir=tmp_path))
    job = SyncJob(
        name="Group", mode="group", source="spotify",
        authorities="spotify,apple", providers="spotify,apple,tidal",
    )

    opts = service._opts_for(job, execute=False)

    assert opts.sync_mode == "group"
    assert opts.sync_source == "spotify"
    assert opts.authorities == "spotify,apple"


def test_liked_track_routes_reach_engine_options(tmp_path):
    from songmirror.services.sync_service import SyncService

    service = SyncService(SettingsStore(dir=tmp_path), EventBus(), SyncStore(dir=tmp_path))
    job = SyncJob(
        name="Liked", source="spotify", providers="spotify,tidal",
        sync_playlists=False, liked_tracks=True,
        liked_routes={"tidal": {"kind": "native"}},
    )

    opts = service._opts_for(job, execute=False)

    assert opts.liked_tracks is True
    assert opts.sync_playlists is False
    assert opts.liked_routes == {"tidal": {"kind": "native"}}


def test_match_originals_defaults_off(tmp_path, monkeypatch):
    from songmirror.engine.config import parse_args
    from songmirror.services.sync_service import SyncService

    monkeypatch.delenv("MATCH_ORIGINALS", raising=False)

    job = SyncJob(name="Default")
    assert job.match_originals is False

    service = SyncService(SettingsStore(dir=tmp_path), EventBus(), SyncStore(dir=tmp_path))
    opts = service._opts_for(job, execute=False)
    assert opts.match_originals is False

    cli_opts = parse_args([])
    assert cli_opts.match_originals is False


def test_legacy_syncs_json_loads_with_match_originals_off(tmp_path):
    import json

    (tmp_path / "syncs.json").write_text(
        json.dumps([{"id": "legacy01", "name": "Old Sync", "mode": "oneway", "source": "ytmusic"}]),
        encoding="utf-8",
    )
    store = SyncStore(dir=tmp_path)
    loaded = store.get("legacy01")
    assert loaded is not None
    assert loaded.match_originals is False


def test_cli_flag_and_env_enable_match_originals(monkeypatch, tmp_path):
    from songmirror.engine.config import parse_args
    from songmirror.services.sync_service import SyncService

    assert parse_args(["--match-originals"]).match_originals is True

    monkeypatch.setenv("MATCH_ORIGINALS", "1")
    assert parse_args([]).match_originals is True

    monkeypatch.setenv("MATCH_ORIGINALS", "0")
    assert parse_args([]).match_originals is False

    service = SyncService(SettingsStore(dir=tmp_path), EventBus(), SyncStore(dir=tmp_path))
    opts = service._opts_for(SyncJob(name="Orig", match_originals=True), execute=False)
    assert opts.match_originals is True


def test_run_job_coalesces(monkeypatch, tmp_path):
    calls = []

    async def scenario():
        import songmirror.services.sync_service as m

        async def fake_pass(opts, should_continue=None):
            calls.append("start")
            await asyncio.sleep(0.05)
            calls.append("end")
            return {"ok": True, "per_target": []}

        monkeypatch.setattr(m, "_run_pass_async", fake_pass)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc, jid = _svc(tmp_path, bus)
        await asyncio.gather(svc.run_job(jid, False), svc.run_job(jid, False))
        assert svc.status()["last"]["ok"] is True
        assert svc.status()["running"] is False

    asyncio.run(scenario())
    assert calls == ["start", "end"]  # the overlapping duplicate trigger was coalesced


def test_song_archive_open_failure_explains_storage_access(monkeypatch, tmp_path):
    from songmirror.services import sync_service
    from songmirror.services.activity_history import ActivityHistory

    path = tmp_path / "missing" / "song_cache.db"
    monkeypatch.setenv("SONG_CACHE_FILE", str(path))
    monkeypatch.delenv("SONGMIRROR_CONTAINER", raising=False)

    async def open_archive(opts, should_continue=None):
        _archive_connection(opts.song_cache_file)

    async def scenario():
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc, jid = _svc(tmp_path, bus, history=history)
        await svc.run_job(jid, execute=True)
        last = svc.status()["last"]
        assert last["ok"] is False
        assert last["storage_error"] == "local"
        assert str(path) in last["error"]

    monkeypatch.setattr(sync_service, "_run_pass_async", open_archive)
    history = ActivityHistory(tmp_path)
    asyncio.run(scenario())
    row, = history.list()["runs"]
    assert row["status"] == "failed"
    warning, = history.get(row["id"], warnings=True)["events"]
    assert path.name in warning["message"]
    assert "retry the sync" in warning["message"]


def test_pause_marks_job_resumable(monkeypatch, tmp_path):
    # Pause only affects the running job; the interrupted pass is recorded as
    # "paused" so the card can offer Resume.
    async def scenario():
        import songmirror.services.sync_service as m

        started, release = asyncio.Event(), asyncio.Event()

        async def held_pass(opts, should_continue=None):
            started.set()
            await release.wait()
            return {"ok": True, "per_target": [], "interrupted": should_continue()}

        monkeypatch.setattr(m, "_run_pass_async", held_pass)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc, jid = _svc(tmp_path, bus)
        task = asyncio.create_task(svc.run_job(jid, True))
        await started.wait()                       # pass is now running
        assert svc.stop("other") is False          # only the running job responds
        assert svc.pause(jid) is True and svc._control == "pause"
        release.set()
        await task
        st = svc.status()
        assert st["last"]["interrupted"] == "pause"
        assert st["jobs"][0]["paused"] is True

    asyncio.run(scenario())


def test_resume_reruns_a_paused_job(monkeypatch, tmp_path):
    runs = []

    async def scenario():
        import songmirror.services.sync_service as m

        async def fake_pass(opts, should_continue=None):
            runs.append(1)
            return {"ok": True, "per_target": [], "interrupted": None}

        monkeypatch.setattr(m, "_run_pass_async", fake_pass)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc, jid = _svc(tmp_path, bus)
        assert svc.resume(jid) is False            # not paused -> no-op
        svc._interrupted[jid] = "paused"           # simulate a paused job
        assert svc.resume(jid) is True
        for _ in range(50):
            if runs:
                break
            await asyncio.sleep(0.01)
        assert runs == [1]                         # resume triggered exactly one re-run
        assert svc.status()["jobs"][0]["paused"] is False  # cleared once it re-ran

    asyncio.run(scenario())


def test_run_job_records_failure(monkeypatch, tmp_path):
    async def scenario():
        import songmirror.services.sync_service as m

        async def boom(opts, should_continue=None):
            raise RuntimeError("nope")

        monkeypatch.setattr(m, "_run_pass_async", boom)
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc, jid = _svc(tmp_path, bus)
        await svc.run_job(jid, True)
        assert svc.status()["last"]["ok"] is False
        assert svc.status()["running"] is False

    asyncio.run(scenario())


def test_history_records_only_the_pass_with_redacted_events(monkeypatch, tmp_path):
    from threading import Event

    from songmirror.engine import logs
    from songmirror.services import sync_service
    from songmirror.services.activity_history import ActivityHistory

    started, release = Event(), Event()

    def fake_pass(opts, should_continue=None):
        logs.log_add("Located the track", tag="tidal", dry=True)
        started.set()
        assert release.wait(5)
        logs.log_warn("Authorization: Bearer token-hidden-by-redaction", tag="tidal")
        return {"ok": True, "per_target": [{"failed": 1}]}

    async def scenario():
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        svc, jid = _svc(tmp_path, bus, history=ActivityHistory(tmp_path))
        task = asyncio.create_task(svc.run_job(jid, False))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            logs.log_note("Unrelated activity", tag="spotify")
            current = svc.active_history()
            assert current["job"] == "J" and current["execute"] is False
            assert [entry["kind"] for entry in current["events"]] == ["section", "add"]
        finally:
            release.set()
        await task
        assert svc.active_history() is None

    monkeypatch.setattr(sync_service, "run_pass", fake_pass)
    asyncio.run(scenario())

    history = ActivityHistory(tmp_path)
    row, = history.list()["runs"]
    assert row["status"] == "issues"
    assert row["execute"] is False
    log = history.get(row["id"])
    assert [entry["kind"] for entry in log["events"]] == ["section", "add", "warn", "summary"]
    assert log["events"][1]["data"] == {"dry": True}
    assert log["events"][2]["message"] == "Authorization: [redacted]"
    assert not log["truncated"]


def test_history_recovers_legacy_partial_runs_and_pages_warnings(tmp_path):
    import time

    from songmirror.engine.logs import Event
    from songmirror.services.activity_history import ActivityHistory, SyncLog

    now = time.time()
    history = ActivityHistory(tmp_path)
    for name, data in (("Legacy", None), ("Failure", {"ok": False})):
        log = SyncLog()
        log.append(Event(now, "section", "local", "Local downloads"))
        log.append(Event(now, "warn", "tidal", "Playlist was incomplete"))
        log.append(Event(now, "summary", "sync", f"{name}: pass finished", data))
        history.save(name, now, "failed", True, log)

    failed, legacy = history.list()["runs"]
    assert failed["status"] == "failed"
    assert legacy["status"] == "issues"
    details = history.get(legacy["id"], warnings=True)
    assert details["status"] == "issues"
    assert [event["message"] for event in details["events"]] == ["Playlist was incomplete"]


def test_history_verification_is_scoped_to_the_account_and_capture(tmp_path):
    import time

    from songmirror.engine.logs import Event
    from songmirror.services.activity_history import ActivityHistory, SyncLog
    from songmirror.soundcloud_web import BROWSER_VERIFICATION_MESSAGE

    now = time.time()
    warning = BROWSER_VERIFICATION_MESSAGE
    account = "profile_default_soundcloud"
    history = ActivityHistory(tmp_path)
    challenged = SyncLog()
    challenged.append(Event(now - 10, "warn", account, f"Create failed: {warning}"))
    challenged.append(Event(now - 9, "summary", account, "Earlier writes succeeded"))
    history.save("Challenged", now - 12, "issues", True, challenged)
    assert history.verification_needed(account, now - 15)
    assert not history.verification_needed(account, now - 5)
    assert not history.verification_needed("profile_other", None)

    clean = SyncLog()
    clean.append(Event(now, "summary", account, "Playlist completed"))
    history.save("Separate playlist", now - 1, "finished", True, clean)
    assert history.verification_needed(account, None)


def test_history_pages_runs_and_events(monkeypatch, tmp_path):
    from songmirror.engine.logs import Event
    from songmirror.services import activity_history

    monkeypatch.setattr(activity_history, "RUNS_PER_PAGE", 2)
    monkeypatch.setattr(activity_history, "EVENTS_PER_PAGE", 1)
    monkeypatch.setattr(activity_history, "MAX_EVENTS", 2)
    monkeypatch.setattr(activity_history, "MAX_MESSAGE", 8)
    history = activity_history.ActivityHistory(tmp_path)
    log = activity_history.SyncLog()
    log.append(Event(1, "note", "", "old"))
    log.append(Event(2, "note", "", "remaining too long"))
    log.append(Event(3, "note", "", "latest", {"payload": "not stored"}))
    assert [entry["message"] for entry in log.recent()] == ["latest"]
    for i in range(3):
        history.save(f"Job {i}", time.time(), "finished", True, log)

    first = history.list()
    newer, older = first["runs"]
    assert (newer["job"], older["job"]) == ("Job 2", "Job 1")
    second = history.list(before=first["older"])
    assert [row["job"] for row in second["runs"]] == ["Job 0"]
    assert second["older"] is None
    assert history.list(after=second["newer"]) == first
    saved = history.get(newer["id"])
    assert saved["truncated"]
    assert [entry["message"] for entry in saved["events"]] == ["latest"]
    previous = history.get(newer["id"], before=saved["older"])
    assert [entry["message"] for entry in previous["events"]] == ["remainin"]
    assert history.get(newer["id"], after=previous["newer"]) == saved
    saved = history.get(newer["id"], download=True)
    assert [entry["message"] for entry in saved["events"]] == ["remainin", "latest"]
    assert "data" not in saved["events"][-1]


def test_expiration_prunes_runs_events_and_audit(monkeypatch, tmp_path):
    from contextlib import closing
    from types import SimpleNamespace

    from songmirror.engine.logs import Event
    from songmirror.services import activity_history

    day = 86400
    now = 30 * day
    clock = SimpleNamespace(time=lambda: now - 8 * day)
    monkeypatch.setattr(activity_history, "time", clock)
    days = ""
    history = activity_history.ActivityHistory(tmp_path, retention=lambda: days)
    log = activity_history.SyncLog()
    log.append(Event(clock.time(), "note", "", "An archived event"))
    history.save("Old run", clock.time(), "finished", True, log)
    history.record_action("account", "added")
    clock.time = lambda: now
    assert history.list()["runs"] == []
    assert history.audit_page()["entries"] == []
    days = "14"
    old, = history.list()["runs"]
    assert len(history.audit_page()["entries"]) == 1
    days = "7"
    history.prune()
    days = "14"
    assert history.get(old["id"]) is None
    assert history.audit_page()["entries"] == []
    with closing(history._connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM sync_run_events").fetchone()[0] == 0
    history.save("New run", now, "finished", True, log)
    assert history.list()["runs"][0]["id"] > old["id"]


def test_match_originals_is_rejected_where_it_cannot_apply():
    import pytest

    from songmirror.services.syncs import validate_sync_job

    with pytest.raises(ValueError, match="original"):
        validate_sync_job(SyncJob(name="Albums", providers="spotify,tidal", source="spotify",
                                  saved_albums=True, sync_playlists=False, max_removals=0,
                                  match_originals=True))
    with pytest.raises(ValueError, match="original"):
        validate_sync_job(SyncJob(name="Peers", mode="nway", providers="spotify,tidal",
                                  source="spotify", match_originals=True))
    for mode in ("oneway", "group"):
        job = SyncJob(name="Ok", mode=mode, providers="spotify,tidal", source="spotify",
                      authorities="spotify,tidal" if mode == "group" else "", match_originals=True)
        assert validate_sync_job(job).match_originals is True
