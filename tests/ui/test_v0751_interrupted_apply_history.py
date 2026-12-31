"""Desktop History: an Apply interrupted at its intent is explained and reconciled (0.7.51)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QItemSelectionModel
from tests.integration.test_v0751_interrupted_apply_recovery import (
    _interrupted,
    _portable_verified_delete_now,
)

from beatneat.ui.main_window import MainWindow


def test_history_explains_and_reconciles_an_interrupted_apply(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage="prefix", close=True)
    window = MainWindow(case.store._session_factory)
    qtbot.addWidget(window)
    notices: list[str] = []
    monkeypatch.setattr(
        window, "show_startup_notice", lambda _title, message, **_kwargs: notices.append(message)
    )
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda _title, message: notices.append(message)
    )

    window.history_controller.reload_recovery_attention_history()

    assert window.history_controller.recovery_attention_model.rowCount() == 1
    assert (
        window.history_controller.recovery_attention_model.item(0, 1).text()
        == "Interrupted before promotion"
    )
    assert (
        "moves its incomplete staged copy"
        in window.history_controller.recovery_attention_model.item(0, 6).text()
    )
    window.history_controller.recovery_attention_table.selectionModel().select(
        window.history_controller.recovery_attention_model.index(0, 0),
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )
    assert window.history_controller.reconcile_recovery_inventory_button.isEnabled()
    assert (
        "close a change that never wrote the file"
        in window.history_controller.recovery_resolution_guidance.text()
    )

    # Off Windows the handle-bound delete fails closed; the recovery tests' portable stand-in.
    _portable_verified_delete_now(monkeypatch)
    window.history_controller.reconcile_recovery_inventory_button.click()

    assert notices and "1 interrupted Apply recorded as not promoted" in notices[-1]
    assert window.history_controller.recovery_attention_model.rowCount() == 0
    assert not case.manifest.staging_path.exists()
