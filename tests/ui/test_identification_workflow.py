"""Desktop identification workflow regressions."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QPushButton

from beatneat.application.identification_service import IdentificationOutcome
from beatneat.audio.fingerprint import FingerprintAvailability
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.background_workers import IdentificationWorker, ScanCancellationToken
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def _seed_inventory(session_factory, path: Path, *, fingerprinted: bool) -> None:  # type: ignore[no-untyped-def]
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=100,
            modified_time_ns=1,
            status="ok",
        )
        if fingerprinted:
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload="synthetic-fingerprint",
                duration_seconds=180,
                generated_at=datetime(2026, 7, 25, tzinfo=UTC),
            )
        session.commit()


def _provider_settings() -> UserSettings:
    return UserSettings(
        online_lookup_enabled=True,
        acoustid_enabled=True,
        musicbrainz_enabled=True,
        acoustid_credential_ref="keyring:beatneat/acoustid",
    )


def test_identify_selected_runs_in_worker_and_refreshes_pipeline(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _seed_inventory(session_factory, song, fingerprinted=True)
    calls: list[Path] = []

    class FakeIdentificationService:
        def identify(
            self,
            path: Path,
            *,
            is_cancelled: Callable[[], bool] | None = None,
        ) -> IdentificationOutcome:
            calls.append(path)
            return IdentificationOutcome(
                disposition="review_required",
                candidate_count=1,
                run_id="synthetic-run",
                summary="1 provider-backed candidate requires review.",
            )

    window = MainWindow(
        session_factory,
        user_settings=_provider_settings(),
        identification_service_factory=lambda _settings: FakeIdentificationService(),
    )
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    button = window.findChild(QPushButton, "identifySelectedButton")

    assert button.isEnabled()
    button.click()
    qtbot.waitUntil(lambda: window._identification_thread is None, timeout=3000)

    assert calls == [song]
    assert "1 proposal" in window.status_label.text().lower()
    activity = WorkflowActivityEventStore(session_factory).list_recent(limit=1)
    assert len(activity) == 1
    assert activity[0].operation_kind == "research"
    assert activity[0].event_type == "COMPLETED"
    assert "identification" in activity[0].message.lower()
    assert window.library_page.scan_button.isEnabled()
    assert not window.cancel_button.isEnabled()


def test_identify_selected_requires_ready_fingerprint(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_inventory(session_factory, tmp_path / "song.mp3", fingerprinted=False)
    window = MainWindow(session_factory, user_settings=_provider_settings())
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    button = window.findChild(QPushButton, "identifySelectedButton")

    assert not button.isEnabled()
    assert "fingerprint" in button.toolTip().lower()


def test_research_uses_the_paths_opened_in_the_tool(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    selected = tmp_path / "library-selection.mp3"
    opened = tmp_path / "opened-from-albums.mp3"
    for path in (selected, opened):
        _seed_inventory(factory, path, fingerprinted=True)
    window = MainWindow(factory, user_settings=_provider_settings())
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    assert window.library_actions_controller.selected_inventory_paths() == (selected,)
    calls: list[tuple[Path, ...]] = []
    monkeypatch.setattr(
        window.identification_controller,
        "start_identification_paths",
        lambda paths, _settings, **_kwargs: calls.append(paths),
    )

    window.identification_controller.open_research_for_paths((opened,))
    qtbot.waitUntil(lambda: bool(calls), timeout=3000)
    assert calls == [(opened,)]


def test_identify_selected_requires_explicit_provider_configuration(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_inventory(session_factory, tmp_path / "song.mp3", fingerprinted=True)
    window = MainWindow(session_factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    button = window.findChild(QPushButton, "identifySelectedButton")

    assert not button.isEnabled()
    assert "provider" in button.toolTip().lower()

    window.start_identification_selected()
    assert window._identification_thread is None
    assert "provider" in window.status_label.text().lower()


def test_deep_research_selected_uses_text_mode_without_acoustid_key(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "2 Live Crew - Me So horny.mp3"
    _seed_inventory(session_factory, song, fingerprinted=True)
    calls: list[Path] = []

    class FakeDeepResearchService:
        def identify(
            self,
            path: Path,
            *,
            is_cancelled: Callable[[], bool] | None = None,
        ) -> IdentificationOutcome:
            calls.append(path)
            return IdentificationOutcome(
                "review_required", 1, "deep-run", "Deep Research created one proposal."
            )

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            online_lookup_enabled=True,
            musicbrainz_enabled=True,
            acoustid_enabled=False,
        ),
        deep_research_service_factory=lambda _settings: FakeDeepResearchService(),
    )
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    assert window.findChild(QPushButton, "deepResearchSelectedButton") is None
    assert window.library_page.deep_research_selected_button.isHidden()
    assert not window.findChild(QPushButton, "identifySelectedButton").isEnabled()
    window.identification_controller.open_deep_research_selected()
    qtbot.waitUntil(lambda: bool(calls), timeout=3000)
    qtbot.waitUntil(lambda: window._identification_thread is None, timeout=3000)

    assert calls == [song]
    assert window.navigation.currentRow() == Workspace.TOOLS
    assert window.tools_workspace.pages.currentWidget() is window.research_workspace
    assert "deep research" in window.status_label.text().lower()
    activity = WorkflowActivityEventStore(session_factory).list_recent(limit=2)
    assert any("deep research" in item.message.lower() for item in activity)


def test_direct_job_handlers_reject_reentrant_or_concurrent_starts(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_inventory(session_factory, tmp_path / "song.mp3", fingerprinted=True)
    window = MainWindow(session_factory, user_settings=_provider_settings())
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    active_thread = QThread(window)
    window._identification_thread = active_thread
    try:
        window.start_scan()
        assert window.scan_controller.job.thread is None
        window.fingerprint_controller.start_fingerprinting_selected()
        assert window.fingerprint_controller.job.thread is None
        window.start_identification_selected()
        assert window._identification_thread is active_thread
        assert window.status_label.text() == "Available when the research finishes."
    finally:
        window._identification_thread = None


def test_identification_factory_uses_start_time_settings_snapshot(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_inventory(session_factory, tmp_path / "song.mp3", fingerprinted=True)
    observed: list[UserSettings] = []

    class FakeIdentificationService:
        def identify(
            self,
            path: Path,
            *,
            is_cancelled: Callable[[], bool] | None = None,
        ) -> IdentificationOutcome:
            raise AssertionError(f"identify should not run in this test: {path}")

    def factory(settings: UserSettings) -> FakeIdentificationService:
        observed.append(settings)
        return FakeIdentificationService()

    window = MainWindow(
        session_factory,
        user_settings=_provider_settings(),
        identification_service_factory=factory,
    )
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    monkeypatch.setattr(QThread, "start", lambda _thread: None)
    expected = window._user_settings

    window.start_identification_selected()
    window._user_settings = UserSettings()
    assert window._identification_worker is not None
    window._identification_worker._service_factory()

    assert observed == [expected]
    activity = WorkflowActivityEventStore(session_factory).list_recent(limit=1)
    assert len(activity) == 1
    assert activity[0].event_type == "STARTED"
    assert activity[0].operation_kind == "research"
    assert "1 selected" in activity[0].message
    assert window.job_surface_controller.job_model.item(0, 0).text().startswith("Identification ·")
    assert window.job_surface_controller.job_model.item(0, 1).text() == "Started"
    window._identification_thread = None
    window._identification_worker = None
    window._identification_cancellation = None


def test_identification_terminal_signal_keeps_scan_disabled_until_thread_cleanup(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window._identification_thread = object()  # type: ignore[assignment]
    window.library_page.scan_button.setEnabled(False)

    window.identification_controller._on_identification_finished(0, 0, 1, 0, 0, "completed")

    assert not window.library_page.scan_button.isEnabled()
    window._identification_thread = None


def test_identification_activity_controls_pause_stop_and_resume(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        session_factory,
        user_settings=_provider_settings(),
    )
    qtbot.addWidget(window)
    window.identification_controller.toggle_identification_pause()
    window.identification_controller.cancel_identification()

    token = ScanCancellationToken()
    window._identification_cancellation = token

    window.identification_controller.toggle_identification_pause()
    assert window.library_page.pause_identification_button.text() == "Continue"
    assert "pause requested" in window.library_page.identification_activity_status.text().lower()

    window.identification_controller.toggle_identification_pause()
    assert window.library_page.pause_identification_button.text() == "Pause"

    # 0.8.61: no Stop. Cancel asks first, then ends after the current file and forgets the
    # files left; completed results stay saved.
    job = window.identification_controller.job
    job.begin(2)
    job.busy = lambda: True
    window._resumable_identification_paths = (tmp_path / "left.mp3",)
    with answer_with(cancel=False) as asked:
        window.identification_controller.cancel_identification()
    assert len(asked) == 1 and not token.should_stop_after_current()
    with answer_with(cancel=True) as asked:
        window.identification_controller.cancel_identification()
    assert len(asked) == 1 and "progress" in asked[0].text
    assert token.should_stop_after_current()
    assert job.cancel_requested
    assert window._resumable_identification_paths == ()
    assert "cancelling" in window.library_page.identification_activity_status.text().lower()
    assert not window.library_page.pause_identification_button.isEnabled()
    assert not window.library_page.cancel_identification_button.isEnabled()
    assert window.library_page.cancel_identification_button.text() == "Cancel…"
    assert not hasattr(window.library_page, "stop_identification_button")
    job.busy = None
    job.forget()

    remaining = (tmp_path / "one.mp3", tmp_path / "two.mp3")
    starts: list[tuple[tuple[Path, ...], UserSettings]] = []
    window._identification_cancellation = None
    window._resumable_identification_paths = remaining
    monkeypatch.setattr(
        window.identification_controller,
        "start_identification_paths",
        lambda paths, settings, **_options: starts.append((paths, settings)),
    )

    window.identification_controller.resume_identification()

    assert starts == [(remaining, window._user_settings)]
    assert window._resumable_identification_paths == ()

    window.identification_controller.resume_identification()
    window._resumable_identification_paths = remaining
    window._user_settings = UserSettings()
    window.identification_controller.resume_identification()
    assert "configure online providers" in window.status_label.text().lower()


def test_identification_empty_start_and_close_after_cleanup_are_safe(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory, user_settings=_provider_settings())
    qtbot.addWidget(window)

    window.start_identification_selected()
    assert "select at least one" in window.status_label.text().lower()
    window.identification_controller.start_identification_paths((), window._user_settings)
    assert window._identification_thread is None

    closed: list[bool] = []
    window._close_after_scan = True
    window._identification_thread = object()  # type: ignore[assignment]
    monkeypatch.setattr(window, "close", lambda: closed.append(True))
    window.identification_controller._on_identification_thread_finished()

    assert closed == [True]
    assert window._identification_thread is None


def test_identification_stage_reports_current_file_and_provider_step(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    song = tmp_path / "song.mp3"
    window._identification_thread = object()  # type: ignore[assignment]

    window.identification_controller._on_identification_stage(
        2, 4, str(song), "MusicBrainz recording 1/3"
    )

    assert window.identification_controller._identification_current_path == song
    assert window.identification_controller._identification_current_index == 2
    assert window.identification_controller._identification_total == 4
    assert (
        window.identification_controller._identification_current_stage
        == "MusicBrainz recording 1/3"
    )
    assert "song.mp3" in window.status_label.text()
    assert "MusicBrainz recording 1/3" in window.library_page.identification_activity_status.text()
    window._identification_thread = None


def test_identification_reports_group_eta_and_allows_one_nonidentification_task(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    completed = tmp_path / "completed.mp3"
    current = tmp_path / "current.mp3"
    window._identification_thread = object()  # type: ignore[assignment]
    window.identification_controller._identification_started_at = time.monotonic() - 30
    window.identification_controller._identification_paths = (
        completed,
        current,
        tmp_path / "three.mp3",
        tmp_path / "four.mp3",
    )
    window.identification_controller._identification_completed_paths = {completed}
    window.identification_controller._identification_current_path = current
    window.identification_controller._identification_current_index = 2
    window.identification_controller._identification_total = 4
    window.identification_controller._identification_current_stage = "MusicBrainz recording 2 of 4"

    window.identification_controller._update_identification_elapsed()
    activity_text = window.library_page.identification_activity_status.text()
    window._identification_thread = None

    assert "Working out the time" in activity_text or "left" in activity_text
    window._identification_thread = object()  # type: ignore[assignment]
    assert window._has_active_job()
    assert not window._has_active_job(ignore_identification=True)
    window._identification_thread = None


def test_automatic_fingerprinting_preference_survives_truthful_unavailable_status(
    qtbot: object, tmp_path: Path
) -> None:
    class UnavailableFingerprintAdapter:
        def __init__(self, _executable: str) -> None:
            pass

        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(False, None, "fpcalc is not available")

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(automatic_fingerprinting=True),
        fingerprint_adapter_factory=UnavailableFingerprintAdapter,
    )
    qtbot.addWidget(window)

    assert window.settings_controls.automatic_fingerprinting_setting.isEnabled()
    assert window.settings_controls.automatic_fingerprinting_setting.isChecked()
    assert "blocked" in window.settings_controls.chromaprint_status_label.text().lower()
    assert "not available" in window.settings_controls.chromaprint_status_label.text().lower()
    window.save_settings()
    with session_factory() as session:
        persisted = UserSettingsRepository(session).load()
    assert persisted.automatic_fingerprinting


def test_identification_worker_honors_cancellation_before_constructing_providers(
    tmp_path: Path,
) -> None:
    constructed: list[None] = []
    token = ScanCancellationToken()
    token.request_cancel()
    worker = IdentificationWorker(
        lambda: constructed.append(None),  # type: ignore[arg-type,return-value]
        (tmp_path / "song.mp3",),
        token,
    )
    outcomes: list[tuple[int, int, int, int, int, str]] = []
    worker.finished.connect(lambda *result: outcomes.append(result))

    worker.run()

    assert constructed == []
    assert outcomes == [(0, 0, 0, 0, 0, "cancelled")]


def test_identification_worker_propagates_cancellation_into_provider_fanout(
    tmp_path: Path,
) -> None:
    token = ScanCancellationToken()
    observed_callbacks: list[object] = []

    class CancellingIdentificationService:
        def identify(
            self,
            path: Path,
            *,
            is_cancelled: object,
        ) -> IdentificationOutcome:
            observed_callbacks.append(is_cancelled)
            token.request_cancel()
            assert callable(is_cancelled)
            assert is_cancelled()
            return IdentificationOutcome(
                disposition="cancelled",
                candidate_count=0,
                run_id="cancelled-run",
                summary=f"Cancelled: {path}",
            )

    worker = IdentificationWorker(
        CancellingIdentificationService,
        (tmp_path / "song.mp3",),
        token,
    )
    outcomes: list[tuple[int, int, int, int, int, str]] = []
    worker.finished.connect(lambda *result: outcomes.append(result))

    worker.run()

    assert len(observed_callbacks) == 1
    assert outcomes == [(0, 0, 0, 0, 0, "cancelled")]


def test_identification_worker_counts_stale_source_as_blocked_not_failed(tmp_path: Path) -> None:
    class StaleIdentificationService:
        def identify(
            self,
            path: Path,
            *,
            is_cancelled: Callable[[], bool] | None = None,
        ) -> IdentificationOutcome:
            return IdentificationOutcome(
                disposition="stale_source",
                candidate_count=0,
                run_id="stale-run",
                summary=f"Source changed: {path}",
            )

    worker = IdentificationWorker(
        StaleIdentificationService,
        (tmp_path / "song.mp3",),
        ScanCancellationToken(),
    )
    outcomes: list[tuple[int, int, int, int, int, str]] = []
    progress: list[tuple[int, int, str]] = []
    worker.finished.connect(lambda *result: outcomes.append(result))
    worker.progress.connect(lambda *update: progress.append(update))

    worker.run()

    assert outcomes == [(0, 0, 0, 1, 0, "completed")]
    assert progress == [(1, 1, str(tmp_path / "song.mp3"))]


def test_identification_worker_runs_three_tracks_concurrently(tmp_path: Path) -> None:
    paths = tuple(tmp_path / f"track-{index}.mp3" for index in range(3))
    rendezvous = threading.Barrier(3)
    calls: list[Path] = []

    class ConcurrentIdentificationService:
        def identify(
            self,
            path: Path,
            *,
            is_cancelled: Callable[[], bool] | None = None,
        ) -> IdentificationOutcome:
            assert is_cancelled is not None and not is_cancelled()
            rendezvous.wait(timeout=2.0)
            calls.append(path)
            return IdentificationOutcome("unresolved", 0, f"run-{path.stem}", "No match")

    worker = IdentificationWorker(
        ConcurrentIdentificationService,
        paths,
        ScanCancellationToken(),
        maximum_parallel_tracks=3,
    )
    outcomes: list[tuple[int, int, int, int, int, str]] = []
    worker.finished.connect(lambda *result: outcomes.append(result))

    worker.run()

    assert set(calls) == set(paths)
    assert outcomes == [(0, 0, 3, 0, 0, "completed")]


def test_identification_worker_pauses_at_safe_file_boundary_and_resumes(
    qtbot: object, tmp_path: Path
) -> None:
    token = ScanCancellationToken()
    paths = (tmp_path / "one.mp3", tmp_path / "two.mp3")
    calls: list[Path] = []

    class PausingIdentificationService:
        def identify(
            self,
            path: Path,
            *,
            is_cancelled: Callable[[], bool] | None = None,
        ) -> IdentificationOutcome:
            calls.append(path)
            if len(calls) == 1:
                token.request_pause()
            return IdentificationOutcome("unresolved", 0, f"run-{len(calls)}", "No match")

    worker = IdentificationWorker(PausingIdentificationService, paths, token)
    outcomes: list[tuple[int, int, int, int, int, str]] = []
    worker.finished.connect(lambda *result: outcomes.append(result))
    thread = threading.Thread(target=worker.run)
    thread.start()

    assert token.wait_until_paused(timeout=2)
    assert calls == [paths[0]]
    token.request_resume()
    thread.join(timeout=2)
    qtbot.waitUntil(lambda: bool(outcomes), timeout=2_000)  # type: ignore[attr-defined]

    assert not thread.is_alive()
    assert calls == list(paths)
    assert outcomes == [(0, 0, 2, 0, 0, "completed")]


def test_identification_worker_stop_after_current_preserves_remaining_paths(
    tmp_path: Path,
) -> None:
    token = ScanCancellationToken()
    paths = (tmp_path / "one.mp3", tmp_path / "two.mp3")
    calls: list[Path] = []

    class StoppingIdentificationService:
        def identify(
            self,
            path: Path,
            *,
            is_cancelled: Callable[[], bool] | None = None,
        ) -> IdentificationOutcome:
            calls.append(path)
            token.request_stop_after_current()
            return IdentificationOutcome("current_metadata", 1, "run-1", "Already current")

    worker = IdentificationWorker(StoppingIdentificationService, paths, token)
    outcomes: list[tuple[int, int, int, int, int, str]] = []
    worker.finished.connect(lambda *result: outcomes.append(result))

    worker.run()

    assert calls == [paths[0]]
    assert outcomes == [(0, 1, 0, 0, 0, "stopped")]


def test_close_during_identification_requests_cancellation(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    token = ScanCancellationToken()
    window._identification_cancellation = token

    class RunningThread:
        @staticmethod
        def isRunning() -> bool:
            return True

    class FakeCloseEvent:
        ignored = False

        def ignore(self) -> None:
            self.ignored = True

    window._identification_thread = RunningThread()  # type: ignore[assignment]
    event = FakeCloseEvent()

    window.closeEvent(event)  # type: ignore[arg-type]

    assert event.ignored
    assert token.is_cancelled()
    assert window._close_after_scan
    assert "identification" in window.status_label.text().lower()


def test_scan_thread_cleanup_reenables_selected_file_actions(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_inventory(session_factory, tmp_path / "song.mp3", fingerprinted=False)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    window.scan_controller.job.thread = object()  # type: ignore[assignment]
    window.library_actions_controller.update_library_actions()
    assert not window.library_page.fingerprint_button.isEnabled()

    window.scan_controller._on_scan_thread_finished()

    assert window.library_page.fingerprint_button.isEnabled()
