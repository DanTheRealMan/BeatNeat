"""Check localized Review controls and confirmations without changing their actions."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QLabel, QMessageBox, QPushButton, QWidget
from tests.ui.test_uat_workflow import _accept_confirmations, _select_and_approve
from tests.ui.test_v0861_repair_on_apply_ui import _idle, _sandbox
from tests.ui.test_v0861_repair_on_apply_ui import _window as repair_window
from tests.ui.test_v0864_outdated_findings_ui import _outdate
from tests.ui.test_v0865_review_approve_as_is import _window
from tests.ui.test_v0865_review_approve_as_is_owner import _AS_THEY_ARE, _songs

from beatneat.db.review_repository import ReviewDecisionTarget
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_approvals_controller import _ApprovalRecorded, _ApproveAllPreview
from beatneat.ui.review_bulk import ReviewBulkBar
from beatneat.ui.review_fields_controller import ReviewFieldsController


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_approve_unchanged_or_all(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, language: str
) -> None:
    factory, songs = _songs(tmp_path, _AS_THEY_ARE)
    before = {song: song.read_bytes() for song, _record in songs.values()}
    confirmations: list[tuple[str, str, Any]] = []

    def decline(_parent: Any, title: str, message: str, _choices: Any, default: Any) -> Any:
        confirmations.append((title, message, default))
        return QMessageBox.StandardButton.No

    with using_catalog(load_catalog(language)):
        window = _window(qtbot, factory, tmp_path)
        page = window.review_page
        approve = page.approve_button
        assert approve.isEnabled() and approve.text() != "Approve as is"
        assert approve.accessibleName() != "Approve the selected track as it is"
        assert "Nothing needs to change" not in approve.toolTip()
        assert "Nothing to change" not in page.review_operator_guidance.text()
        page.review_table.selectAll()
        assert approve.isEnabled() and "3" in approve.text() and approve.text() != "Approve 3 as is"
        assert "selected songs" not in approve.toolTip()
        assert "3" in page.reject_button.text() and page.reject_button.text() != "Keep 3 as is"
        monkeypatch.setattr(QMessageBox, "question", decline)
        target = ReviewDecisionTarget(path=next(iter(before)), candidate_id="test")
        preview = _ApproveAllPreview(
            (target,),
            plugin_count=0,
            unknown_count=2,
            damaged_count=1,
            policy_count=0,
            date_change_count=1,
        )
        window.review_approvals_controller._confirm_approve_all(
            _ApprovalRecorded(None, None, bulk_preview=preview)
        )
        assert len(confirmations) == 1
        title, message, default = confirmations[0]
        assert title == words.LIBRARY_APPROVE()
        assert "1" in message and "current metadata proposal" not in message
        assert words.QUEUE_ALL_PROPOSED_DATE(n=1) in message
        assert words.QUEUE_ALL_UNKNOWN(n=2) in message
        assert words.QUEUE_ALL_DAMAGE(n=1) in message
        assert message.endswith(words.QUEUE_ALL_NO_WRITE())
        assert default == QMessageBox.StandardButton.No
        assert page.review_model.rowCount() == len(before)
        assert all(song.read_bytes() == data for song, data in before.items())


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_keep_actions_and_policy_link(qtbot: Any, language: str) -> None:
    with using_catalog(load_catalog(language)):
        bar = ReviewBulkBar()
        qtbot.addWidget(bar)
        bar.set_selection(3)
        bar._apply_texts(compact=False)
        assert bar.count_label.text() == words.LIBRARY_SELECTED(n=3)
        assert "3" in bar.keep_button.text() and bar.keep_button.text() != "Keep 3 as is"
        assert "3" in bar.skip_button.text() and bar.skip_button.text() != "Skip 3"
        assert "3" in bar.approve_button.text() and bar.approve_button.text() != "Approve 3"
        full = bar.keep_button.text()
        bar._apply_texts(compact=True)
        assert bar.keep_button.accessibleName() == full
        bar.set_selection(3, keep_key="J", approved_pending=1)
        assert "(J)" in bar.keep_button.toolTip()
        assert "1" in bar.skip_button.toolTip() and "(U)" in bar.skip_button.toolTip()
        assert "Skip the selected" not in bar.skip_button.toolTip()
        row = QWidget()
        qtbot.addWidget(row)
        row.setObjectName("genreComparisonPair")
        checkbox = QCheckBox(row)
        caption = QLabel(row)
        caption.setObjectName("genrePolicyReason")
        ReviewFieldsController._show_policy_reason(
            checkbox, "Jazz <rock>", setting="genre", locked=True
        )
        assert caption.property("policySetting") == "genre" and checkbox.property("policyLocked")
        assert 'href="policy"' in caption.text() and "Field write policies" not in caption.text()
        assert "Jazz &lt;rock&gt;" in caption.text()


def test_refusal_before_any_confirmation_keeps_the_source(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, original = _sandbox(tmp_path, "draft-outdated", "truncated_final_frame")
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        MainWindow,
        "_show_operation_warning",
        lambda _self, title, message: warnings.append((title, message)),
    )
    window = repair_window(qtbot, seeded)
    _select_and_approve(window)
    confirmations.clear()
    _outdate(window._session_factory, monkeypatch)
    with using_catalog(load_catalog("de")):
        window.findChild(QPushButton, "applySelectedChangesButton").click()
        _idle(qtbot, window)
        assert warnings and warnings[0][0] == words.COVERS_WRITE_RECHECK()
        assert "Audiodateien > Integritätsprüfung" in warnings[0][1]
        assert "check again first" not in window.review_page.review_action_status.text()
        assert not confirmations
        assert seeded.source_path.read_bytes() == original
