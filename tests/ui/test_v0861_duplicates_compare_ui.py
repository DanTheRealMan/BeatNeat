"""0.8.61: Duplicates' Compare when the automation server writes meanwhile, and its log.

A comparison saved while another process wrote the database is listed with words that say so
(instead of "Comparing failed"), and a comparison that fails is written to the diagnostic log
with the work, the error's class and its frames as file:line (T0971: never its message or a
library path). Driven against fake services.
"""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path
from typing import Any

import pytest
from tests.ui.lazy_pages import build_page
from tests.ui.test_v08xl_duplicates_refresh import FakeService, _group, _settle

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.logging import configure_logging
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    window.resize(1440, 900)
    build_page(window, Workspace.DUPLICATES)
    yield window
    window.close()


class _SavedComparison(FakeService):
    """A saved comparison during which another process wrote the database."""

    def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("audit", options))
        return {
            "items": [dict(group) for group in self.groups],
            "offset": 0,
            "next_offset": None,
            "compared": True,
            "stale": True,
            "changed_while_comparing": options.get("patterns") == "compare",
            "comparison_id": "c" * 32,
            "compared_at": "2026-11-27T16:10:00+00:00",
            "matching": len(self.groups),
            "summary": {"patterns": []},
        }


# T0971: a synthetic library path the diagnostic log must never copy.
LIBRARY_PATH = "C:/Music/Neon Atlas/Afterglow/First song.mp3"


class _FailingAudit(FakeService):
    def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("audit", options))
        raise OSError(2, "No such file or directory", LIBRARY_PATH)


def _use(window: MainWindow, service: FakeService, *, persistent: bool) -> None:
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks, service_factory=lambda: service, persistent_compare=persistent
    )
    window.navigation.setCurrentRow(Workspace.DUPLICATES)


def test_a_comparison_written_over_meanwhile_is_listed_and_says_so(
    window: MainWindow, qtbot: Any
) -> None:
    service = _SavedComparison([_group()])
    _use(window, service, persistent=True)
    workspace = window.duplicates_workspace
    controller = window.duplicates_controller

    # Opening Duplicates reads the saved comparison first.
    _settle(qtbot, lambda: not controller.busy())
    workspace.compare_again_button.click()
    _settle(qtbot, lambda: [name for name, _ in service.calls].count("audit") == 3)
    _settle(qtbot, lambda: not controller.busy())

    # 0.8.61: Start reads the paused comparison's checkpoint first (none here).
    assert [options.get("patterns") for _name, options in service.calls] == [
        "saved",
        "checkpoint",
        "compare",
    ]
    assert workspace.group_model.rowCount() == 1
    status = workspace.status_label.text()
    assert "The library changed during the comparison" in status
    assert "Compare again to refresh these results." in status
    assert "Comparing failed" not in status
    assert not workspace.error_banner.isVisibleTo(workspace)
    assert workspace.copies_pages.currentWidget() is workspace.compared_view

    # A later read of the same saved comparison (a filter, a page) keeps saying why.
    controller._read_saved_filters()
    _settle(qtbot, lambda: [name for name, _ in service.calls].count("audit") == 4)
    _settle(qtbot, lambda: not controller.busy())
    assert "The library changed during the comparison" in workspace.status_label.text()


def test_a_failed_comparison_is_in_the_diagnostic_log(
    window: MainWindow, qtbot: Any, tmp_path: Path
) -> None:
    log = tmp_path / "logs" / "beatneat.jsonl"
    log.parent.mkdir()
    service = _FailingAudit([_group()])
    _use(window, service, persistent=False)
    workspace = window.duplicates_workspace
    controller = window.duplicates_controller
    configure_logging(log_path=log)
    try:
        workspace.compare_button.click()
        _settle(qtbot, lambda: not controller.busy())
        _settle(qtbot, lambda: "could not be compared" in workspace.status_label.text())
    finally:
        configure_logging(log_path=None)

    written = log.read_text(encoding="utf-8")
    events = [json.loads(line) for line in written.splitlines() if line.startswith("{")]
    failed = [event for event in events if event.get("event") == "duplicates_job_failed"]
    assert len(failed) == 1
    entry = failed[0]
    assert entry["operation"] == "duplicates comparison"
    # OSError(2, ...) is a FileNotFoundError.
    assert entry["error_type"] == "FileNotFoundError" and entry["errno"] == 2
    # T0971: where it happened as file:line only; never the message, a traceback or a path.
    assert "message" not in entry and "traceback" not in entry
    frames = entry["frames"]
    assert frames and all(re.fullmatch(r"[\w.-]+\.py:\d+", frame) for frame in frames)
    assert frames[-1].startswith(f"{Path(__file__).name}:")
    assert any(frame.startswith("duplicates_controller.py:") for frame in frames)
    for leaked in ("Neon Atlas", "First song", "No such file"):
        assert leaked not in written


def test_a_cancelled_comparison_is_not_logged_as_a_failure(
    window: MainWindow, qtbot: Any, tmp_path: Path
) -> None:
    from tests.ui.test_v08xl_duplicates_refresh import _SlowAudit

    log = tmp_path / "logs" / "beatneat.jsonl"
    log.parent.mkdir()
    service = _SlowAudit([_group()])
    _use(window, service, persistent=False)
    workspace = window.duplicates_workspace
    controller = window.duplicates_controller
    # 0.8.61: Cancel asks first.
    controller._hooks = dataclasses.replace(controller._hooks, confirm_cancel=lambda _status: True)
    configure_logging(log_path=log)
    try:
        workspace.compare_button.click()
        _settle(qtbot, lambda: workspace.progress_bar.maximum() == 10_000)
        # 0.8.61 (job controls): the shared bar's Cancel, which asks first (job_choices).
        bar = controller.compare_job.bar
        bar.refresh()
        assert bar.cancel_button.isEnabled()
        with answer_with(cancel=True):
            bar.cancel_button.click()
        _settle(qtbot, lambda: not controller.busy())
    finally:
        configure_logging(log_path=None)

    assert workspace.status_label.text() == (
        "The comparison was cancelled and its progress discarded; nothing was changed."
    )
    text = log.read_text(encoding="utf-8") if log.exists() else ""
    assert "duplicates_job_failed" not in text
