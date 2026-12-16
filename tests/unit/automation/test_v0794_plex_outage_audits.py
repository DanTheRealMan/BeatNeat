"""0.7.94 (part A, F8): Plex outages pause the tranche; the post-write audits run in its receipt.

A three-hour Plex HTTP 503 outage failed a tranche at its plex step; the
spelling splits, Plex misfiles and contradicting approved copies of each group were found by
audits run by hand, hours later. Now a Plex outage pauses the job (``plex_unreachable``) and the
server resumes it when Plex answers (``tranche_plex_outage``), and the plex step reports the
audits of what the job wrote (``tranche_post_write_audits``), writing nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0782_tranche_jobs import Library

from beatneat.application.plex_integration import PlexIntegrationError, PlexUnavailableError
from beatneat.automation.runs import self_paused
from beatneat.automation.tranche_operations import TrancheOperations, _Stop, plex_outage


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "plex-outage")
    try:
        yield opened
    finally:
        opened.close()


def _outage() -> Exception:
    try:
        raise PlexUnavailableError("Plex answered HTTP 503", cause="http_503", attempts=3)
    except PlexUnavailableError as inner:
        try:
            raise ValueError("Plex connection test failed; verify the server.") from inner
        except ValueError as outer:
            return outer


def test_a_plex_outage_is_told_from_other_failures() -> None:
    assert plex_outage(_outage())
    assert plex_outage(PlexUnavailableError("timed out", cause="timeout"))
    assert not plex_outage(PlexIntegrationError("Plex refused the token"))
    assert not plex_outage(ValueError("Enable Plex integration in Settings"))
    assert not plex_outage("text")


def _plex_on(library: Library, monkeypatch: pytest.MonkeyPatch, **changes: Any) -> None:
    settings = library.service._settings().model_copy(
        update={
            "plex_enabled": True,
            "plex_sync_mode": "automatic",
            "tranche_pilot_size": 0,
            **changes,
        }
    )
    monkeypatch.setattr(library.service, "_settings", lambda: settings)


def _flaky_plex(
    library: Library, monkeypatch: pytest.MonkeyPatch, failures: int
) -> list[list[str]]:
    calls: list[list[str]] = []

    def plex_check(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        calls.append([str(path) for path in paths])
        if len(calls) <= failures:
            raise _outage()
        return {
            "items": [
                {"requested_path": str(path), "path": str(path), "status": "synchronized"}
                for path in paths
            ],
            "not_in_plex_folders": [],
        }

    monkeypatch.setattr(library.service, "plex_check", plex_check)
    return calls


def _written_until_plex(library: Library, monkeypatch: pytest.MonkeyPatch) -> str:
    """A job written with Plex off, stopped before its plex step, its items written (as the
    0.7.82 plex-step test does): the tranche id."""

    library.service.update_settings({"tranche_pilot_size": 0})

    def stop_at_plex(_self: Any, _context: Any) -> dict[str, Any]:
        raise _Stop("stopped")

    with monkeypatch.context() as patched:
        patched.setattr(TrancheOperations, "_step_plex", stop_at_plex)
        result = library.run(library.items()[:2])
    assert result["status"] == "paused" and result["step"] == "plex"
    with library.service.session_factory.begin() as session:
        session.execute(
            text("UPDATE tranche_job_items SET state = 'written' WHERE tranche_id = :id"),
            {"id": result["tranche_id"]},
        )
    return str(result["tranche_id"])


def _submit(library: Library, tranche_id: str) -> dict[str, Any]:
    return library.service.invoke(
        "operations.runs.submit",
        {"operation": "library.tranche.execute", "arguments": {"tranche_id": tranche_id}},
    )


def test_a_plex_outage_pauses_the_job_and_the_server_resumes_it_when_plex_answers(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    tranche_id = _written_until_plex(library, monkeypatch)
    _plex_on(library, monkeypatch)
    calls = _flaky_plex(library, monkeypatch, failures=1)
    run = _submit(library, tranche_id)

    assert run["status"] == "paused" and run["stop_reason"] == "plex_unreachable", run
    result = run["result"]
    assert result["status"] == "paused" and result["step"] == "plex"
    assert result["plex_unreachable"]["step"] == "plex"
    assert self_paused(result) == "plex_unreachable"
    assert {item["state"] for item in result["items"]} >= {"written"}  # items kept
    runs = library.service.operation_runs
    monkeypatch.setattr(runs, "_writes_accepted", lambda: True)
    monkeypatch.setattr(runs, "_plex_probe", lambda: False)

    waiting = runs.resume_unreachable_runs()

    assert waiting["resumed"] == [] and waiting["waiting"][0]["reason"] == "plex_unreachable"
    monkeypatch.setattr(runs, "_plex_probe", lambda: True)

    resumed = runs.resume_unreachable_runs()

    assert [entry["run_id"] for entry in resumed["resumed"]] == [run["run_id"]]
    finished = library.service.invoke("operations.runs.get", {"run_id": run["run_id"]})
    assert finished["status"] == "completed", finished
    assert finished["result"]["steps"]["plex"]["status"] == "completed"
    assert len(calls) == 2


def test_fail_keeps_the_0793_behaviour(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    tranche_id = _written_until_plex(library, monkeypatch)
    _plex_on(library, monkeypatch, tranche_plex_outage="fail")
    _flaky_plex(library, monkeypatch, failures=1)
    run = _submit(library, tranche_id)
    assert run["status"] == "failed", run
    assert "Plex connection test failed" in str(run["error"])


def test_failed_reads_while_plex_does_not_answer_pause_too(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    tranche_id = _written_until_plex(library, monkeypatch)
    _plex_on(library, monkeypatch)
    monkeypatch.setattr(
        library.service,
        "plex_check",
        lambda paths, **_kwargs: {"items": [], "errors": ["track read: Plex HTTP 503"]},
    )
    monkeypatch.setattr(library.service, "plex_answers", lambda: False)
    run = _submit(library, tranche_id)
    assert run["status"] == "paused" and run["stop_reason"] == "plex_unreachable", run


def _no_rewrites(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("a post-write audit never writes")

    for name in ("execute_spelling_splits_rewrite", "execute_approved_contradictions_rewrite"):
        monkeypatch.setattr(library.service, name, refuse)


def test_the_post_write_audits_are_in_the_receipt_and_write_nothing(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.service.update_settings({"tranche_pilot_size": 0})
    _no_rewrites(library, monkeypatch)

    result = library.run(library.items())

    assert result["status"] == "completed", result
    audits = result["receipt"]["audits"]
    assert set(audits) == {"spelling_splits", "approved_contradictions", "placeholders"}
    for name, document in audits.items():
        assert "error" not in document, (name, document)
        assert document["count"] >= 0 and isinstance(document["paths"], list)
    assert result["steps"]["plex"]["summary"]["status"] == "skipped"  # Plex is off here


def test_off_runs_no_audit(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    library.service.update_settings({"tranche_pilot_size": 0, "tranche_post_write_audits": "off"})
    result = library.run(library.items())
    assert result["status"] == "completed"
    assert result["receipt"]["audits"] is None


def test_an_audit_that_fails_is_reported_not_raised(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.service.update_settings({"tranche_pilot_size": 0})

    def broken(**_kwargs: Any) -> Any:
        raise RuntimeError("the audit broke")

    monkeypatch.setattr(library.service, "approved_placeholders_audit", broken)
    result = library.run(library.items())
    assert result["status"] == "completed"
    assert result["receipt"]["audits"]["placeholders"] == {"error": "RuntimeError: the audit broke"}
