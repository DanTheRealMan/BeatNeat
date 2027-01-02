"""0.8.x (unreleased, part X5): Review in a read-only desktop never lets an approval look saved.

Example: the desktop opened while the automation API server held the database writer lease,
so the window was read-only, and 14 proposals were approved in Review. Each
approval ran on its job, the lease refused it there, and Review said "Review changed · refreshed
current state" with the reason only in a tooltip: none was saved (no review_decisions rows), and
nothing said so. Now every Review decision and write asks before it starts and says why nothing
happened, in Review's status line, the window's and the write-refused banner; a refusal on the job
(the lease lost meanwhile) says the same and the rows show what the database holds.

Synthetic databases only: a seeded UAT sandbox with a second engine standing in for the server's
process (a real lease), or a fake lease the test moves between held and not held.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton, QWidget
from sqlalchemy import Engine, text

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.writer_lease import LeaseHolder, WriterLease, WriterLeaseUnavailableError
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.pipeline import ReviewState
from beatneat.ui.approve_values_dialog import ApproveValuesDialog
from beatneat.ui.desktop_writer import (
    DESKTOP_WRITER_KIND,
    DesktopWriter,
    WriteRefused,
    lease_refusal,
    refusing_lease,
    review_status_words,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.writer_takeover import API_SERVER_KIND, MCP_SERVER_KIND, takeover_route

_WAIT_MS = 30_000
_SERVER_READ_ONLY = "This window is read-only while the background server writes."
_LOCAL = f"{_SERVER_READ_ONLY} Check the server or keep reading here."
_REMOTE = f"{_SERVER_READ_ONLY} You can keep reading here or stop the server where it runs."
NOT_APPROVED = f"Not approved · {_REMOTE}"
NOT_APPLIED = f"Not applied · {_REMOTE}"


def _decision_count(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text("SELECT COUNT(*) FROM review_decisions")).scalar_one())


def _review_says(window: MainWindow, full: str) -> None:
    """Review's own status line shows the first sentence (space is short), its tooltip the
    whole; the window's status line and the banner show the whole."""

    status = window.review_page.review_action_status
    assert status.text() == review_status_words(full)
    assert status.toolTip() == full
    assert window.status_label.text() == full
    assert full in _banner_text(window)


def _banner_text(window: MainWindow) -> str:
    # 0.8.x (unreleased; part Y): while the window is read-only the refusal is folded into the
    # read-only banner; otherwise it is the Change refused banner.
    banner = window.findChild(QWidget, "databaseWriteRefusedBanner") or window.findChild(
        QWidget, "readOnlyStartupNotice"
    )
    # 0.8.62 (Home header): a notice no longer stacks over the page; it waits in the Needs you
    # list of the title row (and Home's card), shown or not.
    assert banner is not None and banner in window.needs_you.panel.banners()
    summary = banner.findChild(QLabel, "shellBannerText")
    details = banner.findChild(QLabel, "shellBannerMoreText")
    toggle = banner.findChild(QPushButton, "shellBannerDetailsButton")
    assert summary is not None and not summary.isHidden()
    assert details is not None and toggle is not None
    if not details.text():
        return summary.text()
    # A compact first line can leave the full reason behind Show details.
    assert not toggle.isHidden()
    if not toggle.isChecked():
        toggle.click()
    assert not details.isHidden()
    return f"{summary.text()} {details.text()}"


def _no_recovery() -> int:
    raise AssertionError("a read-only desktop must not recover")


# -- a real lease held by "the automation API server" -------------------------------------------


@dataclass
class _ReadOnlySandbox:
    window: MainWindow
    desktop_engine: Engine
    source: Path


