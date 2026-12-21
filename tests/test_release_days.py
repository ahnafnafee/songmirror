"""CLI, job configuration and track metadata for the release window."""
import datetime

import pytest
from fastapi import HTTPException

from songmirror.engine.config import parse_args
from songmirror.engine.spotify_cookie import _normalized_content_tracks
from songmirror.engine.spotify import _playlist_item_tracks
from songmirror.engine.targets.apple import _normalized_playlist_track
from songmirror.engine.targets.base import _normalize, _release_window
from songmirror.web.routers.syncs import _job_from


def test_release_days_optional_and_validated():
    assert parse_args([]).release_days is None
    assert parse_args(["--release-days", "14"]).release_days == 14
    with pytest.raises(SystemExit):
        parse_args(["--release-days", "0"])
    assert _job_from({}).release_days is None
    assert _job_from({"release_days": 14}).release_days == 14
    for invalid in (0, -1, 0.5, True, "bad"):
        with pytest.raises(HTTPException) as error:
            _job_from({"release_days": invalid})
        assert error.value.status_code == 422


def test_source_release_date_survives_normalization():
    spotify = _playlist_item_tracks([{
        "track": {"id": "t", "name": "Title", "album": {"release_date": "2026-12-05"}},
    }])[0]
    apple = _normalized_playlist_track({
        "id": "t", "attributes": {"name": "Title", "releaseDate": "2026-12-05"},
    })
    assert spotify["release_date"] == _normalize(apple, "apple")["release_date"] == "2026-12-05"


def test_spotify_web_date_precision_is_respected():
    tracks = _normalized_content_tracks([
        {"itemV2": {"data": {
            "uri": "spotify:track:0123456789abcdefghijkl", "name": "Track",
            "albumOfTrack": {"date": {"isoString": "2026-01-01T00:00:00Z", "precision": precision}},
        }}}
        for precision in ("DAY", "MONTH", "YEAR")
    ])
    assert [t.get("release_date") for t in tracks] == ["2026-01-01T00:00:00Z", None, None]


def test_release_window_rejects_missing_partial_and_invalid_dates(monkeypatch):
    logs = []
    monkeypatch.setattr("songmirror.engine.targets.base.log_note",
                        lambda message, tag: logs.append(message))
    dates = ["2026", "2026-11", "2026-11-31", None, "2026-12-05T10:00:00Z"]
    items = [(i, {"release_date": date, "added_at": "2026-12-05"}) for i, date in enumerate(dates)]
    assert _release_window(items, 1, datetime.date(2026, 12, 5), "test") == [4]
    assert "4 with missing" in logs[0]
