"""Review probes for 0.8.65 "Plex after Apply, and Apply never waits" (desktop).

Written by the independent reviewer of ``codex/v08x-0865-plex-apply`` (head ``46604e356``).
Tests named ``test_probe_`` fail on that head and show a finding; tests named ``test_check_``
pass and record what was checked and found sound.

The synthetic UAT seed (or invented rows), a temporary database and recorded Plex calls; no
request leaves the process and no Plex is contacted.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import QThread
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v08xo_plex_after_writes import (
    _not_updated,
    _record_plex,
    _seed,
    _wait_for_sync,
    _window,
)
from tests.unit.automation.test_v0861_repair_on_apply import _second_track

from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_queue_model import STATE_COLUMN

_WAIT_MS = 60_000


# -- Approve & Apply beside background work -----------------------------------------------------


@pytest.mark.parametrize("background", ["library_processing", "identification"])
def test_approve_and_apply_runs_beside_background_reading_of_another_track(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, background: str
) -> None:
    """Approve & Apply can start while a background job reads a different track."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    active_path = tmp_path / "being-read.mp3"
    review_path = tmp_path / "review-now.mp3"
    _seed_review_candidate(
        session_factory, active_path, title="Other title", artist="Other artist", album="Other"
    )
    _, candidate_id = _seed_review_candidate(
        session_factory, review_path, title="Review title", artist="Review artist", album="Album"
    )
    window = MainWindow(session_factory, user_settings=UserSettings(review_start_state="all"))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    stand_in = QThread(window)
    if background == "library_processing":
        window._library_processing_thread = stand_in
        window.library_processing_controller._library_processing_current_path = active_path
    else:
        window._identification_thread = stand_in
        window.identification_controller._identification_current_path = active_path
    started: list[tuple[Path, ...]] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "_start_file_preflight",
        lambda *_args, **kwargs: started.append(kwargs["protected_paths"]),
    )
    try:
        assert window.review_queue_controller.select_review_path(review_path)

        window.review_approvals_controller.approve_and_apply_selected()

        with contextlib.suppress(Exception):
            qtbot.waitUntil(lambda: bool(started), timeout=5_000)
        said = window.review_page.review_action_status.text()
        assert started == [(review_path,)], f"nothing started; Review says: {said!r}"
        with session_factory() as session:
            approved = IdentificationReviewRepository(session).get_approved_decision(
                review_path.absolute(), candidate_id
            )
        assert approved is not None
    finally:
        # (These two exist only on the reviewed head; the probe also runs on released 0.8.64.)
        controller = window.review_apply_controller
        if (timer := getattr(controller, "_review_action_timer", None)) is not None:
            timer.stop()
        getattr(controller, "_queued_review_actions", []).clear()
        window._library_processing_thread = None
        window._identification_thread = None
        window.close()


def test_a_queued_server_apply_reports_an_unavailable_confirmation(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.automation.desktop_server import (
        LONG_PREVIEW_TIMEOUT_SECONDS,
        DesktopServerRefused,
    )
    from beatneat.db.writer_lease import LeaseHolder
    from beatneat.ui.server_review_apply import ServerApplyPreview, ServerReviewApply
    from beatneat.ui.write_confirmation import SAMPLE_CONFIRMATION

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    controller = ServerReviewApply(window)
    holder = LeaseHolder(kind="automation", process_id=None, holder="synthetic:0:writer")
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: holder)

    class Writer:
        def call(self, operation: str, _arguments: object, *, timeout: float | None = None) -> None:
            assert operation == "review.apply.preview"
            assert timeout == LONG_PREVIEW_TIMEOUT_SECONDS
            raise DesktopServerRefused("The background server refused this action", status=400)

        def run_operation(self, *_args: object, **_kwargs: object) -> None:
            pytest.fail("An unavailable confirmation must never be sent to the writer")

    selection = ((tmp_path / "Synthetic Track.mp3", "synthetic-candidate"),)
    confirmed = ServerApplyPreview(Writer(), "review.apply.execute", {}, SAMPLE_CONFIRMATION)
    messages: list[str] = []
    controller.start_confirmed(confirmed, selection, messages.append)
    qtbot.waitUntil(lambda: bool(messages), timeout=5_000)
    assert "confirmed Review plan is no longer available" in messages[0]
    assert "check the current proposal" in messages[0]
    assert not controller.busy()