@contextmanager
def _read_only_sandbox(
    qtbot: Any, tmp_path: Path, name: str, *, approve_first: bool = False
) -> Iterator[_ReadOnlySandbox]:
    """A seeded UAT library, the desktop opened (as the application opens it: jobs off the GUI
    thread) while another engine's automation API server lease holds the database."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    database = seeded.app_paths.database_path
    if approve_first:
        # Approved before the server started (a desktop that could still write).
        factory = create_session_factory(create_database(database))
        with factory() as session:
            item = IdentificationReviewRepository(session).list_full_queue()[0]
        with factory.begin() as session:
            IdentificationReviewRepository(session).approve_candidates(
                (ReviewDecisionTarget(Path(item.path), item.top_candidate_id),)
            )
    server_engine = create_database(database)
    desktop_engine = create_database(database)
    server = WriterLease(server_engine, kind=API_SERVER_KIND, heartbeat_seconds=3600)
    lease = WriterLease(
        desktop_engine,
        kind=DESKTOP_WRITER_KIND,
        acquire_in_background=False,
        heartbeat_seconds=3600,
    )
    try:
        assert server.start()
        writer = DesktopWriter(lease, recover=_no_recovery)
        assert writer.start() is False
        factory = create_session_factory(desktop_engine)
        with factory() as session:
            settings = UserSettingsRepository(session).load()
        # 0.8.58: every state, so an approved proposal is listed beside the others.
        settings = settings.model_copy(update={"review_start_state": "all"})
        window = MainWindow(factory, user_settings=settings, defer_startup_work=True)
        qtbot.addWidget(window)
        window.attach_database_writer(writer)
        window.resize(1366, 768)
        window.show()
        window.navigation.setCurrentRow(Workspace.REVIEW)
        qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 1, timeout=_WAIT_MS)
        qtbot.waitUntil(
            lambda: not window._has_active_job(ignore_identification=True), timeout=_WAIT_MS
        )
        window.review_page.review_table.selectRow(0)
        # 0.8.33: the selected row's proposal is read off the GUI thread.
        qtbot.waitUntil(
            lambda: not window.review_selection_controller.selection_pending,
            timeout=_WAIT_MS,
        )
        # While the album's covers are read, the window's status line says that. Then it shows
        # what it said before.
        albums = window.review_page.albums
        qtbot.waitUntil(
            lambda: not albums._delay.isActive() and albums._activity_revision is None,
            timeout=_WAIT_MS,
        )
        yield _ReadOnlySandbox(window, desktop_engine, seeded.source_path)
        window.close()
    finally:
        lease.stop()
        server.stop()
        server_engine.dispose()
        desktop_engine.dispose()


def test_an_approval_in_a_read_only_window_is_refused_before_it_starts_and_says_why(
    qtbot: Any, tmp_path: Path
) -> None:
    with _read_only_sandbox(qtbot, tmp_path, "approve") as sandbox:
        window = sandbox.window
        page = window.review_page
        before = _decision_count(sandbox.desktop_engine)
        # The decisions say what they will do before a click: enabled (a click after the server
        # stopped takes the lease), with the reason in their tooltips and Review's guidance.
        assert page.approve_button.isEnabled()
        # 0.8.65: the tooltip names the key first.
        assert page.approve_button.toolTip().startswith(f"Approve (A): {_SERVER_READ_ONLY}")
        assert page.review_operator_guidance.text() == (
            f"{_SERVER_READ_ONLY} Decisions are refused here."
        )

        page.approve_button.click()
        QCoreApplication.processEvents()

        # Nothing started, nothing saved, and it says so where the click was, in the window's
        # status line and in the write-refused banner (it said "Review changed · refreshed
        # current state" and kept the reason in a tooltip).
        assert not window.review_approvals_controller.busy()
        _review_says(window, f"Not approved · {_LOCAL}")
        assert page.review_action_status.text() == (f"Not approved · {_SERVER_READ_ONLY}")
        assert _decision_count(sandbox.desktop_engine) == before
        qtbot.wait(200)
        assert window._review_items[0].review_state == ReviewState.REQUIRED.value
        assert "(" not in page.review_action_status.text()  # no codes, no holder ids


def test_a_window_connected_to_the_server_says_its_decision_is_recorded(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.65: it said "Decisions are refused here." although the server records them."""

    with _read_only_sandbox(qtbot, tmp_path, "connected") as sandbox:
        window = sandbox.window
        page = window.review_page
        selection = window.review_selection_controller
        decisions = (page.reject_button, page.keep_unresolved_action, page.approve_values_action)
        for control in decisions:
            assert "Check the server" in control.toolTip()

        monkeypatch.setattr(window.writer_lease_controller, "tool_server_connected", lambda: True)
        selection.update_review_decision_actions()
        selection.update_review_operator_guidance()

        guidance = page.review_operator_guidance.text()
        assert "refused" not in guidance and "read-only" not in guidance
        assert guidance.endswith("The background server records your decision.")
        assert page.approve_button.toolTip().endswith(
            "The background server records your decision."
        )
        own = [control.toolTip() for control in decisions]
        assert not any("read-only" in words or "Take over" in words for words in own)
        assert own[0].startswith("Keep as is")

        # Disconnected again, the refusal is back; with writing here, the buttons' own words.
        monkeypatch.setattr(window.writer_lease_controller, "tool_server_connected", lambda: False)
        selection.update_review_decision_actions()
        selection.update_review_operator_guidance()
        assert page.review_operator_guidance.text().endswith("Decisions are refused here.")
        assert "Check the server" in page.reject_button.toolTip()
        monkeypatch.setattr(
            window.writer_lease_controller, "review_read_only_hint", lambda _verb: ""
        )
        selection.update_review_decision_actions()
        assert [control.toolTip() for control in decisions] == own


