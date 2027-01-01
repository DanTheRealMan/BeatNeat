"""Second independent check of 0.8.65's "one unreadable file" part: the nightly schedule.

Uses the overnight suite's synthetic library and its clock.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import overnight_measure_operations, tempo_key_batch
from beatneat.automation.overnight_measure_operations import state_store, tick

from .test_overnight_measure import ZONE, _nightly, library

__all__ = ["library"]

FIRST_NIGHT = datetime(2026, 12, 5, 2, 1, tzinfo=ZONE)
NEXT_NIGHT = datetime(2026, 12, 6, 2, 1, tzinfo=ZONE)


def _night_that_fails(library, monkeypatch: pytest.MonkeyPatch) -> tuple[dict, list[Path], Path]:
    """02:01: the nightly tempo and key run starts; the share drops after its first track."""

    service, seeded, _calls = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(overnight_measure_operations, "mood_available", lambda: False)
    monkeypatch.setattr(tempo_key_batch, "_CHECKPOINT_TRACKS", 1)
    _nightly(service)
    root = seeded.source_path.parent
    away = root.with_name("Disconnected")
    read: list[Path] = []

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        read.append(path)
        if len(read) == 2:
            root.rename(away)
            return TempoKeyMeasurement("decode_failed")
        return TempoKeyMeasurement("measured", 123.4, "F# minor", 45.0)

    monkeypatch.setattr(tempo_key_batch, "analyse_file", analyse)
    tick(service, now=FIRST_NIGHT)
    run = service.get_operation_run(state_store(service).load()["runs"]["tempo_key"])
    away.rename(root)
    assert run["status"] == "failed" and run["controls"]["continue"], run["error"]
    return run, read, root


def test_a_continued_nightly_run_the_user_paused_waits_for_the_user(library, monkeypatch) -> None:
    """The owner continues the failed nightly run in the day and pauses it. Their Pause waits
    for their Continue: the next night neither continues it nor starts another run beside it."""

    service, _seeded, _calls = library
    run, read, _root = _night_that_fails(library, monkeypatch)

    def pausing(path: Path, **_options: object) -> TempoKeyMeasurement:
        read.append(path)
        (latest,) = service.list_operation_runs(
            operation="library.tempo_key.batch.measure", limit=1
        )["runs"]
        service.pause_operation_run(latest["run_id"])
        return TempoKeyMeasurement("measured", 123.4, "F# minor", 45.0)

    monkeypatch.setattr(tempo_key_batch, "analyse_file", pausing)
    continued = service.resume_operation_run(run["run_id"])
    assert continued["status"] == "paused" and continued["stop_reason"] == "paused", continued
    before = len(read)

    night = tick(service, now=NEXT_NIGHT)
    assert night["status"] == "held", night
    assert len(read) == before
    assert state_store(service).load()["runs"]["tempo_key"] == continued["run_id"]


def test_home_shows_a_failed_nightly_run_that_can_continue(library, monkeypatch) -> None:
    """The nightly run fails at 2 AM on the server; the owner opens the window in the morning."""

    from beatneat.application.home_status import read_home_runtime

    service, seeded, _calls = library
    run, _read, _root = _night_that_fails(library, monkeypatch)
    runtime = read_home_runtime(
        service.session_factory, service._settings(), seeded.app_paths.database_path
    )
    assert run["run_id"] in [card.run_id for card in runtime.runs], runtime


@pytest.mark.allow_loopback
def test_the_server_offers_continue_and_start_over_to_a_read_only_window(
    library, monkeypatch
) -> None:
    """What the window sends the server for the failed nightly run, with the run's own document."""

    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app

    service, _seeded, _calls = library
    run, read, _root = _night_that_fails(library, monkeypatch)
    headers = {"Authorization": "Bearer fixture-verify-access"}
    with TestClient(create_api_app(service, api_token="fixture-verify-access")) as client:
        url = "/v1/operations/runs"
        seen = client.get(f"{url}/{run['run_id']}", headers=headers).json()
        assert seen["status"] == "failed" and seen["controls"]["continue"], seen
        assert "reachable" in seen["error"]["message"]
        # A fresh Measure submits only the chosen scope. Settings and missing-file
        # counts belong to the paused run and may not be supplied by a client.
        forged = client.post(
            f"{url}/submit",
            headers=headers,
            json={"operation": run["operation"], "arguments": seen["arguments"]},
        )
        assert forged.status_code == 422
        fresh = client.post(
            f"{url}/submit",
            headers=headers,
            json={
                "operation": run["operation"],
                "arguments": {"scope": seen["arguments"]["scope"]},
            },
        )
        assert fresh.status_code < 300, fresh.text
        over = client.get(f"{url}/{fresh.json()['run_id']}?wait_seconds=10", headers=headers).json()
        # Start over keeps the nightly scope: only the tracks still without a measurement.
        assert over["status"] == "completed" and over["result"]["total"] == 2, over["result"]
        assert len(read) == 4
        went_on = client.post(f"{url}/{run['run_id']}/resume", headers=headers, json={})
        assert went_on.status_code < 300, went_on.text
