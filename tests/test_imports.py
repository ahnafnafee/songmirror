"""Create Playlist phases 4/5: playlist writes and URL import."""

from __future__ import annotations

import asyncio
from threading import Event
from types import SimpleNamespace

import pytest

from songmirror.engine import archive
from songmirror.engine.targets.base import MirrorTarget
from datetime import datetime, timedelta, timezone

from songmirror.services.import_matching import MatchCandidate, MatchResult
from songmirror.services.import_models import (
    BulkDecisionRequest,
    CreateTextImportRequest,
    CreateUrlImportRequest,
    ImportStatus,
    TrackDecision,
    TrackDecisionItem,
    UpdateTrackDecisionRequest,
)
from songmirror.services.imports import ImportService, ImportServiceError
from songmirror.services.playlist_links import PlaylistLinkError, parse_playlist_link
from songmirror.services.settings import SettingsStore


class FakeProfiles:
    def __init__(self, mapping=None):
        self._mapping = dict(mapping or {"spotify": "spotify", "tidal": "tidal"})

    def resolve(self, identity):
        provider = self._mapping.get(str(identity))
        if provider is None:
            return None
        return SimpleNamespace(id=str(identity), provider=provider)

    def provider_of(self, identity):
        profile = self.resolve(identity)
        if profile is None:
            raise KeyError(identity)
        return profile.provider

    def archive_aliases(self):
        return None


class FakeDest(MirrorTarget):
    name = "Fake Dest"
    tag = "fake"
    source = "spotify"
    provider = "spotify"

    def __init__(
        self,
        *,
        existing=None,
        create_fail=False,
        add_fail_ids=None,
        partial_add_ids=None,
    ):
        self.cache_file = None
        self._playlists = {}
        self._tracks = {str(key): list(value) for key, value in (existing or {}).items()}
        self.created = []
        self.requested = []
        self.added = []
        self.create_fail = create_fail
        self.add_fail_ids = set(add_fail_ids or [])
        self.partial_add_ids = (
            {str(item) for item in partial_add_ids}
            if partial_add_ids is not None
            else None
        )
        self._seq = 0

    def list_playlists(self):
        return {pl["name"].casefold(): pl for pl in self._playlists.values()}

    def browse_playlists(self):
        return list(self._playlists.values())

    def find_playlist(self, playlist_id):
        return self._playlists.get(str(playlist_id))

    def fetch_playlist(self, playlist_id):
        return self.find_playlist(playlist_id)

    def create(self, sp_playlist):
        self.requested.append(dict(sp_playlist))
        if self.create_fail:
            raise RuntimeError("create failed")
        self._seq += 1
        playlist_id = f"pl-{self._seq}"
        playlist = {
            "id": playlist_id,
            "name": sp_playlist.get("name", ""),
            "description": sp_playlist.get("description", ""),
        }
        self._playlists[playlist_id] = playlist
        self._tracks.setdefault(playlist_id, [])
        self.created.append(playlist)
        return playlist

    def playlist_tracks(self, playlist):
        return list(self._tracks.get(str(self.playlist_id(playlist)), []))

    def track_id(self, track):
        return track.get("id")

    def add(self, playlist, target_ids):
        playlist_id = str(self.playlist_id(playlist))
        bucket = self._tracks.setdefault(playlist_id, [])
        accepted = []
        for target_id in target_ids:
            target_id = str(target_id)
            if target_id in self.add_fail_ids:
                raise RuntimeError(f"add failed: {target_id}")
            if self.partial_add_ids is not None and target_id not in self.partial_add_ids:
                continue
            bucket.append({"id": target_id, "name": target_id, "artist": "Artist"})
            self.added.append((playlist_id, target_id))
            accepted.append(target_id)
        if self.partial_add_ids is not None:
            return accepted
        return None

    def resolve(self, sp_track, cache):
        return None, None

    def search_candidates(self, query, *, limit=5):
        return []


class FakeSource(MirrorTarget):
    name = "Fake Source"
    tag = "fake-src"
    source = "spotify"
    provider = "spotify"

    def __init__(self, playlists=None):
        self.cache_file = None
        self._playlists = dict(playlists or {})

    def list_playlists(self):
        return {pl["name"].casefold(): pl for pl in self._playlists.values()}

    def browse_playlists(self):
        return list(self._playlists.values())

    def find_playlist(self, playlist_id):
        return self._playlists.get(str(playlist_id))

    def fetch_playlist(self, playlist_id):
        return self.find_playlist(playlist_id)

    def playlist_tracks(self, playlist):
        return list(playlist.get("tracks") or [])

    def track_id(self, track):
        return track.get("id")

    def create(self, sp_playlist):
        raise NotImplementedError

    def add(self, playlist, target_ids):
        raise NotImplementedError

    def resolve(self, sp_track, cache):
        return None, None


def _service(tmp_path, *, targets=None, profiles=None):
    settings = SettingsStore(dir=tmp_path)
    settings.apply_to_env()
    service = ImportService(
        archive_module=archive,
        settings=settings,
        profiles=profiles or FakeProfiles(),
    )
    built = dict(targets or {})

    def fake_build(account_id, opts, sp=None):
        return built.get(str(account_id))

    service._build_target = fake_build  # type: ignore[method-assign]
    return service