def test_approve_and_apply_and_keep_as_is_are_refused_the_same_way(
    qtbot: Any, tmp_path: Path
) -> None:
    with _read_only_sandbox(qtbot, tmp_path, "approve-apply") as sandbox:
        window = sandbox.window
        page = window.review_page
        before = _decision_count(sandbox.desktop_engine)

        window.review_approvals_controller.approve_and_apply_selected()
        assert page.review_action_status.text().startswith(
            f"Not approved or applied · {_SERVER_READ_ONLY}"
        )
        # The accepted decision is never painted first ("Approve & Apply accepted").
        assert "accepted" not in page.review_action_status.text()

        page.reject_button.click()
        assert page.review_action_status.text().startswith(
            "Not kept as is · This window is read-only"
        )
        assert "Check the server" in page.review_action_status.toolTip()
        assert _decision_count(sandbox.desktop_engine) == before
        assert not window.review_approvals_controller.busy()


def test_approve_values_and_reviewer_decisions_ask_before_any_dialog(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_dialog(_dialog: object) -> int:
        raise AssertionError("no dialog opens in a read-only window")

    monkeypatch.setattr(ApproveValuesDialog, "exec", no_dialog)
    with _read_only_sandbox(qtbot, tmp_path, "values") as sandbox:
        window = sandbox.window
        page = window.review_page
        before = _decision_count(sandbox.desktop_engine)

        window.review_approvals_controller.approve_selected_values()
        assert page.review_action_status.text().startswith(
            "Values not approved · This window is read-only"
        )

        panel = page.reviewer_decision_panel
        panel.record("keep")
        assert panel.status.text() == f"Not recorded · {_SERVER_READ_ONLY}"
        assert window.status_label.text().startswith(panel.status.text())
        assert "Check the server" in window.status_label.text()
        assert _decision_count(sandbox.desktop_engine) == before


def test_approve_all_is_refused_before_its_question(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[object] = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **_kwargs: asked.append(args) or QMessageBox.StandardButton.Yes,
    )
    with _read_only_sandbox(qtbot, tmp_path, "approve-all") as sandbox:
        window = sandbox.window
        # No local automation server to ask. A local holder gets an asynchronous preview.
        monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: None)
        before = _decision_count(sandbox.desktop_engine)

        window.review_approvals_controller.approve_all_proposals()

        assert asked == []
        assert window.status_label.text().startswith("Nothing approved · This window is read-only")
        assert _decision_count(sandbox.desktop_engine) == before


def test_apply_and_the_apply_bar_are_refused_before_any_check_and_change_no_file(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _read_only_sandbox(qtbot, tmp_path, "apply", approve_first=True) as sandbox:
        window = sandbox.window
        monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: None)
        page = window.review_page
        content = sandbox.source.read_bytes()
        assert window._review_items[0].review_state == ReviewState.APPROVED.value
        bar = window.review_workspace.apply_bar
        # The bar says what Apply will do, and stays enabled.
        assert bar.apply_button.isEnabled()
        assert bar.detail_label.text().startswith(_SERVER_READ_ONLY)

        window.review_apply_controller.apply_review_selection()
        _review_says(window, f"Not applied · {_LOCAL}")
        assert window.review_apply_controller.preflight_job.thread is None

        window.review_queue_controller.apply_approved_from_bar()
        _review_says(window, f"Not applied · {_LOCAL}")
        assert window.review_apply_controller.preflight_job.thread is None
        assert sandbox.source.read_bytes() == content
        assert page.apply_file_changes_button.toolTip().startswith(_SERVER_READ_ONLY)


