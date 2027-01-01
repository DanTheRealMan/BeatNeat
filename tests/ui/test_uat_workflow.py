"""End-to-end writable UI checks from the supported synthetic UAT seed."""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from threading import get_ident
from unittest.mock import Mock

import pytest
from mutagen.id3 import ID3
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QTableView,
)
from tests.unit.automation.test_classical_review_apply import _FIELDS, _cache_recording

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.media_server_refresh import MediaChange, MediaServerRefresh
from beatneat.application.uat_seed import load_synthetic_uat, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.ui import review_apply_controller
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_the_first_undo_click_during_apply_asks_once_after_it_finishes(
    qtbot, monkeypatch, tmp_path
) -> None:
    from beatneat.ui.toast import ToastHost

    seeded = seed_synthetic_uat(tmp_path / "beatneat-uat-first-click")
    original = seeded.source_path.read_bytes()
    window = MainWindow(create_session_factory(create_database(seeded.app_paths.database_path)))
    qtbot.addWidget(window)
    window.show()
    confirmations = []
    _accept_confirmations(monkeypatch, confirmations)
    _select_and_approve(window)
    clicked = []

    def undo(toast):
        if not clicked and toast.undo_button is not None:
            clicked.append(window._file_mutation_thread is not None)
            assert seeded.source_path.read_bytes() != original
            toast.undo_button.click()

    window.findChild(ToastHost).message_shown.connect(undo)
    window.findChild(QPushButton, "applySelectedChangesButton").click()
    qtbot.waitUntil(lambda: bool(clicked) and window._file_mutation_thread is None, timeout=20000)
    assert clicked == [True]
    qtbot.waitUntil(lambda: len(confirmations) >= 2, timeout=10000)
    qtbot.waitUntil(lambda: seeded.source_path.read_bytes() == original, timeout=20000)
    qtbot.waitUntil(lambda: window._file_mutation_thread is None)
    assert len(confirmations) == 2


@pytest.mark.parametrize("late_job", [False, True], ids=["idle", "a-job-starts-before-undo"])
def test_seeded_keep_current_apply_and_restart_undo_restore_exact_source(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
    late_job: bool,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-keep-current")
    original = seeded.source_path.read_bytes()
    original_sha256 = hashlib.sha256(original).hexdigest()
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)

    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    qtbot.waitUntil(
        lambda: (
            window._file_preflight_thread is None  # type: ignore[attr-defined]
            and window._file_mutation_thread is None
        ),  # type: ignore[attr-defined]
        timeout=60_000,
    )

    status = window.findChild(QLabel, "reviewActionStatus")
    assert ID3(seeded.source_path).getall("TIT2")[0].text == ["Synthetic Verified Title"], (
        status.text(),
        status.toolTip(),
    )
    # 0.8.5: one confirmation; a keep-current Apply leaves the file name and folder.
    assert confirmations and "the file name and folder" in confirmations[0]
    assert FileTransactionEventStore(session_factory).list_recent(limit=1)[0].event_type == (
        "COMMITTED"
    )
    assert load_synthetic_uat(seeded.root) == seeded.app_paths

    restarted = MainWindow(session_factory)
    qtbot.addWidget(restarted)  # type: ignore[attr-defined]
    undo = restarted.findChild(QPushButton, "undoFileChangesButton")
    assert undo is not None and undo.isEnabled()
    held = _hold_the_first_undo_click(monkeypatch, restarted, undo) if late_job else []
    _undo_and_wait_for_it(qtbot, restarted, undo, session_factory)
    if late_job:
        assert held == ["Undo waits until the scan finishes."]

    assert seeded.source_path.read_bytes() == original
    assert hashlib.sha256(seeded.source_path.read_bytes()).hexdigest() == original_sha256
    assert FileTransactionEventStore(session_factory).list_recent(limit=1)[0].transaction_kind == (
        "file_undo"
    )


