"""0.8.20: a desktop write's automatic Plex sync runs, or says why it didn't.

Example: after Take over writing, two Review proposals were applied (a retag, and a retag
with a rename) with ``plex_sync_mode`` automatic; Plex kept the old values and no
Plex sync row was ever recorded. The desktop ran the sync's preview and its execute on two
``AutomationService`` instances: the execute recomputed the comparison, found the just-written
track by the identity the preview had cached instead of by its path, and refused ("confirmation
does not match the current exact preview") before anything reached Plex. Now one service serves
both phases, the automatic sync starts on its own once no write runs, and every sync that does not
update Plex is a "Plex wasn't updated" banner with Synchronize now.

The UAT seed, a temporary database and a transport-level fake Plex (or recorded service calls);
no request leaves the process.
"""

from __future__ import annotations

import os
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QLabel, QListWidget, QMessageBox, QPushButton, QTableView
from tests.ui.test_uat_workflow import _ONE_PIXEL_PNG, _select_and_approve
from tests.unit.automation.plex_fakes import FakePlex
from tests.unit.automation.test_v0861_repair_on_apply import _second_track

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.plex_integration import PlexClient
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.ui import plex_sync_controller as plex_sync
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.shell_banners import Banner

_WAIT_MS = 60_000


class _UpdatingPlex(FakePlex):
    """The fake Plex, also applying the metadata PUTs a sync sends (so it can verify them)."""

    def __call__(self, method: str, url: str, headers: Any, _timeout: float, _size: int) -> bytes:
        if method == "PUT":
            query = parse_qs(urlparse(url).query)
            key = (query.get("id") or [""])[0]
            track = self.tracks.get(key)
            if track is not None:
                if "title.value" in query:
                    track.title = query["title.value"][0]
                if "originalTitle.value" in query:
                    track.artist = query["originalTitle.value"][0]
                if "originallyAvailableAt.value" in query:
                    track.date = query["originallyAvailableAt.value"][0]
                if "album.title.value" in query:
                    self.albums[track.album_key].title = query["album.title.value"][0]
                if "artist.title.value" in query:
                    album = self.albums[track.album_key]
                    self.artists[album.artist_key].title = query["artist.title.value"][0]
        return super().__call__(method, url, headers, _timeout, _size)


def _seed(tmp_path: Path, name: str, **settings: object) -> tuple[UatSeedResult, Any]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with session_factory.begin() as session:
        repository = UserSettingsRepository(session)
        repository.save(
            repository.load().model_copy(
                update={
                    "plex_enabled": True,
                    "plex_sync_mode": "automatic",
                    "plex_library_key": "1",
                    "plex_server_url": "http://127.0.0.1:32400",
                    "plex_windows_root": str(seeded.media_directory),
                    "plex_server_root": "/music",
                    "plex_credential_ref": "keyring:mp3-cleaner/plex",
                    "backup_directory": str(seeded.backup_directory),
                    "path_update_mode": "keep_current",
                    **settings,
                }
            )
        )
    return seeded, session_factory


def _window(qtbot: Any, seeded: UatSeedResult, session_factory: Any, **kwargs: Any) -> MainWindow:
    window = MainWindow(session_factory, cache_dir=seeded.app_paths.cache_dir, **kwargs)
    qtbot.addWidget(window)
    return window


def _accept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )


