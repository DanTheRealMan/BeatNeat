"""Recovery controls in the trial keep their actions and original evidence."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QWidget
from tests.ui.test_v08x_activity_workspace import _report

from beatneat.application.earlier_failures import EarlierFailure, EarlierFailureReport
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as msg
from beatneat.ui.earlier_failures_dialog import EarlierFailuresDialog
from beatneat.ui.home_recovery import server_recovery
from beatneat.ui.recovery_check_dialog import RecoveryCheckDialog
from beatneat.ui.toast import CompletionMessage, Toast
from beatneat.ui.window_banners import WindowBanners, _recovery_spec


@pytest.mark.parametrize(
    ("lang", "action", "mark"),
    [
        ("de", "Starten Sie den Server neu", "Als gelöst markieren"),
        ("fr", "Redémarrez le serveur", "Marquer comme résolu"),
        ("es", "Reinicia el servidor", "Marcar como resuelto"),
    ],
)
def test_recovery_window_uses_the_viewers_language(
    qtbot: Any, lang: str, action: str, mark: str
) -> None:
    # The worker has no catalog. Only the display thread knows the language.
    status = server_recovery(42, {"state": "failed", "summary": {"other_error": "hidden.mp3"}})
    assert "Restart the server" in status.text
    parent = QWidget()
    qtbot.addWidget(parent)
    with using_catalog(load_catalog(lang)):
        assert action in status.text and "hidden.mp3" not in status.text
        dialog = RecoveryCheckDialog(parent, ["a", "b"])
        qtbot.addWidget(dialog)
        assert dialog.windowTitle() == dialog.accessibleName() == msg.ACTIVITY_BANNER_RESOLVE()
        assert dialog.mark_button.text() == dialog.mark_button.accessibleName() == mark
        assert dialog.check_again_button.text() == msg.HOME_CHECK_AGAIN()
        assert dialog.review_button.text() == msg.ACTIVITY_BANNER_REVIEW()
        assert dialog.previous_button.text() != "Previous"
        assert dialog.next_button.text() != "Next"
        assert dialog.settle_button.text() != "Settle automatically"
        assert dialog.undo_button.text() != "Undo"
        assert dialog.operation_id == "a" and not dialog.mark_button.isEnabled()
    assert "Restart the server" in status.text


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_earlier_failures_keep_the_original_evidence(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, lang: str
) -> None:
    monkeypatch.setattr(EarlierFailuresDialog, "_check", lambda _self: None)
    with using_catalog(load_catalog(lang)):
        dialog = EarlierFailuresDialog(None, None)
        qtbot.addWidget(dialog)
        assert dialog.open_entry.text() == msg.HOME_RUN_ACTIVITY()
        assert dialog.next_page.text() == msg.LIBRARY_PAGE_NEXT()
        assert dialog.again.text() == dialog.again.accessibleName() == msg.HOME_CHECK_AGAIN()
        assert dialog.cancel.text() == msg.CANCEL()
        item = EarlierFailure("id", "Apply", "M:/Now.mp3", False, "uncertain", "Now {n}", "op")
        dialog._rows.put(item)
        dialog._show_results(
            "check",
            EarlierFailureReport({"waiting": 0, "uncertain": 1}, (item,), 1, 1),
        )
        assert dialog._selected() is item
        assert dialog.detail.text().endswith(f"M:/Now.mp3\n{msg.NOW()} · Now {{n}}")
        assert "uncertain." not in dialog.status.text()
        assert "1" in dialog.status.text() and "0" in dialog.status.text()


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_recovery_banner_actions_and_toasts_keep_their_targets(qtbot: Any, lang: str) -> None:
    calls = []

    def retry() -> None:
        calls.append("retry")

    def keep() -> None:
        calls.append("keep")

    with using_catalog(load_catalog(lang)):
        banner = _recovery_spec(_report(), keep, retry)
        assert "Transaction recovery" not in banner.title
        assert [a.label for a in banner.actions] == [
            msg.ACTIVITY_BANNER_RESOLVE(),
            msg.HOME_RUN_ACTIVITY(),
        ]
        cleanup = WindowBanners.repair_cleanup(
            SimpleNamespace(show=lambda spec: spec), 2, retry, keep
        )
        assert cleanup.actions[0].label == msg.HOME_TRY_NOW()
        assert cleanup.actions[1].label != "Keep both copies"
        cleanup.actions[1].callback()
        assert calls == ["keep"]

        toast = Toast(CompletionMessage("View", view=retry, undo=keep))
        qtbot.addWidget(toast)
        assert toast.view_button.text() == msg.HOME_VIEW()
        assert toast.undo_button.text() == msg.HOME_UNDO()
        assert toast.view_button.accessibleName() == f"{msg.HOME_VIEW()}: View"
        toast.update_message(CompletionMessage("{n}", view=retry, view_label="Custom", undo=keep))
        assert toast.view_button.text() == "Custom"
        assert toast.view_button.accessibleName() == "Custom: {n}"
        assert not toast.undo_button.accessibleName().startswith("Undo:")
        toast.view_button.click()
        assert calls == ["keep", "retry"]
