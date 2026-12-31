"""The live operation document, CLI and desktop all consume the same evidence."""

from unittest.mock import Mock

from beatneat.automation.runs import RUN_SPECS, _RunState, spec_of
from beatneat.automation.runs_client import WAIT_SLICE_SECONDS, progress_line
from beatneat.automation.service import _CAPABILITIES, AutomationService


def run_for(operation: str) -> _RunState:
    return _RunState(
        run_id="example",
        operation=operation,
        spec=spec_of(operation),
        lane=None,
        transport="cli",
        arguments={},
        items=[],
        segment=1,
        submitted_at="",
        status="running",
        clock=lambda: 0.0,
        started_monotonic=0.0,
    )


def test_each_run_reports_time_and_explains_silence_even_without_positions() -> None:
    for operation in sorted(set(RUN_SPECS) | {item.name for item in _CAPABILITIES}):
        state = run_for(operation)
        now = 0.0
        last = ""
        for second in (0, 3, 7, 11, 15, 19, 23):
            now = float(second)
            state.clock = state.scope.clock = lambda now=now: now
            progress = state.progress_document()
            line = progress["line"]
            assert line and last != line and "%" not in line, operation
            assert progress["elapsed_seconds"] == second
            assert progress["events"] == 0 and not progress["last_event_at"]
            if second >= 15:
                assert f"No news for {second} seconds" in line
                assert progress["quiet_seconds"] == second
            last = line


def test_every_operation_names_terminal_states_and_waits_during_control_requests() -> None:
    for operation in sorted(set(RUN_SPECS) | {item.name for item in _CAPABILITIES}):
        state = run_for(operation)
        for status, control, word in (
            ("queued", None, "Waiting"),
            ("running", "pause", "Pausing"),
            ("running", "cancel", "Cancelling"),
        ):
            state.status, state.control = status, control
            last = ""
            for second in (3, 7, 11):
                state.clock = state.scope.clock = lambda second=second: float(second)
                line = state.progress_document()["line"]
                assert word in line and last != line, (operation, status, line)
                last = line
        state.control = None
        for status in ("paused", "interrupted", "cancelled", "failed", "completed", "refused"):
            state.status = status
            assert status in state.progress_document()["line"].lower(), (operation, status)


def test_cli_never_hides_a_slow_runs_line_for_five_seconds() -> None:
    assert WAIT_SLICE_SECONDS < 5


def test_artist_operation_dispatches_both_hooks_and_cli_uses_the_same_line() -> None:
    state = run_for("plex.artists.audit")
    service = Mock(spec=AutomationService)
    service.writer_readiness = None
    service.audit_plex_artists.return_value = {"items": []}
    AutomationService.invoke(service, state.operation, {"query": "Example"}, controls=state)
    options = service.audit_plex_artists.call_args.kwargs
    assert state.spec.stop == "between_items"
    assert state.spec.resume_after_stop
    options["progress"](100, None, "track_membership_page")
    server = state.progress_document()
    assert server["unit_name"] == "tracks"
    assert "track_membership_page" not in server["line"]
    options["progress"](12_345, None, "Example")
    progress = state.progress_document()
    assert progress["done"] == 12_345 and progress["total"] is None
    assert "12,345" in progress["line"] and "Example" in progress["line"]
    assert "Plex" in progress["line"]
    options["progress"](12_346, 300_000, "Example")
    progress = state.progress_document()
    assert progress["line"] in progress_line({"progress": progress, "status": "running"})
    assert "12,346 of 300,000" in progress["line"]
    state.control = "cancel"
    assert options["is_cancelled"]() and state.stop_observed


def test_lane_wait_names_the_other_job_and_does_not_restart_on_poll() -> None:
    state = run_for("plex.artists.audit")
    state.status = "queued"
    state.started_monotonic = None
    now = 0.0
    state.scope.clock = state.clock = lambda: now
    conflict = {"conflicts": [{"operation": "plex.artists.repair.execute", "run_id": "other"}]}
    state.waiting(conflict)
    state.progress_document()
    now = 22
    state.waiting(conflict)
    progress = state.progress_document()
    assert "Repairing Plex artists" in progress["line"] and "22 seconds" in progress["line"]
    assert progress["waiting_seconds"] == 22 and "No news" not in progress["line"]
    state.waiting(None)
    state.status = "running"
    assert "Repairing" not in state.progress_document()["line"]


def test_silent_known_count_keeps_position_and_never_rounds_up_to_complete() -> None:
    state = run_for("plex.artists.audit")
    now = 0.0
    state.scope.clock = state.clock = lambda: now
    state.progress_document()
    now += 4
    state.position_progress(299_999, 300_000, "Example")
    assert state.progress_document()["percent"] < 100
    now += 45
    progress = state.progress_document()
    assert progress["eta_seconds"] is None
    assert "No news for 45 seconds" in progress["line"]
    assert "299,999" in progress["line"] and "Example" in progress["line"]


def test_plex_page_estimate_never_overrides_the_shared_line() -> None:
    state = run_for("plex.sync.execute")
    state.position_progress(56, 100, "Reading Plex · 56/100 · ETA calculating")
    text = state.progress_document()["line"]
    assert "Reading Plex" in text and "56%" in text
    assert "calculating" not in text and "56/100" not in text
