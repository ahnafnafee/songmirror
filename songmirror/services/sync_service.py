"""SyncService — the single serialization point for every engine invocation.

Runs multiple named sync jobs (SyncStore), each with its own auto-sync interval,
plus on-demand ("run now") passes. Exactly one pass runs at a time — a shared
lock serializes jobs AND transfers, because the engine's on-disk resolve caches
and shared SQLite are not safe under concurrent writers.

Scheduling is per-job: each enabled job fires on wall-clock boundaries (epoch
multiples of its interval, e.g. 3h -> 00:00/03:00/06:00 UTC), so the cadence
survives restarts instead of resetting to "interval after boot". All timers are
gated by a global master switch (AUTO_SYNC — the Dashboard toggle). The download mirror is global
(SettingsStore) and a job opts in via `job.download`. Passes run in a worker
thread so the event loop stays responsive; lifecycle events reach the live view
through the EventBus.
"""

import asyncio
import os
import time
from dataclasses import asdict
from contextlib import asynccontextmanager

from ..engine import logs
from ..engine.config import DEFAULT_INTERVAL, parse_args, parse_interval
from ..engine.runner import SongArchiveAccessError, run_pass
from .activity_history import SyncLog
from .syncs import SyncStore
from .folders import download_directory
from ..diagnostics import redact_data, redact_text


async def _run_pass_async(opts, should_continue=None):
    """Run one blocking pass off the event loop (patched in tests)."""
    return await asyncio.to_thread(run_pass, opts, should_continue)


def next_boundary_delay(now, interval):
    """Seconds until the next wall-clock boundary (epoch multiple of interval).
    Exactly on a boundary -> a full interval, so a pass can't double-fire."""
    return interval - (now % interval)


