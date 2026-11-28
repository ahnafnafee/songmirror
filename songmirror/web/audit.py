"""Record successful application changes by their registered route."""

import asyncio
import logging
import sqlite3


_ACTIONS = {
    ("PUT", "/api/settings"): ("settings", "updated"),
    ("POST", "/api/accounts"): ("account", "added"),
    ("PATCH", "/api/accounts/{account_id}"): ("account", "updated"),
    ("POST", "/api/accounts/{account_id}/config"): ("account", "updated"),
    ("POST", "/api/accounts/{account_id}/disconnect"): ("account", "disconnected"),
    ("DELETE", "/api/accounts/{account_id}"): ("account", "removed"),
    ("POST", "/api/syncs"): ("sync", "added"),
    ("PUT", "/api/syncs/{job_id}"): ("sync", "updated"),
    ("DELETE", "/api/syncs/{job_id}"): ("sync", "removed"),
    ("POST", "/api/sync/schedule"): ("sync", "updated"),
    ("PATCH", "/api/playlists/{provider}/{playlist_id}"): ("playlist", "updated"),
    ("DELETE", "/api/playlists/{provider}/{playlist_id}/tracks"): ("tracks", "removed"),
    ("PUT", "/api/links"): ("link", "updated"),
    ("DELETE", "/api/links/{link_id}"): ("link", "removed"),
    ("POST", "/api/transfers"): ("transfer", "queued"),
    ("POST", "/api/imports/{job_id}/create"): ("playlist", "queued"),
    ("PUT", "/api/playlist-backups/{account_id}"): ("backup", "updated"),
    ("DELETE", "/api/playlist-backups/{account_id}"): ("backup", "removed"),
    ("POST", "/api/playlist-backups/{account_id}/run"): ("backup", "queued"),
    ("DELETE", "/api/playlist-backups/{account_id}/snapshots/{filename}"): ("backup", "removed"),
}


class AuditMutations:
    def __init__(self, app, history):
        self.app = app
        self.history = history

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"PUT", "POST", "PATCH", "DELETE"}:
            return await self.app(scope, receive, send)

        async def audit_send(message):
            if message["type"] == "http.response.start" and 200 <= message["status"] < 300:
                # Use the route template, never the URL, path parameters, headers
                # or request/response body. An accepted queue request records
                # "queued" even when its background job eventually fails.
                entry = _ACTIONS.get((scope["method"], getattr(scope.get("route"), "path", "")))
                if entry is not None:
                    try:
                        await asyncio.to_thread(self.history.record_action, *entry)
                    except (OSError, sqlite3.Error):
                        logging.getLogger(__name__).exception("Could not record activity")
            await send(message)

        return await self.app(scope, receive, audit_send)