def _seed_ready_job(service, *, playlist_id=None, tracks=None, mode="create", public=False):
    request = CreateTextImportRequest(
        text="AURORA - Runaway\nThe Vaccines - Post Break-Up Sex",
        destination_account="spotify",
        destination_mode=mode,
        destination_playlist_id=playlist_id,
        name="Night Drive",
        description="imported",
        public=public,
    )
    job = asyncio.run(service.create_text_import(request))

    def write(conn):
        rows = service.archive.get_import_tracks(conn, job.id, offset=0, limit=1000)
        seeded = tracks or [
            {"resolved_target_id": "t1", "decision": TrackDecision.auto.value},
            {"resolved_target_id": "t2", "decision": TrackDecision.approved.value},
        ]
        for row, patch in zip(rows, seeded):
            service.archive.update_import_track(conn, job.id, row["position"], patch)
        return service.archive.get_import_job(conn, job.id)

    return service._job_from_row(service._with_conn(write))


async def _run_and_wait(service, starter):
    started = await starter
    task = service._tasks.get(started.id)
    if task is not None:
        await task
    return started


def test_create_playlist_writes_tracks_and_marks_done(tmp_path):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service)

    started = asyncio.run(_run_and_wait(service, service.create_playlist(job.id)))
    assert started.status == ImportStatus.creating

    done = asyncio.run(service.get_job(job.id))
    assert done.job.status == ImportStatus.done
    assert done.job.destination_playlist_id == "pl-1"
    assert [track.write_status for track in done.tracks] == ["added", "added"]
    assert done.job.tracks_added == 2
    assert done.job.tracks_skipped == 0
    assert done.job.tracks_failed == 0
    assert dest.created[0]["name"] == "Night Drive"
    assert dest.added == [("pl-1", "t1"), ("pl-1", "t2")]


@pytest.mark.parametrize("public", [True, False])
def test_create_playlist_requests_the_chosen_visibility(tmp_path, public):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service, public=public)
    assert job.destination_public is public

    asyncio.run(_run_and_wait(service, service.create_playlist(job.id)))

    assert dest.requested == [
        {"name": "Night Drive", "description": "imported", "_create_public": public},
    ]
    assert asyncio.run(service.get_job(job.id)).job.destination_public is public


def test_appending_never_records_a_visibility_request(tmp_path):
    dest = FakeDest()
    existing = dest.create({"name": "Existing"})
    service = _service(tmp_path, targets={"spotify": dest})

    job = _seed_ready_job(service, mode="append", playlist_id=existing["id"], public=True)

    assert job.destination_public is False


def test_create_playlist_marks_partial_provider_rejects(tmp_path):
    dest = FakeDest(partial_add_ids={"t1"})
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service)

    asyncio.run(_run_and_wait(service, service.create_playlist(job.id)))

    done = asyncio.run(service.get_job(job.id))
    assert done.job.status == ImportStatus.done
    assert [track.write_status for track in done.tracks] == ["added", "failed"]
    assert done.job.tracks_added == 1
    assert done.job.tracks_skipped == 0
    assert done.job.tracks_failed == 1
    assert done.tracks[1].write_error == "Rejected by provider"
    assert dest.added == [("pl-1", "t1")]


def test_text_parser_keeps_hash_prefixed_titles():
    from songmirror.services.import_parsers.text import parse_text

    result = parse_text("#1 Crush - Garbage\n#41\nArtist - Title")
    assert [(track.artist, track.title) for track in result.tracks] == [
        ("#1 Crush", "Garbage"),
        (None, "#41"),
        ("Artist", "Title"),
    ]


def test_create_playlist_reuses_existing_playlist_and_marks_already_present(tmp_path):
    dest = FakeDest(existing={"keep-me": [{"id": "t1", "name": "Runaway", "artist": "AURORA"}]})
    dest._playlists["keep-me"] = {
        "id": "keep-me",
        "name": "Existing",
        "description": "",
    }
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service, playlist_id="keep-me", mode="append")

    asyncio.run(_run_and_wait(service, service.create_playlist(job.id)))

    done = asyncio.run(service.get_job(job.id))
    assert done.job.status == ImportStatus.done
    assert done.job.destination_playlist_id == "keep-me"
    assert done.tracks[0].write_status == "already_present"
    assert done.tracks[1].write_status == "added"
    assert done.job.tracks_added == 1
    assert done.job.tracks_skipped == 1
    assert done.job.tracks_failed == 0
    assert dest.created == []
    assert dest.added == [("keep-me", "t2")]


def test_create_playlist_dedupes_batch_internal_duplicate_target_ids(tmp_path):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(
        service,
        tracks=[
            {"resolved_target_id": "t1", "decision": TrackDecision.auto.value},
            {"resolved_target_id": "t1", "decision": TrackDecision.approved.value},
        ],
    )

    asyncio.run(_run_and_wait(service, service.create_playlist(job.id)))

    done = asyncio.run(service.get_job(job.id))
    assert done.job.status == ImportStatus.done
    assert [track.write_status for track in done.tracks] == ["added", "already_present"]
    assert done.job.tracks_added == 1
    assert done.job.tracks_skipped == 1
    assert done.job.tracks_failed == 0
    assert dest.added == [("pl-1", "t1")]


def test_create_playlist_keeps_batch_duplicates_retryable_on_failed_write(tmp_path):
    dest = FakeDest(add_fail_ids={"t1"})
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(
        service,
        tracks=[
            {"resolved_target_id": "t1", "decision": TrackDecision.auto.value},
            {"resolved_target_id": "t1", "decision": TrackDecision.approved.value},
        ],
    )

    # The create worker stores the failure on the job; both duplicate positions
    # stay failed/retryable instead of one being marked already_present.
    asyncio.run(_run_and_wait(service, service.create_playlist(job.id)))

    done = asyncio.run(service.get_job(job.id))
    assert done.job.status == ImportStatus.failed
    assert [track.write_status for track in done.tracks] == ["failed", "failed"]
    assert dest.added == []


