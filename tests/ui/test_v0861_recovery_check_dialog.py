"""0.8.61: the recovery notice names the files and opens Check and resolve.

"Interrupted changes need attention" listed two files without a way to fix them. The
window banner and Home's Configuration and health now name the files and offer Check and resolve
first; the journal's recovery list and Activity's interrupted-changes banner open it too. The
dialog shows each file as it is now; Mark as resolved (normal style: it changes no file) records
the decision, and Undo puts the entry back. Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from tests.integration.test_v0751_interrupted_apply_recovery import _retitle
from tests.integration.test_v0861_recovery_superseded_after_promotion import (
    _attention,
    _stopped_rename,
)

from beatneat.application.scan_service import ScanService
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.domain.why import forbidden_display_tokens
from beatneat.ui.main_window import MainWindow
from beatneat.ui.recovery_check_dialog import RecoveryCheckDialog
from beatneat.ui.recovery_notice import notice_text
from beatneat.ui.window_banners import RECOVERY_KEY


def _window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    case = _stopped_rename(tmp_path, monkeypatch, keep_stage=False)
    _retitle(case.source, "Edited Outside BeatNeat")
    factory = case.store._session_factory
    ScanService(factory, inspector=inspect_mp3, batch_size=1, progress_every=1).scan(
        OperationScope(roots=(ScanRoot(case.source.parent, recursive=False),))
    )
    window = MainWindow(factory, cache_dir=tmp_path / "cache")
    qtbot.addWidget(window)
    report = _attention(case.store).inspect()
    assert report.total == 1
    window.show_transaction_recovery_notice(report)
    return window, case


def _dialog(qtbot: Any, window: Any) -> RecoveryCheckDialog:
    dialog = window.recovery_check_dialog
    assert isinstance(dialog, RecoveryCheckDialog)
    qtbot.waitUntil(lambda: dialog.check is not None and not dialog.busy, timeout=20_000)
    return dialog


def test_the_notice_names_the_file_and_opens_check_and_resolve(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, case = _window(qtbot, tmp_path, monkeypatch)
    try:
        banner = window.banners.area.banner(RECOVERY_KEY)
        assert banner is not None
        assert banner.spec.title == "Interrupted changes need attention"
        assert "“066 - Easybeats - Friday On My Mind.mp3” (a tag change and rename)" in (
            banner.spec.text
        )
        assert "couldn't prove whether it took effect" in banner.spec.text
        assert case.operation_id not in banner.spec.text
        assert forbidden_display_tokens(banner.spec.text) == []
        first, second = banner.action_buttons()
        assert (first.text(), second.text()) == ("Check and resolve", "Open in Activity")
        assert first.property("kind") != "write"

        first.click()

        dialog = _dialog(qtbot, window)
        assert dialog.heading.text() == (
            "Tag change and rename of “066 - Easybeats - Friday On My Mind.mp3”"
        )
        roles = [label.text() for label in dialog.findChildren(QLabel, "recoveryCheckPathRole")]
        assert roles == ["Its original name", "The new name it was given"]
        facts = [label.text() for label in dialog.findChildren(QLabel, "recoveryCheckPathFact")]
        assert "Does not exist" in facts
        assert any(fact.startswith("Integrity check:") for fact in facts)
        assert any(fact.startswith("Library:") for fact in facts)
        for text in (dialog.summary.text(), *facts, dialog.status.text()):
            assert case.operation_id not in text
            assert forbidden_display_tokens(text) == []
        dialog.reject()
    finally:
        window.close()


def test_home_lists_the_notice_with_check_and_resolve(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Home's Configuration and health lists the notice; its button opens Check and resolve."""

    window, _case = _window(qtbot, tmp_path, monkeypatch)
    try:
        window.show()
        window.shell._show_home_status()
        panel = window.shell.home._configuration
        qtbot.waitUntil(lambda: bool(panel.need_rows()), timeout=5000)
        need = next(
            row
            for row in panel.need_rows()
            if row.fact and row.fact.label == "Interrupted changes need attention"
        )
        assert need.fact is not None
        assert need.fact.destination == f"banner:{RECOVERY_KEY}"
        assert "066 - Easybeats - Friday On My Mind.mp3" in need.fact.why
        assert need.fix_button.text() == "Check and resolve"

        need.fix_button.click()

        _dialog(qtbot, window).reject()
    finally:
        window.close()


