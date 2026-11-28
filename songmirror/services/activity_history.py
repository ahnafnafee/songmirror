"""Paginated history of completed sync passes and their redacted activity."""

import json
import logging
import os
import sqlite3
import threading
import time
from collections import deque
from contextlib import closing
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path

from ..diagnostics import redact_text
from .private_files import owner_only


RETENTION_KEY = "ACTIVITY_HISTORY_DAYS"
DEFAULT_DAYS = 7
RUNS_PER_PAGE = 20
EVENTS_PER_PAGE = 50
MAX_EVENTS = 2000
MAX_MESSAGE = 1024


def parse_retention_days(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        return None
    try:
        return int(value) or None
    except ValueError:
        return None


class SyncLog:
    def __init__(self):
        self._events = deque(maxlen=MAX_EVENTS)
        self._lock = threading.Lock()
        self._truncated = False

    def append(self, event):
        # Event redacts messages on creation. Keep only display fields and the
        # dry-run marker; diagnostics and provider payloads stay out of history.
        entry = {"ts": event.ts, "kind": event.kind, "tag": event.tag,
                 "message": event.message[:MAX_MESSAGE]}
        if (event.data or {}).get("dry") is True:
            entry["data"] = {"dry": True}
        with self._lock:
            if len(self._events) == MAX_EVENTS or len(event.message) > MAX_MESSAGE:
                self._truncated = True
            self._events.append(entry)

    def snapshot(self):
        with self._lock:
            return list(self._events), self._truncated

    def recent(self):
        with self._lock:
            events = list(islice(reversed(self._events), EVENTS_PER_PAGE))
        events.reverse()
        return events


def _page(db, sql, args, column, limit, before, after):
    # An ID cursor stays valid while other runs finish or expired rows are pruned.
    if before is not None:
        sql += f" AND {column} < ?"
        args += (before,)
    elif after is not None:
        sql += f" AND {column} > ?"
        args += (after,)
    direction = "ASC" if after is not None else "DESC"
    rows = db.execute(f"{sql} ORDER BY {column} {direction} LIMIT ?", (*args, limit + 1)).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    if after is not None:
        rows.reverse()
    return rows, {
        "older": rows[-1][column] if rows and (after is not None or has_more) else None,
        "newer": rows[0][column] if rows and (before is not None or after is not None and has_more) else None,
    }


class ActivityHistory:
    def __init__(self, data_dir, *, retention=None):
        self._retention = retention
        self.path = Path(data_dir) / "activity_history.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        owner_only(self.path)
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sync_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT NOT NULL,
                    started_at REAL NOT NULL, status TEXT NOT NULL,
                    execute INTEGER NOT NULL, truncated INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sync_runs_by_age ON sync_runs(started_at);
                CREATE TABLE IF NOT EXISTS sync_run_events (
                    run_id INTEGER NOT NULL REFERENCES sync_runs(id) ON DELETE CASCADE,
                    seq INTEGER NOT NULL, event TEXT NOT NULL,
                    PRIMARY KEY (run_id, seq)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS audit_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
                    resource TEXT NOT NULL, action TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS audit_entries_by_age ON audit_entries(ts);
            """)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA secure_delete = ON")
        return db

    def _cutoff(self):
        days = parse_retention_days(self._retention()) if self._retention is not None else None
        return max(0, int(time.time()) - (days or DEFAULT_DAYS) * 86400)

    def prune(self):
        try:
            with closing(self._connect()) as db, db:
                cutoff = self._cutoff()
                db.execute("DELETE FROM sync_runs WHERE started_at < ?", (cutoff,))
                db.execute("DELETE FROM audit_entries WHERE ts < ?", (cutoff,))
        except (OSError, sqlite3.Error):
            logging.getLogger(__name__).exception("Could not prune activity history")

    def record_action(self, resource, action):
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO audit_entries (ts, resource, action) VALUES (?, ?, ?)",
                       (time.time(), resource, action))

    def audit_page(self, *, before=None, after=None):
        with closing(self._connect()) as db:
            rows, cursors = _page(
                db, "SELECT id, ts, resource, action FROM audit_entries WHERE ts >= ?",
                (self._cutoff(),), "id", RUNS_PER_PAGE, before, after,
            )
        return {"entries": [dict(row) for row in rows], **cursors}

    def save(self, job, started_at, status, execute, log):
        events, truncated = log.snapshot()
        with closing(self._connect()) as db, db:
            cutoff = self._cutoff()
            db.execute("DELETE FROM sync_runs WHERE started_at < ?", (cutoff,))
            if started_at < cutoff:
                return
            run_id = db.execute(
                "INSERT INTO sync_runs (job, started_at, status, execute, truncated) VALUES (?, ?, ?, ?, ?)",
                (redact_text(job), started_at, status, execute, truncated),
            ).lastrowid
            db.executemany(
                "INSERT INTO sync_run_events (run_id, seq, event) VALUES (?, ?, ?)",
                ((run_id, seq, json.dumps(event)) for seq, event in enumerate(events, start=1)),
            )

    def list(self, *, before=None, after=None):
        with closing(self._connect()) as db:
            rows, cursors = _page(
                db, "SELECT id, job, started_at, status, execute FROM sync_runs WHERE started_at >= ?",
                (self._cutoff(),), "id", RUNS_PER_PAGE, before, after,
            )
        return {"runs": [{**dict(row), "execute": bool(row["execute"])} for row in rows], **cursors}

    def get(self, run_id, *, before=None, after=None, download=False):
        with closing(self._connect()) as db:
            # Read the run and its entries from the same snapshot if pruning
            # overlaps a request.
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM sync_runs WHERE id = ? AND started_at >= ?",
                             (run_id, self._cutoff())).fetchone()
            if row is None:
                return None
            sql = "SELECT seq, event FROM sync_run_events WHERE run_id = ?"
            if download:
                events = db.execute(sql + " ORDER BY seq", (run_id,)).fetchall()
                cursors = {}
            else:
                events, cursors = _page(db, sql, (run_id,), "seq", EVENTS_PER_PAGE, before, after)
                events.reverse()
        return {**dict(row), "execute": bool(row["execute"]), "truncated": bool(row["truncated"]),
                "events": [json.loads(event["event"]) for event in events], **cursors}


def format_sync_log(run):
    def timestamp(value):
        return datetime.fromtimestamp(value, UTC).isoformat(timespec="seconds")

    mode = "sync" if run["execute"] else "preview"
    lines = [f"SongMirror {mode}: {run['job']}",
             f"Started: {timestamp(run['started_at'])}", f"Status: {run['status']}", ""]
    if run["truncated"]:
        lines.extend(["Log truncated. The most recent entries are included below.", ""])
    for event in run["events"]:
        label = " ".join(part for part in (event["kind"], event["tag"]) if part)
        lines.append(f"{timestamp(event['ts'])} [{label}] {event['message']}")
    return "\n".join(lines) + "\n"