def test_search_track_normalizes_catalog_results(tmp_path):
    dest = FakeDest()

    def search_candidates(query, *, limit=5):
        assert "Runaway" in query
        return [
            {
                "id": "t1",
                "name": "Runaway",
                "artists": [{"name": "AURORA"}, {"name": "Guest"}],
                "album": "All My Demons",
                "image": "https://img/t1",
                "external_url": "https://open.example/t1",
            },
            {
                "id": "t1",
                "name": "Runaway (duplicate)",
                "artist": "Should be skipped",
            },
            {
                "target_id": "t2",
                "title": "Runaway (Live)",
                "artist": "AURORA",
            },
        ][:limit]

    dest.search_candidates = search_candidates  # type: ignore[method-assign]
    service = _service(tmp_path, targets={"spotify": dest})

    results = asyncio.run(service.search_track("spotify", "AURORA Runaway", limit=10))
    assert results == [
        {
            "id": "t1",
            "name": "Runaway",
            "artist": "AURORA, Guest",
            "album": "All My Demons",
            "duration_ms": None,
            "image": "https://img/t1",
            "external_url": "https://open.example/t1",
        },
        {
            "id": "t2",
            "name": "Runaway (Live)",
            "artist": "AURORA",
            "album": None,
            "duration_ms": None,
            "image": None,
            "external_url": None,
        },
    ]

    with pytest.raises(ImportServiceError, match="query is required"):
        asyncio.run(service.search_track("spotify", "   "))


def test_recover_orphaned_jobs_marks_in_progress_as_failed(tmp_path):
    service = _service(tmp_path)
    job = _seed_ready_job(service)

    def prepare(conn):
        service.archive.update_import_job(
            conn,
            job.id,
            {
                "status": ImportStatus.matching.value,
                "finished_at": None,
                "error": None,
            },
        )

    service._with_conn(prepare)
    recovered = asyncio.run(service.recover_orphaned_jobs())
    assert recovered == 1

    saved = asyncio.run(service.get_job(job.id))
    assert saved.job.status == ImportStatus.failed
    assert "Process restarted" in (saved.job.error or "")
    assert saved.job.finished_at is not None


def test_cleanup_old_jobs_deletes_terminal_history(tmp_path):
    service = _service(tmp_path)
    old_job = _seed_ready_job(service)
    fresh_job = _seed_ready_job(service)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat(timespec="seconds")
    recent = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def prepare(conn):
        service.archive.update_import_job(
            conn,
            old_job.id,
            {
                "status": ImportStatus.done.value,
                "finished_at": cutoff,
            },
        )
        service.archive.update_import_job(
            conn,
            fresh_job.id,
            {
                "status": ImportStatus.done.value,
                "finished_at": recent,
            },
        )

    service._with_conn(prepare)
    deleted = asyncio.run(service.cleanup_old_jobs(days=30))
    assert deleted == 1

    jobs = asyncio.run(service.list_jobs())
    assert [item.id for item in jobs.jobs] == [fresh_job.id]


def test_bulk_update_track_decisions(tmp_path):
    service = _service(tmp_path)
    job = _seed_ready_job(service)

    result = asyncio.run(
        service.bulk_update_track_decisions(
            job.id,
            BulkDecisionRequest(
                decisions=[
                    TrackDecisionItem(
                        position=0,
                        decision=TrackDecision.approved,
                        resolved_target_id="6pHtgTMzsmP6ccN2ocv7XN",
                    ),
                    TrackDecisionItem(
                        position=1,
                        decision=TrackDecision.skipped,
                    ),
                ]
            ),
        )
    )
    assert result == {"updated": 2}

    saved = asyncio.run(service.get_job(job.id))
    assert saved.tracks[0].decision == TrackDecision.approved
    assert saved.tracks[0].resolved_target_id == "6pHtgTMzsmP6ccN2ocv7XN"
    assert saved.tracks[1].decision == TrackDecision.skipped
    assert saved.tracks[1].resolved_target_id is None


def test_resume_ready_job_is_noop(tmp_path):
    service = _service(tmp_path)
    job = _seed_ready_job(service)
    resumed = asyncio.run(service.resume(job.id))
    assert resumed.status == ImportStatus.ready
    assert resumed.id == job.id


def test_manual_import_decision_parses_before_saving_and_preserves_on_error(tmp_path):
    service = _service(tmp_path)
    job = _seed_ready_job(service)
    request = UpdateTrackDecisionRequest(decision=TrackDecision.selected,
        resolved_target_id="https://open.spotify.com/track/6pHtgTMzsmP6ccN2ocv7XN")
    saved = asyncio.run(service.update_track_decision(job.id, 0, request))
    assert saved.resolved_target_id == "6pHtgTMzsmP6ccN2ocv7XN"
    with pytest.raises(ImportServiceError, match="Spotify track"):
        asyncio.run(service.update_track_decision(job.id, 0, UpdateTrackDecisionRequest(
            decision=TrackDecision.selected, resolved_target_id="https://open.spotify.com/album/123")))
    current = asyncio.run(service.get_job(job.id))
    assert current.tracks[0].resolved_target_id == saved.resolved_target_id