class _Calls:
    """Recorded Plex sync calls: (phase, paths, scan_required, the service that ran them)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Path, ...], object, int]] = []
        self.fail_preview: str | None = None

    def phases(self) -> list[str]:
        return [call[0] for call in self.calls]


def _record_plex(monkeypatch: pytest.MonkeyPatch) -> _Calls:
    calls = _Calls()

    def preview(self: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.calls.append(("preview", tuple(paths), kwargs.get("scan_required"), id(self)))
        if calls.fail_preview is not None:
            raise ValueError(calls.fail_preview)
        return {
            "preview": {"sources": [str(path) for path in paths]},
            "confirmation_id": "confirmed",
            "preview_id": "confirmed",
        }

    def execute(self: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.calls.append(("execute", tuple(paths), kwargs.get("scan_required"), id(self)))
        assert kwargs["confirmation_id"] == "confirmed"
        return {"targeted_scan_count": 0, "metadata_update_count": len(paths)}

    monkeypatch.setattr(AutomationService, "preview_plex_sync", preview)
    monkeypatch.setattr(AutomationService, "execute_plex_sync", execute)
    return calls


def test_review_can_finish_an_apply_during_automatic_plex_followup(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "review-during-plex")
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    from PySide6.QtCore import QThread

    # A pending worker stands in for Plex without starting a network request.
    plex.sync_job.thread = QThread(window)
    try:
        assert window._has_active_job(ignore_automatic_plex=True)
        plex._plex_sync_automatic = True
        _apply_review(qtbot, window)
        assert window._last_file_receipt is not None
        assert plex.sync_job.thread is not None
    finally:
        plex.sync_job.thread = None
        plex._automatic_timer.stop()
        window.close()


def test_bulk_apply_writes_all_approved_files_during_automatic_plex_followup(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "bulk-during-plex", review_start_state="all")
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(seeded.source_path, seeded.candidate_id)
        second, _ = _second_track(service, seeded, "Second.mp3", "Second reviewed title")
    window = _window(qtbot, seeded, session_factory)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert window.review_queue_controller.select_review_paths((seeded.source_path, second))
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)
    plex._plex_sync_automatic = True
    try:
        window.review_apply_controller.bulk_apply_selected_file_changes()
        qtbot.waitUntil(lambda: window._last_bulk_file_receipt is not None, timeout=_WAIT_MS)
        assert plex.sync_job.thread is not None
        assert {
            member.source_path for member in window._last_bulk_file_receipt.member_receipts
        } == {
            seeded.source_path,
            second,
        }
    finally:
        plex.sync_job.thread = None
        plex._automatic_timer.stop()
        window.close()


def test_the_auto_selected_row_can_apply_while_plex_catches_up(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "auto-selected-during-plex", review_start_state="all")
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        second, _ = _second_track(
            service, seeded, "Synthetic Successor.mp3", "Second reviewed title"
        )
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)
    plex._plex_sync_automatic = True
    try:
        window.navigation.setCurrentRow(Workspace.REVIEW)
        assert window.review_queue_controller.select_review_path(seeded.source_path)
        window.review_approvals_controller.approve_selected_candidate()
        window.review_apply_controller.apply_review_selection()
        qtbot.waitUntil(lambda: window._last_file_receipt is not None, timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: window.review_selection.review_path == second, timeout=_WAIT_MS)
        first = window._last_file_receipt
        window.review_apply_controller.apply_review_selection()
        qtbot.waitUntil(lambda: window._last_file_receipt is not first, timeout=_WAIT_MS)
        assert window._last_file_receipt.source_path == second
        assert plex.sync_job.thread is not None
    finally:
        plex.sync_job.thread = None
        plex._automatic_timer.stop()
        window.close()


def test_approve_and_apply_finishes_during_automatic_plex_followup(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "approve-and-apply-during-plex")
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    page = window.review_page
    page.review_table.selectRow(0)
    targets = window.review_approvals_controller.selected_review_targets()
    assert len(targets) == 1
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)
    plex._plex_sync_automatic = True
    try:
        assert page.approve_and_apply_button.isEnabled()
        page.approve_and_apply_button.click()
        qtbot.waitUntil(lambda: window._last_file_receipt is not None, timeout=15_000)
        assert window._last_file_receipt.source_path == targets[0].path
        assert plex.sync_job.thread is not None
        assert not window.review_apply_controller.has_queued_review_actions()
    finally:
        plex.sync_job.thread = None
        plex._plex_sync_automatic = False
        plex._automatic_timer.stop()
        window.close()


@pytest.mark.parametrize("case", ["same-source", "replaced-source", "cancelled"])
def test_queued_approval_applies_only_its_original_file_without_changing_the_selection(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    seeded, session_factory = _seed(
        tmp_path,
        "queued-exact-target",
        review_start_state="all",
        apply_changes_immediately=False,
    )
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        another, _ = _second_track(service, seeded, "Another.mp3", "Another reviewed title")
    window = _window(qtbot, seeded, session_factory)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    queue = window.review_queue_controller
    assert queue.select_review_path(seeded.source_path)
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)
    confirmations = []

    def confirm(_parent: object, specification: object, **_options: object) -> bool:
        assert plex.sync_job.thread is not None
        assert window._last_file_receipt is None
        confirmations.append(specification)
        return case != "cancelled"

    monkeypatch.setattr("beatneat.ui.review_apply_controller.confirm_write", confirm)
    try:
        window.review_approvals_controller.approve_and_apply_selected()
        assert window.review_apply_controller.queued_approved_count() == 1
        qtbot.waitUntil(lambda: len(confirmations) == 1, timeout=_WAIT_MS)
        assert queue.select_review_path(another)
        selected = []
        window.review_page.review_table.selectionModel().selectionChanged.connect(
            lambda *_: selected.append(window.review_selection.review_path)
        )
        if case == "replaced-source":
            path = seeded.source_path
            stat = path.stat()
            data = path.read_bytes()
            path.write_bytes(data[:-1] + bytes((data[-1] ^ 1,)))
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        plex.sync_job.thread = None
        if case == "replaced-source":
            qtbot.waitUntil(
                lambda: (
                    "Review changed while Apply was queued"
                    in window.review_page.review_action_status.text()
                ),
                timeout=_WAIT_MS,
            )
            assert window._last_file_receipt is None
            assert (
                "Review changed"
                in queue.review_items_at((seeded.source_path,))[seeded.source_path].reason
            )
        elif case == "cancelled":
            from beatneat.db.review_repository import IdentificationReviewRepository

            assert window._last_file_receipt is None
            assert not window.review_apply_controller.has_queued_review_actions()
            with session_factory() as session:
                assert (
                    IdentificationReviewRepository(session).get_approved_decision(
                        seeded.source_path, seeded.candidate_id
                    )
                    is not None
                )
        else:
            qtbot.waitUntil(lambda: window._last_file_receipt is not None, timeout=_WAIT_MS)
            assert window._last_file_receipt.source_path == seeded.source_path
        assert window.review_selection.review_path == another
        assert seeded.source_path not in selected
        assert len(confirmations) == 1
    finally:
        plex.sync_job.thread = None
        plex._automatic_timer.stop()
        window.close()


@pytest.mark.parametrize("changed_choice", (False, True), ids=("unchanged", "choice-edited"))
def test_approve_and_apply_waits_for_manual_plex_and_rechecks_the_choice(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    changed_choice: bool,
) -> None:
    seeded, session_factory = _seed(tmp_path, "queue-review-approval")
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    page = window.review_page
    window.navigation.setCurrentRow(Workspace.REVIEW)
    page.review_table.selectRow(0)
    controller = window.review_approvals_controller
    targets = controller.selected_review_targets()
    assert len(targets) == 1
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)
    try:
        controller.approve_and_apply_selected()
        assert window._last_file_receipt is None
        assert "starts when Syncing Plex finishes (1 waiting)" in page.review_action_status.text()
        assert any(
            "1 waiting" in job.detail
            for job in window.shell.running_jobs()
            if job.key == "review_apply_waiting"
        )
        if changed_choice:
            keep_title = page.lock_title_field_checkbox
            keep_title.setChecked(not keep_title.isChecked())
        else:
            page.review_table.clearSelection()
        plex.sync_job.thread = None
        if changed_choice:
            qtbot.waitUntil(lambda: "Review changed" in page.review_action_status.text())
            assert window._last_file_receipt is None
        else:
            qtbot.waitUntil(lambda: window._last_file_receipt is not None, timeout=15_000)
            assert window._last_file_receipt.source_path == targets[0].path
    finally:
        plex.sync_job.thread = None
        plex._automatic_timer.stop()
        window.close()


def test_approve_all_records_proposals_while_automatic_plex_is_running(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "approve-all-during-plex")
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)
    plex._plex_sync_automatic = True
    try:
        window.review_approvals_controller.approve_all_proposals()
        from beatneat.db.review_repository import IdentificationReviewRepository

        def recorded() -> bool:
            with session_factory() as session:
                return (
                    IdentificationReviewRepository(session).get_approved_decision(
                        seeded.source_path, seeded.candidate_id
                    )
                    is not None
                )

        qtbot.waitUntil(recorded, timeout=15_000)
        assert plex.sync_job.thread is not None and plex._plex_sync_automatic
        assert window._last_file_receipt is None
    finally:
        plex.sync_job.thread = None
        window.close()


@pytest.mark.skipif(
    os.name != "nt", reason="Mapped-drive and UNC path spelling is Windows-specific"
)
def test_automatic_followup_merges_share_spelling_and_skips_an_unknown_path(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.filesystem import path_identity

    seeded, session_factory = _seed(tmp_path, "plex-scope-spellings")
    calls = _record_plex(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    share = Path(r"\\synthetic-host\sandbox")
    drive = str(seeded.media_directory) + "\\"
    monkeypatch.setattr(
        path_identity,
        "mapped_drive_roots",
        lambda: ((str(share).rstrip("\\").casefold() + "\\", drive),),
    )
    equivalent = share / seeded.source_path.name
    missing = seeded.media_directory / "Never scanned.mp3"
    try:
        window.plex_sync_controller.queue_automatic_plex_sync(
            (seeded.source_path, equivalent, missing)
        )
        _wait_for_sync(qtbot, window, calls)
        assert [paths for _phase, paths, _scan, _service in calls.calls] == [
            (seeded.source_path,),
            (seeded.source_path,),
        ]
        assert "1 queued path was skipped" in window.status_label.text()
    finally:
        window.close()


def test_bulk_review_refusals_name_the_active_blocker(qtbot: Any, tmp_path: Path) -> None:
    seeded, session_factory = _seed(tmp_path, "bulk-review-refusal")
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)
    try:
        controller = window.review_apply_controller
        status = window.review_page.review_action_status
        controller.bulk_apply_selected_file_changes()
        assert "Bulk Apply refused" in status.text() and "another task" in status.text()
        window._last_bulk_file_receipt = object()
        controller.undo_last_bulk_file_changes()
        assert "Bulk Undo refused" in status.text() and "another task" in status.text()
    finally:
        window._last_bulk_file_receipt = None
        plex.sync_job.thread = None
        window.close()


def test_plex_checkpoint_reports_each_save_failure_and_wakes_the_pending_update(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from concurrent.futures import Future
    from types import SimpleNamespace

    seeded, session_factory = _seed(tmp_path, "plex-checkpoint-save")
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    broken: Future[None] = Future()
    broken.set_exception(OSError("synthetic journal failure"))
    saved: Future[None] = Future()
    saved.set_result(None)
    receipts = iter((broken, saved))
    executor = SimpleNamespace(submit=lambda *_args: next(receipts))
    try:
        plex._load_automatic_checkpoint()
        qtbot.waitUntil(lambda: plex._checkpoint_reader is None and not plex._checkpoint_writes)
        assert plex._checkpoint_profile == plex._automatic_profile() is not None
        with monkeypatch.context() as patch:
            patch.setattr(plex, "_checkpoint_worker", lambda: executor)
            plex._pending_automatic_plex_paths = (seeded.source_path,)
            plex._save_automatic_checkpoint()
            plex._save_automatic_checkpoint()
            plex._automatic_timer.start(1_000)

            plex._poll_automatic_checkpoint()

            assert "Could not save the pending Plex update" in window.status_label.text()
            assert plex._automatic_timer.remainingTime() == 0
    finally:
        plex._automatic_timer.stop()
        window.close()


def test_automatic_plex_scans_only_folders_with_moved_files(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.db.repositories import InventoryRepository

    seeded, session_factory = _seed(tmp_path, "plex-scan-mixed")
    calls = _record_plex(monkeypatch)
    original = AutomationService.preview_plex_sync
    scopes: list[list[Path]] = []

    def preview(service: AutomationService, paths: list[Path], **options: Any) -> dict[str, Any]:
        scopes.append(options["scan_roots"])
        return original(service, paths, **options)

    monkeypatch.setattr(AutomationService, "preview_plex_sync", preview)
    renamed = seeded.media_directory / "Renamed" / "New Name.mp3"
    tagged = seeded.media_directory / "Tags Only" / "Same Name.mp3"
    for path in (renamed, tagged):
        path.parent.mkdir()
        path.write_bytes(seeded.source_path.read_bytes())
        with session_factory.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=path,
                size_bytes=path.stat().st_size,
                modified_time_ns=path.stat().st_mtime_ns,
                status="ok",
            )
    window = _window(qtbot, seeded, session_factory)
    try:
        window.plex_sync_controller.queue_automatic_plex_sync(
            (renamed, tagged), scan_required=True, pending_discovery=(renamed,)
        )
        _wait_for_sync(qtbot, window, calls)
        assert calls.calls[0][1] == (renamed, tagged)
        assert scopes == [[renamed.parent]]
    finally:
        window.close()


def test_a_new_receipt_retries_a_stale_automatic_sync_without_a_banner(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from threading import Event

    seeded, session_factory = _seed(tmp_path, "plex-newer-receipt")
    calls = _record_plex(monkeypatch)
    original = AutomationService.execute_plex_sync
    entered = Event()
    release = Event()

    def execute(service: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        result = original(service, paths, **kwargs)
        if not entered.is_set():
            entered.set()
            release.wait(30)
            raise ValueError("Plex sync confirmation does not match the current exact preview.")
        return result

    monkeypatch.setattr(AutomationService, "execute_plex_sync", execute)
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    reported: list[str] = []
    monkeypatch.setattr(
        plex, "_report_automatic_problem", lambda reason, *_args, **_kwargs: reported.append(reason)
    )
    try:
        scope = (seeded.source_path,)
        plex.queue_automatic_plex_sync(scope)
        qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
        plex.queue_automatic_plex_sync(scope)
        release.set()
        _wait_for_sync(qtbot, window, calls, phases=4)
        assert calls.phases() == ["preview", "execute", "preview", "execute"]
        assert not reported
    finally:
        release.set()
        window.close()


def test_a_second_move_captures_history_before_the_automatic_carry(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from threading import Event

    seeded, session_factory = _seed(tmp_path, "plex-history-fence")
    _record_plex(monkeypatch)
    first_verifying, second_captured = Event(), Event()
    sequence: list[str] = []
    calls = 0

    def execute(_service: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            first_verifying.set()
            assert second_captured.wait(15)
        if not kwargs["can_carry_history"]():
            sequence.append("deferred")
            return {"history_carries_deferred": True}
        sequence.append("carried")
        return {"metadata_update_count": len(paths)}

    monkeypatch.setattr(AutomationService, "execute_plex_sync", execute)
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    try:
        plex.queue_automatic_plex_sync((seeded.source_path,))
        qtbot.waitUntil(first_verifying.is_set, timeout=_WAIT_MS)
        plex.history_capture_fence.start_capture()
        sequence.append("captured")
        plex.history_capture_fence.finish_capture()
        second_captured.set()
        qtbot.waitUntil(lambda: calls == 2 and window._plex_sync_thread is None, timeout=_WAIT_MS)
        assert sequence == ["captured", "deferred", "carried"]
        assert window.findChild(Banner, "plexNotUpdatedBanner") is None
    finally:
        second_captured.set()
        window.close()


@pytest.mark.parametrize("restart", (False, True), ids=("same-window", "after-restart"))
def test_paused_automatic_followup_continues_with_its_original_scope(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, restart: bool
) -> None:
    from threading import Event

    seeded, session_factory = _seed(tmp_path, "pause-automatic-plex")
    calls = _record_plex(monkeypatch)
    original = AutomationService.execute_plex_sync
    entered = Event()
    release = Event()
    executions: list[dict[str, Any]] = []

    def execute(service: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        executions.append(kwargs)
        result = original(service, paths, **kwargs)
        if not entered.is_set():
            entered.set()
            release.wait(30)
            return {**result, "cancelled": kwargs["is_cancelled"]()}
        return result

    monkeypatch.setattr(AutomationService, "execute_plex_sync", execute)
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    try:
        paths = (seeded.source_path,)
        plex.queue_automatic_plex_sync(paths, scan_required=True, pending_discovery=paths)
        qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
        assert plex.sync_job.pause()
        release.set()
        qtbot.waitUntil(plex.sync_job.can_continue, timeout=_WAIT_MS)
        assert _not_updated(window) is None
        plex.queue_automatic_plex_sync(paths)
        if restart:
            window.close()
            window = _window(qtbot, seeded, session_factory)
            plex = window.plex_sync_controller
            qtbot.waitUntil(plex.sync_job.can_continue, timeout=_WAIT_MS)
        plex.start_pending_automatic_plex_sync()
        assert plex.sync_job.can_continue()
        assert not plex.sync_job.active()
        assert plex._continue_sync()
        _wait_for_sync(qtbot, window, calls, phases=4)
        assert len(executions) == 2
        assert all(run["automatic_followup"] is True for run in executions)
        assert all(run["pending_discovery"] == paths for run in executions)
    finally:
        release.set()
        window.close()


def _not_updated(window: MainWindow) -> Banner | None:
    return window.banners.banner(plex_sync.AUTOMATIC_SYNC_BANNER_KEY)


def _apply_review(qtbot: Any, window: MainWindow) -> None:
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=_WAIT_MS,
    )


def _wait_for_sync(qtbot: Any, window: MainWindow, calls: _Calls, phases: int = 2) -> None:
    qtbot.waitUntil(
        lambda: len(calls.calls) >= phases and window._plex_sync_thread is None,
        timeout=_WAIT_MS,
    )


# -- the production failure ------------------------------------------------------------------


def test_review_apply_updates_plex_through_one_service(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The root cause: the execute confirms the preview it was given, so the PUT reaches Plex.

    A writable cache folder (as in production) is what made the second service find the track by
    its cached identity and refuse.
    """

    seeded, session_factory = _seed(tmp_path, "plex-apply")
    plex = _UpdatingPlex()
    plex.artist("100", "Old Artist")
    plex.album("200", "Old Album", "100")
    plex.track("300", ["/music/Synthetic Source.mp3"], title="Old Title", album_key="200")
    plex.tracks["300"].thumb = "/library/metadata/200/thumb/1"
    services: list[int] = []

    def client(
        service: AutomationService, settings: object, *, require_token: bool = False
    ) -> PlexClient:
        services.append(id(service))
        return PlexClient(
            "http://127.0.0.1:32400",
            token="token",
            transport=plex,
            upload_transport=lambda *_args: b"{}",
        )

    monkeypatch.setattr(AutomationService, "_plex_client", client)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)

    _apply_review(qtbot, window)
    qtbot.waitUntil(lambda: bool(plex.queries("PUT ")), timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: window._plex_sync_thread is None, timeout=_WAIT_MS)

    assert "id=300" in plex.queries("PUT ")[0]
    assert plex.tracks["300"].title == "Synthetic Verified Title"
    assert len(set(services)) == 1, "the preview and the execute share one service"
    assert _not_updated(window) is None
    assert "Plex Sync verified" in window.status_label.text()
    window.close()