def test_classical_apply_shows_exact_confirmation_even_when_immediate_apply_is_enabled(
    qtbot, monkeypatch, tmp_path: Path
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-classical-confirmation")
    original = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"classical_work_tags": True, "apply_changes_immediately": True})
        _cache_recording(service, movement=_FIELDS)
    finally:
        service.close()
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    confirmations = []

    def decline(_window, spec, **_options):
        confirmations.append(spec)
        return False

    monkeypatch.setattr(review_apply_controller, "confirm_write", decline)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    _select_and_approve(window)

    button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert button is not None and button.isEnabled()
    button.click()
    qtbot.waitUntil(lambda: window._file_preflight_thread is None, timeout=60_000)

    assert len(confirmations) == 1
    assert {"Work", "Movement name", "Movement number"} <= {
        row.field for row in confirmations[0].rows
    }
    assert seeded.source_path.read_bytes() == original


def test_seeded_standardized_move_and_restart_undo_restore_path_and_bytes(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-standardized-move")
    original = seeded.source_path.read_bytes()
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    settings = UserSettings(
        backup_directory=str(seeded.backup_directory),
        path_update_mode="standardized",
        media_server_jellyfin={
            "enabled": True,
            "url": "https://jellyfin.example",
            "mappings": [{"local_root": str(seeded.media_directory), "server_root": "/music"}],
        },
        media_server_lidarr={
            "enabled": True,
            "url": "https://lidarr.example",
            "mappings": [{"local_root": str(seeded.media_directory), "server_root": "/music"}],
        },
    )
    with session_factory.begin() as session:
        UserSettingsRepository(session).save(settings)
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    refreshes: list[tuple[MediaChange, ...]] = []
    worker_threads: list[int] = []

    def notify(_service: MediaServerRefresh, changes: tuple[MediaChange, ...]) -> dict:
        worker_threads.append(get_ident())
        refreshes.append(changes)
        return {"jellyfin": {"status": "failed"}}

    monkeypatch.setattr(  # type: ignore[attr-defined]
        MediaServerRefresh, "refresh_changes", notify
    )
    monkeypatch.setattr(  # type: ignore[attr-defined]
        MediaServerRefresh, "check_lidarr", lambda _service, paths: {"status": "warning"}
    )

    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    announced = Mock(wraps=window.shell.announce)
    monkeypatch.setattr(window.shell, "announce", announced)  # type: ignore[attr-defined]
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    qtbot.waitUntil(
        lambda: (
            window._file_preflight_thread is None  # type: ignore[attr-defined]
            and window._file_mutation_thread is None
        ),  # type: ignore[attr-defined]
        timeout=60_000,
    )

    target = (
        seeded.media_directory
        / "MP3 Cleaner UAT"
        / "Synthetic Verified Album"
        / "01-01 - Synthetic Verified Title.mp3"
    )
    assert not seeded.source_path.exists()
    assert target.is_file()
    assert ID3(target).getall("TIT2")[0].text == ["Synthetic Verified Title"]
    # 0.8.5: the move is a Location row of the one confirmation (it used to ask twice).
    assert len(confirmations) == 1
    assert f"Location: {seeded.source_path} → {target}" in confirmations[0]
    assert "moves to its album folder" in confirmations[0]
    qtbot.waitUntil(lambda: len(refreshes) == 1, timeout=10_000)  # type: ignore[attr-defined]
    assert refreshes == [((str(seeded.source_path), "deleted"), (str(target), "created"))]
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: any(
            call.args[0] == "Media server refresh needs attention"
            for call in announced.call_args_list
        ),
        timeout=10_000,
    )
    announced.assert_any_call(
        "Media server refresh needs attention", "Jellyfin · the request failed."
    )
    announced.assert_any_call(
        "Lidarr can retag shared files",
        "Open Settings > Plex and media servers > Other media servers.",
    )

    restarted = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(restarted)  # type: ignore[attr-defined]
    undo = restarted.findChild(QPushButton, "undoFileChangesButton")
    assert undo is not None and undo.isEnabled()
    _undo_and_wait_for_it(qtbot, restarted, undo, session_factory)

    assert seeded.source_path.read_bytes() == original
    assert not target.exists()
    qtbot.waitUntil(lambda: len(refreshes) == 2, timeout=10_000)  # type: ignore[attr-defined]
    assert refreshes[1] == ((str(target), "deleted"), (str(seeded.source_path), "created"))
    assert all(thread != get_ident() for thread in worker_threads)