def test_bulk_import_decisions_validate_all_inputs_before_saving(tmp_path):
    service = _service(tmp_path)
    job = _seed_ready_job(service)
    before = asyncio.run(service.get_job(job.id)).tracks
    with pytest.raises(ImportServiceError):
        asyncio.run(service.bulk_update_track_decisions(job.id, BulkDecisionRequest(decisions=[
            TrackDecisionItem(position=0, decision=TrackDecision.selected, resolved_target_id="6pHtgTMzsmP6ccN2ocv7XN"),
            TrackDecisionItem(position=1, decision=TrackDecision.selected, resolved_target_id="not a track"),
        ])))
    after = asyncio.run(service.get_job(job.id)).tracks
    assert [t.model_dump() for t in after] == [t.model_dump() for t in before]


def test_candidate_selection_is_scoped_and_rolls_back_with_track_edits(tmp_path):
    service = _service(tmp_path)
    job, other = _seed_ready_job(service), _seed_ready_job(service)
    first, second = "A" * 22, "B" * 22
    candidates = [
        {"import_id": job_id, "position": position, "rank": rank, "target_id": target_id,
         "title": f"Title {rank}", "artist": "Artist", "score": 0.9 / rank, "selected": rank == 1}
        for job_id in (job.id, other.id) for position in (0, 1)
        for rank, target_id in enumerate((first, second), start=1)
    ]
    service._with_conn(lambda conn: archive.add_import_candidates(conn, candidates))

    def snapshot(job_id):
        result = asyncio.run(service.get_job(job_id))
        return result.model_dump(include={"tracks", "candidates"})

    expected = snapshot(job.id)
    untouched = snapshot(other.id)
    saved = asyncio.run(service.update_track_decision(job.id, 0, UpdateTrackDecisionRequest(
        decision=TrackDecision.selected, resolved_target_id=second)))
    assert saved.resolved_target_id == second
    expected["tracks"][0].update(decision=TrackDecision.selected, resolved_method="manual", resolved_target_id=second)
    for candidate in expected["candidates"]["0"]:
        candidate["selected"] = candidate["target_id"] == second
    assert snapshot(job.id) == expected
    assert snapshot(other.id) == untouched

    with pytest.raises(ImportServiceError, match="track not found"):
        asyncio.run(service.bulk_update_track_decisions(job.id, BulkDecisionRequest(decisions=[
            TrackDecisionItem(position=0, decision=TrackDecision.selected, resolved_target_id=first),
            TrackDecisionItem(position=99, decision=TrackDecision.skipped),
        ])))
    assert snapshot(job.id) == expected
    assert snapshot(other.id) == untouched


@pytest.mark.parametrize("change, error", [
    ({}, None),
    ({"status": "creating"}, "while matching or creating"),
    ({"destination_account": "spotify"}, "destination changed"),
])
def test_deezer_link_resolution_leaves_writer_free_and_rechecks_job(tmp_path, monkeypatch, change, error):
    service = _service(tmp_path, profiles=FakeProfiles({"deezer": "deezer", "spotify": "spotify"}))
    job = asyncio.run(service.create_text_import(CreateTextImportRequest(text="A - B", destination_account="deezer")))
    other = _seed_ready_job(service)

    def during_redirect(url, *, timeout):
        def concurrent_write(conn):
            conn.execute("PRAGMA busy_timeout=0")
            archive.update_import_job(conn, other.id, {"destination_name": "Edited during lookup"})
            if change:
                archive.update_import_job(conn, job.id, change)
        service._with_conn(concurrent_write)
        return "https://www.deezer.com/track/123"

    monkeypatch.setattr("songmirror.engine.targets.deezer.share_location", during_redirect)
    save = service.update_track_decision(job.id, 0, UpdateTrackDecisionRequest(
        decision=TrackDecision.selected, resolved_target_id="https://link.deezer.com/s/test"))
    if error:
        with pytest.raises(ImportServiceError, match=error):
            asyncio.run(save)
        assert asyncio.run(service.get_job(job.id)).tracks[0].resolved_target_id is None
    else:
        assert asyncio.run(save).resolved_target_id == "123"
    assert asyncio.run(service.get_job(other.id)).job.destination_name == "Edited during lookup"


@pytest.mark.parametrize("position", [0, 1], ids=["track-skipped", "track-still-pending"])
def test_slow_review_save_rejects_an_intervening_creation_run(tmp_path, monkeypatch, position):
    class DeezerDest(FakeDest):
        provider = "deezer"

    dest = DeezerDest()
    playlist = dest.create({"name": "Existing"})
    profiles = FakeProfiles({"spotify": "spotify", "deezer": "deezer"})
    service = _service(tmp_path, profiles=profiles, targets={"deezer": dest})
    job = _seed_ready_job(service, playlist_id=playlist["id"], tracks=[
        {"decision": "unmatched"}, {"decision": "auto", "resolved_target_id": "22"},
    ])
    service._with_conn(lambda conn: archive.update_import_job(conn, job.id, {
        "status": "paused", "destination_account": "deezer", "options_json": '{"resume_phase":"create"}',
    }))
    resolving, release_lookup = Event(), Event()
    skipped, release_worker = Event(), Event()
    original_update = archive.update_import_track

    def slow_redirect(url, *, timeout):
        resolving.set()
        assert release_lookup.wait(10)
        return "https://www.deezer.com/track/123"

    def wait_after_skip(conn, job_id, position, updates, **kwargs):
        row = original_update(conn, job_id, position, updates, **kwargs)
        if updates.get("write_status") == "skipped":
            skipped.set()
            assert release_worker.wait(10)
        return row

    monkeypatch.setattr("songmirror.engine.targets.deezer.share_location", slow_redirect)
    monkeypatch.setattr(archive, "update_import_track", wait_after_skip)

    async def run():
        # Creation skips the first row and pauses before it touches the second.
        save = asyncio.create_task(service.update_track_decision(job.id, position, UpdateTrackDecisionRequest(
            decision=TrackDecision.selected, resolved_target_id="https://link.deezer.com/s/slow")))
        try:
            assert await asyncio.to_thread(resolving.wait, 5)
            await service.resume(job.id)
            worker = service._tasks[job.id]
            assert await asyncio.to_thread(skipped.wait, 5)
            await service.pause(job.id)
            release_worker.set()
            await worker
        finally:
            release_worker.set()
            release_lookup.set()
        with pytest.raises(ImportServiceError, match="reload"):
            await save
        current = await service.get_job(job.id)
        assert current.job.status == ImportStatus.paused
        assert [(t.resolved_target_id, t.write_status) for t in current.tracks] == [
            (None, "skipped"), ("22", "pending"),
        ]
        fresh = await service.update_track_decision(job.id, position, UpdateTrackDecisionRequest(
            decision=TrackDecision.selected, resolved_target_id="456"))
        assert fresh.write_status == "pending"
        await _run_and_wait(service, service.resume(job.id))
        expected_ids = ["456", "22"] if position == 0 else ["456"]
        assert dest.added == [(playlist["id"], target_id) for target_id in expected_ids]

    asyncio.run(run())


