"""Exercise renewed Keep and date choices through the desktop Review card."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QMessageBox
from sqlalchemy import select
from tests.ui.test_v0858_review_workbench import _window
from tests.unit.automation.test_rv1_probe_server_dates import _FILE_DATE, _OWNER_CASES, _seed

from beatneat.application.release_policy import ORIGINAL_ALBUM_VERIFICATION_MARKER
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository

_OTHER_DAY = "1987-12-05"


@pytest.mark.parametrize("field", ["date", "title"])
def test_reapproval_records_the_new_keep_choice(qtbot: Any, tmp_path: Path, field: str) -> None:
    seeded, service = _seed(tmp_path, f"desktop-keep-{field}", release_date=_OTHER_DAY)
    path = seeded.source_path
    try:
        window = _window(qtbot, service.session_factory, review_start_state="all")
        page = window.review_page
        assert window.review_queue_controller.select_review_path(path)

        def approval():
            with service.session_factory() as session:
                return IdentificationReviewRepository(session).get_approved_decision(
                    path, seeded.candidate_id
                )

        qtbot.waitUntil(page.approve_button.isEnabled, timeout=10_000)
        if field == "date":
            qtbot.waitUntil(lambda: page.proposed_date_value.text() == _OTHER_DAY, timeout=10_000)
            assert not page.lock_date_field_checkbox.isChecked()
        else:
            page.lock_title_field_checkbox.setChecked(True)

        page.approve_button.click()
        qtbot.waitUntil(lambda: approval() is not None, timeout=10_000)
        qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=10_000)
        first = approval()
        assert first is not None
        if field == "date":
            assert first.proposed_date == _OTHER_DAY
        else:
            assert first.proposed_title == "Synthetic Source"
        assert window.review_queue_controller.select_review_path(path)
        if field == "date":
            page.lock_date_field_checkbox.setChecked(True)
        else:
            page.lock_title_field_checkbox.setChecked(False)

        qtbot.waitUntil(page.approve_button.isEnabled, timeout=10_000)
        page.approve_button.click()

        def new_approval() -> bool:
            latest = approval()
            return latest is not None and latest.id != first.id

        qtbot.waitUntil(new_approval, timeout=10_000)
        qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=10_000)
        latest = approval()
        assert latest is not None
        if field == "date":
            assert latest.proposed_date == _FILE_DATE
        else:
            assert latest.proposed_title == "Synthetic Verified Title"
        window.close()
    finally:
        service.close()


@pytest.mark.parametrize(("proposed", "expected"), _OWNER_CASES)
def test_desktop_approve_all_reports_a_date_only_row(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, proposed: str, expected: str
) -> None:
    seeded, service = _seed(
        tmp_path, "desktop-bulk-date", release_date=proposed, original_release_date=proposed
    )
    path = seeded.source_path
    try:
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            row = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
            assert candidate is not None and row is not None
            for name in ("title", "artist", "album", "album_artist", "genre"):
                setattr(candidate, name, getattr(row, name))
            candidate.release_track_number = candidate.release_track_total = None
            candidate.release_disc_number = candidate.release_disc_total = None
            candidate.query_summary = ORIGINAL_ALBUM_VERIFICATION_MARKER
            row.artwork_count = 1
        window = _window(qtbot, service.session_factory)
        prompts: list[str] = []

        def confirm(_parent: object, _title: str, text: str, *_args: object):
            prompts.append(text)
            return QMessageBox.StandardButton.Yes

        monkeypatch.setattr(QMessageBox, "question", confirm)

        def approval():
            with service.session_factory() as session:
                return IdentificationReviewRepository(session).get_approved_decision(
                    path, seeded.candidate_id
                )

        window.review_approvals_controller.approve_all_proposals()
        if expected != _FILE_DATE:
            qtbot.waitUntil(lambda: approval() is not None, timeout=10_000)
            assert len(prompts) == 1
            assert "1 proposal has a different date" in prompts[0]
            assert "uses the proposed date" in prompts[0]
            recorded = approval()
            assert recorded is not None and recorded.proposed_date == expected
        else:
            qtbot.waitUntil(
                lambda: "No metadata-changing proposals" in window.status_label.text(),
                timeout=10_000,
            )
            assert prompts == []
            assert approval() is None
        window.close()
    finally:
        service.close()


@pytest.mark.parametrize(
    ("action", "empty_message"),
    [
        ("audit_current_proposal_original_albums", "No current proposals"),
        ("recheck_filename_conflicting_proposals", "No Ready metadata proposals"),
    ],
)
def test_queue_wide_rechecks_prepare_on_a_worker(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str, empty_message: str
) -> None:
    _seeded, service = _seed(tmp_path, "desktop-recheck-scope")
    try:
        window = _window(qtbot, service.session_factory)
        gui_thread = window.thread()
        threads: list[QThread] = []

        def empty_queue(_repository: IdentificationReviewRepository) -> list[Any]:
            threads.append(QThread.currentThread())
            return []

        monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", empty_queue)
        getattr(window.review_selection_controller, action)()
        assert "preparing" in window.review_page.review_action_status.text().casefold()
        qtbot.waitUntil(
            lambda: empty_message in window.review_page.review_action_status.text(), timeout=8000
        )
        assert len(threads) == 1 and threads[0] is not gui_thread
        window.close()
    finally:
        service.close()