# -- a fake lease the test moves --------------------------------------------------------------

SERVER = LeaseHolder(API_SERVER_KIND, 4242, "another-computer:4242:remote00")


class _FakeLease:
    """A writer lease the test moves between held and not held."""

    def __init__(self, *, held: bool) -> None:
        self.held = held
        self.other_holder: str | None = None if held else SERVER.describe()
        self.other_holder_record: LeaseHolder | None = None if held else SERVER
        self.on_acquired: Callable[[bool], None] | None = None
        self.admit: Callable[[], None] | None = None

    def start(self) -> bool:
        return self.held

    def acquire(self) -> bool:
        return self.held

    def stop(self) -> None:
        self.held = False

    def lose(self) -> None:
        self.held = False
        self.other_holder = SERVER.describe()
        self.other_holder_record = SERVER

    @contextmanager
    def exempt(self) -> Iterator[None]:
        yield


def _seed_proposals(factory: SessionFactory, folder: Path, count: int) -> list[Path]:
    paths = []
    for number in range(1, count + 1):
        path = folder / f"track {number:02d}.mp3"
        path.write_bytes(b"synthetic mp3")
        with factory() as session:
            inventory = InventoryRepository(session)
            record = inventory.upsert_discovered_file(
                path=path, size_bytes=100, modified_time_ns=1, status="ok"
            )
            inventory.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=None,
                artist=None,
                album=None,
                album_artist=None,
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=None,
                date=None,
                genre=None,
                artwork_count=0,
                duration_seconds=180.0,
                bitrate=None,
                sample_rate=None,
                channels=None,
            )
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=f"fingerprint-{number}",
                duration_seconds=180,
                generated_at=datetime(2026, 7, 25, tzinfo=UTC),
            )
            IdentificationReviewRepository(session).replace_candidates(
                path,
                (
                    CandidateProposal(
                        provider="synthetic",
                        provider_recording_id=f"recording-{number}",
                        provider_release_id=None,
                        title=f"Your Song {number}",
                        artist="Your Artist",
                        album="Your Album",
                        release_group_id=None,
                        release_date=None,
                        original_release_date=None,
                        edition=None,
                        source_url=None,
                        confidence_score=0.9,
                        rank=1,
                        query_summary="synthetic",
                        retrieved_at=datetime(2026, 7, 25, tzinfo=UTC),
                        evidence=(),
                    ),
                ),
            )
            session.commit()
        paths.append(path)
    return paths


def _window(
    qtbot: Any, tmp_path: Path, lease: _FakeLease, *, count: int
) -> tuple[MainWindow, SessionFactory]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_proposals(factory, tmp_path, count)
    window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)
    writer = DesktopWriter(lease, recover=lambda: 0)
    writer.start()
    window.attach_database_writer(writer)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == count, timeout=_WAIT_MS)
    qtbot.waitUntil(
        lambda: not window._has_active_job(ignore_identification=True), timeout=_WAIT_MS
    )
    return window, factory


def test_approving_several_rows_and_bulk_apply_are_refused_in_a_read_only_window(
    qtbot: Any, tmp_path: Path
) -> None:
    window, factory = _window(qtbot, tmp_path, _FakeLease(held=False), count=3)
    page = window.review_page
    page.review_table.selectAll()
    qtbot.wait(50)

    assert window.review_approvals_controller.approve_selected_candidates(refresh_models=True) is (
        False
    )
    _review_says(window, NOT_APPROVED)
    with factory() as session:
        assert all(
            item.review_state == ReviewState.REQUIRED.value
            for item in IdentificationReviewRepository(session).list_full_queue()
        )
    window.review_apply_controller.start_bulk_apply(
        tuple(Path(item.path) for item in window._review_items), scope="approved"
    )
    _review_says(window, NOT_APPLIED)
    assert window.review_apply_controller.preflight_job.thread is None
    window.close()


