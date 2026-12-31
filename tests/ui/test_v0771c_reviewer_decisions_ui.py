"""0.7.71 (part C): reviewer decisions in the desktop.

v0.7.70 made a reviewer's decision about a track durable (``review.decisions.record``: keep,
hold, values, candidate by MusicBrainz release, reject, cover; ``.list``, ``.revoke``,
``.reconcile``), on HTTP, MCP and the CLI only: the desktop neither showed nor recorded them, and
its own approvals superseded them. Review now shows the selected track's decisions and records
every kind (Evidence > Reviewer decision, and File Actions > Reviewer Decision), and the queue's
**Decisions** section lists them (stale first) to revoke, reconcile and open the track.

Synthetic UAT sandbox only (one owned MP3; offline synthetic research).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QGuiApplication, QStandardItem, QStandardItemModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QComboBox,
    QDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QTableView,
    QWidget,
)
from sqlalchemy import select

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.reviewer_decisions import (
    STATUS_FILTERS,
    RecordDecisionDialog,
    ReviewerDecisionPanel,
    ReviewerDecisionsView,
    RevokeDecisionDialog,
    ValuesDecisionDialog,
    decision_details_text,
    decision_state,
    decision_title,
    reconcile_summary,
)

RELEASE = "87654321-4321-4321-8321-cba987654321"  # the synthetic research's release
OTHER_RELEASE = "11111111-2222-4333-8444-555555555555"


def _png(color: str, size: int = 48) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (size, size), color).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0771c")


@pytest.fixture
def window(qtbot: Any, seeded: Any) -> Iterator[MainWindow]:
    engine = create_database(seeded.app_paths.database_path)
    session_factory = create_session_factory(engine)
    main = MainWindow(
        session_factory,
        cache_dir=seeded.app_paths.cache_dir,
        diagnostics_log_path=seeded.app_paths.log_dir / "beatneat.jsonl",
    )
    qtbot.addWidget(main)
    yield main
    engine.dispose()


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _add_candidate(window: MainWindow, *, release: str, title: str, rank: int) -> str:
    """A second candidate of the current research run (another release)."""

    with window._session_factory.begin() as session:  # type: ignore[attr-defined]
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        model = session.scalar(
            select(IdentificationCandidateModel).where(
                IdentificationCandidateModel.identification_run_id
                == inventory.current_identification_run_id
            )
        )
        assert model is not None
        other = IdentificationCandidateModel(
            **{
                column.name: getattr(model, column.name)
                for column in IdentificationCandidateModel.__table__.columns
                if column.name != "id"
            }
        )
        other.id = str(uuid.uuid4())
        other.provider_release_id = release
        other.title = title
        other.album = f"{title} Album"
        other.rank = rank
        other.confidence_score = 0.5
        other.recording_confidence_score = 0.5
        session.add(other)
        inventory.candidate_count += 1
        return other.id


def _select_first_row(table: QTableView) -> None:
    """Select the first row as a plain click does, whatever modifier keys an earlier test left.

    ``QTableView.selectRow`` follows ``QGuiApplication.keyboardModifiers()`` in extended
    selection mode, and a simulated key click with a modifier leaves that modifier set for the
    rest of the process on the offscreen platform: with Shift (the Shift+F1 test of
    ``test_v0771b_setting_info.py``) the row extends a stale anchor's range, with Ctrl an already
    selected row is toggled off. Found in 0.7.72, when new tests moved this module into the same
    CI shard as such a test.
    """

    table.selectionModel().setCurrentIndex(
        table.model().index(0, 0),
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )


def _select_track(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.REVIEW)
    # These decisions can already be approved or still waiting.
    window.review_queue_controller.set_review_state_filter("all")
    # Decisions recorded through the service are read when Review renders its selection.
    window.review_queue_controller.reload_review_queue()  # type: ignore[attr-defined]
    assert window.review_page.review_model.rowCount() == 1
    _select_first_row(window.review_page.review_table)


def _accept(
    monkeypatch: pytest.MonkeyPatch,
    note: str,
    *,
    seen: list[RecordDecisionDialog] | None = None,
    fill: Any = None,
) -> None:
    def run(dialog: RecordDecisionDialog) -> QDialog.DialogCode:
        if seen is not None:
            seen.append(dialog)
        if fill is not None:
            fill(dialog)
        assert not dialog.record_button.isEnabled() or dialog.cover_picker is not None
        dialog.note_edit.setPlainText(note)
        assert dialog.record_button.isEnabled(), dialog.status.text()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(RecordDecisionDialog, "exec", run)


def _decisions(service: AutomationService, path: Path, **filters: Any) -> list[dict[str, Any]]:
    return list(service.list_reviewer_decisions(paths=[path], **filters)["items"])


def _panel(window: MainWindow) -> ReviewerDecisionPanel:
    panel = window.findChild(ReviewerDecisionPanel, "reviewerDecisionPanel")
    assert panel is not None
    return panel


def _wait(qtbot: Any, widget: Any) -> None:
    qtbot.waitUntil(lambda: not widget.busy, timeout=20_000)


# --- recording from Review ----------------------------------------------------------------------


def test_review_records_hold_reject_and_keep_and_shows_each_decision(
    qtbot: Any, window: MainWindow, seeded: Any, service: AutomationService, monkeypatch: Any
) -> None:
    _add_candidate(window, release=OTHER_RELEASE, title="Other", rank=2)
    _select_track(window)
    panel = _panel(window)
    assert panel.status.text() == "No decision: Review and Full Auto decide as usual."
    assert panel.record_button.isEnabled() and not panel.revoke_button.isEnabled()

    seen: list[RecordDecisionDialog] = []
    _accept(monkeypatch, "  Waiting for the CD   to arrive. ", seen=seen)
    panel.actions_by_kind["hold"].trigger()
    _wait(qtbot, panel)
    (hold,) = _decisions(service, seeded.source_path)
    assert (hold["kind"], hold["status"], hold["note"]) == (
        "hold",
        "active",
        "Waiting for the CD to arrive.",
    )
    assert "Hold · Active" in panel.status.text()
    assert "Waiting for the CD to arrive." in panel.status.text()
    assert panel.revoke_button.isEnabled()
    assert (
        "Never write this track automatically"
        in seen[0].findChild(QWidget, "recordDecisionEffect").text()
    )
    assert window.review_page.review_action_status.text().startswith("Recorded hold for 1 track ")
    assert seeded.source_path.read_bytes()  # nothing was written (checked below by SHA)

    # Reject the release of the chosen candidate: the dialog names it, and the queue now
    # proposes the other release.
    panel.actions_by_kind["reject"].trigger()
    _wait(qtbot, panel)
    assert RELEASE in seen[1].summary.text()
    rejects = _decisions(service, seeded.source_path, kinds=["reject"])
    assert [item["release_id"] for item in rejects] == [RELEASE]
    assert window.review_page.review_model.rowCount() == 1
    _select_first_row(window.review_page.review_table)
    assert f"Rejected release {RELEASE}" in panel.status.text()
    assert window._review_items[0].proposed_title == "Other"  # type: ignore[attr-defined]

    # Keep: the Review row is closed (the queue empties) and the keep replaces the hold.
    panel.actions_by_kind["keep"].trigger()
    _wait(qtbot, panel)
    statuses = {item["kind"]: item["status"] for item in _decisions(service, seeded.source_path)}
    assert statuses["keep"] == "active" and statuses["hold"] == "superseded"
    assert window.review_page.review_model.rowCount() == 0
    assert "1 Review row closed" in window.review_page.review_action_status.text()
    assert hashlib.sha256(seeded.source_path.read_bytes()).hexdigest() == seeded.source_sha256


def test_review_records_a_candidate_release_and_my_values(
    qtbot: Any, window: MainWindow, seeded: Any, service: AutomationService, monkeypatch: Any
) -> None:
    _select_track(window)
    panel = _panel(window)
    window.review_page.lock_title_field_checkbox.setChecked(True)
    seen: list[RecordDecisionDialog] = []
    _accept(monkeypatch, "The 2026 album is right.", seen=seen)
    panel.actions_by_kind["candidate"].trigger()
    _wait(qtbot, panel)

    (candidate,) = _decisions(service, seeded.source_path)
    assert (candidate["kind"], candidate["release_id"]) == ("candidate", RELEASE)
    assert candidate["locks"] == ["title"]
    assert "Keeps the current title." in seen[0].summary.text()
    # It became the track's manual approval (Apply writes it).
    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None and inventory.review_state == "approved"
    assert "1 approved (Apply writes it)" in window.review_page.review_action_status.text()
    _select_first_row(window.review_page.review_table)
    assert f"Chosen release {RELEASE} · Active" in panel.status.text()

    def values(dialog: ValuesDecisionDialog) -> QDialog.DialogCode:
        assert dialog.windowTitle() == "Record Decision: My Values"
        assert dialog.approve_button.text() == "Record Decision"
        assert not dialog.keep_release_context_checkbox.isHidden()
        dialog.edits["album"].setText("White Christmas")
        dialog.edits["date"].setText("1942")
        dialog.note_edit.setPlainText("Decca 18429, the 1942 78.")
        dialog.keep_filename_checkbox.setChecked(True)
        dialog.keep_release_context_checkbox.setChecked(True)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ValuesDecisionDialog, "exec", values)
    panel.actions_by_kind["values"].trigger()
    _wait(qtbot, panel)
    current = _decisions(service, seeded.source_path, statuses=["active"])
    (mine,) = [item for item in current if item["kind"] == "values"]
    assert mine["values"] == {"album": "White Christmas", "date": "1942"}
    assert mine["locks"] == ["filename"] and mine["release_id"] == RELEASE
    superseded = _decisions(service, seeded.source_path, statuses=["superseded"])
    assert [item["kind"] for item in superseded] == ["candidate"]
    assert hashlib.sha256(seeded.source_path.read_bytes()).hexdigest() == seeded.source_sha256


def test_review_records_a_cover_decision_for_the_selected_track(
    qtbot: Any,
    window: MainWindow,
    seeded: Any,
    service: AutomationService,
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    image = tmp_path / "front.png"
    image.write_bytes(_png("teal"))
    _select_track(window)
    panel = _panel(window)

    def cover(dialog: RecordDecisionDialog) -> None:
        picker = dialog.cover_picker
        assert picker is not None
        # An image URL needs its SHA-256 for a durable cover decision.
        picker.set_source("url")
        picker.url_edit.setText("https://cdn-images.dzcdn.net/images/cover/ab/1000x1000.jpg")
        dialog.note_edit.setPlainText("note")
        assert not dialog.record_button.isEnabled()
        assert dialog.status.text() == "Enter the web address and code of the picture you reviewed."
        picker.set_file(str(image))
        assert hashlib.sha256(image.read_bytes()).hexdigest() == picker.file_sha256()

    _accept(monkeypatch, "The taper's photo of the show.", fill=cover)
    panel.actions_by_kind["cover"].trigger()
    _wait(qtbot, panel)
    (decision,) = _decisions(service, seeded.source_path, kinds=["cover"])
    assert decision["cover"] == {
        "image_path": str(image),
        "sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
    }
    assert "Cover: image file" in panel.status.text()

    # Keep the current cover replaces it.
    _accept(
        monkeypatch,
        "The embedded cover is the right one.",
        fill=lambda dialog: dialog.cover_picker.set_source("keep_current"),
    )
    panel.actions_by_kind["cover"].trigger()
    _wait(qtbot, panel)
    active = _decisions(service, seeded.source_path, kinds=["cover"], statuses=["active"])
    assert [item["cover"] for item in active] == [{"keep_current": True}]


def test_a_cancelled_dialog_records_nothing(
    qtbot: Any, window: MainWindow, seeded: Any, service: AutomationService, monkeypatch: Any
) -> None:
    _select_track(window)
    monkeypatch.setattr(RecordDecisionDialog, "exec", lambda _self: QDialog.DialogCode.Rejected)
    _panel(window).actions_by_kind["keep"].trigger()
    assert not _panel(window).busy
    assert _decisions(service, seeded.source_path) == []
    assert window.review_page.review_model.rowCount() == 1


def test_a_refused_decision_is_reported_and_nothing_is_recorded(
    qtbot: Any, window: MainWindow, seeded: Any, service: AutomationService, monkeypatch: Any
) -> None:
    _select_track(window)
    panel = _panel(window)
    # The file changes after its scan: a keep is refused (rescan first).
    with seeded.source_path.open("ab") as handle:
        handle.write(b"\0" * 16)
    _accept(monkeypatch, "Looks right.")
    panel.actions_by_kind["keep"].trigger()
    _wait(qtbot, panel)
    assert _decisions(service, seeded.source_path) == []
    assert "1 not recorded" in window.review_page.review_action_status.text()
    assert "rescan it" in panel.status.text()


def test_reject_and_candidate_need_a_musicbrainz_release(
    qtbot: Any, window: MainWindow, seeded: Any, monkeypatch: Any
) -> None:
    with window._session_factory.begin() as session:  # type: ignore[attr-defined]
        for model in session.scalars(select(IdentificationCandidateModel)):
            model.provider_release_id = "itunes:12345"
    _select_track(window)
    seen: list[RecordDecisionDialog] = []

    def run(dialog: RecordDecisionDialog) -> QDialog.DialogCode:
        seen.append(dialog)
        dialog.note_edit.setPlainText("note")
        assert not dialog.record_button.isEnabled()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(RecordDecisionDialog, "exec", run)
    _panel(window).actions_by_kind["reject"].trigger()
    assert "names no MusicBrainz release" in seen[0].summary.text()
    assert "No selected track can take this decision." in seen[0].status.text()


# --- stale decisions, the list, revoke, reconcile -------------------------------------------------


def test_decisions_and_reconcile_describe_the_stale_route_choices(qtbot: Any) -> None:
    from beatneat.config import UserSettings
    from beatneat.ui.logic_settings import STALE_ROUTE_ROW
    from beatneat.ui.reviewer_decision_settings import ReviewerDecisionSettingsGroup
    from beatneat.ui.settings_layout import setting_location

    settings = UserSettings()
    choices = ReviewerDecisionSettingsGroup(settings).stale_route
    assert choices.currentData() == settings.reviewer_decision_stale_route == "ordinary"
    assert [choices.itemData(i) for i in range(choices.count())] == [
        "ordinary",
        "ordinary_attention",
        "hold",
    ]
    prompts: list[str] = []

    def decline(_parent: QWidget, _title: str, text: str) -> bool:
        prompts.append(text)
        return False

    view = ReviewerDecisionsView(lambda: None, confirm=decline)
    qtbot.addWidget(view)
    view.reconcile()
    guidance = view.findChild(QLabel, "reviewDecisionsGuidance")
    assert guidance is not None
    route = setting_location("reviewer_decision_stale_route", STALE_ROUTE_ROW).replace(" → ", " > ")
    for text in (guidance.text(), prompts[0]):
        assert route in text
        assert "By default, Full Auto uses its usual rules" in text
        assert "flag the track" in text and "hold it" in text


def test_a_stale_decision_is_shown_listed_first_reconciled_and_revoked(
    qtbot: Any, window: MainWindow, seeded: Any, service: AutomationService, monkeypatch: Any
) -> None:
    service.record_reviewer_decision(
        seeded.source_path, kind="candidate", note="The album.", release_id=RELEASE
    )
    service.record_reviewer_decision(
        seeded.source_path, kind="reject", note="A bootleg.", release_id=OTHER_RELEASE
    )
    # Research no longer offers the chosen release.
    with window._session_factory.begin() as session:  # type: ignore[attr-defined]
        for model in session.scalars(select(IdentificationCandidateModel)):
            model.provider_release_id = OTHER_RELEASE.replace("1111", "2222", 1)
    _select_track(window)
    panel = _panel(window)
    assert "no longer fits: research no longer offers the chosen release" in panel.status.text()
    assert "A stale decision no longer decides the track" in panel.status.text()
    assert panel.status.property("tone") == "accent"

    view = window.findChild(ReviewerDecisionsView, "reviewDecisionsPanel")
    assert view is not None
    panel.show_all_button.click()
    assert window.review_page.review_queue_tabs.currentWidget() is view
    _wait(qtbot, view)
    assert [item["kind"] for item in view.items] == ["reject", "candidate"]

    confirmations: list[str] = []
    view._confirm = lambda _parent, _title, text: confirmations.append(text) or True  # type: ignore[method-assign]
    view.reconcile_button.click()
    _wait(qtbot, view)
    qtbot.waitUntil(lambda: not view.busy and bool(view.items), timeout=20_000)
    assert "every track with an open decision" in confirmations[0]
    assert "1 recorded stale" in window.review_page.review_action_status.text()
    # Stale first, then the active rejection.
    assert [(item["kind"], item["status"]) for item in view.items] == [
        ("candidate", "stale"),
        ("reject", "active"),
    ]
    _select_first_row(view.table)
    details = view.details.toPlainText()
    assert "Stale: research no longer offers the chosen release" in details
    assert "Why it is stale:" in details and "Events:" in details
    window.review_page.review_queue_tabs.setCurrentIndex(0)
    _select_first_row(window.review_page.review_table)
    assert "Stale: research no longer offers the chosen release" in panel.status.text()

    # Revoke the stale decision with a reason.
    window.review_page.review_queue_tabs.setCurrentWidget(view)
    _select_first_row(view.table)

    def revoke(dialog: RevokeDecisionDialog) -> QDialog.DialogCode:
        assert not dialog.revoke_button.isEnabled()
        dialog.reason_edit.setPlainText("Research was right after all.")
        assert dialog.revoke_button.isEnabled()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(RevokeDecisionDialog, "exec", revoke)
    view.revoke_button.click()
    _wait(qtbot, view)
    qtbot.waitUntil(lambda: not view.busy, timeout=20_000)
    candidate = _decisions(service, seeded.source_path, kinds=["candidate"])[0]
    assert candidate["status"] == "revoked"
    assert candidate["events"][-1]["message"] == "Research was right after all."
    assert [(item["kind"], item["status"]) for item in view.items] == [("reject", "active")]


def test_the_list_filters_by_kind_and_status_and_opens_the_track(
    qtbot: Any, window: MainWindow, seeded: Any, service: AutomationService
) -> None:
    service.record_reviewer_decision(seeded.source_path, kind="hold", note="Wait.")
    service.record_reviewer_decision(
        seeded.source_path, kind="reject", note="A bootleg.", release_id=OTHER_RELEASE
    )
    service.record_reviewer_decision(seeded.source_path, kind="keep", note="Right as it is.")
    view = window.findChild(ReviewerDecisionsView, "reviewDecisionsPanel")
    assert view is not None
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_queue_tabs.setCurrentWidget(view)
    _wait(qtbot, view)
    assert view.loaded and [item["kind"] for item in view.items] == ["keep", "reject"]

    view.status_combo.setCurrentIndex(
        next(index for index, (label, _s) in enumerate(STATUS_FILTERS) if label == "Superseded")
    )
    _wait(qtbot, view)
    assert [item["kind"] for item in view.items] == ["hold"]
    view.status_combo.setCurrentIndex(len(STATUS_FILTERS) - 1)  # every decision, stale first
    _wait(qtbot, view)
    assert sorted(item["kind"] for item in view.items) == ["hold", "keep", "reject"]
    # Sortable by a column header (the loaded order is stale first); rows map to their decision.
    assert view.table.isSortingEnabled()
    assert view.table.horizontalHeader().sortIndicatorSection() == -1
    view.table.sortByColumn(1, Qt.SortOrder.AscendingOrder)
    _select_first_row(view.table)
    assert [item["kind"] for item in view.selected_items()] == ["hold"]
    assert view.details.toPlainText().startswith("Hold")
    view.kind_combo.setCurrentIndex(view.kind_combo.findData("reject"))
    _wait(qtbot, view)
    assert [item["kind"] for item in view.items] == ["reject"]
    assert view.table.model().index(0, 1).data() == f"Rejected release {OTHER_RELEASE}"
    assert view.table.model().index(0, 2).data() == "Active"

    # A kept track has left the Review queue: Open track shows it in Library.
    _select_first_row(view.table)
    view.table.setFocus()
    view.table.setCurrentIndex(view.table.model().index(0, 0))
    QTest.keyClick(view.table, Qt.Key.Key_Return)
    assert window.navigation.currentRow() == Workspace.LIBRARY
    selected = window.library_page.inventory_table.selectionModel().selectedRows()
    assert len(selected) == 1
    assert window.inventory_model.record_at(selected[0].row()).path == seeded.source_path


def test_open_track_selects_a_review_row_and_the_details_name_former_paths(
    qtbot: Any, window: MainWindow, seeded: Any, service: AutomationService
) -> None:
    former = seeded.media_directory / "Old Name.mp3"
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        record_path_left(
            session, inventory_record_id=int(inventory.id), path=str(former), reason="apply"
        )
    # A former path still names the track.
    service.record_reviewer_decision(former, kind="hold", note="Wait.")
    view = window.findChild(ReviewerDecisionsView, "reviewDecisionsPanel")
    assert view is not None
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_queue_tabs.setCurrentWidget(view)
    _wait(qtbot, view)
    _select_first_row(view.table)
    details = view.details.toPlainText()
    assert f"Track now: {seeded.source_path}" in details
    assert "Former paths:" in details and str(former) in details
    view.open_button.click()
    assert window.review_page.review_queue_tabs.currentIndex() == 0
    assert window.reviewer_decisions_controller.review_decision_paths() == (seeded.source_path,)  # type: ignore[attr-defined]


# --- texts ---------------------------------------------------------------------------------------


def test_texts_name_the_decision_and_its_state_without_color() -> None:
    view: dict[str, Any] = {
        "id": "d1",
        "kind": "values",
        "status": "stale",
        "values": {"album": "White Christmas"},
        "release_id": RELEASE,
        "note": "Decca.",
        "decided_at": "2026-10-16T10:00:00+00:00",
        "stale_reason": "written_values_changed",
        "stale_message": "The file no longer carries the values.",
        "path": "C:/Music/a.mp3",
        "decided_path": "C:/Music/old.mp3",
        "former_paths": ["C:/Music/old.mp3"],
        "events": [{"event": "stale", "message": "gone", "occurred_at": "2026-10-16"}],
    }
    assert decision_title(view) == f"My values: album 'White Christmas' (release {RELEASE})"
    assert decision_state(view) == ("Stale: the written values are gone (an Undo or a later write)")
    details = decision_details_text(view)
    assert "Decided at: C:/Music/old.mp3" in details and "Former paths:" in details
    assert decision_state({"status": "active", "fit": "written"}) == (
        "Active · Written: the file carries it"
    )
    assert decision_state({"status": "active", "fit": "fits", "approved_now": True}) == (
        "Active · Fits, the current approval"
    )
    assert reconcile_summary({"count": 2, "actions": {"approved": 1, "recorded_stale": 1}}) == (
        "Reconciled 2 tracks: 1 approved, 1 recorded stale · no file was written"
    )


# --- keyboard and screen readers -----------------------------------------------------------------


def _interactive(root: QWidget) -> list[QWidget]:
    kinds = (QAbstractButton, QComboBox, QLineEdit, QPlainTextEdit, QTableView, QListWidget)
    return [
        widget
        for widget in root.findChildren(QWidget)
        if isinstance(widget, kinds) and not widget.isHidden()
    ]


def test_decision_controls_are_named_keyboard_reachable_and_large_enough(
    qtbot: Any, window: MainWindow, monkeypatch: Any
) -> None:
    _select_track(window)
    panel = _panel(window)
    view = window.findChild(ReviewerDecisionsView, "reviewDecisionsPanel")
    assert view is not None
    for root in (panel, view):
        for widget in _interactive(root):
            assert widget.accessibleName(), widget.objectName()
            assert widget.focusPolicy() & Qt.FocusPolicy.TabFocus, widget.objectName()
            if isinstance(widget, QAbstractButton):
                hint = widget.minimumSizeHint().expandedTo(widget.minimumSize())
                assert hint.width() >= 24 and hint.height() >= 24, widget.objectName()
    # Every decision is a named menu action, also under File Actions.
    assert {action.objectName() for action in panel.menu.actions()} == {
        "recordKeepDecisionAction",
        "recordHoldDecisionAction",
        "recordRejectDecisionAction",
        "recordCandidateDecisionAction",
        "recordValuesDecisionAction",
        "recordCoverDecisionAction",
    }
    assert panel.menu.menuAction() in window.review_page.group_tools_button.menu().actions()
    # The record button opens its menu from the keyboard.
    panel.record_button.setFocus()
    assert panel.record_button.popupMode() == panel.record_button.ToolButtonPopupMode.InstantPopup

    # Every dialog control is named too.
    dialogs: list[QWidget] = []

    def run(dialog: RecordDecisionDialog) -> QDialog.DialogCode:
        dialogs.append(dialog)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(RecordDecisionDialog, "exec", run)
    panel.actions_by_kind["cover"].trigger()
    for widget in _interactive(dialogs[0]):
        if widget.parent() is not None and widget.objectName().startswith("qt_"):
            continue
        assert widget.accessibleName() or isinstance(widget, QAbstractButton), widget
    revoke = RevokeDecisionDialog([{"id": "x", "kind": "hold", "status": "active"}])
    qtbot.addWidget(revoke)
    for widget in _interactive(revoke):
        assert widget.accessibleName() or widget.text(), widget  # type: ignore[attr-defined]


def test_no_decision_is_recorded_while_a_background_task_processes_the_track(
    qtbot: Any, window: MainWindow, seeded: Any, service: AutomationService, monkeypatch: Any
) -> None:
    _select_track(window)
    opened: list[object] = []
    monkeypatch.setattr(RecordDecisionDialog, "exec", lambda dialog: opened.append(dialog) or 0)
    monkeypatch.setattr(window, "_background_processing_conflicts", lambda _paths: True)
    panel = _panel(window)
    panel.actions_by_kind["hold"].trigger()
    assert opened == [] and not panel.busy
    assert panel.status.text().startswith("Paused · a selected track is still being processed")
    assert _decisions(service, seeded.source_path) == []


def test_a_decision_takes_at_most_256_tracks(qtbot: Any, tmp_path: Path) -> None:
    paths = tuple(tmp_path / f"{index}.mp3" for index in range(257))
    asked: list[object] = []
    panel = ReviewerDecisionPanel(
        lambda: pytest.fail("no service call"),
        paths_provider=lambda: paths,
        selection_provider=lambda: asked.append("selection") or pytest.fail("not built"),
    )
    qtbot.addWidget(panel)
    panel.refresh = lambda: None  # type: ignore[method-assign]
    panel._update_actions()  # type: ignore[attr-defined]
    assert not panel.record_button.isEnabled()
    assert not any(action.isEnabled() for action in panel.actions_by_kind.values())
    panel.record("hold")
    assert panel.status.text() == "Select at most 256 tracks for one decision."
    assert asked == []


@pytest.mark.parametrize(
    "modifier", [Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier]
)
def test_rows_are_selected_whatever_modifier_an_earlier_test_left(
    qtbot: Any, modifier: Qt.KeyboardModifier
) -> None:
    """The row helper's reason (0.7.72): a key click with Shift or Ctrl leaves that modifier
    set, and selectRow then extends a stale range or toggles the row off; the helper selects it
    as a plain click does."""

    edit = QLineEdit()
    qtbot.addWidget(edit)
    table = QTableView()
    qtbot.addWidget(table)
    model = QStandardItemModel()
    for value in ("stale", "active", "revoked"):
        model.appendRow([QStandardItem(value)])
    table.setModel(model)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    table.selectRow(2)  # an anchor an earlier selection left
    QTest.keyClick(edit, Qt.Key.Key_F1, modifier)
    if QGuiApplication.keyboardModifiers() & modifier:
        table.selectRow(0)
        table.selectRow(0)
        # What the helper avoids: a range from the stale anchor, or the row toggled off.
        assert [index.row() for index in table.selectionModel().selectedRows()] != [0]

    _select_first_row(table)
    _select_first_row(table)

    assert [index.row() for index in table.selectionModel().selectedRows()] == [0]
    # Leave no modifier behind for the next test.
    QTest.keyClick(edit, Qt.Key.Key_A)


def test_decisions_pages_use_the_counts_of_all_status_segments(qtbot, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QComboBox, QLabel, QToolButton

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    status_counts = {"stale": 5, "active": 46}

    class Decisions:
        def list_reviewer_decisions(self, *, statuses, offset, limit, **_):
            status = statuses[0]
            total = status_counts[status]
            return {
                "total": total,
                "items": [
                    {
                        "id": f"{status}-{index}",
                        "path": str(tmp_path / f"Song {index:03}.flac"),
                        "status": status,
                        "kind": "keep",
                    }
                    for index in range(offset, min(total, offset + limit))
                ],
            }

    def build():
        view = ReviewerDecisionsView(Decisions, session_factory=factory)
        qtbot.addWidget(view)
        view.show()
        view.load()
        return view

    view = build()
    qtbot.waitUntil(lambda: view.model.rowCount() == 51)
    picker = view.pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(25))
    qtbot.waitUntil(lambda: view.model.rowCount() == 25)
    assert view._item_at(0)["status"] == "stale"
    view.pager.findChild(QToolButton, "pageControlsLast").click()
    qtbot.waitUntil(lambda: view.model.rowCount() == 1)
    assert view.pager.findChild(QLabel, "pageControlsStatus").text() == "Page 3 of 3"
    view.table.selectRow(0)
    assert view.selected_items()[0]["id"] == "active-45"

    status_counts["active"] = 71
    view.pager.findChild(QToolButton, "pageControlsBack").click()
    qtbot.waitUntil(lambda: not view.busy and view._page == 1)
    assert view.pager.findChild(QLabel, "pageControlsStatus").text() == "Page 2 of 4"
    assert view._item_at(0)["id"] == "active-20"

    status_counts["active"] = 16
    view._load_page(1)
    qtbot.waitUntil(lambda: not view.busy and view._page == 0)
    assert view.pager.findChild(QLabel, "pageControlsStatus").text() == "Page 1 of 1"
    status_counts["active"] = 46
    view.close()
    reopened = build()
    qtbot.waitUntil(lambda: reopened.model.rowCount() == 25)
    assert reopened.pager.findChild(QComboBox).currentData() == 25
