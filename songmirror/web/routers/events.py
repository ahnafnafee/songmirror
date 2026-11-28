"""Live sync events and completed-pass history."""

import asyncio
import json
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from ...services.activity_history import format_sync_log

router = APIRouter()
_PRIVATE = {"Cache-Control": "no-store"}
RunId = Annotated[int, Path(ge=1, le=2**63 - 1)]
Cursor = Annotated[int | None, Query(ge=1, le=2**63 - 1)]


def _validate_cursor(before, after):
    if before is not None and after is not None:
        raise HTTPException(status_code=422, detail="Use only one pagination cursor")


@router.get("/api/sync-history")
def sync_history(request: Request, before: Cursor = None, after: Cursor = None):
    _validate_cursor(before, after)
    current = request.app.state.sync.active_history() if before is None and after is None else None
    page = request.app.state.activity_history.list(before=before, after=after)
    if current and any(run["started_at"] == current["started_at"] for run in page["runs"]):
        current = None
    page["current"] = current
    return JSONResponse(page, headers=_PRIVATE)


def _sync_run(request, run_id, **options):
    run = request.app.state.activity_history.get(run_id, **options)
    if run is None:
        raise HTTPException(status_code=404, detail="Sync run not found")
    return run


@router.get("/api/sync-history/{run_id}")
def sync_run(request: Request, run_id: RunId, before: Cursor = None, after: Cursor = None, warnings: bool = False):
    _validate_cursor(before, after)
    return JSONResponse(_sync_run(request, run_id, before=before, after=after, warnings=warnings), headers=_PRIVATE)


@router.get("/api/sync-history/{run_id}/log")
def download_sync_log(request: Request, run_id: RunId):
    run = _sync_run(request, run_id, download=True)
    return PlainTextResponse(format_sync_log(run), headers={
        **_PRIVATE, "Content-Disposition": f'attachment; filename="songmirror-sync-{run_id}.log"',
    })


@router.get("/api/audit-log")
def audit_log(request: Request, before: Cursor = None, after: Cursor = None):
    _validate_cursor(before, after)
    return JSONResponse(request.app.state.activity_history.audit_page(before=before, after=after), headers=_PRIVATE)


def _fmt(event) -> str:
    return f"data: {json.dumps(asdict(event))}\n\n"


@router.get("/events")
async def events(request: Request):
    bus = request.app.state.bus
    auth = request.app.state.profile_auth
    try:
        q = bus.subscribe()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    async def gen():
        try:
            yield ": connected\n\n"  # flush headers immediately
            for e in bus.recent():  # backfill the current/last pass
                if auth.enabled and not auth.signed_in(request):
                    return
                yield _fmt(e)
            # Poll disconnect each second so a closed browser is noticed promptly
            # (blocking on q.get for long would strand the generator).
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(q.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    event = None
                if auth.enabled and not auth.signed_in(request):
                    return
                yield _fmt(event) if event is not None else ": keep-alive\n\n"
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream")