def test_a_refusal_on_the_approval_job_says_so_and_shows_what_was_saved(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lease lost after the approval started (the check passed): the job's refusal is said
    as visibly as a refusal before it starts, never only in a tooltip, and the rows are not
    shown as approved."""

    lease = _FakeLease(held=True)
    window, factory = _window(qtbot, tmp_path, lease, count=2)
    page = window.review_page
    page.review_table.selectAll()
    qtbot.wait(50)
    original = IdentificationReviewRepository.approve_candidates

    def lose_the_lease(self: IdentificationReviewRepository, *args: Any, **kwargs: Any) -> int:
        lease.lose()
        raise WriterLeaseUnavailableError(
            "Another BeatNeat process holds the database write lease: " + SERVER.describe()
        )

    monkeypatch.setattr(IdentificationReviewRepository, "approve_candidates", lose_the_lease)
    assert window.review_approvals_controller.approve_selected_candidates(refresh_models=True)
    qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=_WAIT_MS)
    qtbot.waitUntil(
        lambda: not window.review_queue_controller._review_queue_runner.busy, timeout=_WAIT_MS
    )
    monkeypatch.setattr(IdentificationReviewRepository, "approve_candidates", original)

    _review_says(window, NOT_APPROVED)
    assert "Review changed" not in page.review_action_status.text()
    assert all(item.review_state == ReviewState.REQUIRED.value for item in window._review_items)
    with factory() as session:
        assert all(
            item.review_state == ReviewState.REQUIRED.value
            for item in IdentificationReviewRepository(session).list_full_queue()
        )
    window.close()


def test_the_refusal_stays_when_the_refreshed_rows_are_shown_after_it(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.64: after the refusal, the refreshed rows' selection is read off the GUI thread and
    shown after the refusal message. Showing it emptied Review's status line, so the refusal
    vanished a moment later (the test above caught it in 1 run of 35). The count of Review's
    lists, read beside the queue since 0.8.64, never writes the status line either. Both reads
    are held here until the refusal is shown."""

    import beatneat.ui.review_queue_controller as queue_module
    import beatneat.ui.review_selection_controller as selection_module

    lease = _FakeLease(held=True)
    window, _factory = _window(qtbot, tmp_path, lease, count=2)
    page = window.review_page
    selection = window.review_selection_controller
    page.review_table.selectAll()
    qtbot.waitUntil(lambda: not selection.selection_pending, timeout=_WAIT_MS)
    selection_gate = threading.Event()
    count_gate = threading.Event()
    read_selection = selection_module.read_review_selection
    read_count = queue_module.read_review_list_facts

    def held_selection(*args: Any, **kwargs: Any) -> Any:
        selection_gate.wait(_WAIT_MS / 1000)
        return read_selection(*args, **kwargs)

    def held_count(session: Any) -> Any:
        count_gate.wait(_WAIT_MS / 1000)
        return read_count(session)

    def lose_the_lease(self: IdentificationReviewRepository, *args: Any, **kwargs: Any) -> int:
        lease.lose()
        raise WriterLeaseUnavailableError(
            "Another BeatNeat process holds the database write lease: " + SERVER.describe()
        )

    monkeypatch.setattr(selection_module, "read_review_selection", held_selection)
    monkeypatch.setattr(queue_module, "read_review_list_facts", held_count)
    original = IdentificationReviewRepository.approve_candidates
    monkeypatch.setattr(IdentificationReviewRepository, "approve_candidates", lose_the_lease)
    try:
        assert window.review_approvals_controller.approve_selected_candidates(refresh_models=True)
        qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=_WAIT_MS)
        qtbot.waitUntil(
            lambda: not window.review_queue_controller._review_queue_runner.busy,
            timeout=_WAIT_MS,
        )
        monkeypatch.setattr(IdentificationReviewRepository, "approve_candidates", original)
        assert selection.selection_pending
        _review_says(window, NOT_APPROVED)

        count_gate.set()
        qtbot.waitUntil(
            lambda: not window.review_queue_controller._list_facts_runner.busy,
            timeout=_WAIT_MS,
        )
        _review_says(window, NOT_APPROVED)

        selection_gate.set()
        qtbot.waitUntil(lambda: not selection.selection_pending, timeout=_WAIT_MS)
        qtbot.wait(50)
        _review_says(window, NOT_APPROVED)
    finally:
        selection_gate.set()
        count_gate.set()
    window.close()


