"""The accuracy report and the refit on every interface: the catalog, runs, HTTP, MCP and CLI,
the monthly schedule on the API server and the writer rule (temporary databases only)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from scripts.operation_reference import area_of
from tests.accuracy_report_fixtures import Track, build_library

from beatneat.application.evidence_confidence import default_model
from beatneat.automation import interface_map
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths, UserSettings

OPERATIONS = {
    "library.accuracy_report.run": ("none", True),
    "library.accuracy_report.latest": ("none", False),
    "library.accuracy_report.history": ("none", False),
    "library.evidence_confidence.refit.preview": ("none", True),
    "library.evidence_confidence.refit.execute": ("preview_id", True),
    "library.evidence_confidence.refit.undo": ("operation_id", True),
}


def test_configured_refit_minimum_has_a_floor_for_five_fold_validation() -> None:
    with pytest.raises(ValidationError, match="greater than or equal to 100"):
        UserSettings(confidence_refit_min_examples=99)
    assert UserSettings(confidence_refit_min_examples=100).confidence_refit_min_examples == 100


def test_the_operations_are_catalogued_with_their_safety_and_reach_every_surface() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    tools = interface_map.mcp_tools_by_operation()
    routes = interface_map.http_routes_by_operation()
    for name, (confirmation, writes) in OPERATIONS.items():
        capability = catalog[name]
        assert capability.confirmation == confirmation, name
        assert capability.mutates_database is writes, name
        assert not capability.mutates_media and not capability.uses_network, name
        assert area_of(name) == "Processing and research operations", name
        assert name in tools and name in routes, name
        # Plain names only: no rule codes and no release numbers in the descriptions.
        assert re.search(r"\([a-z]{1,3}\)|0\.\d+\.\d+", capability.summary) is None, name
    assert routes["library.accuracy_report.latest"] == ["GET /v1/library/accuracy-report/latest"]
    assert routes["library.evidence_confidence.refit.execute"] == [
        "POST /v1/library/evidence-confidence/refit/execute"
    ]
    for name in ("library.accuracy_report.run", "library.evidence_confidence.refit.preview"):
        spec = RUN_SPECS[name]
        assert (spec.hooks, spec.stop, spec.resume, spec.resume_after_stop) == (
            "checkpoint",
            "between_items",
            "all",
            True,
        )


def _service(tmp_path: Path, factory: Any) -> AutomationService:
    bind = factory.kw["bind"]
    database = tmp_path / "accuracy.sqlite3"
    return AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
        engine=bind,
        session_factory=factory,
    )


def test_run_latest_history_and_the_refit_through_invoke_and_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    factory = build_library(
        tmp_path,
        [*(Track() for _ in range(60)), *(Track(outcome="title") for _ in range(60))],
        now=now,
    )
    service = _service(tmp_path, factory)
    monkeypatch.setattr(service, "_settings", lambda: UserSettings())
    try:
        latest = service.invoke("library.accuracy_report.latest", {})
        assert latest["report"] is None and latest["reports"] == 0
        assert latest["schedule"]["schedule"] == "monthly"
        assert latest["settings"] == {
            "day": 1,
            "time": "04:00",
            "window_days": 30,
            "threshold_percent": 95,
            "refit_rule": "interval_below",
            "minimum_sample": 30,
        }
        assert latest["model"] == default_model().name
        run = service.submit_operation_run("library.accuracy_report.run", {}, transport="test")
        saved = service.get_operation_run(run["run_id"], wait_seconds=30)
        assert saved["status"] == "completed", saved
        assert saved["progress"]["total"] == 120 and saved["progress"]["done"] == 120
        report = saved["result"]["report"]
        assert report["confident"]["count"] == 120 and report["falls_behind"] is True
        latest = service.invoke("library.accuracy_report.latest", {})
        assert latest["report"]["id"] == report["id"]
        assert latest["refit"]["operation"] == "library.evidence_confidence.refit.preview"
        history = service.invoke("library.accuracy_report.history", {"limit": 5})
        assert history["count"] == 1 and history["items"][0]["right"] == 60
        with pytest.raises(ValueError):
            service.invoke("library.accuracy_report.history", {"limit": 0})

        monkeypatch.setattr(
            service,
            "_settings",
            lambda: UserSettings(
                accuracy_report_min_decisions=20, confidence_refit_min_examples=121
            ),
        )
        assert (
            service.invoke("library.accuracy_report.latest", {})["settings"]["minimum_sample"] == 20
        )
        with pytest.raises(ValueError, match="at least 121 decided proposals"):
            service.invoke("library.evidence_confidence.refit.preview", {})
        monkeypatch.setattr(
            service,
            "_settings",
            lambda: UserSettings(
                accuracy_report_min_decisions=20, confidence_refit_min_examples=100
            ),
        )
        preview = service.invoke("library.evidence_confidence.refit.preview", {})
        assert preview["stored"] is True and preview["examples"] == 120
        applied = service.invoke(
            "library.evidence_confidence.refit.execute",
            {"confirmation_id": preview["confirmation_id"]},
        )
        assert applied["model"] == preview["model"]
        # The refresh follows the active model.
        refresh = service.invoke("library.evidence_confidence.refresh", {"count_only": True})
        assert refresh == {"selected": 240}
        assert service.invoke("library.accuracy_report.latest", {})["refit"] is None
        undone = service.invoke(
            "library.evidence_confidence.refit.undo", {"operation_id": applied["operation_id"]}
        )
        assert undone["model"] == default_model().name
    finally:
        service.close()
        factory.kw["bind"].dispose()


def test_a_window_that_cannot_write_is_refused(tmp_path: Path) -> None:
    factory = build_library(tmp_path, [Track()])
    service = _service(tmp_path, factory)
    service.derived_writes_gate = lambda: False
    try:
        for name, arguments in (
            ("library.accuracy_report.run", {}),
            ("library.evidence_confidence.refit.preview", {}),
            ("library.evidence_confidence.refit.execute", {"confirmation_id": "a" * 32}),
            ("library.evidence_confidence.refit.undo", {"operation_id": "a" * 32}),
        ):
            with pytest.raises(ValueError, match="background server"):
                service.invoke(name, arguments)
        # Reading needs no writer.
        assert service.invoke("library.accuracy_report.latest", {})["report"] is None
    finally:
        service.close()
        factory.kw["bind"].dispose()


def test_the_api_server_submits_one_report_a_month(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = build_library(tmp_path, [Track()])
    service = _service(tmp_path, factory)
    service.update_check_start_delay_seconds = 60.0
    settings = UserSettings(
        update_check_schedule="on_request",
        accuracy_report_schedule="off",
        accuracy_report_day=3,
        accuracy_report_time="05:30",
    )
    monkeypatch.setattr(service, "_settings", lambda: settings)
    monkeypatch.setattr(service, "_writes_accepted_for_runs", lambda: True)
    local = datetime(2026, 12, 3, 5, 40).astimezone()
    try:
        service.start_update_scheduler()
        monitor = service.accuracy_report_monitor
        assert monitor is not None
        monkeypatch.setattr(monitor, "_now", lambda: local)
        assert monitor.step().reason == "off"
        settings = settings.model_copy(update={"accuracy_report_schedule": "monthly"})
        assert monitor.step().reason == "scheduled"
        assert monitor.step().reason == "waiting"
        run_id = monitor._store.load()["last_run_id"]
        saved = service.get_operation_run(run_id, wait_seconds=30)
        assert saved["status"] == "completed" and saved["transport"] == "schedule"
        assert saved["result"]["stored"] is True
        # The next month is due on its first day; a refit is never submitted.
        monkeypatch.setattr(monitor, "_now", lambda: local + timedelta(days=31))
        assert monitor.step().reason == "scheduled"
        runs = service.operation_runs.list_runs(
            operation="library.evidence_confidence.refit.preview"
        )
        assert int(runs.get("total") or 0) == 0
    finally:
        service.close()
        factory.kw["bind"].dispose()


def test_the_cli_reaches_the_operations_through_the_generic_call() -> None:
    from beatneat.cli import build_parser

    arguments = build_parser().parse_args(
        ["automation", "call", "library.accuracy_report.latest", "--input", "{}"]
    )
    assert arguments.operation == "library.accuracy_report.latest"