@pytest.mark.parametrize("resume_early", [False, True], ids=["after-add", "during-add"])
def test_pause_during_final_add_keeps_new_selection_resumable(tmp_path, monkeypatch, resume_early):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service, tracks=[
        {"decision": "unmatched"}, {"decision": "auto", "resolved_target_id": "t1"},
    ])
    adding, release = Event(), Event()
    add = dest.add

    def slow_add(playlist, ids):
        adding.set()
        assert release.wait(10)
        return add(playlist, ids)

    monkeypatch.setattr(dest, "add", slow_add)
    selected = "B" * 22

    async def run():
        await service.create_playlist(job.id)
        worker = service._tasks[job.id]
        try:
            assert await asyncio.to_thread(adding.wait, 5)
            await service.pause(job.id)
            saved = await service.update_track_decision(job.id, 0, UpdateTrackDecisionRequest(
                decision=TrackDecision.selected, resolved_target_id=selected))
            assert saved.write_status == "pending"
            if resume_early:
                resume = asyncio.create_task(_run_and_wait(service, service.resume(job.id)))
                await asyncio.sleep(0)  # Let resume reach the still-running worker.
                assert not resume.done()
                assert job.id not in service._creation_starts
        finally:
            release.set()
            await worker

        if resume_early:
            await resume
        else:
            paused = await service.get_job(job.id)
            assert paused.job.status == ImportStatus.paused
            assert [track.write_status for track in paused.tracks] == ["pending", "added"]
            await _run_and_wait(service, service.resume(job.id))
        assert (await service.get_job(job.id)).job.status == ImportStatus.done
        assert dest.added == [("pl-1", "t1"), ("pl-1", selected)]

    asyncio.run(run())


def test_paused_match_rejects_stale_save_and_keeps_fresh_selection(tmp_path, monkeypatch):
    service = _service(tmp_path, profiles=FakeProfiles({"deezer": "deezer"}), targets={"deezer": FakeDest()})
    job = asyncio.run(service.create_text_import(CreateTextImportRequest(
        text="Artist - Title", destination_account="deezer")))
    service._with_conn(lambda conn: archive.update_import_job(conn, job.id, {
        "status": "paused", "options_json": '{"resume_phase":"match"}',
    }))
    resolving, release_link = Event(), Event()
    matching, release_match = Event(), Event()

    def slow_redirect(url, *, timeout):
        resolving.set()
        assert release_link.wait(10)
        return "https://www.deezer.com/track/222"

    def slow_match(self, track):
        matching.set()
        assert release_match.wait(10)
        candidate = MatchCandidate("111", "Title", "Artist", score=1.0)
        return MatchResult("exact", best=candidate, candidates=[candidate], confidence=1.0)

    monkeypatch.setattr("songmirror.engine.targets.deezer.share_location", slow_redirect)
    monkeypatch.setattr("songmirror.services.imports.ImportMatcher.match_track", slow_match)
    monkeypatch.setattr("songmirror.services.imports.load_target_cache", lambda dest: {})

    async def select(value):
        return await service.update_track_decision(job.id, 0, UpdateTrackDecisionRequest(
            decision=TrackDecision.selected, resolved_target_id=value))

    async def run():
        stale = asyncio.create_task(select("https://link.deezer.com/s/slow"))
        try:
            assert await asyncio.to_thread(resolving.wait, 5)
            await service.resume(job.id)
            worker = service._tasks[job.id]
            assert await asyncio.to_thread(matching.wait, 5)
            await service.pause(job.id)
            release_link.set()
            with pytest.raises(ImportServiceError, match="reload"):
                await stale
            assert (await select("333")).resolved_target_id == "333"
        finally:
            release_link.set()
            release_match.set()
        await worker
        paused = await service.get_job(job.id)
        assert paused.job.status == ImportStatus.paused
        assert paused.tracks[0].decision == TrackDecision.selected
        assert paused.tracks[0].resolved_target_id == "333"
        assert not paused.candidates.get("0")

    asyncio.run(run())