@pytest.mark.parametrize("message_precedes_second_click", [False, True])
def test_a_message_about_one_row_goes_when_another_row_is_shown(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, message_precedes_second_click: bool
) -> None:
    """0.8.64 (T1017): the status line is compared with the selection actually shown. The
    second row's read is held, then the third row is picked. A message about the second row,
    said before that click, goes when the third row is shown; one said after the click stays.
    The third row's read took over the revision noted for the second row's, so the second
    row's refusal stayed under the third row."""

    import beatneat.ui.review_selection_controller as selection_module

    window, _factory = _window(qtbot, tmp_path, _FakeLease(held=True), count=3)
    queue = window.review_queue_controller
    selection = window.review_selection_controller
    status = window.review_page.review_action_status
    qtbot.waitUntil(lambda: not selection.selection_pending, timeout=_WAIT_MS)
    paths = [Path(item.path) for item in window._review_items]
    assert queue.select_review_path(paths[0])
    qtbot.waitUntil(lambda: not selection.selection_pending, timeout=_WAIT_MS)
    entered = threading.Event()
    release = threading.Event()
    read_selection = selection_module.read_review_selection

    def held_once(*args: Any, **kwargs: Any) -> Any:
        if not entered.is_set():
            entered.set()
            release.wait(_WAIT_MS / 1000)
        return read_selection(*args, **kwargs)

    monkeypatch.setattr(selection_module, "read_review_selection", held_once)
    try:
        assert queue.select_review_path(paths[1])
        qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
        if message_precedes_second_click:
            status.setText("A refusal about the second row")
        assert queue.select_review_path(paths[2])
        if not message_precedes_second_click:
            status.setText("A message said after the last click")
        release.set()
        qtbot.waitUntil(lambda: not selection.selection_pending, timeout=_WAIT_MS)
        assert window.review_selection.review_path == paths[2]
        assert status.text() == (
            "" if message_precedes_second_click else "A message said after the last click"
        )
    finally:
        release.set()
    window.close()


