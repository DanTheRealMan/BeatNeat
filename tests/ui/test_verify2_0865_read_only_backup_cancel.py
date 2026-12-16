"""Last-check probe (0.8.65): a cancelled backup, across two processes."""

from __future__ import annotations

import time
from typing import Any

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton
from tests.ui.test_v0865_owner_writer import (  # noqa: F401
    OwnerSetup,
    confirmed,
    library,
    setup,
)

from beatneat.application import database_maintenance
from beatneat.application.maintenance_activity import MAINTENANCE_SCOPE
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.job_choices import answer_with

pytestmark = [pytest.mark.allow_loopback, pytest.mark.timeout(240)]


@pytest.mark.parametrize("route", ["cancel", "close"])
def test_a_cancelled_backup_leaves_nothing_and_is_recorded_once(
    setup: OwnerSetup,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    folder = setup.seeded.root / "operator copies"
    folder.mkdir()
    target = folder / "operator-backup.sqlite3"
    target.write_bytes(b"the owner's earlier backup")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(target), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(database_maintenance, "_COPY_BATCH_PAGES", 8)
    real = database_maintenance._check_cancelled

    def slow(cancelled: Any) -> None:
        time.sleep(0.01)
        real(cancelled)

    monkeypatch.setattr(database_maintenance, "_check_cancelled", slow)
    with setup.desktop() as window:
        window.settings_controls.database_backup_button.click()
        status = window.settings_controls.database_maintenance_status
        setup.qtbot.waitUntil(lambda: "Copying the database · " in status.text(), timeout=15_000)
        job = window.maintenance_controller.job
        assert any(item.suffix == ".tmp" for item in folder.iterdir())
        assert job.progress.total
        if route == "cancel":
            buttons = window.findChildren(QPushButton, "databaseMaintenanceJobCancelButton")
            # The buttons appear with the bar's next refresh, after the first status line.
            setup.qtbot.waitUntil(
                lambda: not buttons[0].isHidden() and buttons[0].parent().target is job,
                timeout=5_000,
            )
            assert buttons and all(button.isEnabled() for button in buttons)
            with answer_with(cancel=True) as asked:
                buttons[0].click()
            assert len(asked) == 1
        else:
            window.close()
        setup.qtbot.waitUntil(lambda: not job.active(), timeout=15_000)

    assert [item.name for item in folder.iterdir()] == [target.name]
    assert target.read_bytes() == b"the owner's earlier backup"
    events = [
        item
        for item in WorkflowActivityEventStore(setup.sessions).list_recent()
        if item.source_path == f"{MAINTENANCE_SCOPE}{target}"
    ]
    assert [item.event_type for item in events] == ["CANCELLED", "STARTED"]
    assert len({item.operation_id for item in events}) == 1
    assert not setup.desktop_writes