def test_seeded_artwork_preview_embed_and_restart_undo_restore_exact_source(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-artwork")
    original = seeded.source_path.read_bytes()
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    settings = UserSettings(
        **{
            **settings.model_dump(),
            "online_lookup_enabled": True,
            "confirm_artwork_replacement": True,
        }
    )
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

    class SyntheticArtworkService:
        def discover(
            self,
            release_id: str | None,
            *,
            artist: str | None = None,
            album: str | None = None,
            title: str | None = None,
            context_id: str | None = None,
        ) -> ArtworkDiscovery:
            assert release_id == "87654321-4321-4321-8321-cba987654321"
            assert (artist, album, title) == (
                "MP3 Cleaner UAT",
                "Synthetic Verified Album",
                "Synthetic Verified Title",
            )
            return ArtworkDiscovery(
                release=CoverArtRelease(
                    release_id=release_id,
                    images=(image,),
                    retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
                    from_cache=False,
                ),
                candidates=(
                    ArtworkCandidate(
                        image=image,
                        thumbnail=ArtworkImageBytes(
                            url=image_url,
                            content_type="image/png",
                            data=_ONE_PIXEL_PNG,
                            width=1,
                            height=1,
                            final_url=image_url,
                        ),
                    ),
                ),
                context_id=context_id,
            )

        @staticmethod
        def fetch_full_resolution(
            discovery: ArtworkDiscovery,
            candidate: ArtworkCandidate,
        ) -> ArtworkImageBytes:
            assert discovery.candidates == (candidate,)
            return ArtworkImageBytes(
                url=image_url,
                content_type="image/png",
                data=_ONE_PIXEL_PNG,
                width=1,
                height=1,
                final_url=image_url,
            )

    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    service = SyntheticArtworkService()
    window = MainWindow(
        session_factory,
        user_settings=settings,
        artwork_service_factory=lambda _settings: service,
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    _select_and_approve(window)
    lookup = window.findChild(QPushButton, "lookupCoverArtMetadataButton")
    view_full = window.findChild(QPushButton, "viewFullArtworkButton")
    embed = window.findChild(QPushButton, "embedSelectedArtworkButton")
    assert lookup is not None and view_full is not None and embed is not None
    assert lookup.isEnabled()
    lookup.click()
    qtbot.waitUntil(view_full.isEnabled, timeout=60_000)  # type: ignore[attr-defined]
    view_full.click()
    qtbot.waitUntil(lambda: window._cover_art_thread is None, timeout=60_000)  # type: ignore[attr-defined]
    artwork_status = window.findChild(QLabel, "coverArtMetadataStatus")
    assert embed.isEnabled(), (artwork_status.text(), artwork_status.toolTip())
    embed.click()
    qtbot.waitUntil(
        lambda: (
            window._artwork_preflight_thread is None  # type: ignore[attr-defined]
            and window._artwork_mutation_thread is None
        ),  # type: ignore[attr-defined]
        timeout=60_000,
    )

    assert ID3(seeded.source_path).getall("APIC")[0].data == _ONE_PIXEL_PNG
    assert confirmations and "replace 1 existing artwork" in confirmations[0]
    assert ArtworkTransactionEventStore(session_factory).list_recent(limit=1)[0].event_type == (
        "COMMITTED"
    )

    restarted = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(restarted)  # type: ignore[attr-defined]
    undo = restarted.findChild(QPushButton, "undoArtworkButton")
    assert undo is not None and undo.isEnabled()
    undo.click()
    qtbot.waitUntil(lambda: restarted._artwork_mutation_thread is None, timeout=60_000)  # type: ignore[attr-defined]

    assert seeded.source_path.read_bytes() == original


def test_seeded_standardized_apply_skips_occupied_rename_but_applies_tags(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-occupied-destination")
    original = seeded.source_path.read_bytes()
    target = (
        seeded.media_directory
        / "MP3 Cleaner UAT"
        / "Synthetic Verified Album"
        / "01-01 - Synthetic Verified Title.mp3"
    )
    target.parent.mkdir(parents=True)
    occupied = b"unrelated occupied destination"
    target.write_bytes(occupied)
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    settings = UserSettings(
        backup_directory=str(seeded.backup_directory),
        path_update_mode="standardized",
    )
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)

    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    qtbot.waitUntil(
        lambda: (
            window._file_preflight_thread is None  # type: ignore[attr-defined]
            and window._file_mutation_thread is None
        ),  # type: ignore[attr-defined]
        timeout=60_000,
    )

    status = window.findChild(QLabel, "reviewActionStatus")
    assert status.text().startswith("Changes applied in ")
    assert "verified backup:" in status.text()
    assert len(confirmations) == 1
    assert seeded.source_path.read_bytes() != original
    assert ID3(seeded.source_path).getall("TIT2")[0].text == ["Synthetic Verified Title"]
    assert target.read_bytes() == occupied
    assert any(
        event.transaction_kind == "file_apply" and event.event_type == "COMMITTED"
        for event in FileTransactionEventStore(session_factory).list_recent(limit=10)
    )


def test_seeded_inline_review_records_a_manual_value_approval(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-dialog")
    original = seeded.source_path.read_bytes()
    monkeypatch.setattr(  # type: ignore[attr-defined]
        AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths)
    )
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(session_factory, cache_dir=seeded.app_paths.cache_dir)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    navigation = window.findChild(QListWidget, "navigationRail")
    queue = window.findChild(QTableView, "reviewQueueTable")
    action = window.findChild(QAction, "approveValuesAction")
    assert navigation is not None and queue is not None and action is not None
    navigation.setCurrentRow(Workspace.REVIEW)
    assert not action.isEnabled()
    queue.selectRow(0)
    assert action.isEnabled()

    action.trigger()
    album = window.findChild(QLineEdit, "reviewEditAlbum")
    date = window.findChild(QLineEdit, "reviewEditDate")
    title = window.findChild(QLineEdit, "reviewEditTitle")
    note = window.findChild(QLineEdit, "reviewEditEvidenceNote")
    approve = window.review_page.approve_button
    assert album is not None and date is not None and title is not None and note is not None
    assert album.text() == "Synthetic Verified Album"
    assert not approve.isEnabled()
    album.setText("White Christmas")
    assert not approve.isEnabled()
    note.setText("  Decca 18429:  the 1942 78 rpm single.  ")
    assert approve.isEnabled()
    previous_title = title.text()
    title.clear()
    assert not approve.isEnabled()
    title.setText(previous_title)
    date.setText("1942-05-29")
    approve.click()

    status = window.findChild(QLabel, "reviewActionStatus")
    assert status is not None
    assert status.text().startswith("Your values were approved"), status.toolTip()
    assert seeded.source_path.read_bytes() == original
    with session_factory() as session:
        repository = IdentificationReviewRepository(session)
        item = repository.get_queue_item(seeded.source_path)
        decision = repository.get_latest_decision(seeded.source_path)
    assert item is not None and item.review_state == "approved"
    assert item.provider == "manual-values"
    assert (item.proposed_album, item.proposed_date) == ("White Christmas", "1942-05-29")
    assert decision is not None and decision.origin == "manual"
    assert decision.reason == "Decca 18429: the 1942 78 rpm single."
    window.history_controller._reload_review_history()  # type: ignore[attr-defined]
    history = window.history_controller.review_history_model  # type: ignore[attr-defined]
    assert history.item(0, 0).text() == "Approved values"
    assert "Decca 18429" in history.item(0, 0).toolTip()


def test_seeded_inline_review_keeps_the_release_context(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-release")
    monkeypatch.setattr(  # type: ignore[attr-defined]
        AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths)
    )
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(session_factory, cache_dir=seeded.app_paths.cache_dir)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    navigation = window.findChild(QListWidget, "navigationRail")
    queue = window.findChild(QTableView, "reviewQueueTable")
    action = window.findChild(QAction, "approveValuesAction")
    assert navigation is not None and queue is not None and action is not None
    navigation.setCurrentRow(Workspace.REVIEW)
    queue.selectRow(0)

    action.trigger()
    album = window.findChild(QLineEdit, "reviewEditAlbum")
    note = window.findChild(QLineEdit, "reviewEditEvidenceNote")
    assert album is not None and note is not None
    album.setText("Back Stabbers")
    note.setText("Philadelphia International KZ 31712.")
    window.review_page.approve_button.click()

    status = window.findChild(QLabel, "reviewActionStatus")
    assert status is not None
    assert status.text().startswith("Your values were approved"), status.toolTip()
    with session_factory() as session:
        item = IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
        assert item is not None and item.provider == "manual-values"
        manual = session.get(IdentificationCandidateModel, item.top_candidate_id)
    assert manual is not None
    assert manual.album == "Back Stabbers"
    assert manual.provider_release_id == "87654321-4321-4321-8321-cba987654321"
    assert manual.release_group_id == "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"


def _select_and_approve(window: MainWindow) -> None:
    navigation = window.findChild(QListWidget, "navigationRail")
    queue = window.findChild(QTableView, "reviewQueueTable")
    approve = window.findChild(QPushButton, "approveProposalButton")
    assert navigation is not None and queue is not None and approve is not None
    navigation.setCurrentRow(Workspace.REVIEW)
    assert queue.model().rowCount() == 1
    queue.selectRow(0)
    assert approve.isEnabled()
    before = window.review_selection.review_path
    approve.click()
    # An approved song leaves To decide and waits under Approved.
    assert queue.model().rowCount() == 0
    window.review_workspace.state_segment.buttons["approved"].click()
    assert queue.model().rowCount() == 1
    queue.selectRow(0)
    assert window.review_selection.review_path == before


def _hold_the_first_undo_click(
    monkeypatch: pytest.MonkeyPatch, window: MainWindow, undo: QPushButton
) -> list[str]:
    """Inject a conflict inside the click, after the caller already saw an idle window."""

    original_click = undo.click
    refusals: list[str] = []

    def click() -> None:
        if refusals:
            original_click()
            return
        with monkeypatch.context() as gate:
            gate.setattr(window, "_blocking_job_key", lambda **_options: "scan")
            original_click()
        refusals.append(window.review_page.review_action_status.text())

    monkeypatch.setattr(undo, "click", click)
    return refusals


def _undo_and_wait_for_it(
    qtbot: object, window: MainWindow, undo: QPushButton, session_factory: object
) -> None:
    """Click Undo once the window takes it, then wait for the Undo's own record.

    Undo does nothing while a job runs, and a restarted window may start one (its startup
    reads) at any time. 0.8.65: before, the test waited for the window to be idle, clicked, and
    took "no write thread and the file exists" as the end of the Undo; a job that started between
    the wait and the click made the click do nothing, and that wait passed at once (a flake under
    load). Now a click counts only when the Undo started, and the end is its committed Undo."""

    started = False

    def undo_started() -> bool:
        nonlocal started
        if not started and not window._has_active_job(ignore_identification=True):  # type: ignore[attr-defined]
            undo.click()
            # The click reads the latest journals off the UI thread before starting Undo.
            started = (
                window.review_apply_controller._last_change.busy
                or window._file_mutation_thread is not None  # type: ignore[attr-defined]
            )
        return started

    qtbot.waitUntil(undo_started, timeout=60_000)  # type: ignore[attr-defined]

    def undo_committed() -> bool:
        if window._file_mutation_thread is not None:  # type: ignore[attr-defined]
            return False
        latest = FileTransactionEventStore(session_factory).list_recent(limit=1)  # type: ignore[arg-type]
        return bool(latest) and (latest[0].transaction_kind, latest[0].event_type) == (
            "file_undo",
            "COMMITTED",
        )

    qtbot.waitUntil(undo_committed, timeout=60_000)  # type: ignore[attr-defined]


def _accept_confirmations(monkeypatch: object, messages: list[str]) -> None:
    def confirm(
        _parent: object,
        _title: str,
        message: str,
        _buttons: object,
        _default: object,
    ) -> QMessageBox.StandardButton:
        messages.append(message)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)  # type: ignore[attr-defined]