@pytest.mark.parametrize("refusal_during_reread", [False, True])
def test_reading_the_same_row_again_keeps_a_refusal_shown_on_it(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusal_during_reread: bool
) -> None:
    """0.8.64 (T1017b): a refusal shown on the selected row stays when Review reads that same
    row again on its own (a reload of the queue). The revision noted for the row was dropped
    once the row was shown, so the next reread noted the line with the refusal on it, and
    showing the row emptied it. A refusal said while the reread is pending stayed already."""

    import beatneat.ui.review_selection_controller as selection_module

    window, _factory = _window(qtbot, tmp_path, _FakeLease(held=True), count=2)
    queue = window.review_queue_controller
    selection = window.review_selection_controller
    status = window.review_page.review_action_status
    path = Path(window._review_items[0].path)
    assert queue.select_review_path(path)
    qtbot.waitUntil(lambda: not selection.selection_pending, timeout=_WAIT_MS)
    assert window.review_selection.review_path == path
    entered = threading.Event()
    release = threading.Event()
    read_selection = selection_module.read_review_selection

    def held(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        release.wait(_WAIT_MS / 1000)
        return read_selection(*args, **kwargs)

    monkeypatch.setattr(selection_module, "read_review_selection", held)
    refusal = "Not approved: synthetic lease refusal."
    try:
        if not refusal_during_reread:
            status.setText(refusal)
        queue.reload_review_queue(after_write=False)
        qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
        if refusal_during_reread:
            status.setText(refusal)
        release.set()
        qtbot.waitUntil(lambda: not selection.selection_pending, timeout=_WAIT_MS)
        assert window.review_selection.review_path == path
        assert status.text() == refusal
    finally:
        release.set()
    window.close()


def test_a_refusal_on_a_write_job_says_so_too(qtbot: Any, tmp_path: Path) -> None:
    lease = _FakeLease(held=True)
    window, _factory = _window(qtbot, tmp_path, lease, count=1)
    controller = window.review_apply_controller
    lease.lose()

    controller._on_file_preflight_finished(WriteRefused("refused by the writer lease"))
    _review_says(window, NOT_APPLIED)

    # A refused write job may have written a file before its record was refused: "stopped",
    # never "not applied", and the file is left to the next startup recovery.
    controller._file_mutation_action = "bulk_apply"
    controller._on_file_mutation_finished(WriteRefused("refused by the writer lease"))
    _review_says(
        window,
        f"Bulk Apply stopped · {_REMOTE} "
        "A file already written is checked by the next startup recovery.",
    )
    controller._file_mutation_action = "undo"
    controller._on_file_mutation_finished(WriteRefused("refused by the writer lease"))
    assert window.review_page.review_action_status.text() == (f"Undo stopped · {_SERVER_READ_ONLY}")
    assert _REMOTE in window.status_label.text()
    window.close()


def test_the_refusal_helpers_find_the_lease_behind_wrapped_errors() -> None:
    refusal = WriterLeaseUnavailableError("held elsewhere")
    try:
        try:
            raise refusal
        except WriterLeaseUnavailableError as exc:
            raise ValueError("the transaction failed") from exc
    except ValueError as wrapped:
        assert lease_refusal(wrapped) is refusal
    assert lease_refusal(ValueError("other")) is None

    def refused() -> int:
        raise RuntimeError("wrapped") from refusal

    def broken() -> int:
        raise KeyError("not a refusal")

    assert refusing_lease(refused)() == WriteRefused("held elsewhere")
    assert refusing_lease(lambda: 7)() == 7
    with pytest.raises(KeyError):
        refusing_lease(broken)()
    assert review_status_words("Not approved · a. B c.") == "Not approved · a."
    assert review_status_words("One sentence.") == "One sentence."


def test_refusal_wording_names_each_holder_plainly(qtbot: Any, tmp_path: Path) -> None:
    lease = _FakeLease(held=False)
    window, _factory = _window(qtbot, tmp_path, lease, count=1)
    controller = window.writer_lease_controller
    host = socket.gethostname()
    for kind, computer, answered, expected in (
        (API_SERVER_KIND, host, True, "Take over writing to approve."),
        (API_SERVER_KIND, host, False, "Check the server"),
        (API_SERVER_KIND, "other-" + host, True, "keep reading"),
        (
            MCP_SERVER_KIND,
            host,
            False,
            "An AI app's helper makes the changes now. "
            "Close the AI app that started it, or keep reading here.",
        ),
        (DESKTOP_WRITER_KIND, host, False, "Close the other window or work there."),
        ("something else", host, False, "keep reading"),
    ):
        holder = LeaseHolder(kind, 1, f"{computer}:1:abcd")
        lease.other_holder_record = holder
        controller._server_holder = holder.holder if answered else None
        text_shown = controller.review_refusal_text("Not approved", "approve")
        assert expected in text_shown, kind
        can_ask = takeover_route(holder).available and answered
        for reason in (
            text_shown,
            controller.review_read_only_hint("apply"),
            controller.unrouted_tool_reason(),
        ):
            assert reason is not None
            assert ("Take over writing" in reason) == can_ask
            assert "process 1" not in reason and ":1:abcd" not in reason

    # A batch refused part-way says how many were saved first.
    lease.other_holder_record = LeaseHolder(API_SERVER_KIND, 1, "computer:1:abcd")
    window.review_approvals_controller._show_refused(WriteRefused("refused", 3, 14))
    partial = f"Saved 3 of 14; the rest not saved · {_SERVER_READ_ONLY}"
    assert window.review_page.review_action_status.text() == partial
    assert window.status_label.text().startswith(f"Saved 3 of 14; the rest not saved · {_REMOTE}")
    qtbot.waitUntil(
        lambda: not window.review_queue_controller._review_queue_runner.busy, timeout=_WAIT_MS
    )
    assert window.review_page.review_action_status.text() == partial
    lease.held = True
    assert controller.review_read_only_hint("apply") == ""
    window.close()


def test_account_connection_only_offers_an_available_takeover(qtbot: Any, tmp_path: Path) -> None:
    lease = _FakeLease(held=False)
    window, _ = _window(qtbot, tmp_path, lease, count=1)
    controller = window.writer_lease_controller
    host = socket.gethostname()
    for kind, computer, answered, instruction in (
        (API_SERVER_KIND, host, True, "Take over writing"),
        (API_SERVER_KIND, host, False, "keep reading"),
        (API_SERVER_KIND, "other-" + host, True, "keep reading"),
        (MCP_SERVER_KIND, host, False, "helper"),
        (DESKTOP_WRITER_KIND, host, False, "Close that window"),
        ("other", host, False, "keep reading"),
    ):
        holder = LeaseHolder(kind, 42, f"{computer}:42:synthetic")
        lease.other_holder_record = holder
        controller._server_holder = holder.holder if answered else None
        hint = window.maintenance_controller._acoustid_link_blocker()
        can_ask = takeover_route(holder).available and answered
        assert ("Take over writing" in hint) == can_ask, (kind, answered, hint)
        assert instruction in hint
        assert "AcoustID" in hint
    window.close()