def test_mark_as_resolved_clears_the_notice_and_undo_puts_the_entry_back(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, case = _window(qtbot, tmp_path, monkeypatch)
    try:
        dialog = window.open_recovery_check()
        assert dialog is not None
        dialog = _dialog(qtbot, window)
        mark = dialog.mark_button
        assert mark.isEnabled() and mark.isVisibleTo(dialog)
        # Normal style: it records a decision and changes no file (amber is for writes).
        assert mark.property("kind") not in {"write", "remove", "danger"}
        for button in dialog.findChildren(QPushButton):
            if button.isVisibleTo(dialog):
                assert button.minimumWidth() >= 24 and button.minimumHeight() >= 24
                assert button.accessibleName() or button.text()
        before = case.source.read_bytes()

        mark.click()
        qtbot.waitUntil(
            lambda: dialog.check is not None and dialog.check.get("marked_resolved"),
            timeout=20_000,
        )

        assert case.source.read_bytes() == before
        assert dialog.undo_button.isVisibleTo(dialog) and dialog.undo_button.isEnabled()
        assert not dialog.mark_button.isVisibleTo(dialog)
        assert window.banners.area.banner(RECOVERY_KEY) is None
        controller = window.history_controller
        assert controller.recovery_entry_ids() == ()
        model = controller.recovery_attention_model
        assert model.rowCount() == 1
        assert model.item(0, 1).text() == "Marked as resolved"

        dialog.undo_button.click()
        qtbot.waitUntil(
            lambda: dialog.check is not None and not dialog.check.get("marked_resolved"),
            timeout=20_000,
        )

        assert controller.recovery_entry_ids() == (case.operation_id,)
        assert "back in the recovery list" in dialog.status.text()
        assert dialog.mark_button.isEnabled()
        dialog.reject()
    finally:
        window.close()


def test_entry_navigation_has_its_own_row(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _ = _window(qtbot, tmp_path, monkeypatch)
    dialog = RecoveryCheckDialog(window, ["one", "two", "three"])
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.previous_button.isEnabled()
    assert dialog.next_button.isEnabled()
    for control in (dialog.previous_button, dialog.position, dialog.next_button):
        assert control.geometry().bottom() < dialog.check_again_button.y()


def test_the_journal_and_activity_open_check_and_resolve(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, case = _window(qtbot, tmp_path, monkeypatch)
    try:
        controller = window.history_controller
        button = controller.check_recovery_entries_button
        assert not button.isEnabled()
        controller.recovery_attention_table.selectRow(0)
        assert button.isEnabled() and button.text() == "Check and resolve…"
        button.click()
        dialog = _dialog(qtbot, window)
        assert dialog.operation_id == case.operation_id
        dialog.reject()

        # Enter on a row (keyboard access) opens it too.
        table = controller.recovery_attention_table
        table.setFocus()
        table.activated.emit(controller.recovery_attention_model.index(0, 3))
        _dialog(qtbot, window).reject()

        workspace = window.activity_workspace
        report = _attention(case.store).inspect()
        window.activity_controller.set_recovery(report)
        check = workspace.check_button
        assert check.text() == "Check and resolve"
        banner = workspace.interrupted_banner
        banner.resize(580, banner.heightForWidth(580))
        banner.layout().setGeometry(banner.rect())
        assert workspace.interrupted_text.geometry().bottom() < check.y()
        check.click()
        assert _dialog(qtbot, window).operation_id == case.operation_id
        window.recovery_check_dialog.reject()
    finally:
        window.close()


def test_needs_you_names_the_first_blocked_song_and_remaining_copy() -> None:
    from datetime import UTC, datetime

    from beatneat.application.recovery_attention import RecoveryAttention, RecoveryAttentionReport

    message = 'Verified copies at "New/Two.mp3". Put the song back at "Old/Two.mp3".'
    batch = RecoveryAttention(
        category="batch",
        operation_id="b" * 32,
        transaction_kind="bulk_file_undo",
        event_type="MEMBER_UNDONE",
        stage="Interrupted transaction",
        severity="failure",
        occurred_at=datetime(2026, 9, 6, tzinfo=UTC),
        path="2 selected files",
        detail=f'Bulk Undo is waiting. {message}\nRestored at "Old/One.mp3".',
        affected_paths=("New/One.mp3", "New/Two.mp3"),
    )
    text = notice_text(RecoveryAttentionReport(items=(batch,)))
    assert message in text
    assert "One.mp3" not in text


def test_the_notice_text_counts_and_names_several_entries() -> None:
    from datetime import UTC, datetime

    from beatneat.application.recovery_attention import (
        RecoveryAttention,
        RecoveryAttentionReport,
    )

    def item(name: str, kind: str, category: str, severity: str) -> RecoveryAttention:
        return RecoveryAttention(
            category=category,  # type: ignore[arg-type]
            operation_id=name.encode().hex()[:32].ljust(32, "0"),
            transaction_kind=kind,
            event_type="RECOVERY_REQUIRED" if severity == "failure" else "PROJECTION_INTENT",
            stage="Recovery required",
            severity=severity,  # type: ignore[arg-type]
            occurred_at=datetime(2026, 9, 6, tzinfo=UTC),
            path=f"M:\\Music\\{name}",
            detail="",
            affected_paths=(f"M:\\Music\\{name}",),
        )

    report = RecoveryAttentionReport(
        items=(
            item("One.mp3", "artwork_apply", "artwork", "failure"),
            item("Two.mp3", "file_apply", "file", "attention"),
        )
    )
    text = notice_text(report)
    assert text.startswith("2 interrupted changes need a check: ")
    assert "“One.mp3” (a cover change) and “Two.mp3” (a tag change)" in text
    assert "couldn't prove whether 1 of them took effect" in text
    assert "1 is written but not yet recorded in the library" in text
    assert forbidden_display_tokens(text) == []