@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
@pytest.mark.parametrize("new_id", ["222", "333"], ids=["reaffirm-selection", "change-selection"])
def test_slow_link_save_preserves_newer_review_decision(tmp_path, monkeypatch, bulk, new_id):
    service = _service(tmp_path, profiles=FakeProfiles({"deezer": "deezer"}))
    job = asyncio.run(service.create_text_import(CreateTextImportRequest(
        text="A - B\nC - D", destination_account="deezer")))
    service._with_conn(lambda conn: archive.add_import_candidates(conn, [
        {"import_id": job.id, "position": 1, "rank": rank, "target_id": track_id, "score": 0.8}
        for rank, track_id in enumerate(("111", "222", "333"), start=1)
    ]))

    def select(track_id):
        return service.update_track_decision(job.id, 1, UpdateTrackDecisionRequest(
            decision=TrackDecision.selected, resolved_target_id=track_id))

    asyncio.run(select("222"))

    def during_redirect(url, *, timeout):
        assert asyncio.run(select(new_id)).resolved_target_id == new_id
        return "https://www.deezer.com/track/111"

    monkeypatch.setattr("songmirror.engine.targets.deezer.share_location", during_redirect)
    slow_link = "https://link.deezer.com/s/slow"
    if bulk:
        save = service.bulk_update_track_decisions(job.id, BulkDecisionRequest(decisions=[
            TrackDecisionItem(position=0, decision=TrackDecision.selected, resolved_target_id="444"),
            TrackDecisionItem(position=1, decision=TrackDecision.selected, resolved_target_id=slow_link),
        ]))
    else:
        save = select(slow_link)
    with pytest.raises(ImportServiceError, match="reload"):
        asyncio.run(save)
    result = asyncio.run(service.get_job(job.id))
    assert result.tracks[0].resolved_target_id is None
    assert (result.tracks[1].decision, result.tracks[1].resolved_target_id) == (TrackDecision.selected, new_id)
    assert [candidate.target_id for candidate in result.candidates["1"] if candidate.selected] == [new_id]


def test_bulk_review_rejects_changed_write_state_during_link_lookup(tmp_path, monkeypatch):
    service = _service(tmp_path, profiles=FakeProfiles({"deezer": "deezer"}))
    job = asyncio.run(service.create_text_import(CreateTextImportRequest(text="A - B\nC - D", destination_account="deezer")))
    service._with_conn(lambda conn: archive.update_import_job(conn, job.id, {"status": "paused"}))

    def during_redirect(url, *, timeout):
        service._with_conn(lambda conn: archive.update_import_track(conn, job.id, 1, {"write_status": "skipped"}))
        return "https://www.deezer.com/track/123"

    monkeypatch.setattr("songmirror.engine.targets.deezer.share_location", during_redirect)
    with pytest.raises(ImportServiceError, match="reload"):
        asyncio.run(service.bulk_update_track_decisions(job.id, BulkDecisionRequest(decisions=[
            TrackDecisionItem(position=0, decision=TrackDecision.selected, resolved_target_id="456"),
            TrackDecisionItem(position=1, decision=TrackDecision.selected, resolved_target_id="https://link.deezer.com/s/slow"),
        ])))
    result = asyncio.run(service.get_job(job.id))
    assert [(t.resolved_target_id, t.write_status) for t in result.tracks] == [(None, "pending"), (None, "skipped")]


@pytest.mark.parametrize("resume", [False, True], ids=["skip-last-track", "select-next-track-on-resume"])
def test_creation_uses_committed_review_decisions(tmp_path, monkeypatch, resume):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service, tracks=[
        {"decision": "auto", "resolved_target_id": "t1", "write_status": "added" if resume else "pending"},
        {"decision": "skipped"},
    ])
    if resume:
        playlist = dest.create({"name": "Existing destination"})
        service._with_conn(lambda conn: archive.update_import_job(conn, job.id, {
            "status": "paused", "options_json": '{"resume_phase":"create"}', "destination_playlist_id": playlist["id"],
        }))
    edited, claiming = Event(), Event()
    connect, update_track = service._connect, archive.update_import_track

    def traced_connect():
        conn = connect()
        # Release the pending save when creation tries to reserve the writer.
        # An implementation that reads eligibility first only blocks at UPDATE.
        def trace(sql):
            if edited.is_set() and sql.startswith(("BEGIN IMMEDIATE", "UPDATE playlist_import SET")):
                claiming.set()
        conn.set_trace_callback(trace)
        return conn

    def hold_edit(*args, **kwargs):
        track = update_track(*args, **kwargs)
        if kwargs.get("commit") is False:
            edited.set()
            assert claiming.wait(5)
        return track

    monkeypatch.setattr(service, "_connect", traced_connect)
    monkeypatch.setattr(archive, "update_import_track", hold_edit)
    track_id = "B" * 22

    async def run():
        decision = (UpdateTrackDecisionRequest(decision=TrackDecision.selected, resolved_target_id=track_id)
                    if resume else UpdateTrackDecisionRequest(decision=TrackDecision.skipped))
        save = asyncio.create_task(service.update_track_decision(job.id, 1 if resume else 0, decision))
        try:
            assert await asyncio.to_thread(edited.wait, 5)
            if resume:
                started = await _run_and_wait(service, service.resume(job.id))
                assert started.status == ImportStatus.creating
            else:
                with pytest.raises(ImportServiceError, match="no matched tracks"):
                    await _run_and_wait(service, service.create_playlist(job.id))
        finally:
            claiming.set()
            await save

    asyncio.run(run())
    if resume:
        assert asyncio.run(service.get_job(job.id)).job.status == ImportStatus.done
        assert len(dest.created) == 1
        assert dest.added == [(playlist["id"], track_id)]
    else:
        assert asyncio.run(service.get_job(job.id)).job.status == ImportStatus.ready
        assert not dest.created