def test_review_apply_with_a_rename_queues_a_scan_and_starts_the_sync(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-rename", path_update_mode="standardized")
    calls = _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)

    # Independent of the completion slot's own steps after the queue (the Review fix covers one).
    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        _wait_for_sync(qtbot, window, calls)

    target = (
        seeded.media_directory
        / "MP3 Cleaner UAT"
        / "Synthetic Verified Album"
        / "01-01 - Synthetic Verified Title.mp3"
    )
    assert target.is_file()
    assert calls.phases() == ["preview", "execute"]
    preview, execute = calls.calls
    assert preview[1] == (target,) and preview[2] is True
    assert execute[3] == preview[3], "the execute runs on the preview's service"
    assert _not_updated(window) is None
    window.close()


def test_a_cover_write_queues_and_starts_the_sync(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(
        tmp_path, "plex-cover", online_lookup_enabled=True, confirm_artwork_replacement=True
    )
    calls = _record_plex(monkeypatch)
    _accept(monkeypatch)
    image_url = "https://coverartarchive.org/release/87654321-4321-4321-8321-cba987654321/front"
    image = CoverArtImage(
        image_id=1,
        image_url=image_url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Synthetic UAT artwork",
    )
    picture = ArtworkImageBytes(
        url=image_url,
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
        width=1,
        height=1,
        final_url=image_url,
    )

    class Covers:
        def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
            return ArtworkDiscovery(
                release=CoverArtRelease(
                    release_id=release_id or "",
                    images=(image,),
                    retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
                    from_cache=False,
                ),
                candidates=(ArtworkCandidate(image=image, thumbnail=picture),),
                context_id=kwargs.get("context_id"),
            )

        @staticmethod
        def fetch_full_resolution(
            _discovery: ArtworkDiscovery, _candidate: ArtworkCandidate
        ) -> ArtworkImageBytes:
            return picture

    covers = Covers()
    window = _window(
        qtbot, seeded, session_factory, artwork_service_factory=lambda _settings: covers
    )
    _select_and_approve(window)
    lookup = window.findChild(QPushButton, "lookupCoverArtMetadataButton")
    view_full = window.findChild(QPushButton, "viewFullArtworkButton")
    embed = window.findChild(QPushButton, "embedSelectedArtworkButton")
    lookup.click()
    qtbot.waitUntil(view_full.isEnabled, timeout=_WAIT_MS)
    view_full.click()
    qtbot.waitUntil(lambda: window._cover_art_thread is None, timeout=_WAIT_MS)
    status = window.findChild(QLabel, "coverArtMetadataStatus")
    assert embed.isEnabled(), (status.text(), status.toolTip())
    embed.click()
    qtbot.waitUntil(
        lambda: (
            window._artwork_preflight_thread is None and window._artwork_mutation_thread is None
        ),
        timeout=_WAIT_MS,
    )
    _wait_for_sync(qtbot, window, calls)

    assert calls.phases() == ["preview", "execute"]
    assert calls.calls[0][1] == (seeded.source_path,)
    assert calls.calls[1][3] == calls.calls[0][3]
    window.close()


def test_a_rename_queues_and_starts_the_sync(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(
        tmp_path,
        "plex-filename",
        path_update_mode="standardized",
        naming_template="{title} - {artist}.mp3",
    )
    calls = _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_page.inventory_table.selectRow(0)

    window.filename_rename_controller.rename_selected_files()
    qtbot.waitUntil(
        lambda: (
            window._filename_preflight_thread is None and window._filename_mutation_thread is None
        ),
        timeout=_WAIT_MS,
    )
    _wait_for_sync(qtbot, window, calls)

    target = seeded.media_directory / "Synthetic Source - MP3 Cleaner UAT.mp3"
    assert target.is_file()
    assert calls.phases() == ["preview", "execute"]
    assert calls.calls[0][1] == (target,) and calls.calls[0][2] is True
    window.close()


# -- Recycle Bin moves -------------------------------------------------------------------------


class _RemovalService:
    """``preview/execute_library_delete`` and the Synchronize now rescan, recorded."""

    def __init__(self, rescan: dict[str, Any]) -> None:
        self.rescan = rescan
        self.rescans: list[list[Path]] = []

    def preview_library_delete(self, paths: list[Path]) -> dict[str, Any]:
        return {"file_count": len(paths), "total_bytes": 10, "confirmation_id": "remove"}

    def execute_library_delete(
        self, paths: list[Path], *, confirmation_id: str, **hooks: Any
    ) -> dict[str, Any]:
        assert confirmation_id == "remove"
        # 0.8.22: the desktop's move stops between files (its job's Pause and Stop).
        assert set(hooks) == {"is_cancelled", "progress"}
        return {
            "completed_count": len(paths),
            "failed_count": 0,
            "completed": [{"operation_id": "op"} for _path in paths],
            "failed": [],
            "plex_rescan": self.rescan,
        }

    def rescan_removed_plex_folders(self, paths: list[Path]) -> dict[str, Any]:
        self.rescans.append(paths)
        return {"status": "completed", "verified": True}


def _move_to_recycle_bin(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rescan: dict[str, Any]
) -> tuple[MainWindow, _RemovalService, UatSeedResult]:
    seeded, session_factory = _seed(tmp_path, "plex-recycle")
    service = _RemovalService(rescan)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    monkeypatch.setattr(window, "_automation_service_for_window", lambda: service)
    monkeypatch.setattr(
        plex_sync._SyncService,
        "get",
        lambda _self: service,  # type: ignore[return-value]
    )
    window.library_delete_controller.start_recoverable_library_delete((seeded.source_path,))
    qtbot.waitUntil(lambda: window._library_delete_thread is None, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: window._library_delete_thread is None, timeout=_WAIT_MS)
    qtbot.wait(50)
    qtbot.waitUntil(lambda: window._library_delete_thread is None, timeout=_WAIT_MS)
    return window, service, seeded


def test_a_recycle_bin_move_whose_plex_rescan_is_verified_shows_no_banner(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window, _service, _seeded = _move_to_recycle_bin(
        qtbot, monkeypatch, tmp_path, {"status": "completed", "verified": True}
    )

    qtbot.waitUntil(lambda: "Recoverable Delete complete" in window.status_label.text())
    assert window.banners.banner(plex_sync.REMOVAL_RESCAN_BANNER_KEY) is None
    window.close()


def test_an_unverified_removal_rescan_is_a_banner_and_synchronize_now_rescans(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window, service, seeded = _move_to_recycle_bin(
        qtbot,
        monkeypatch,
        tmp_path,
        {"status": "completed", "verified": False, "still_listed_count": 1},
    )

    qtbot.waitUntil(
        lambda: window.banners.banner(plex_sync.REMOVAL_RESCAN_BANNER_KEY) is not None,
        timeout=_WAIT_MS,
    )
    banner = window.banners.banner(plex_sync.REMOVAL_RESCAN_BANNER_KEY)
    assert banner is not None
    assert banner.title() == "Plex wasn't updated"
    assert "Plex still lists 1 of them" in banner.text()
    button = banner.findChild(QPushButton, "plexRescanRemovedNowButton")
    assert button is not None and button.text() == "Synchronize now"

    button.click()
    qtbot.waitUntil(lambda: bool(service.rescans), timeout=_WAIT_MS)
    qtbot.waitUntil(
        lambda: window.plex_sync_controller.removal_rescan_job.thread is None, timeout=_WAIT_MS
    )

    assert service.rescans == [[seeded.source_path.absolute()]]
    assert window.banners.banner(plex_sync.REMOVAL_RESCAN_BANNER_KEY) is None
    window.close()


# -- never silent ------------------------------------------------------------------------------


def test_an_incomplete_plex_setup_is_a_banner_not_a_silent_skip(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-gap", plex_library_key=None)
    calls = _record_plex(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    opened: list[str] = []
    monkeypatch.setattr(window.navigation_controller, "setup_open_settings", opened.append)

    window.plex_sync_controller.queue_automatic_plex_sync((seeded.source_path,))

    banner = _not_updated(window)
    assert banner is not None
    assert banner.title() == "Plex wasn't updated"
    assert "no Plex music library is selected" in banner.text()
    names = [button.objectName() for button in banner.action_buttons()]
    assert names == ["plexSynchronizeNowButton", "plexOpenSettingsButton"]
    banner.action_buttons()[1].click()
    assert opened == ["plex_enabled"]
    qtbot.wait(50)
    assert calls.calls == []
    window.close()


def test_plex_off_or_a_manual_sync_mode_queues_nothing_and_says_nothing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-manual", plex_sync_mode="manual")
    calls = _record_plex(monkeypatch)
    window = _window(qtbot, seeded, session_factory)

    window.plex_sync_controller.queue_automatic_plex_sync((seeded.source_path,))
    qtbot.wait(50)

    assert window.plex_sync_controller._pending_automatic_plex_paths == ()
    assert _not_updated(window) is None
    assert calls.calls == []
    window.close()


def test_a_failed_automatic_sync_is_a_banner_and_synchronize_now_runs_it_again(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-failed")
    calls = _record_plex(monkeypatch)
    calls.fail_preview = "Plex sync confirmation does not match the current exact preview."
    window = _window(qtbot, seeded, session_factory)

    window.plex_sync_controller.queue_automatic_plex_sync((seeded.source_path,))
    _wait_for_sync(qtbot, window, calls, phases=1)
    qtbot.waitUntil(lambda: _not_updated(window) is not None, timeout=_WAIT_MS)

    banner = _not_updated(window)
    assert banner is not None
    assert banner.title() == "Plex wasn't updated"
    assert "the check before the update changed, so nothing was sent to Plex" in banner.text()
    assert "did not accept" not in banner.text()
    assert "Diagnostic: Plex sync confirmation does not match" in banner.text()

    calls.fail_preview = None
    button = banner.findChild(QPushButton, "plexSynchronizeNowButton")
    assert button is not None and button.text() == "Synchronize now"
    button.click()
    _wait_for_sync(qtbot, window, calls, phases=3)

    assert calls.phases() == ["preview", "preview", "execute"]
    assert calls.calls[1][1] == (seeded.source_path,)
    assert _not_updated(window) is None
    window.close()


def test_synchronize_now_keeps_the_failed_rename_discovery_scope(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "retry-plex-rename")
    calls = _record_plex(monkeypatch)
    original_preview = AutomationService.preview_plex_sync
    scopes: list[dict[str, Any]] = []
    former_scans: list[list[Path]] = []

    def preview(service: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        scopes.append(kwargs)
        return original_preview(service, paths, **kwargs)

    def former(_service: AutomationService, paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        former_scans.append(list(paths))
        return {"scan_count": 1}

    monkeypatch.setattr(AutomationService, "preview_plex_sync", preview)
    monkeypatch.setattr(AutomationService, "rescan_former_plex_folders", former)
    monkeypatch.setattr(plex_sync, "track_watermark_reader", lambda _settings: lambda: "42")
    window = _window(qtbot, seeded, session_factory)
    try:
        calls.fail_preview = "The comparison stopped."
        controller = window.plex_sync_controller
        controller.note_write_starting()
        path = seeded.source_path
        former_path = path.parent / "Old folder" / path.name
        controller.queue_automatic_plex_sync(
            (path,), scan_required=True, former_paths=(former_path,), pending_discovery=(path,)
        )
        _wait_for_sync(qtbot, window, calls, phases=1)
        banner = _not_updated(window)
        assert banner is not None
        calls.fail_preview = None
        button = banner.findChild(QPushButton, "plexSynchronizeNowButton")
        assert button is not None
        button.click()
        _wait_for_sync(qtbot, window, calls, phases=3)

        assert [scope["new_items_after"] for scope in scopes] == ["42", "42"]
        assert [scope["pending_discovery"] for scope in scopes] == [(path,), (path,)]
        assert former_scans == [[former_path]]
    finally:
        window.close()


def test_the_pending_sync_waits_for_a_running_write_and_then_starts(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-wait")
    calls = _record_plex(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    monkeypatch.setattr(plex_sync, "AUTOMATIC_RETRY_MS", 20)
    window._artwork_mutation_thread = object()  # type: ignore[assignment]

    window.plex_sync_controller.queue_automatic_plex_sync((seeded.source_path,))
    qtbot.wait(150)
    assert calls.calls == []
    assert window.plex_sync_controller._pending_automatic_plex_paths == (seeded.source_path,)

    window._artwork_mutation_thread = None
    _wait_for_sync(qtbot, window, calls)
    assert calls.phases() == ["preview", "execute"]
    window.close()


def test_a_manual_sync_refused_before_plex_says_so(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    controller = window.plex_sync_controller
    controller._plex_sync_phase = "execute"
    controller._plex_sync_error = "Plex sync confirmation does not match the current exact preview."

    controller._on_plex_sync_thread_finished()

    banner = window.banners.banner("problem:Plex wasn't updated")
    assert banner is not None
    assert "nothing was sent to Plex" in banner.text()
    assert "did not accept" not in banner.text()
    window.close()


def test_nightly_plex_checks_for_changes_then_retries_unfinished_work(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from datetime import date

    seeded, session_factory = _seed(tmp_path, "retry-plex-overnight")
    calls = _record_plex(monkeypatch)
    calls.fail_preview = "Plex did not answer"
    seen: list[str | None] = []
    day = date(2026, 7, 8)

    def probe(_service: AutomationService, watermark: str | None) -> plex_sync.PlexNightlyProbe:
        seen.append(watermark)
        return plex_sync.PlexNightlyProbe("42", 1, ())

    monkeypatch.setattr(plex_sync, "probe_nightly_plex", probe)
    monkeypatch.setattr(
        plex_sync,
        "nightly_window",
        lambda _settings, _now, checked: day if checked is None else None,
    )
    window = _window(qtbot, seeded, session_factory)
    controller = window.plex_sync_controller
    try:
        controller.queue_automatic_plex_sync((seeded.source_path,), scan_required=True)
        qtbot.waitUntil(lambda: _not_updated(window) is not None, timeout=_WAIT_MS)
        calls.fail_preview = None
        controller._check_plex_at_night()
        _wait_for_sync(qtbot, window, calls, phases=3)
        assert seen == [None]
        assert calls.phases() == ["preview", "preview", "execute"]
        assert all(call[1:3] == ((seeded.source_path,), True) for call in calls.calls)
        controller._check_plex_at_night()
        assert seen == [None]
    finally:
        window.close()


def test_a_track_plex_never_indexes_gets_a_check_now_after_reopening(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "never-indexed")
    _record_plex(monkeypatch)
    catalog_checks: list[bool] = []

    def execute(_service: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        check_catalog = kwargs.get("check_catalog", False)
        catalog_checks.append(check_catalog)
        assert paths == [seeded.source_path]
        if check_catalog:
            return {"metadata_update_count": 1}
        return {
            "attention_count": 1,
            "attention_items": [{"path": str(paths[0]), "status": "not_in_plex"}],
        }

    monkeypatch.setattr(AutomationService, "execute_plex_sync", execute)
    window = _window(qtbot, seeded, session_factory)
    window.plex_sync_controller.queue_automatic_plex_sync(
        (seeded.source_path,), scan_required=True, pending_discovery=(seeded.source_path,)
    )
    try:
        qtbot.waitUntil(lambda: _not_updated(window) is not None, timeout=_WAIT_MS)
        assert catalog_checks == [False]
    finally:
        window.close()

    reopened = _window(qtbot, seeded, session_factory)
    try:
        qtbot.waitUntil(lambda: _not_updated(reopened) is not None, timeout=_WAIT_MS)
        banner = _not_updated(reopened)
        assert banner is not None
        assert "overnight" in banner.text().lower()
        check = banner.findChild(QPushButton, "plexCheckNowButton")
        assert check is not None and check.text() == "Check now"
        qtbot.waitUntil(lambda: not reopened.plex_sync_controller._checkpoint_writes)
        check.click()
        qtbot.waitUntil(lambda: catalog_checks == [False, True], timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: _not_updated(reopened) is None, timeout=_WAIT_MS)
    finally:
        reopened.close()


def test_pending_automatic_sync_survives_a_window_restart(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-close")
    calls = _record_plex(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    window._artwork_mutation_thread = object()  # type: ignore[assignment]
    window.plex_sync_controller.queue_automatic_plex_sync(
        (seeded.source_path,), scan_required=True, pending_discovery=(seeded.source_path,)
    )
    window._artwork_mutation_thread = None
    window.close()
    assert not calls.calls

    reopened = _window(qtbot, seeded, session_factory)
    try:
        qtbot.waitUntil(lambda: len(calls.calls) == 2, timeout=6000)
        _wait_for_sync(qtbot, reopened, calls)
        assert all(call[1:3] == ((seeded.source_path,), True) for call in calls.calls)
    finally:
        reopened.close()


def test_the_review_tour_window_still_builds_with_plex_settings(qtbot: Any, tmp_path: Path) -> None:
    """A smoke check that the controller's timer and job are created and torn down."""

    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(plex_enabled=True, plex_sync_mode="automatic"),
    )
    qtbot.addWidget(window)
    assert window.plex_sync_controller.removal_rescan_job in window.controller_jobs()
    navigation = window.findChild(QListWidget, "navigationRail")
    queue = window.findChild(QTableView, "reviewQueueTable")
    assert navigation is not None and queue is not None
    window.close()
    assert not window.plex_sync_controller._automatic_timer.isActive()


def test_plex_check_comparison_restores_its_column_sort_and_width(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog

    seeded, session_factory = _seed(tmp_path, "plex-comparison-layout")
    preview = {
        "comparisons": [
            {
                "source_path": str(seeded.source_path),
                "status": "different",
                "differences": {"title": ["Current value", "Plex value"]},
            },
        ]
    }

    def change_layout(dialog: QDialog) -> QDialog.DialogCode:
        table = dialog.findChild(QTableView, "plexComparisonTable")
        table.setColumnWidth(0, 210)
        table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
        from beatneat.ui.table_widgets import PersistentTableBehavior

        behavior = table.horizontalHeader().findChild(PersistentTableBehavior)
        assert behavior is not None
        qtbot.waitUntil(lambda: not behavior._save_timer.isActive())
        return QDialog.DialogCode.Rejected

    def restored_layout(dialog: QDialog) -> QDialog.DialogCode:
        table = dialog.findChild(QTableView, "plexComparisonTable")
        assert table.columnWidth(0) == 210
        assert table.horizontalHeader().sortIndicatorSection() == 1
        assert table.horizontalHeader().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        return QDialog.DialogCode.Rejected

    window = _window(qtbot, seeded, session_factory)
    monkeypatch.setattr(QDialog, "exec", change_layout)
    assert not window.plex_sync_controller._confirm_plex_sync_preview(preview, track_count=1)
    window.close()
    reopened = _window(qtbot, seeded, session_factory)
    monkeypatch.setattr(QDialog, "exec", restored_layout)
    assert not reopened.plex_sync_controller._confirm_plex_sync_preview(preview, track_count=1)
    reopened.close()


def test_the_activity_strip_names_the_plex_jobs(qtbot: Any, tmp_path: Path) -> None:
    from PySide6.QtCore import QThread

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    rescan = QThread(window)
    sync = QThread(window)
    window.plex_sync_controller.removal_rescan_job.thread = rescan
    window._plex_sync_thread = sync
    try:
        labels = [job.label for job in window.shell.running_jobs()]
    finally:
        window.plex_sync_controller.removal_rescan_job.thread = None
        window._plex_sync_thread = None

    assert "Syncing Plex" in labels
    assert "Asking Plex to rescan removed files' folders" in labels
    window.close()
