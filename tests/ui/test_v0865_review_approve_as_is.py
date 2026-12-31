"""0.8.65: Review's Approve works when nothing is proposed ("Approve as is").

Before, Approve was disabled on a row whose proposal matched the file, so the row could only
wait in Review. Now the file is confirmed as it is: the row leaves Review as Up to date, History
holds the approval, research leaves the track alone and nothing is written. What the database
records is in ``tests/unit/automation/test_v0865_approve_as_is.py``. Invented names only.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from mutagen.id3 import ID3, TALB, TIT2, TPE1
from PySide6.QtWidgets import QListWidget, QPushButton, QTableView
from tests.ui.test_main_window import _seed_review_candidate

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.reviewer_decision_repository import (
    CONFIRMED_KEY,
    KEPT_AS_REVIEWED_REASON,
    ReviewerDecisionRepository,
)
from beatneat.domain.library import ScanRoot
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def _library(tmp_path: Path, *, proposed_title: str = "Paper Boats") -> tuple[Any, Path, int]:
    """One invented song whose file carries "Paper Boats" by The Lamplighters, waiting in
    Review with a proposal of ``proposed_title``."""

    library = tmp_path / "library"
    library.mkdir()
    song = library / "The Lamplighters - Paper Boats.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Paper Boats"]))
    tags.add(TPE1(encoding=3, text=["The Lamplighters"]))
    tags.add(TALB(encoding=3, text=["Harbour Lights"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    record_id, _candidate = _seed_review_candidate(
        session_factory,
        song,
        title=proposed_title,
        artist="The Lamplighters",
        album="Harbour Lights",
        current_album="Harbour Lights",
    )
    status = song.stat()
    with session_factory.begin() as session:
        inventory = session.get(InventoryRecordModel, record_id)
        assert inventory is not None
        # As the last scan read the file.
        inventory.title = "Paper Boats"
        inventory.artist = "The Lamplighters"
        inventory.size_bytes = status.st_size
        inventory.modified_time_ns = status.st_mtime_ns
    return session_factory, song, record_id


def _window(qtbot: Any, session_factory: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="keep_current", backup_directory=str(tmp_path / "backups")
        ),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.set_review_state_filter("all")
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    return window


def test_approve_reads_approve_as_is_and_is_enabled_when_nothing_is_proposed(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _song, _record = _library(tmp_path)
    window = _window(qtbot, session_factory, tmp_path)

    # An already matching proposal is optional. It stays out of To decide, but can
    # still be explicitly confirmed in All. An applied row cannot be confirmed again.
    row = window.review_queue_controller.review_item_at_row(0)
    assert row.review_state == "not_ready" and row.decision_state == "required"
    assert replace(row, candidate_status="applied").decision_state == "not_ready"
    assert replace(row, candidate_status="selected").decision_state == "not_ready"
    assert replace(row, effective_change_state="metadata_changes").decision_state == "not_ready"
    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.isEnabled()
    assert approve.text() == "Approve as is"
    assert "leaves Review as Up to date" in approve.toolTip()
    assert "Nothing is written" in approve.toolTip()


def test_a_proposal_with_a_change_keeps_the_plain_approve(qtbot: Any, tmp_path: Path) -> None:
    session_factory, _song, _record = _library(tmp_path, proposed_title="Paper Boats (Live)")
    window = _window(qtbot, session_factory, tmp_path)

    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.isEnabled() and approve.text() == "Approve"


def test_approve_as_is_takes_the_row_out_of_review_and_writes_nothing(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, song, record_id = _library(tmp_path)
    window = _window(qtbot, session_factory, tmp_path)
    file_bytes = song.read_bytes()

    window.findChild(QPushButton, "approveProposalButton").click()

    assert window.review_page.review_model.rowCount() == 0  # it left Review
    assert song.read_bytes() == file_bytes  # nothing was written
    status = window.review_page.review_action_status.text()
    assert status.startswith("Approved as is") and "nothing was written" in status
    with session_factory() as session:
        inventory = session.get(InventoryRecordModel, record_id)
        assert inventory is not None
        # Confirmed: identified and up to date, never rejected or unresolved.
        assert inventory.review_state == "not_ready"
        assert inventory.identification_state == "identified"
        assert str(inventory.unresolved_reason).startswith(KEPT_AS_REVIEWED_REASON)
        decisions = ReviewerDecisionRepository(session)
        intent = decisions.track(record_id).intent
        assert intent is not None and intent.kind == "keep"
        assert intent.document[CONFIRMED_KEY] is True
        assert decisions.closes_research(inventory)  # research leaves it alone
        approval = IdentificationReviewRepository(session).get_latest_decision(song)
    # History: an approval equal to the file's tags.
    assert approval is not None and approval.decision == "approved"
    assert (approval.proposed_title, approval.proposed_artist, approval.proposed_album) == (
        "Paper Boats",
        "The Lamplighters",
        "Harbour Lights",
    )
    assert approval.keep_current_filename


def test_approve_and_apply_on_a_row_with_nothing_to_change_ends_at_approve_as_is(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, song, record_id = _library(tmp_path)
    window = _window(qtbot, session_factory, tmp_path)
    file_bytes = song.read_bytes()

    window.review_approvals_controller.approve_and_apply_selected()

    assert window.review_page.review_model.rowCount() == 0
    assert song.read_bytes() == file_bytes
    assert window._file_mutation_thread is None and window._file_preflight_thread is None
    with session_factory() as session:
        inventory = session.get(InventoryRecordModel, record_id)
        assert inventory is not None and inventory.review_state == "not_ready"


def test_a_file_changed_since_its_scan_is_not_approved_as_is_and_says_why(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _song, record_id = _library(tmp_path)
    window = _window(qtbot, session_factory, tmp_path)
    with session_factory.begin() as session:
        inventory = session.get(InventoryRecordModel, record_id)
        assert inventory is not None
        inventory.size_bytes = int(inventory.size_bytes) + 1  # edited by another program since

    window.findChild(QPushButton, "approveProposalButton").click()

    assert "changed since it was last scanned" in (
        window.review_page.review_action_status.toolTip()
    )
    assert window.review_page.review_model.rowCount() == 1  # it still waits
    with session_factory() as session:
        inventory = session.get(InventoryRecordModel, record_id)
        assert inventory is not None and inventory.review_state == "required"