def test_creation_claim_survives_request_cancellation(tmp_path, monkeypatch):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service)
    committed, release = Event(), Event()
    claim = service._claim_creation

    def hold_after_commit(conn, job_id):
        row = claim(conn, job_id)
        committed.set()
        assert release.wait(5)
        return row

    monkeypatch.setattr(service, "_claim_creation", hold_after_commit)

    async def run():
        request = asyncio.create_task(service.create_playlist(job.id))
        try:
            assert await asyncio.to_thread(committed.wait, 5)
            assert (await service.get_job(job.id)).job.status == ImportStatus.creating
            with pytest.raises(ImportServiceError, match="already creating"):
                await service.create_playlist(job.id)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
        finally:
            release.set()
        await service._wait_for_creation_start(job.id)
        if worker := service._tasks.get(job.id):
            await worker

    asyncio.run(run())
    assert asyncio.run(service.get_job(job.id)).job.status == ImportStatus.done
    assert len(dest.created) == 1


def test_legacy_invalid_import_decision_fails_before_creating_playlist(tmp_path):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service, tracks=[
        {"resolved_target_id": "https://open.spotify.com/album/123", "decision": "selected", "resolved_method": "manual"},
        {"decision": "skipped"},
    ])
    asyncio.run(_run_and_wait(service, service.create_playlist(job.id)))
    saved = asyncio.run(service.get_job(job.id))
    assert saved.job.status == ImportStatus.failed
    assert "Spotify track" in saved.tracks[0].write_error
    assert dest.created == []
    assert dest.added == []


def test_resume_failed_orphaned_job_can_restart_matching(tmp_path):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service)

    def prepare(conn):
        service.archive.update_import_job(
            conn,
            job.id,
            {
                "status": ImportStatus.failed.value,
                "error": "Process restarted while job was in progress.",
                "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "options_json": '{"resume_phase": "match"}',
            },
        )
        tracks = service.archive.get_import_tracks(conn, job.id, offset=0, limit=10)
        for track in tracks:
            service.archive.update_import_track(
                conn,
                job.id,
                track["position"],
                {
                    "decision": TrackDecision.auto.value,
                    "resolved_target_id": None,
                    "score": None,
                },
            )

    service._with_conn(prepare)

    async def resume_only():
        started = await service.resume(job.id)
        task = service._tasks.get(job.id)
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        return started

    resumed = asyncio.run(resume_only())
    assert resumed.status == ImportStatus.matching


def test_resume_create_does_not_recreate_playlist(tmp_path):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service)

    # Simulate a crash after the playlist id was persisted but before all writes.
    def prepare(conn):
        playlist = dest.create({
            "name": "Night Drive",
            "description": "imported",
        })
        service.archive.update_import_job(
            conn,
            job.id,
            {
                "status": ImportStatus.paused.value,
                "destination_playlist_id": playlist["id"],
                "options_json": '{"resume_phase": "create"}',
            },
        )
        tracks = service.archive.get_import_tracks(conn, job.id, offset=0, limit=10)
        service.archive.update_import_track(
            conn,
            job.id,
            tracks[0]["position"],
            {"write_status": "added"},
        )
        return playlist["id"]

    playlist_id = service._with_conn(prepare)
    resumed = asyncio.run(_run_and_wait(service, service.resume(job.id)))
    assert resumed.status == ImportStatus.creating

    done = asyncio.run(service.get_job(job.id))
    assert done.job.status == ImportStatus.done
    assert done.job.destination_playlist_id == playlist_id
    assert len(dest.created) == 1
    assert done.tracks[0].write_status == "added"
    assert done.tracks[1].write_status == "added"
    assert dest.added == [(playlist_id, "t2")]


def test_cancel_keeps_already_written_tracks(tmp_path):
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": dest})
    job = _seed_ready_job(service)

    def prepare(conn):
        service.archive.update_import_job(
            conn,
            job.id,
            {
                "status": ImportStatus.creating.value,
                "destination_playlist_id": "pl-keep",
            },
        )
        tracks = service.archive.get_import_tracks(conn, job.id, offset=0, limit=10)
        service.archive.update_import_track(
            conn,
            job.id,
            tracks[0]["position"],
            {"write_status": "added"},
        )

    service._with_conn(prepare)
    cancelled = asyncio.run(service.cancel(job.id))
    assert cancelled.status == ImportStatus.cancelled

    saved = asyncio.run(service.get_job(job.id))
    assert saved.tracks[0].write_status == "added"
    assert saved.tracks[1].write_status == "pending"