class SyncService:
    def __init__(self, settings, bus, syncs=None, profiles=None, folders=None, *, history=None):
        self._settings = settings
        self._bus = bus
        self._syncs = syncs or SyncStore()
        self._profiles = profiles
        self._folders = folders
        self._history = history
        self._running_job = None       # id of the job currently holding the lock, or None
        self._running_mode = None      # "preview" | "execute" while a pass runs
        self._running_log = None
        self._active = set()           # ids running-or-queued, to coalesce duplicate triggers
        self._stopping = False
        self._last = {}                # job_id -> last summary
        self._last_any = None          # most recent finished summary (any job), for the dashboard
        self._next_run = {}            # job_id -> epoch seconds of its next scheduled pass
        self._schedulers = {}          # job_id -> asyncio.Task
        self._lock = asyncio.Lock()    # one engine writer at a time (jobs + transfers)
        self._control = "run"          # "run" | "pause" | "stop" for the in-flight pass
        self._interrupted = {}         # job_id -> "paused" | "stopped" (last pass was cut short)

    # -- running ---------------------------------------------------------------
    def _opts_for(self, job, execute):
        """Build engine Options from a job + the global download mirror."""
        self._settings.apply_to_env()
        opts = parse_args([])
        opts.account_profiles = self._profiles
        opts.execute = execute
        opts.sync_mode = job.mode
        opts.sync_source = job.source
        opts.authorities = job.authorities
        opts.providers = job.providers
        opts.playlists = job.playlists
        opts.playlist_name_template = job.playlist_name_template
        opts.sync_playlists = job.sync_playlists
        opts.liked_tracks = job.liked_tracks
        opts.saved_albums = job.saved_albums
        opts.saved_album_file = str(self._settings.data_dir / "saved_albums.json")
        opts.liked_routes = job.liked_routes
        opts.sources = [asdict(source) for source in job.sources]
        opts.destination = asdict(job.destination) if job.destination is not None else None
        opts.removal_strategy = job.removal_strategy
        opts.sync_job_id = job.id
        opts.max_adds = job.max_adds
        opts.release_days = job.release_days
        opts.max_removals = job.max_removals
        opts.apply_large_removals = job.apply_large_removals
        opts.match_originals = job.match_originals
        # Explicit UI folder choices are validated on the server. Legacy host
        # paths still fall back to Docker's configured mount.
        opts.download_dir = download_directory(self._settings) if job.download else ""
        if opts.download_dir and self._folders is not None:
            opts.download_dir = str(self._folders.directory(opts.download_dir, writable=True))
        return opts

    async def run_job(self, job_id, execute=False):
        """Run one job's pass, serialized on the shared lock. A duplicate trigger
        of a job already running-or-queued is coalesced; a DIFFERENT job queues
        behind the lock rather than overlapping (safe for the engine's caches)."""
        job = self._syncs.get(job_id)
        if job is None:
            return
        if job_id in self._active:
            self._emit("note", f"{job.name}: already running or queued — request coalesced", "sync")
            return
        self._active.add(job_id)
        try:
            async with self._lock:
                self._running_job, self._running_mode = job_id, ("execute" if execute else "preview")
                self._control = "run"
                self._interrupted.pop(job_id, None)
                started_at = time.time()
                run_log = SyncLog() if self._history is not None else None
                if run_log is not None:
                    self._running_log = (redact_text(job.name), started_at, execute, run_log)
                summary = {"ok": False}
                try:
                    if job.mode == "merge" and job.destination is not None:
                        detail = (
                            f"{len(job.sources)} source{'s' if len(job.sources) != 1 else ''} → "
                            f"{job.destination.name or job.destination.playlist_id}"
                        )
                        start = self._emit(
                            "section",
                            f"{job.name}: aggregate pass started ({'execute' if execute else 'dry run'}; {detail})",
                            "sync",
                        )
                    else:
                        start = self._emit("section", f"{job.name}: pass started ({'execute' if execute else 'dry run'})", "sync")
                    if run_log is not None:
                        run_log.append(start)
                    with logs.capture_events(run_log.append if run_log is not None else None):
                        summary = await _run_pass_async(self._opts_for(job, execute),
                                                        should_continue=lambda: self._control)
                    summary = redact_data(summary)
                    summary.update(job_id=job_id, job_name=job.name, started_at=started_at)
                    aggregate = summary.get("aggregate") or {}
                    created_destination_id = aggregate.get("destination_playlist_id")
                    if (
                        execute
                        and created_destination_id
                        and job.destination is not None
                        and not job.destination.playlist_id
                    ):
                        # Creation is part of the serialized pass, so no later
                        # scheduled/manual run can race this durable id update.
                        job.destination.playlist_id = str(created_destination_id)
                        self._syncs.upsert(job)
                    self._last[job_id] = self._last_any = summary
                    if summary.get("interrupted"):
                        self._interrupted[job_id] = "paused" if summary["interrupted"] == "pause" else "stopped"
                        end = self._emit("note", f"{job.name}: pass {self._interrupted[job_id]}", "sync")
                    else:
                        end = self._emit("summary", f"{job.name}: pass finished", "sync", summary)
                    if run_log is not None:
                        run_log.append(end)
                except asyncio.CancelledError:
                    summary = {"interrupted": "stop"}
                    raise
                except BaseException as e:  # a bad pass must never kill the scheduler
                    error = str(e) if isinstance(e, (SongArchiveAccessError, PermissionError)) else repr(e)
                    summary = {"ok": False, "error": redact_text(error), "per_target": [],
                               "job_id": job_id, "job_name": job.name, "started_at": started_at}
                    if isinstance(e, SongArchiveAccessError):
                        summary["storage_error"] = "container" if e.in_container else "local"
                    self._last[job_id] = self._last_any = summary
                    failure = self._emit("warn", f"{job.name}: pass failed: {error}", "sync")
                    if run_log is not None:
                        run_log.append(failure)
                finally:
                    try:
                        if run_log is not None:
                            await self._save_history(job.name, started_at, summary, execute, run_log)
                    finally:
                        self._running_log = None
                        self._running_job = self._running_mode = None
        finally:
            self._active.discard(job_id)

    async def _save_history(self, job, started_at, summary, execute, run_log):
        status = {"pause": "paused", "stop": "stopped"}.get(summary.get("interrupted"))
        if status is None:
            if summary.get("error") or not summary.get("ok"):
                status = "failed"
            elif any(target.get("failed") or target.get("error") for target in summary.get("per_target") or ()):
                status = "issues"
            else:
                status = "finished"
        try:
            await asyncio.to_thread(self._history.save, job, started_at, status, execute, run_log)
        except Exception as exc:
            self._emit("warn", f"Could not save sync history: {exc}", "sync")

    def active_history(self):
        current = self._running_log
        if current is None:
            return None
        job, started_at, execute, run_log = current
        return {"job": job, "started_at": started_at, "execute": execute, "events": run_log.recent()}

    async def run_all(self, execute=False):
        """Run every enabled job once, sequentially — the Dashboard's 'Sync now'."""
        for job in self._syncs.list():
            if job.enabled:
                await self.run_job(job.id, execute=execute)

    @asynccontextmanager
    async def engine_slot(self):
        """Reserve the shared engine before setup, I/O or a running status."""
        async with self._lock:
            yield

    async def run_exclusive(self, fn):
        """Run a blocking engine op (a transfer) serialized with syncs — it queues
        behind any in-flight pass rather than overlapping it."""
        async with self.engine_slot():
            work = asyncio.ensure_future(asyncio.to_thread(fn))
            try:
                return await asyncio.shield(work)
            except asyncio.CancelledError:
                # The thread cannot be stopped, so the slot stays held until it ends.
                await asyncio.wait({work})
                raise

    def pause(self, job_id):
        """Ask the running pass to halt at the next playlist boundary and hold as
        resumable. False if that job isn't the one currently running."""
        if self._running_job != job_id:
            return False
        self._control = "pause"
        return True

    def stop(self, job_id):
        """Abort the running pass at the next playlist boundary — applied changes
        stay. False if that job isn't currently running."""
        if self._running_job != job_id:
            return False
        self._control = "stop"
        return True

    def resume(self, job_id):
        """Re-run a paused job. reconcile is idempotent, so already-applied changes
        are skipped and the pass picks up the remaining work. False if not paused."""
        if self._interrupted.get(job_id) != "paused":
            return False
        asyncio.create_task(self.run_job(job_id, execute=True))
        return True

    # -- scheduling ------------------------------------------------------------
    def _master_on(self):
        return self._settings.get("AUTO_SYNC", "on") != "off"

    async def start(self):
        self._stopping = False
        await self.reconcile()

    async def reconcile(self):
        """Bring the running per-job schedulers in line with the store + master
        switch. Call after boot and after any job CRUD or master-switch toggle."""
        want = {j.id for j in self._syncs.list() if j.enabled} if (self._master_on() and not self._stopping) else set()
        for jid in list(self._schedulers):
            if jid not in want:
                self._schedulers.pop(jid).cancel()
                self._next_run.pop(jid, None)
        for jid in want:
            if jid not in self._schedulers:
                self._schedulers[jid] = asyncio.create_task(self._job_scheduler(jid))

    async def shutdown(self):
        """Cancel every per-job scheduler — app teardown. (Not to be confused with
        stop(job_id), which aborts a single in-flight pass.)"""
        self._stopping = True
        for jid in list(self._schedulers):
            self._schedulers.pop(jid).cancel()
        self._next_run.clear()

    async def _job_scheduler(self, job_id):
        try:
            while not self._stopping:
                job = self._syncs.get(job_id)
                if job is None or not job.enabled:
                    break
                interval = self._interval_s(job.interval)
                delay = next_boundary_delay(time.time(), interval)
                self._next_run[job_id] = time.time() + delay
                await asyncio.sleep(delay)
                if not self._stopping:
                    await self.run_job(job_id, execute=True)
        except asyncio.CancelledError:
            pass
        finally:
            self._next_run.pop(job_id, None)

    # -- status ----------------------------------------------------------------
    def status(self):
        """Aggregate view (for the dashboard) plus per-job detail."""
        jobs = self._syncs.list()
        next_runs = [self._next_run[j.id] for j in jobs if j.id in self._next_run]
        return {
            "running": self._running_job is not None,
            "mode": self._running_mode,
            "running_job": self._running_job,
            "master": self._master_on(),
            "scheduled": self._master_on() and any(j.enabled for j in jobs),
            "next_run_at": min(next_runs) if next_runs else None,
            "last": self._last_any,
            "jobs": [self._job_status(j) for j in jobs],
        }

    def _job_status(self, job):
        status = {
            "id": job.id, "name": job.name, "enabled": job.enabled,
            "sync_mode": job.mode,
            "running": self._running_job == job.id,
            # Triggered but waiting behind the shared lock for the running pass to
            # finish — passes are serialized (shared caches/archive/rate limits),
            # so a second "Sync now" queues rather than overlaps.
            "queued": job.id in self._active and self._running_job != job.id,
            # Its last pass was cut short by Pause and can be resumed (re-run).
            "paused": self._interrupted.get(job.id) == "paused",
            # A pause/stop requested on the running job but not yet in effect (it
            # halts at the next checkpoint) — drives the "Pausing…" indicator.
            "pending": self._control if (self._running_job == job.id and self._control != "run") else None,
            "next_run_at": self._next_run.get(job.id),
            "last": self._last.get(job.id),
        }
        if job.mode == "merge":
            status.update({
                "source_count": len(job.sources),
                "destination": asdict(job.destination) if job.destination is not None else None,
                "removal_strategy": job.removal_strategy,
            })
        return status

    def _interval_s(self, value):
        try:
            return parse_interval(value)
        except Exception:
            return parse_interval(DEFAULT_INTERVAL)

    def _emit(self, kind, message, tag, data=None):
        event = logs.Event(time.time(), kind, tag, message, data)
        self._bus.publish(event)
        return event
