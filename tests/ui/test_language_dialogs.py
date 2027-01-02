"""Draft button labels must never choose or authorize the action."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox, QPushButton
from scripts.language_trial import preview_language

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import job_choices
from beatneat.ui import review_messages as words
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.help_cards import default_settings
from beatneat.ui.write_confirmation import (
    DIALOG_MIN_WIDTH,
    ChangeRow,
    StructuredWriteDialog,
    WriteConfirmationSpec,
)


@pytest.mark.parametrize("theme", ["light", "midnight"])
@pytest.mark.parametrize("tag", ["de", "fr", "es", "pseudo"])
def test_write_buttons_keep_their_actions_and_fit(
    qtbot: Any, qapp: Any, theme: str, tag: str
) -> None:
    register_bundled_fonts()
    with using_catalog(load_catalog(tag)):
        spec = WriteConfirmationSpec(
            words.APPLY_TITLE(n=2),
            "Synthetic",
            tuple(ChangeRow(name, "Title", "A", "B", file=name) for name in ("1.mp3", "2.mp3")),
            (words.CHECK_FIRST(),),
            extra_details="A & B",
            problems=("A < B",),
            details_problem="A < B",
            required_acknowledgement="A + B",
        )
        dialog = StructuredWriteDialog(spec)
        qtbot.addWidget(dialog)
        dialog.setStyleSheet(appearance_stylesheet(theme, default_settings().font_size))
        dialog.show()
        panel = dialog.panel
        assert panel.cancel_button.text() == words.CANCEL()
        assert panel.confirm_button.text() == spec.title
        assert not panel.confirm_button.isEnabled()
        assert not panel.confirm_button.autoDefault()
        assert not panel.confirm_button.isDefault()
        assert "A + B" in panel.blocked_reason()
        assert panel.confirm_button.toolTip() == panel.blocked_reason()
        assert not panel.blocked_reason().startswith("Tick ")
        dialog._confirm_from_keyboard()
        assert dialog.isVisible()
        assert panel.more_button.text() != "&More"
        assert (
            panel.more_button.palette().buttonText().color()
            == panel.steps_toggle.palette().buttonText().color()
        )
        assert panel.more_button.shortcut().toString() == "Alt+M"
        assert not panel.more_button.accessibleName().startswith("More:")
        assert "Show the list" not in panel.problems_label.text()
        assert "A &lt; B" in panel.problems_label.text()
        panel.problems_label.linkActivated.emit("more")
        assert panel.extra_details.isVisible() and panel.extra_details.toPlainText() == "A & B"
        panel.steps_toggle.click()
        assert panel.steps_label.isVisible()
        assert panel.steps_toggle.accessibleName() != "Hide how this is done"
        panel.steps_toggle.click()
        assert panel.steps_toggle.accessibleName() == words.HOW_A11Y()
        show = panel.show_all_button
        assert "Show every change" not in show.text() and "2" in show.text()
        show.click()
        assert "Hide every change" not in show.text() and "2" in show.text()
        assert panel.change_list.isVisible()
        show.click()
        assert not panel.change_list.isVisible()
        panel.acknowledgement_box.click()
        assert panel.confirm_button.isEnabled()
        assert not panel.confirm_button.toolTip()
        for width in (1500, DIALOG_MIN_WIDTH):
            dialog.resize(width, 760)
            qapp.processEvents()
            assert dialog.width() == width
            for control in (
                panel.cancel_button,
                panel.confirm_button,
                panel.more_button,
                panel.steps_toggle,
                show,
            ):
                assert control.width() >= control.sizeHint().width(), control.text()
        qtbot.keyClick(panel.confirm_button, Qt.Key.Key_Return)
        assert dialog.isVisible()
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        assert dialog.result() == QDialog.DialogCode.Rejected and not dialog.isVisible()


@pytest.mark.parametrize("tag", ["de", "fr", "es"])
def test_batch_restore_and_legacy_cancel(
    qtbot: Any, qapp: Any, monkeypatch: pytest.MonkeyPatch, tag: str
) -> None:
    from beatneat.ui import review_apply_controller as review

    # No library: the question names the files, and no tag values that were recorded for them.
    window = Mock(_safe_mode=False, _session_factory=None)
    window._has_active_job.return_value = False
    window.track_menu_controller.server_change_blocker.return_value = None
    window.writer_lease_controller.server_click.return_value = False
    window.writer_lease_controller.tool_server_holder.return_value = None
    window._user_settings.media_server_navidrome.enabled = False
    receipt = Mock()
    receipt.operation_id = "synthetic"
    receipt.plan.companions = receipt.plan.playlist_edits = ()
    receipt.plan.moves_files_along = False
    receipt.member_receipts = [
        Mock(source_path=Path("Paper Moons", name), target_path=Path("Paper Moons", name))
        for name in ("1.mp3", "2.mp3")
    ]
    for member in receipt.member_receipts:
        member.manifest.managed_values.lyrics = None
    ask = Mock(return_value=False)
    monkeypatch.setattr(review, "confirm_write", ask)
    monkeypatch.setattr(review, "may_change_song_identity", lambda _: False)
    controller = SimpleNamespace(_window=window)
    review.ReviewApplyController._undo_bulk_receipt(controller, receipt)
    assert ask.call_args.args[1].confirm_label == "Put back 2 files"
    with preview_language(qapp, tag):
        review.ReviewApplyController._undo_bulk_receipt(controller, receipt)
        spec: WriteConfirmationSpec = ask.call_args.args[1]
        assert "2" in spec.confirm_label and spec.confirm_label != "Put back 2 files"
        dialog = StructuredWriteDialog(spec)
        qtbot.addWidget(dialog)
        stock = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        qtbot.addWidget(stock)
        cancel = dialog.panel.cancel_button
        assert cancel.text() == stock.button(QDialogButtonBox.StandardButton.Cancel).text()
        assert cancel.text() == words.CANCEL()
        assert dialog.panel.confirm_button.text() == spec.confirm_label
        # The last one first, each by its folder and name (0.9.10).
        assert [row.track for row in spec.rows] == [
            str(Path("Paper Moons", name)) for name in ("2.mp3", "1.mp3")
        ]


@pytest.mark.parametrize("tag", ["de", "fr", "es"])
def test_job_questions_preserve_defaults_and_roles(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tag: str
) -> None:
    def choose(box: QMessageBox) -> int:
        keep = box.findChild(QPushButton, "jobCancelKeepButton")
        if keep is not None:
            assert box.defaultButton() is box.escapeButton() is keep
            assert keep.text() != "Keep it"
            cancel = box.findChild(QPushButton, "jobCancelConfirmButton")
            assert cancel.text() != "Cancel the job"
            assert box.buttonRole(cancel) == QMessageBox.ButtonRole.DestructiveRole
            keep.setText(cancel.text())
            keep.click()
        else:
            resume = box.findChild(QPushButton, "jobStartContinueButton")
            again = box.findChild(QPushButton, "jobStartOverButton")
            later = box.findChild(QPushButton, "jobStartNotNowButton")
            assert box.defaultButton() is resume and box.escapeButton() is later
            assert "3" in resume.text() and "11" in resume.text()
            assert not resume.text().startswith("Continue from ")
            assert later.text() != "Not now" and again.text() != "Start over"
            assert box.buttonRole(again) == QMessageBox.ButtonRole.DestructiveRole
            resume.setText(again.text())
            resume.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", choose)
    with preview_language(qapp, tag):
        assert not job_choices.confirm_cancel(None, "Synthetic", writes_files=True)
        assert job_choices.start_choice(None, "Synthetic", done=3, total=11) == "continue"
        unknown = job_choices.start_question("Synthetic", done=1, total=None)
        assert "1" in unknown.continue_label and "files" not in unknown.continue_label
        custom = job_choices.start_question("Synthetic", done=3, total=11, unit="a + b")
        assert "a + b" in custom.continue_label


@pytest.mark.parametrize("tag", ["de", "fr", "es"])
def test_worker_previews_get_separate_approval_and_write_labels_in_the_ui(
    monkeypatch: pytest.MonkeyPatch, tag: str
) -> None:
    from beatneat.ui import server_review_apply as server

    presenter = Mock(_queue_preview=None, _approval_recorded=False)
    ask = Mock(return_value=False)
    monkeypatch.setattr(server, "confirm_write", ask)
    with using_catalog(load_catalog(tag)):
        for phase, name in (("approval_preview", "Approve"), ("preview", "Apply changes")):
            spec = WriteConfirmationSpec("Synthetic", "", (), (), confirm_label=name)
            preview = SimpleNamespace(confirmation=spec, unread_moves=(), grouped=False)
            server.ServerReviewApply._finished(presenter, phase, preview)
            shown = ask.call_args.args[1]
            assert shown.confirm_label != name
            assert (shown.confirm_label == words.APPROVE()) == (phase == "approval_preview")
            assert spec.confirm_label == name
            presenter._task.start.assert_not_called()