def test_cancel_during_create_stops_worker(tmp_path):
    """Cancel must stop the create worker via the control flag, not task.cancel().

    Regression for the race where task.cancel() made the wrapper finally-block
    pop the control entry while the executor thread was still writing tracks.
    """
    import threading

    release = threading.Event()
    in_add = threading.Event()

    class BlockingDest(FakeDest):
        def add(self, playlist, target_ids):
            in_add.set()
            assert release.wait(timeout=5), "timed out waiting for cancel release"
            return super().add(playlist, target_ids)

    dest = BlockingDest()
    service = _service(tmp_path, targets={"spotify": dest})
    text = "\n".join(f"Artist {i} - Track {i}" for i in range(60))
    job = asyncio.run(
        service.create_text_import(
            CreateTextImportRequest(
                text=text,
                destination_account="spotify",
                name="Cancel Race",
            )
        )
    )

    def seed(conn):
        rows = service.archive.get_import_tracks(conn, job.id, offset=0, limit=1000)
        for index, row in enumerate(rows):
            service.archive.update_import_track(
                conn,
                job.id,
                row["position"],
                {
                    "resolved_target_id": f"t{index}",
                    "decision": TrackDecision.auto.value,
                },
            )

    service._with_conn(seed)

    async def run():
        started = await service.create_playlist(job.id)
        assert started.status == ImportStatus.creating
        assert await asyncio.to_thread(in_add.wait, 5)
        cancelled = await service.cancel(job.id)
        assert cancelled.status == ImportStatus.cancelled
        # Control must remain visible to the in-flight worker thread.
        assert service._controls.get(job.id) == "cancel"
        release.set()
        task = service._tasks.get(job.id)
        if task is not None:
            await asyncio.wait_for(task, timeout=5)
        return cancelled

    asyncio.run(run())

    saved = asyncio.run(service.get_job(job.id))
    assert saved.job.status == ImportStatus.cancelled
    written = [
        track
        for track in saved.tracks
        if track.write_status in {"added", "written", "already_present"}
    ]
    pending = [track for track in saved.tracks if track.write_status == "pending"]
    # First batch of 50 may flush before cancel is observed; the rest must stop.
    assert len(written) <= 50
    assert len(pending) > 0
    assert service._controls.get(job.id) is None


def test_url_import_parses_provider_playlist_and_starts_matching(tmp_path, monkeypatch):
    source = FakeSource(
        playlists={
            "37i9dQZF1DXcBWIGoYBM5M": {
                "id": "37i9dQZF1DXcBWIGoYBM5M",
                "name": "Today's Top Hits",
                "description": "from spotify",
                "tracks": [
                    {
                        "id": "sp1",
                        "name": "Runaway",
                        "artist": "AURORA",
                        "album": "All My Demons",
                        "duration_ms": 243000,
                        "isrc": "NOX9X1501010",
                    },
                    {
                        "id": "sp2",
                        "name": "Post Break-Up Sex",
                        "artists": ["The Vaccines"],
                        "duration_ms": 174000,
                    },
                ],
            }
        }
    )
    dest = FakeDest()
    service = _service(tmp_path, targets={"spotify": source, "tidal": dest}, profiles=FakeProfiles({
        "spotify": "spotify",
        "tidal": "tidal",
    }))

    started = []

    async def fake_start(job_id):
        started.append(job_id)
        row = service._with_conn(lambda conn: service.archive.get_import_job(conn, job_id))
        return service._job_from_row(row)

    monkeypatch.setattr(service, "start_matching", fake_start)

    job = asyncio.run(
        service.create_url_import(
            CreateUrlImportRequest(
                url="https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M",
                source_account="spotify",
                destination_account="tidal",
                name=None,
                description=None,
            )
        )
    )

    assert started == [job.id]
    assert job.source_kind.value == "url"
    assert job.source_provider == "spotify"
    assert job.source_name == "Today's Top Hits"
    assert job.destination_name == "Today's Top Hits"
    assert job.total_tracks == 2

    detail = asyncio.run(service.get_job(job.id))
    assert [track.title for track in detail.tracks] == ["Runaway", "Post Break-Up Sex"]
    assert detail.tracks[0].source_isrc == "NOX9X1501010"
    assert detail.tracks[0].source_track_id == "sp1"


def test_url_import_rejects_provider_mismatch(tmp_path):
    service = _service(tmp_path, targets={}, profiles=FakeProfiles({
        "spotify": "spotify",
        "tidal": "tidal",
    }))
    with pytest.raises(ImportServiceError, match="TIDAL"):
        asyncio.run(
            service.create_url_import(
                CreateUrlImportRequest(
                    url="https://tidal.com/playlist/dcb0f8f9-1c0b-4b6a-9f0e-1a2b3c4d5e6f",
                    source_account="spotify",
                    destination_account="tidal",
                )
            )
        )


def test_url_import_rejects_invalid_playlist_link(tmp_path):
    service = _service(tmp_path)
    with pytest.raises(ImportServiceError):
        asyncio.run(
            service.create_url_import(
                CreateUrlImportRequest(
                    url="https://open.spotify.com/album/1DFixLWuPkv3KT3TnV35m3",
                    source_account="spotify",
                    destination_account="spotify",
                )
            )
        )


@pytest.mark.parametrize(
    "url, expected",
    [
        (
            "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M",
            ("spotify", "37i9dQZF1DXcBWIGoYBM5M"),
        ),
        (
            "https://music.apple.com/us/playlist/mix/pl.f4d106fed2bd41149aaacabb233eb5eb",
            ("apple", "pl.f4d106fed2bd41149aaacabb233eb5eb"),
        ),
        (
            "https://music.youtube.com/playlist?list=PLabc123def",
            ("ytmusic", "PLabc123def"),
        ),
        (
            "https://tidal.com/playlist/dcb0f8f9-1c0b-4b6a-9f0e-1a2b3c4d5e6f",
            ("tidal", "dcb0f8f9-1c0b-4b6a-9f0e-1a2b3c4d5e6f"),
        ),
        ("https://www.deezer.com/playlist/1234567890", ("deezer", "1234567890")),
        ("https://open.qobuz.com/playlist/12345678", ("qobuz", "12345678")),
        (
            "https://music.amazon.com/user-playlists/abc123def456",
            ("amazon", "abc123def456"),
        ),
    ],
)
def test_url_parsing_covers_each_provider(url, expected):
    assert parse_playlist_link(url) == expected


def test_album_link_still_raises_playlist_link_error():
    with pytest.raises(PlaylistLinkError):
        parse_playlist_link("https://open.spotify.com/album/1DFixLWuPkv3KT3TnV35m3")