# -- A manual Pause -------------------------------------------------------------------------------


@pytest.mark.parametrize("entry", ["tools", "folder", "continue"])
def test_a_paused_plex_update_survives_a_manual_comparison(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, entry: str
) -> None:
    """Keep the same automatic scope for Continue after a separate read-only comparison."""
    from beatneat.db.plex_followup_repository import PlexFollowUpRepository

    seeded, session_factory = _seed(tmp_path, "pause-then-compare")
    calls = _record_plex(monkeypatch)
    original = AutomationService.execute_plex_sync
    entered, release = Event(), Event()

    def execute(service: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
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
        paused = plex._stopped_sync
        assert paused is not None and paused.automatic and paused.paths == paths

        # Tools > Sync to Plex > Compare, for the selected track.
        window._plex_verified_configuration = window._plex_configuration_signature(
            window._user_settings
        )
        monkeypatch.setattr(
            window.library_actions_controller, "inventory_selection_count", lambda: 1
        )
        monkeypatch.setattr(
            window.library_actions_controller, "selected_inventory_paths", lambda: paths
        )
        window.navigation.setCurrentRow(Workspace.TOOLS)
        tools = window.tools_workspace
        tools.rows["plex_sync"].open_button.click()
        form = tools.pages.currentWidget()
        before = len(calls.calls)
        if entry == "folder":

            def folder_preview(
                _service: AutomationService, roots: list[Path], **_kwargs: Any
            ) -> dict[str, Any]:
                calls.calls.append(("folder preview", tuple(roots), None, 0))
                return {
                    "preview": {"sources": [str(paths[0])]},
                    "confirmation_id": "read-only",
                }

            monkeypatch.setattr(AutomationService, "preview_plex_folder_sync", folder_preview)
            monkeypatch.setattr(plex, "selected_sync_roots", lambda: (paths[0].parent,))
            # Library's own menu opens the same page, with the folders chosen.
            plex.start_manual_plex_folder_sync()
        else:
            form.compare_button.click()
        # The comparison first lists the songs in the background.
        qtbot.waitUntil(lambda: "is paused with 1 file left" in form.outcome.message_label.text())
        assert len(calls.calls) == before
        assert "is paused with 1 file left" in form.outcome.message_label.text()
        go_on, compare_only = form.outcome.buttons
        assert go_on.text() == "Continue the update"
        (go_on if entry == "continue" else compare_only).click()
        qtbot.waitUntil(
            lambda: len(calls.calls) > before and window._plex_sync_thread is None,
            timeout=_WAIT_MS,
        )

        if entry == "continue":
            qtbot.waitUntil(
                lambda: calls.phases()[before:] == ["preview", "execute"], timeout=_WAIT_MS
            )
            assert plex._stopped_sync is None
            assert calls.calls[before][1] == paths
            return
        assert len(calls.calls) == before + 1
        assert plex._stopped_sync is not None and plex._stopped_sync.automatic
        assert plex._stopped_sync == paused
        assert plex.sync_job.can_continue()
        assert not form.apply_button.isEnabled()
        qtbot.waitUntil(lambda: not plex._checkpoint_writes, timeout=_WAIT_MS)
        profile = plex._automatic_profile()
        assert profile is not None
        saved = PlexFollowUpRepository(session_factory).load(profile)
        assert saved is not None and saved.paused is not None
        assert saved.paused.paths == paths
        assert saved.paused.discovery == paths
    finally:
        release.set()
        window.close()


# -- Files that left the Library -----------------------------------------------------------------


def test_a_plex_update_for_a_file_no_longer_in_library_is_dropped_not_kept_failing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Drop an unavailable queued path even when it is the whole batch."""

    seeded, session_factory = _seed(tmp_path, "plex-gone-file")
    _record_plex(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    gone = seeded.media_directory / "Renamed Again.mp3"
    try:
        plex.queue_automatic_plex_sync((gone,), scan_required=True, pending_discovery=(gone,))
        qtbot.waitUntil(
            lambda: (
                window._plex_sync_thread is None
                and not plex.pending_automatic_count
                and (_not_updated(window) is not None or "skipped" in window.status_label.text())
            ),
            timeout=_WAIT_MS,
        )

        assert plex._failed_automatic is None
        assert _not_updated(window) is None
    finally:
        window.close()


def test_only_the_file_that_needs_attention_is_kept_for_the_retry(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Retain just the track still waiting for Plex."""

    seeded, session_factory = _seed(tmp_path, "plex-attention-scope")
    calls = _record_plex(monkeypatch)
    fine = seeded.source_path
    waiting = seeded.media_directory / "Not In Plex Yet.mp3"
    waiting.write_bytes(fine.read_bytes())
    with session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=waiting,
            size_bytes=waiting.stat().st_size,
            modified_time_ns=waiting.stat().st_mtime_ns,
            status="ok",
        )

    def execute(_service: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.calls.append(("execute", tuple(paths), kwargs.get("scan_required"), 0))
        return {
            "metadata_update_count": 1,
            "attention_count": 1,
            "attention_items": [{"path": str(waiting), "message": "Not in Plex yet."}],
        }

    monkeypatch.setattr(AutomationService, "execute_plex_sync", execute)
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    try:
        plex.queue_automatic_plex_sync((fine, waiting))
        _wait_for_sync(qtbot, window, calls)
        qtbot.waitUntil(lambda: plex._failed_automatic is not None, timeout=_WAIT_MS)

        assert plex._failed_automatic.paths == (waiting,)
    finally:
        window.close()


# -- Several queued Approve & Apply clicks --------------------------------------------------------


def test_a_second_queued_approve_and_apply_waits_for_the_first_cover_search(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The queue preserves the first action's handoff while its cover search stops."""

    from beatneat.ui.background_workers import ArtworkRequestToken, ScanCancellationToken

    seeded, session_factory = _seed(
        tmp_path,
        "queued-handoff",
        review_start_state="all",
        apply_changes_immediately=True,
    )
    _record_plex(monkeypatch)
    first = seeded.source_path
    with contextlib.closing(AutomationService.open(seeded.app_paths)) as service:
        second, _ = _second_track(service, seeded, "Second.mp3", "Second reviewed title")
    window = _window(qtbot, seeded, session_factory)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    monkeypatch.setattr(window.review_apply_controller, "apply_review_selection", lambda: None)
    controller = window.review_apply_controller
    approvals = window.review_approvals_controller
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)  # a running job both clicks queue behind
    try:
        for path in (first, second):
            assert window.review_queue_controller.select_review_path(path)
            approvals.approve_and_apply_selected()
        assert "(2 waiting)" in window.review_page.review_action_status.text()
        # Hold the older cover search while the first queued Apply reaches its handoff.
        window._cover_art_thread = QThread(window)
        window._cover_art_operation = "discovery"
        window._cover_art_cancellation = ScanCancellationToken()
        window.artwork_lookup_controller._cover_art_request_token = ArtworkRequestToken(
            generation=0,
            operation="discovery",
            review_path=first,
            review_candidate_id=seeded.candidate_id,
            release_id=None,
        )

        plex.sync_job.thread = None  # the job ends: the first queued click starts
        qtbot.waitUntil(
            lambda: window._queued_approve_and_apply_after_artwork_discovery is not None,
            timeout=_WAIT_MS,
        )
        with contextlib.suppress(Exception):  # the queue looks again every quarter second
            qtbot.waitUntil(lambda: not controller.has_queued_review_actions(), timeout=2_000)

        held = window._queued_approve_and_apply_after_artwork_discovery
        assert held is not None and {target.path for target in held} == {first}
        assert controller.has_queued_review_actions()  # the second click still waits its turn
        assert {target.path for target in approvals.selected_review_targets()} == {second}
    finally:
        controller._review_action_timer.stop()
        controller._queued_review_actions.clear()
        plex.sync_job.thread = None
        window._cover_art_thread = None
        window._cover_art_cancellation = None
        window.close()


def test_a_queued_approval_is_saved_before_the_blocking_job_finishes(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, factory = _seed(
        tmp_path,
        "queued-approval-then-close",
        review_start_state="all",
        apply_changes_immediately=True,
    )
    _record_plex(monkeypatch)
    path = seeded.source_path
    window = _window(qtbot, seeded, factory)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert window.review_queue_controller.select_review_path(path)
    approvals = window.review_approvals_controller
    (target,) = approvals.selected_review_targets()
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)

    def saved() -> bool:
        with factory() as session:
            return (
                IdentificationReviewRepository(session).get_approved_decision(
                    path, target.candidate_id
                )
                is not None
            )

    try:
        approvals.approve_and_apply_selected()
        qtbot.waitUntil(saved, timeout=5_000)
        assert window.review_apply_controller.has_queued_review_actions()
        assert plex.sync_job.thread is not None
    finally:
        plex.sync_job.thread = None
        window.close()
    assert saved()
    assert "1 queued Apply will wait in Approved" in window.status_label.text()


# -- The cover an Apply carries --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("blocking_read", "late_snapshot"),
    [(False, False), (True, False), (True, True)],
    ids=["automatic-plex", "same-file-read", "late-startup-snapshot"],
)
def test_bundled_cover_runs_during_automatic_plex_and_retries_after_a_conflicting_read(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    blocking_read: bool,
    late_snapshot: bool,
) -> None:
    """A bundled cover can run beside Plex and waits for a read of its own track."""

    import hashlib

    from PySide6.QtWidgets import QListWidget, QPushButton, QTableView
    from tests.ui.test_uat_workflow import _ONE_PIXEL_PNG
    from tests.ui.test_v08xo_plex_after_writes import _accept

    from beatneat.application.artwork_mutation import ArtworkProvenance
    from beatneat.application.artwork_service import ArtworkCandidate
    from beatneat.providers.artwork import ArtworkImageBytes
    from beatneat.providers.coverartarchive import CoverArtImage
    from beatneat.ui import artwork_apply_controller

    # Watch both the approval and the applied row while its cover waits.
    seeded, session_factory = _seed(tmp_path, "cover-beside-plex", review_start_state="all")
    _record_plex(monkeypatch)
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    queue = window.findChild(QTableView, "reviewQueueTable")
    image = CoverArtImage(
        image_id=88,
        image_url="https://coverartarchive.org/release/invented/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )

    def choose_cover() -> None:
        selection = window.review_selection
        selection.artwork_candidate = ArtworkCandidate(image=image, thumbnail=None)
        selection.artwork_payload = ArtworkImageBytes(
            url=image.image_url,
            content_type="image/png",
            data=_ONE_PIXEL_PNG,
            width=1,
            height=1,
            final_url=image.image_url,
        )
        selection.artwork_provenance = ArtworkProvenance(
            provider_key=image.provider_key,
            provider_name=image.provider_name,
            candidate_id=str(image.image_id),
            context_id=seeded.candidate_id,
            expected_url=image.image_url,
            final_url=image.image_url,
            payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
        )

    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    queue.selectRow(0)
    choose_cover()
    window.findChild(QPushButton, "approveProposalButton").click()
    assert queue.model().rowCount() == 1
    assert window.review_queue_controller.review_item_at_row(0).review_state == "approved"
    queue.selectRow(0)
    choose_cover()
    plex = window.plex_sync_controller
    plex.sync_job.thread = QThread(window)  # the previous Apply's automatic Plex update
    plex._plex_sync_automatic = True
    cover_status = window.review_page.cover_art_metadata_status
    queued_paths: list[tuple[Path, ...]] = []
    enqueue = plex.queue_automatic_plex_sync

    def record_enqueue(paths: tuple[Path, ...], **kwargs: Any) -> None:
        queued_paths.append(paths)
        enqueue(paths, **kwargs)

    monkeypatch.setattr(plex, "queue_automatic_plex_sync", record_enqueue)
    release_snapshot = Event()
    if blocking_read:
        controller = window.artwork_apply_controller
        start_cover = controller.start_bundled_artwork_apply
        # Hold the window's startup read until the tags commit but the cover still waits.
        read_startup = controller._read_owed_saved_covers
        monkeypatch.setattr(controller, "_read_owed_saved_covers", lambda: None)

        def try_cover_during_read() -> None:
            monkeypatch.setattr(
                window.artwork_apply_controller, "start_bundled_artwork_apply", start_cover
            )
            source = window._pending_bundled_artwork_source
            assert source is not None
            window._library_processing_thread = QThread(window)
            window.library_processing_controller._library_processing_current_path = source
            start_cover()

        monkeypatch.setattr(
            window.artwork_apply_controller, "start_bundled_artwork_apply", try_cover_during_read
        )
    try:
        window.findChild(QPushButton, "applySelectedChangesButton").click()
        qtbot.waitUntil(lambda: window._last_file_receipt is not None, timeout=_WAIT_MS)
        if blocking_read:
            qtbot.waitUntil(
                lambda: "Cover waiting" in window.review_page.review_action_status.text()
            )
            assert window._pending_bundled_artwork_source == window._last_file_receipt.target_path
            assert window._pending_bundled_artwork is not None
            assert window._artwork_mutation_thread is None
            model = window.review_page.review_model
            assert any(
                "Cover waiting" in model.index(row, STATE_COLUMN).data()
                for row in range(model.rowCount())
            )
            # Let that read see the sealed cover. Its answer can arrive on either side of
            # the successful retry. Neither order should start a second cover job.
            read = artwork_apply_controller.owed_saved_covers
            captured = Event()

            def snapshot(session: Any) -> Any:
                covers = read(session)
                assert len(covers) == 1 and covers[0].sealed
                captured.set()
                assert release_snapshot.wait(_WAIT_MS / 1000)
                return covers

            monkeypatch.setattr(artwork_apply_controller, "owed_saved_covers", snapshot)
            read_startup()
            qtbot.waitUntil(captured.is_set, timeout=_WAIT_MS)
            if not late_snapshot:
                release_snapshot.set()
                qtbot.waitUntil(lambda: not controller._saved_cover_reader.busy, timeout=_WAIT_MS)
            window._library_processing_thread = None
        qtbot.waitUntil(
            lambda: (
                window._last_artwork_receipt is not None and window._artwork_mutation_thread is None
            ),
            timeout=_WAIT_MS,
        )
        if blocking_read:
            release_snapshot.set()
            qtbot.waitUntil(lambda: not controller._saved_cover_reader.busy, timeout=_WAIT_MS)
            controller._embed_saved_covers_when_idle()
            assert window._artwork_mutation_thread is None, "already embedded by the retry"

        assert "Artwork embedded" in cover_status.text(), cover_status.text()
        changed = window._last_file_receipt.target_path
        assert len([paths for paths in queued_paths if changed in paths]) == 2
    finally:
        release_snapshot.set()
        window._library_processing_thread = None
        plex.sync_job.thread = None
        plex._plex_sync_automatic = False
        plex._automatic_timer.stop()
        window.close()


# -- A failed update after the desktop reopens -----------------------------------------------------


@pytest.mark.parametrize("read_only", [False, True])
def test_a_failed_plex_update_is_still_shown_after_the_desktop_reopens(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, read_only: bool
) -> None:
    """Restore the retry banner and keep the recorded failure in Activity."""

    from PySide6.QtWidgets import QPushButton

    from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

    seeded, session_factory = _seed(tmp_path, "failed-then-reopen")
    calls = _record_plex(monkeypatch)
    calls.fail_preview = "Plex did not answer"
    window = _window(qtbot, seeded, session_factory)
    window.plex_sync_controller.queue_automatic_plex_sync((seeded.source_path,))
    qtbot.waitUntil(lambda: _not_updated(window) is not None, timeout=_WAIT_MS)
    window.close()

    if read_only:
        monkeypatch.setattr(
            MainWindow, "database_writer_state", property(lambda _window: "read_only")
        )
    reopened = _window(qtbot, seeded, session_factory)
    plex = reopened.plex_sync_controller
    try:
        qtbot.waitUntil(lambda: plex._failed_automatic is not None, timeout=_WAIT_MS)
        assert plex._failed_automatic.paths == (seeded.source_path,)  # saved and read back

        waiting = [job for job in reopened.shell.running_jobs() if "Plex" in job.label]
        assert _not_updated(reopened) is not None or waiting
        assert reopened.findChild(QPushButton, "plexSynchronizeNowButton") is not None
        events = WorkflowActivityEventStore(session_factory).list_recent()
        failures = [
            event
            for event in events
            if event.operation_kind == "plex_sync" and event.event_type == "FAILED"
        ]
        assert len(failures) == 1 and "Plex did not answer" in failures[0].message
        if read_only:
            count = len(calls.calls)
            plex.synchronize_failed_automatic()
            assert "needs write access to the library" in reopened.status_label.text()
            assert len(calls.calls) == count
            assert plex._failed_automatic is not None
    finally:
        reopened.close()


# -- A file Plex cannot hold ---------------------------------------------------------------------


def test_a_file_outside_the_plex_folders_does_not_stop_the_other_files_update(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Send the mapped file to Plex and report the skipped path."""

    from tests.ui.test_v08xo_plex_after_writes import _UpdatingPlex

    from beatneat.application.plex_integration import PlexClient

    seeded, session_factory = _seed(tmp_path, "plex-outside-mapping")
    plex_server = _UpdatingPlex()
    plex_server.artist("100", "Old Artist")
    plex_server.album("200", "Old Album", "100")
    plex_server.track("300", ["/music/Synthetic Source.mp3"], title="Old Title", album_key="200")
    plex_server.tracks["300"].thumb = "/library/metadata/200/thumb/1"
    monkeypatch.setattr(
        AutomationService,
        "_plex_client",
        lambda _service, _settings, *, require_token=False: PlexClient(
            "http://127.0.0.1:32400",
            token="token",
            transport=plex_server,
            upload_transport=lambda *_args: b"{}",
        ),
    )
    outside = tmp_path / "another-library-folder" / "Outside.mp3"
    outside.parent.mkdir()
    outside.write_bytes(seeded.source_path.read_bytes())
    with session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=outside,
            size_bytes=outside.stat().st_size,
            modified_time_ns=outside.stat().st_mtime_ns,
            status="ok",
        )
    window = _window(qtbot, seeded, session_factory)
    plex = window.plex_sync_controller
    try:
        plex.queue_automatic_plex_sync((seeded.source_path, outside))
        qtbot.waitUntil(
            lambda: (
                window._plex_sync_thread is None
                and not plex.pending_automatic_count
                and (
                    _not_updated(window) is not None
                    # Not "verified": this Plex gives no picture to compare the cover with.
                    or "Plex Sync finished" in window.status_label.text()
                )
            ),
            timeout=_WAIT_MS,
        )

        banner = _not_updated(window)
        said = "" if banner is None else banner.text()
        assert plex_server.queries("PUT "), f"nothing reached Plex; the banner says: {said!r}"
        assert "outside the configured Plex mapping" in window.status_label.text()
        if plex._failed_automatic is not None:
            assert outside not in plex._failed_automatic.paths
    finally:
        window.close()
