"""PySide6 desktop-shell behavior tests."""

import base64
import contextlib
import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path, PureWindowsPath
from threading import Event, Lock
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from mutagen import MutagenError
from mutagen.id3 import APIC, ID3, TALB, TCOM, TCON, TDRC, TIPL, TIT2, TPE1, TPE2, TPUB
from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QIODevice,
    QItemSelectionModel,
    QModelIndex,
    QPoint,
    QPointF,
    QRect,
    Qt,
    QThread,
)
from PySide6.QtGui import (
    QAccessible,
    QAction,
    QColor,
    QPainter,
    QPixmap,
    QShortcut,
    QStandardItem,
    QStandardItemModel,
    QWheelEvent,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QProxyStyle,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QStyle,
    QStyleFactory,
    QStyleOptionButton,
    QStyleOptionViewItem,
    QTableView,
    QTabWidget,
    QToolButton,
    QWidget,
)
from sqlalchemy import update
from tests.ui.lazy_pages import build_everything

import beatneat.ui.main_window as main_window_module
from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationExecutor,
    ArtworkProvenance,
)
from beatneat.application.artwork_projection import ArtworkProjectionService
from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.backup_retention import (
    BackupRetentionService,
    BackupTransactionState,
)
from beatneat.application.crash_reporting import SessionRecoveryNotice
from beatneat.application.exact_duplicate_service import ExactDuplicateAnalysis
from beatneat.application.library_processing import (
    LibraryProcessingProgress,
    LibraryProcessingResult,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    SourceIdentity,
    build_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.application.recovery_attention import (
    RecoveryAttention,
    RecoveryAttentionReport,
)
from beatneat.application.scan_service import ScanResult, ScanService
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.application.update_check import UpdateCheckResult
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.config import UserSettings
from beatneat.db.artwork_execution_repository import (
    ArtworkAuthorizationRepository,
    ArtworkExecutionSnapshotRepository,
)
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.library_processing_checkpoint_repository import (
    LibraryProcessingCheckpointRepository,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import (
    InventoryRepository,
    ProviderCacheRepository,
    RootRepository,
    ScanJobRepository,
)
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionRecord,
    ReviewDecisionTarget,
    ReviewDecisionValues,
    ReviewHistorySnapshot,
)
from beatneat.db.settings_repository import (
    PlexVerificationRepository,
    UserSettingsRepository,
    plex_configuration_digest,
)
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.identification import (
    CandidateProposal,
    CandidateRecord,
    EvidenceItem,
    ReviewQueueItem,
)
from beatneat.domain.library import InventoryFilter, PipelineFilter
from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    ProviderLookupState,
    ReviewState,
)
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.logging import configure_logging
from beatneat.providers.artwork import ArtworkImageBytes, ArtworkImageClient
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.providers.http import HttpRequest, HttpResponse, RateLimiter, RedirectPolicy
from beatneat.ui import (
    artwork_apply_controller,
    library_processing_controller,
    look_alikes_controller,
    maintenance_controller,
    review_apply_controller,
    review_queue_controller,
)
from beatneat.ui.background_workers import (
    ArtworkRequestToken,
    FingerprintWorker,
    ScanCancellationToken,
    ScanWorker,
)
from beatneat.ui.design_system import STATE_KEY_ROLE, EnvironmentCard, LegendView
from beatneat.ui.inventory_table_model import InventoryTableModel, inventory_pipeline_tone
from beatneat.ui.library_workspace import (
    INVENTORY_ARTIST_COLUMN,
    INVENTORY_FOLDER_COLUMN,
    INVENTORY_STATE_COLUMN,
    INVENTORY_TITLE_COLUMN,
    LibraryTrackStateDelegate,
    LibraryWorkspace,
)
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.main_window import MainWindow, RowSelectionCheckBox
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_fields_controller import ReviewFieldsController
from beatneat.ui.review_items import (
    artwork_candidate_list_text,
    candidate_choice_presentations,
    review_item_requires_album_recheck,
    review_item_requires_user_action,
    review_state_word,
    review_values_differ,
)
from beatneat.ui.review_queue_model import ReviewQueueModel
from beatneat.ui.review_records import ArtworkSelectionSnapshot, QueuedReviewApplyResult
from beatneat.ui.settings_workspace import SettingsWorkspace
from beatneat.ui.table_widgets import (
    PIPELINE_ROW_TONE_ROLE,
    CheckableHeaderView,
    SelectionCheckBoxTableView,
)
from beatneat.ui.theme import app_stylesheet, stylesheet_for_theme
from beatneat.ui.window_text import batch_eta_label, deep_stage_eta_label
from beatneat.ui.window_widgets import (
    FitPixmapLabel,
    InteractiveArtworkLabel,
    review_confidence_tone,
)
from beatneat.ui.write_confirmation import WriteConfirmationSpec
from beatneat.ui.write_dialog import WriteConfirmationDialog, WriteDialogSpec

_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_legend_explains_the_confidence_bar_and_neutral_rows(qtbot: object) -> None:
    # 0.8.36: no row colours to explain; the confidence bar instead.
    legend = LegendView()
    qtbot.addWidget(legend)

    assert legend.findChildren(QLabel, "pipelineRowLegendSwatch") == []
    note = legend.findChild(QLabel, "legendConfidenceMeaning")
    assert note is not None and "bar" in note.text() and "never coloured" in note.text()


def test_enabled_online_lookup_uses_verified_green_tone(qtbot: object) -> None:
    environment = EnvironmentCard()
    qtbot.addWidget(environment)

    environment.update_status(fpcalc=True, key_reference=True, online=True)

    assert environment.online_status.text() == "Online lookup · Enabled"
    assert environment.online_status.property("tone") == "ok"


def test_recovery_maintenance_controls_and_safe_mode_fail_closed(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "crash-report.json").write_text("{}", encoding="utf-8")
    window = MainWindow(
        session_factory,
        diagnostics_log_path=log_dir / "beatneat.jsonl",
    )
    qtbot.addWidget(window)

    assert window.settings_controls.database_backup_button.isEnabled()
    assert window.settings_controls.database_restore_button.isEnabled()
    assert window.settings_controls.export_crash_report_button.isEnabled()
    assert window.settings_controls.clear_crash_report_button.isEnabled()
    assert window.settings_controls.check_updates_button.isEnabled()

    window.set_safe_mode(True)

    assert "Safe Mode" in window.windowTitle()
    assert not window.settings_controls.check_updates_button.isEnabled()
    assert not window.findChild(QPushButton, "saveSettingsButton").isEnabled()
    assert not window.review_page.apply_file_changes_button.isEnabled()
    assert not window.review_page.embed_selected_artwork_button.isEnabled()
    assert "writes are disabled" in window.status_label.text()


def test_explicit_update_check_surfaces_only_verified_release_link(
    monkeypatch: pytest.MonkeyPatch,
    qtbot: object,
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    channels: list[object] = []

    class FakeChecker:
        # 0.7.72: the desktop names the saved release channel (update_check_releases) and
        # (part C) the GitHub token source of the saved reference (None: no token configured).
        def __init__(self, *, releases: object, github_token: object = None) -> None:
            channels.append(releases)
            assert github_token is None

        def check(self) -> UpdateCheckResult:
            return UpdateCheckResult(
                status="update_available",
                current_version="0.2.0",
                latest_version="0.3.0",
                release_url=("https://github.com/DanTheRealMan/beatneat/releases/tag/v0.3.0"),
                installer_url=(
                    "https://github.com/DanTheRealMan/beatneat/releases/download/v0.3.0/"
                    "beatneat-0.3.0-setup.exe"
                ),
                installer_sha256="a" * 64,
                attested=True,
                summary="Verified update available.",
            )

    monkeypatch.setattr(maintenance_controller, "ReleaseUpdateChecker", FakeChecker)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.settings_controls.check_updates_button.click()
    qtbot.waitUntil(lambda: window._maintenance_thread is None, timeout=30_000)

    assert window.settings_controls.update_check_status.text() == "Verified update available."
    assert window.settings_controls.open_update_page_button.isEnabled()
    assert channels == ["prerelease"]


def test_every_table_column_is_manually_resizable(qtbot: object, tmp_path: Path) -> None:
    """Every current and future user-facing table must expose interactive column sizing."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    build_everything(window)  # 0.8.x: the pages built on first open hold tables too

    tables = window.findChildren(QTableView)

    assert {table.objectName() for table in tables} >= {
        "scopeRootsTable",
        "inventoryTable",
        "jobDrawerTable",
        "reviewQueueTable",
        "cohortEvidenceTable",
        "evidenceTable",
        "duplicateGroupsTable",
        "exactDuplicateGroupsTable",
        "artworkTransactionHistoryTable",
        "fileTransactionHistoryTable",
        "reviewHistoryTable",
    }
    for table in tables:
        model = table.model()
        assert model is not None, table.objectName()
        assert table.horizontalHeader().sectionsClickable(), table.objectName()
        assert table.horizontalHeader().isSortIndicatorShown(), table.objectName()
        for column in range(model.columnCount()):
            assert (
                table.horizontalHeader().sectionResizeMode(column)
                == QHeaderView.ResizeMode.Interactive
            ), f"{table.objectName()} column {column} is not manually resizable"


def test_inventory_table_width_and_global_sort_survive_restart(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    table = window.findChild(QTableView, "inventoryTable")
    table.setColumnWidth(INVENTORY_TITLE_COLUMN, 233)
    table.sortByColumn(INVENTORY_ARTIST_COLUMN, Qt.SortOrder.DescendingOrder)
    qtbot.wait(250)

    from beatneat.ui.table_widgets import table_column_ids

    columns = table_column_ids(table.model())
    persisted = layout_store(session_factory).list_layout(
        session_factory, "library-tracks", columns
    )
    assert persisted is not None
    assert persisted.widths[columns[INVENTORY_TITLE_COLUMN]] == 233
    assert persisted.sort_column == columns[INVENTORY_ARTIST_COLUMN]
    assert persisted.descending

    restarted = MainWindow(session_factory)
    qtbot.addWidget(restarted)
    restarted_table = restarted.findChild(QTableView, "inventoryTable")
    assert restarted_table.columnWidth(INVENTORY_TITLE_COLUMN) == 233
    assert restarted_table.horizontalHeader().sortIndicatorSection() == INVENTORY_ARTIST_COLUMN
    assert restarted_table.horizontalHeader().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder


def test_inventory_table_keeps_user_resizable_columns_with_smooth_horizontal_scroll(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    table = window.findChild(QTableView, "inventoryTable")

    assert table.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    assert table.horizontalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel
    assert table.horizontalHeader().minimumSectionSize() == 56
    shown = {
        column for column in range(table.model().columnCount()) if not table.isColumnHidden(column)
    }
    assert shown == set(range(INVENTORY_TITLE_COLUMN, table.model().columnCount())) - {
        INVENTORY_FOLDER_COLUMN
    }
    folder_action = window.library_workspace.column_menu().findChild(
        QAction, f"libraryColumnAction{INVENTORY_FOLDER_COLUMN}"
    )
    assert folder_action is not None and not folder_action.isChecked()
    folder_action.setChecked(True)
    assert not table.isColumnHidden(INVENTORY_FOLDER_COLUMN)


def test_double_clicking_inventory_filename_opens_exact_file_in_default_player(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "library" / "play me.mp3"
    song.parent.mkdir()
    song.write_bytes(b"synthetic mp3")
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=song.stat().st_size,
            modified_time_ns=song.stat().st_mtime_ns,
            status="ok",
        )
        session.commit()
    opened: list[str] = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    # 0.8.10: a double-click anywhere on the row opens it (Title is the first column).
    index = window.inventory_model.index(0, INVENTORY_TITLE_COLUMN)
    qtbot.mouseDClick(
        window.library_page.inventory_table.viewport(),
        Qt.MouseButton.LeftButton,
        pos=window.library_page.inventory_table.visualRect(index).center(),
    )

    assert len(opened) == 1 and Path(opened[0]) == song.resolve()
    assert "default audio player" in window.status_label.text().lower()


def test_double_clicking_review_filename_opens_exact_file_in_default_player(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "review me.mp3"
    song.write_bytes(b"synthetic mp3")
    _seed_review_candidate(session_factory, song)
    opened: list[str] = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.show()
    # 0.8.58 (option D): Title is the first column shown (File is in the Columns menu).
    index = window.review_page.review_model.index(0, 2)
    qtbot.mouseDClick(
        window.review_page.review_table.viewport(),
        Qt.MouseButton.LeftButton,
        pos=window.review_page.review_table.visualRect(index).center(),
    )

    assert len(opened) == 1 and Path(opened[0]) == song.resolve()
    assert "default audio player" in window.review_page.review_action_status.text().lower()


def _seed_review_candidate(  # type: ignore[no-untyped-def]
    session_factory,
    path: Path,
    *,
    source_url: str | None = None,
    include_alternative: bool = False,
    release_id: str | None = None,
    title: str = "Candidate",
    artist: str = "Artist",
    provider: str = "synthetic",
    album: str | None = None,
    confidence_score: float = 0.9,
    duration_integrity_summary: str | None = None,
    release_date: str | None = None,
    original_release_date: str | None = None,
    genre: str | None = None,
    composer: str | None = None,
    producer: str | None = None,
    publisher: str | None = None,
    current_album: str | None = None,
) -> tuple[str, str]:
    with session_factory() as session:
        inventory_repository = InventoryRepository(session)
        # Queue-only fixtures may have no file. Apply fixtures need the actual scan facts.
        facts = path.stat() if path.is_file() else None
        inventory = inventory_repository.upsert_discovered_file(
            path=path,
            size_bytes=100 if facts is None else facts.st_size,
            modified_time_ns=1 if facts is None else facts.st_mtime_ns,
            status="ok",
        )
        inventory_repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=None,
            artist=None,
            album=current_album,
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
            inventory_record_id=inventory.id,
            fingerprint_payload="initial-fingerprint",
            duration_seconds=180,
            generated_at=datetime(2026, 7, 25, tzinfo=UTC),
        )
        evidence = (
            (
                EvidenceItem(
                    source="MusicBrainz",
                    kind="duration_integrity",
                    supports=False,
                    weight=0.5,
                    summary=duration_integrity_summary,
                    source_url=None,
                    retrieved_at=datetime(2026, 7, 25, tzinfo=UTC),
                ),
            )
            if duration_integrity_summary is not None
            else ()
        )
        top = CandidateProposal(
            provider=provider,
            provider_recording_id="recording-1",
            provider_release_id=release_id,
            title=title,
            artist=artist,
            album=album,
            release_group_id=None,
            release_date=release_date,
            original_release_date=original_release_date,
            edition=None,
            source_url=source_url,
            confidence_score=confidence_score,
            rank=1,
            query_summary="synthetic",
            retrieved_at=datetime(2026, 7, 25, tzinfo=UTC),
            evidence=evidence,
            genre=genre,
            composer=composer,
            producer=producer,
            publisher=publisher,
        )
        proposals = (top,)
        if include_alternative:
            proposals += (
                CandidateProposal(
                    provider="synthetic",
                    provider_recording_id="recording-2",
                    provider_release_id="release-2",
                    title="Alternative candidate",
                    artist="Alternative artist",
                    album="Alternative album",
                    release_group_id="group-2",
                    release_date="1999-01-01",
                    original_release_date="1998-01-01",
                    edition="Alternative edition",
                    source_url=None,
                    confidence_score=0.84,
                    recording_confidence_score=0.95,
                    release_confidence_score=0.75,
                    rank=2,
                    query_summary="synthetic alternative",
                    retrieved_at=datetime(2026, 7, 25, tzinfo=UTC),
                    evidence=(),
                ),
            )
        candidate = IdentificationReviewRepository(session).replace_candidates(path, proposals)[0]
        session.commit()
        return inventory.id, candidate.id


def _bind_execution_snapshot(
    session_factory: Any, path: Path, candidate_id: str, decision_id: str, tmp_path: Path
) -> None:
    """Bind an execution snapshot to an approval, as an earlier (here unfinished) Apply did."""

    with session_factory() as session:
        decision = next(
            record
            for record in IdentificationReviewRepository(session).list_decision_history(
                limit=500, offset=0
            )
            if record.id == decision_id
        )
    manifest = build_mutation_manifest(
        decision_id=decision_id,
        source=SourceIdentity(
            path=Path(decision.path), size_bytes=1, modified_time_ns=1, sha256_hex="a" * 64
        ),
        managed_values=ManagedID3Values(
            title=decision.proposed_title,
            artist=decision.proposed_artist,
            album_artist=decision.proposed_artist,
            album=decision.proposed_album,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
        library_root=Path(decision.path).parent,
        target_relative_path=PureWindowsPath(Path(decision.path).name),
        backup_root=(tmp_path.parent / f"{tmp_path.name}-snapshot-backups").resolve(),
    )
    with session_factory.begin() as session:
        ReviewExecutionSnapshotRepository(session).bind(
            manifest, MutationAuthorization(manifest.manifest_id, True, False, candidate_id)
        )


def _approve_current_review_for_apply(window: MainWindow) -> QPushButton:
    """Persist approval and retain its restart-safe actionable queue row."""

    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve is not None and approve.isEnabled()
    approve.click()
    queue = window.findChild(QTableView, "reviewQueueTable")
    assert queue is not None and queue.model().rowCount() == 1
    assert [index.row() for index in queue.selectionModel().selectedRows()] == [0]
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    return apply_button


def test_new_metadata_proposal_remains_approvable_after_older_applied_history(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "Chicago - Alive Again.mp3"
    _, historical_id = _seed_review_candidate(
        session_factory,
        song,
        title="Alive Again",
        artist="Chicago",
        album="Old compilation",
    )
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidate(song, historical_id)
        decision = review.get_approved_decision(song, historical_id)
        assert decision is not None
        review.mark_decision_applied(song, decision_id=decision.id)
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=101,
            modified_time_ns=2,
            status="ok",
        )
        current = review.replace_candidates(
            song,
            (
                CandidateProposal(
                    provider="musicbrainz",
                    provider_recording_id="alive-again",
                    provider_release_id="chicago-13",
                    title="Alive Again",
                    artist="Chicago",
                    album="Chicago 13",
                    release_group_id="chicago-13-group",
                    release_date="1979-08-13",
                    original_release_date="1979-08-13",
                    edition="Original album",
                    source_url="https://musicbrainz.org/release/chicago-13",
                    confidence_score=0.95,
                    rank=1,
                    query_summary="Current original-album research.",
                    retrieved_at=datetime(2026, 8, 9, tzinfo=UTC),
                    evidence=(),
                ),
            ),
        )[0]
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.show()
    qtbot.wait(0)  # type: ignore[attr-defined]
    window.review_page.review_table.selectRow(0)

    assert window.review_page.review_model.rowCount() == 1
    assert window.review_selection.candidate_id == current.id
    assert window.review_page.approve_button.isEnabled()
    window.review_page.approve_button.click()

    with session_factory() as session:
        approved = IdentificationReviewRepository(session).get_approved_decision(song, current.id)
    assert approved is not None


def test_applied_pipeline_stage_filters_review_to_applied_rows(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    applied_song = tmp_path / "applied.mp3"
    _, applied_candidate_id = _seed_review_candidate(session_factory, applied_song)
    _seed_review_candidate(session_factory, tmp_path / "pending.mp3", title="Pending")
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidate(applied_song, applied_candidate_id)
        decision = review.get_approved_decision(applied_song, applied_candidate_id)
        assert decision is not None
        review.mark_decision_applied(applied_song, decision_id=decision.id)
        InventoryRepository(session).upsert_discovered_file(
            path=applied_song,
            size_bytes=101,
            modified_time_ns=2,
            status="ok",
        )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    # 0.8.58 (option D): no pipeline band in Review; Library's Applied count opens the stage and
    # the state segment counts the applied file.
    assert window.review_workspace.state_segment.buttons["applied"].text() == "Applied 1"
    window.library_page.handle_pipeline_stage(6)
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            window.review_page.review_model.rowCount() == 1
            and window.review_page.review_model.item(0, 6).text().startswith("Applied")
            and "Applied" in window.review_page.review_filter_count.text()
        ),
        timeout=2_000,
    )
    assert window.navigation.currentRow() == Workspace.REVIEW
    assert window.review_workspace.state_segment.current() == "applied"
    assert [
        index.row() for index in window.review_page.review_table.selectionModel().selectedRows()
    ] == [0]

    window.library_page.handle_pipeline_stage(5)
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 2, timeout=2_000)  # type: ignore[attr-defined]
    assert window.review_workspace.state_segment.current() == "all"


def test_applied_review_inspector_uses_written_snapshot_without_stale_differences(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "applied-snapshot.mp3"
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        title="Provider title",
        artist="Provider artist",
        album="Provider compilation",
    )
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        review = IdentificationReviewRepository(session)
        review.approve_candidates(
            (ReviewDecisionTarget(path=song, candidate_id=candidate_id),),
            values_by_candidate={
                candidate_id: ReviewDecisionValues(
                    title="Written title",
                    artist="Written artist",
                    album="Original album",
                    date="1984",
                    genre="Rock",
                    composer=None,
                    producer=None,
                    publisher=None,
                )
            },
        )
        decision = review.get_approved_decision(song, candidate_id)
        assert decision is not None
        review.mark_decision_applied(song, decision_id=decision.id)
        inventory.upsert_discovered_file(
            path=song,
            size_bytes=101,
            modified_time_ns=2,
            status="ok",
        )
        inventory.mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Written title",
            artist="Written artist",
            album="Original album",
            album_artist="Written artist",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=1984,
            date="1984",
            genre="Rock",
            artwork_count=1,
            duration_seconds=180,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )

    # 0.8.58: every state, so the approved or applied proposal is listed.
    window = MainWindow(session_factory, user_settings=UserSettings(review_start_state="all"))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)

    assert window.review_page.proposed_title_value.text() == "Written title"
    assert window.review_page.proposed_artist_value.text() == "Written artist"
    assert window.review_page.proposed_album_value.text() == "Original album"
    assert window.review_page.proposed_date_value.text() == "1984"
    assert window.review_page.proposed_genre_value.text() == "Rock"
    for label in (
        window.review_page.proposed_title_value,
        window.review_page.proposed_artist_value,
        window.review_page.proposed_album_value,
        window.review_page.proposed_date_value,
        window.review_page.proposed_genre_value,
    ):
        assert label.property("changed") is not True


def test_inventory_header_checkbox_selects_and_clears_all_loaded_rows(
    qtbot: object, tmp_path: Path
) -> None:
    """The Library header checkbox selects/clears every loaded row and reflects state."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for index in range(3):
            inventory.upsert_discovered_file(
                path=tmp_path / f"song{index}.mp3",
                size_bytes=100,
                modified_time_ns=index,
                status="ok",
            )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    table = window.library_page.inventory_table
    header = window.library_page.inventory_header
    table.clearSelection()

    for button in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
        qtbot.mouseClick(header.viewport(), button, pos=header._checkbox_rect().center())
        assert len(table.selectionModel().selectedRows()) == 0
        assert header._checked is False

    header.toggled_all.emit(True)
    qtbot.waitUntil(lambda: len(table.selectionModel().selectedRows()) == 3, timeout=1_000)  # type: ignore[attr-defined]
    assert len(table.selectionModel().selectedRows()) == 3
    window.library_actions_controller.sync_inventory_header_checkbox()
    assert header._checked is True
    assert window.library_page.fingerprint_button.isEnabled()

    window.inventory_model.reload()

    assert len(table.selectionModel().selectedRows()) == 0
    assert header._checked is False
    assert not window.library_page.fingerprint_button.isEnabled()

    header.toggled_all.emit(True)
    qtbot.waitUntil(lambda: len(table.selectionModel().selectedRows()) == 3, timeout=1_000)  # type: ignore[attr-defined]
    assert len(table.selectionModel().selectedRows()) == 3

    header.toggled_all.emit(False)
    assert len(table.selectionModel().selectedRows()) == 0

    table.selectRow(0)
    window.library_actions_controller.sync_inventory_header_checkbox()
    assert header._checked is False
    assert header._check_state is Qt.CheckState.PartiallyChecked


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_inventory_and_review_selection_checkboxes_are_accessible_and_keyboard_operable(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, tmp_path / "song.mp3")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    controls = (
        (window.library_page.inventory_table, window.library_page.inventory_header.checkbox),
        (window.review_page.review_table, window.review_page.review_header.checkbox),
    )
    for table, header_checkbox in controls:
        row_checkbox = table.indexWidget(table.model().index(0, 0))
        assert isinstance(row_checkbox, QCheckBox)
        for checkbox in (header_checkbox, row_checkbox):
            interface = QAccessible.queryAccessibleInterface(checkbox)
            assert interface is not None
            assert interface.role() is QAccessible.Role.CheckBox
            assert checkbox.accessibleName()

        table.clearSelection()
        row_checkbox.setFocus()
        qtbot.keyClick(row_checkbox, Qt.Key.Key_Space)
        assert [index.row() for index in table.selectionModel().selectedRows()] == [0]

        table.clearSelection()
        header_checkbox.setFocus()
        qtbot.keyClick(header_checkbox, Qt.Key.Key_Space)
        assert [index.row() for index in table.selectionModel().selectedRows()] == [0]


def test_header_checkbox_geometry_contains_native_indicator_across_styles(
    qtbot: object,
) -> None:
    table = SelectionCheckBoxTableView()
    model = QStandardItemModel(1, 2)
    model.setHorizontalHeaderLabels(("Filename", "Title"))
    table.setModel(model)
    header = CheckableHeaderView(table)
    table.setHorizontalHeader(header)
    table.resize(640, 240)
    table.show()
    qtbot.addWidget(table)

    checked_styles = 0
    for style_name in ("Fusion", "Windows"):
        style = QStyleFactory.create(style_name)
        if style is None:
            continue
        checked_styles += 1
        style.setParent(header.checkbox)
        header.checkbox.setStyle(style)
        header._position_checkbox()
        target = header.checkbox.geometry()
        section = QRect(
            header.sectionPosition(0) - header.offset(),
            0,
            header.sectionSize(0),
            header.height(),
        )
        option = QStyleOptionButton()
        option.initFrom(header.checkbox)
        indicator = style.subElementRect(
            QStyle.SubElement.SE_CheckBoxIndicator,
            option,
            header.checkbox,
        )
        assert target.width() >= 24
        assert target.height() >= 24
        assert section.contains(target)
        assert header.viewport().rect().contains(target)
        assert header.checkbox.rect().contains(indicator)
        assert target.right() < section.left() + header._checkbox_gutter()
    assert checked_styles >= 1


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_row_checkboxes_install_once_with_minimum_pointer_target(qtbot: object) -> None:
    table = SelectionCheckBoxTableView()
    table.setObjectName("inventoryTable")
    model = QStandardItemModel(0, 1)
    table.setModel(model)
    qtbot.addWidget(table)

    for row in range(200):
        model.appendRow(QStandardItem(f"song-{row}.mp3"))

    checkboxes = table.viewport().findChildren(RowSelectionCheckBox)
    assert len(checkboxes) == 200
    first = checkboxes[0]
    assert first.text() == model.item(0, 0).text()
    assert first.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    assert table.itemDelegateForColumn(0).__class__.__name__ == ("_SelectionCellBackgroundDelegate")
    first.resize(max(first.width(), 100), max(first.height(), 24))
    assert first.hitButton(QPoint(23, first.height() // 2))
    assert first.hitButton(QPoint(40, first.height() // 2))
    assert not first.hitButton(QPoint(first.width() + 1, first.height() // 2))
    qtbot.mouseClick(first, Qt.MouseButton.LeftButton, pos=QPoint(first.width() - 2, 2))
    assert table.selectionModel().isRowSelected(0, QModelIndex())
    qtbot.mouseClick(first, Qt.MouseButton.LeftButton, pos=QPoint(8, first.height() // 2))
    assert not table.selectionModel().isRowSelected(0, QModelIndex())


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_row_checkboxes_remain_embedded_and_labeled_after_repeated_sorting(
    qtbot: object,
) -> None:
    """Sorting must not flash row controls as windows or blank the first column."""

    table = SelectionCheckBoxTableView()
    table.setObjectName("reviewQueueTable")
    model = QStandardItemModel(0, 2)
    model.setHorizontalHeaderLabels(("File", "Title"))
    for filename, title in (
        ("charlie.mp3", "Third"),
        ("alpha.mp3", "First"),
        ("bravo.mp3", "Second"),
    ):
        model.appendRow((QStandardItem(filename), QStandardItem(title)))
    table.setModel(model)
    table.setSortingEnabled(True)
    table.resize(640, 240)
    table.show()
    qtbot.addWidget(table)

    for order in (
        Qt.SortOrder.AscendingOrder,
        Qt.SortOrder.DescendingOrder,
        Qt.SortOrder.AscendingOrder,
    ):
        model.sort(0, order)
        QApplication.processEvents()
        labels: list[str] = []
        for row in range(model.rowCount()):
            checkbox = table.indexWidget(model.index(row, 0))
            assert isinstance(checkbox, RowSelectionCheckBox)
            assert checkbox.parentWidget() is table.viewport()
            assert not checkbox.isWindow()
            assert checkbox.text() == model.item(row, 0).text()
            labels.append(checkbox.text())
        assert all(labels)
        first_checkbox = table.indexWidget(model.index(0, 0))
        assert isinstance(first_checkbox, RowSelectionCheckBox)
        qtbot.mouseClick(first_checkbox, Qt.MouseButton.LeftButton)
        assert table.selectionModel().isRowSelected(0, QModelIndex())
        qtbot.mouseClick(first_checkbox, Qt.MouseButton.LeftButton)
        assert not table.selectionModel().isRowSelected(0, QModelIndex())

    assert not any(
        isinstance(widget, RowSelectionCheckBox) for widget in QApplication.topLevelWidgets()
    )


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_selection_checkbox_delegate_never_draws_model_text_under_its_label(
    qtbot: object,
) -> None:
    """The checkbox is the sole first-column text painter, including selected rows."""

    drawn_text: list[str] = []

    class RecordingStyle(QProxyStyle):
        def drawControl(  # type: ignore[no-untyped-def]
            self, element, option, painter, widget=None
        ) -> None:
            if element is QStyle.ControlElement.CE_ItemViewItem and isinstance(
                option, QStyleOptionViewItem
            ):
                drawn_text.append(option.text)
            super().drawControl(element, option, painter, widget)

    table = SelectionCheckBoxTableView()
    table.setObjectName("inventoryTable")
    model = QStandardItemModel(1, 1)
    model.setItem(0, 0, QStandardItem("only-once.mp3"))
    table.setModel(model)
    style = RecordingStyle()
    style.setParent(table)
    table.setStyle(style)
    table.selectRow(0)
    qtbot.addWidget(table)

    option = QStyleOptionViewItem()
    option.initFrom(table)
    option.widget = table
    option.rect = QRect(0, 0, 220, 40)
    option.state |= QStyle.StateFlag.State_Selected
    surface = QPixmap(220, 40)
    surface.fill(Qt.GlobalColor.transparent)
    painter = QPainter(surface)
    table.itemDelegateForColumn(0).paint(painter, option, model.index(0, 0))
    painter.end()

    assert drawn_text
    assert drawn_text[-1] == ""
    checkbox = table.indexWidget(model.index(0, 0))
    assert isinstance(checkbox, QCheckBox)
    assert checkbox.text() == "only-once.mp3"


def test_semantic_row_delegate_draws_non_filename_text_once(qtbot: object) -> None:
    """A row-color wash must not repaint native cell text underneath itself."""

    drawn_text: list[str] = []

    class RecordingStyle(QProxyStyle):
        def drawControl(  # type: ignore[no-untyped-def]
            self, element, option, painter, widget=None
        ) -> None:
            if element is QStyle.ControlElement.CE_ItemViewItem and isinstance(
                option, QStyleOptionViewItem
            ):
                drawn_text.append(option.text)
            super().drawControl(element, option, painter, widget)

    table = SelectionCheckBoxTableView()
    model = QStandardItemModel(1, 2)
    model.setItem(0, 0, QStandardItem("song.mp3"))
    status = QStandardItem("Ready")
    status.setData("success", PIPELINE_ROW_TONE_ROLE)
    status.setData(QColor(24, 169, 87, 45), Qt.ItemDataRole.BackgroundRole)
    model.setItem(0, 1, status)
    table.setModel(model)
    style = RecordingStyle()
    style.setParent(table)
    table.setStyle(style)
    qtbot.addWidget(table)

    option = QStyleOptionViewItem()
    option.initFrom(table)
    option.widget = table
    option.rect = QRect(0, 0, 220, 40)
    surface = QPixmap(220, 40)
    surface.fill(Qt.GlobalColor.transparent)
    painter = QPainter(surface)
    index = model.index(0, 1)
    table.itemDelegateForIndex(index).paint(painter, option, index)
    painter.end()

    assert drawn_text == [""]


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_inventory_row_checkboxes_toggle_rows_without_clearing_other_selections(
    qtbot: object, tmp_path: Path
) -> None:
    """Real checkbox clicks toggle only the targeted Library row."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for index in range(3):
            inventory.upsert_discovered_file(
                path=tmp_path / f"song{index}.mp3",
                size_bytes=100,
                modified_time_ns=index,
                status="ok",
            )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    table = window.library_page.inventory_table

    def click_checkbox(row: int, button: Qt.MouseButton = Qt.MouseButton.LeftButton) -> None:
        checkbox = table.indexWidget(table.model().index(row, 0))
        assert isinstance(checkbox, RowSelectionCheckBox)
        qtbot.mouseClick(checkbox, button, pos=checkbox.rect().center())

    click_checkbox(0)
    assert [index.row() for index in table.selectionModel().selectedRows()] == [0]
    click_checkbox(1)
    assert [index.row() for index in table.selectionModel().selectedRows()] == [0, 1]
    click_checkbox(0)
    assert [index.row() for index in table.selectionModel().selectedRows()] == [1]
    click_checkbox(2, Qt.MouseButton.RightButton)
    assert [index.row() for index in table.selectionModel().selectedRows()] == [1]
    click_checkbox(2, Qt.MouseButton.MiddleButton)
    assert [index.row() for index in table.selectionModel().selectedRows()] == [1]


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_row_checkbox_filename_label_selects_on_the_first_click(
    qtbot: object, tmp_path: Path
) -> None:
    """The whole visible checkbox control is one immediate selection target."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "one-click.mp3",
            size_bytes=100,
            modified_time_ns=1,
            status="ok",
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    table = window.library_page.inventory_table
    checkbox = table.indexWidget(table.model().index(0, 0))
    assert isinstance(checkbox, RowSelectionCheckBox)

    qtbot.mouseClick(
        checkbox,
        Qt.MouseButton.LeftButton,
        pos=QPoint(max(0, checkbox.rect().right() - 8), checkbox.rect().center().y()),
    )

    assert checkbox.isChecked()
    assert [index.row() for index in table.selectionModel().selectedRows()] == [0]
    qtbot.wait(30)
    assert checkbox.isChecked()
    assert [index.row() for index in table.selectionModel().selectedRows()] == [0]

    qtbot.mouseClick(
        checkbox,
        Qt.MouseButton.LeftButton,
        pos=QPoint(max(0, checkbox.rect().right() - 8), checkbox.rect().center().y()),
    )
    assert not checkbox.isChecked()
    assert table.selectionModel().selectedRows() == []


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_duplicates_checkbox_selects_on_first_click_and_stays_selected(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "duplicates.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    row = [
        QStandardItem("2"),
        QStandardItem("a.mp3\nb.mp3"),
        QStandardItem("Chromaprint 2 · abc"),
        QStandardItem("180.0 s"),
        QStandardItem("Not verified"),
    ]
    window.look_alikes_controller.duplicate_groups_model.appendRow(row)
    table = window.look_alikes_controller.duplicate_groups_table
    checkbox = table.indexWidget(table.model().index(0, 0))
    assert isinstance(checkbox, RowSelectionCheckBox)

    qtbot.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=checkbox.rect().center())
    qtbot.wait(30)

    assert checkbox.isChecked()
    assert [index.row() for index in table.selectionModel().selectedRows()] == [0]
    assert window.look_alikes_controller.verify_exact_duplicates_button.isEnabled()


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_shift_click_checkbox_selects_the_inclusive_row_range(
    qtbot: object, tmp_path: Path
) -> None:
    """Shift-click extends checkbox selection from the last selected row."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for index in range(6):
            inventory.upsert_discovered_file(
                path=tmp_path / f"range-{index}.mp3",
                size_bytes=100,
                modified_time_ns=index,
                status="ok",
            )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    table = window.library_page.inventory_table

    def click_checkbox(
        row: int,
        modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        checkbox = table.indexWidget(table.model().index(row, 0))
        assert isinstance(checkbox, RowSelectionCheckBox)
        option = QStyleOptionButton()
        option.initFrom(checkbox)
        indicator = checkbox.style().subElementRect(
            QStyle.SubElement.SE_CheckBoxIndicator, option, checkbox
        )
        qtbot.mouseClick(
            checkbox,
            Qt.MouseButton.LeftButton,
            modifier,
            indicator.center(),
        )

    click_checkbox(1)
    click_checkbox(4, Qt.KeyboardModifier.ShiftModifier)
    assert [index.row() for index in table.selectionModel().selectedRows()] == [1, 2, 3, 4]


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_inventory_hover_and_plain_row_click_do_not_select_rows(
    qtbot: object, tmp_path: Path
) -> None:
    """Only checkboxes, never hover or a plain cell click, change batch selection."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for index in range(3):
            inventory.upsert_discovered_file(
                path=tmp_path / f"toggle-{index}.mp3",
                size_bytes=100,
                modified_time_ns=index,
                status="ok",
            )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    table = window.library_page.inventory_table
    assert table.selectionMode() is QAbstractItemView.SelectionMode.NoSelection
    assert (
        window.review_page.review_table.selectionMode()
        is QAbstractItemView.SelectionMode.NoSelection
    )
    assert (
        window.library_page.scope_view.selectionMode()
        is QAbstractItemView.SelectionMode.NoSelection
    )

    first_cell = table.visualRect(table.model().index(0, 1))
    second_cell = table.visualRect(table.model().index(1, 1))
    qtbot.mouseMove(table.viewport(), pos=first_cell.center())
    assert table.selectionModel().selectedRows() == []

    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=first_cell.center())
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=second_cell.center())
    assert table.selectionModel().selectedRows() == []
    assert table.currentIndex().row() == 1

    first_checkbox = table.indexWidget(table.model().index(0, 0))
    second_checkbox = table.indexWidget(table.model().index(1, 0))
    assert isinstance(first_checkbox, QCheckBox)
    assert isinstance(second_checkbox, QCheckBox)
    first_checkbox.click()
    second_checkbox.click()
    assert [index.row() for index in table.selectionModel().selectedRows()] == [0, 1]


def test_inventory_header_checkbox_tracks_horizontal_scroll(qtbot: object, tmp_path: Path) -> None:
    """The header checkbox scrolls with logical column zero instead of floating."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    table = window.library_page.inventory_table
    header = window.library_page.inventory_header
    table.resize(320, 240)
    for column in range(table.model().columnCount()):
        table.setColumnWidth(column, 220)
    table.show()
    qtbot.wait(20)

    table.horizontalScrollBar().setValue(table.horizontalScrollBar().maximum())
    qtbot.wait(20)

    # 0.8.10: the checkbox sits in the first shown column, Title.
    expected_left = header.sectionPosition(header.checkbox_section) - header.offset() + 4
    assert header._checkbox_rect().left() == expected_left


def test_inventory_header_resets_for_empty_reload_and_rejects_empty_select_all(
    qtbot: object, tmp_path: Path
) -> None:
    """The Library header never claims an empty or reset model is fully selected."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=100,
            modified_time_ns=1,
            status="ok",
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    table = window.library_page.inventory_table
    header = window.library_page.inventory_header

    header.toggled_all.emit(True)
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert header._checked is True

    window.inventory_model.set_filter(InventoryFilter(text="no such track"))
    assert table.model().rowCount() == 0
    assert header._checked is False

    qtbot.mouseClick(
        header.viewport(),
        Qt.MouseButton.LeftButton,
        pos=header._checkbox_rect().center(),
    )
    assert header._checked is False


def test_shared_track_table_uses_native_click_shift_and_arrow_selection(qtbot: object) -> None:
    model = QStandardItemModel(0, 3)
    for row in range(6):
        model.appendRow(
            [
                QStandardItem(f"track-{row}.mp3"),
                QStandardItem("Artist"),
                QStandardItem("Album"),
            ]
        )
    table = SelectionCheckBoxTableView()
    table.setModel(model)
    table.resize(700, 300)
    table.show()
    qtbot.addWidget(table)
    qtbot.waitUntil(lambda: [index.row() for index in table.selectionModel().selectedRows()] == [0])

    assert table.selectionMode() is QAbstractItemView.SelectionMode.ExtendedSelection
    assert table.indexWidget(model.index(0, 0)) is None
    assert not table.horizontalHeader().findChildren(QCheckBox)

    table.setFocus()
    qtbot.keyClick(table, Qt.Key.Key_Down)
    assert [index.row() for index in table.selectionModel().selectedRows()] == [1]

    qtbot.mouseClick(
        table.viewport(),
        Qt.MouseButton.LeftButton,
        pos=table.visualRect(model.index(2, 2)).center(),
    )
    assert [index.row() for index in table.selectionModel().selectedRows()] == [2]

    qtbot.mouseClick(
        table.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier,
        pos=table.visualRect(model.index(5, 1)).center(),
    )
    assert [index.row() for index in table.selectionModel().selectedRows()] == [2, 3, 4, 5]

    qtbot.mouseClick(
        table.viewport(),
        Qt.MouseButton.LeftButton,
        pos=table.visualRect(model.index(4, 0)).center(),
    )
    assert [index.row() for index in table.selectionModel().selectedRows()] == [4]


def test_every_track_list_uses_the_shared_native_selection_model(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, tmp_path / "song.mp3")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    build_everything(window)  # 0.8.x: Duplicates is built when it is first opened

    for table in (
        window.library_page.inventory_table,
        window.review_page.review_table,
        window.look_alikes_controller.duplicate_groups_table,
        window.look_alikes_controller.duplicate_member_table,
    ):
        assert isinstance(table, SelectionCheckBoxTableView)
        assert table.selectionMode() is QAbstractItemView.SelectionMode.ExtendedSelection
        assert not table.property("checkboxSelectionOnly")
        assert not table.viewport().findChildren(RowSelectionCheckBox)
        header_checkbox = table.horizontalHeader().findChild(QCheckBox, "selectAllRowsCheckBox")
        assert header_checkbox is not None

    assert window.library_page.scope_view.property("checkboxSelectionOnly")
    assert (
        window.library_page.scope_header.checkbox.isVisible() or window.scope_model.rowCount() == 0
    )

    qtbot.waitUntil(
        lambda: (
            [
                index.row()
                for index in window.library_page.inventory_table.selectionModel().selectedRows()
            ]
            == [0]
        )
    )
    qtbot.waitUntil(
        lambda: (
            [
                index.row()
                for index in window.review_page.review_table.selectionModel().selectedRows()
            ]
            == [0]
        )
    )


@pytest.mark.parametrize(
    ("score", "expected"),
    [(0.80, "success"), (0.55, "attention"), (0.549, "failure"), (None, None)],
)
def test_review_confidence_tone_uses_documented_thresholds(
    score: float | None, expected: str | None
) -> None:
    assert review_confidence_tone(score) == expected


def test_review_rows_are_neutral_and_keep_the_confidence_tone_for_every_cell(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "review-colors.sqlite3"))
    expected_by_display = {"90%": "success", "70%": "attention", "30%": "failure"}
    for index, score in enumerate((0.9, 0.7, 0.3)):
        _seed_review_candidate(
            session_factory,
            tmp_path / f"confidence-{index}.mp3",
            confidence_score=score,
        )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    model = window.review_page.review_model

    assert model.rowCount() == 3
    for row in range(model.rowCount()):
        confidence = model.item(row, 4).text()
        tone = expected_by_display[confidence]
        # 0.8.36: no row colours; the State column's badge and the
        # Confidence column's bar carry the state and the score. The tone stays as data.
        backgrounds = [
            model.data(model.index(row, column), int(Qt.ItemDataRole.BackgroundRole))
            for column in range(model.columnCount())
        ]
        assert all(background is None for background in backgrounds)
        assert all(
            model.data(model.index(row, column), PIPELINE_ROW_TONE_ROLE) == tone
            for column in range(model.columnCount())
        )
        assert window.review_page.review_table.indexWidget(model.index(row, 0)) is None


def test_review_file_header_sort_keeps_filenames_and_row_bindings(
    qtbot: object, tmp_path: Path
) -> None:
    """The real Review header sort retains filenames and proposal identity."""

    session_factory = create_session_factory(create_database(tmp_path / "review-sort.sqlite3"))
    for filename in ("charlie.mp3", "alpha.mp3", "bravo.mp3"):
        _seed_review_candidate(session_factory, tmp_path / filename)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table
    header = window.review_page.review_header
    click_point = QPoint(
        header.sectionViewportPosition(0) + header.sectionSize(0) - 12,
        header.height() // 2,
    )

    qtbot.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=click_point)
    QApplication.processEvents()

    descending = header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    expected = sorted(("alpha.mp3", "bravo.mp3", "charlie.mp3"), reverse=descending)
    displayed: list[str] = []
    for row in range(table.model().rowCount()):
        filename = str(table.model().data(table.model().index(row, 0)))
        assert filename
        displayed.append(filename)
        assert Path(window.review_queue_controller.review_item_at_row(row).path).name == filename
    assert displayed == expected
    assert all(table.indexWidget(table.model().index(row, 0)) is None for row in range(3))


def test_review_header_checkbox_selects_and_clears_all_loaded_proposals(
    qtbot: object, tmp_path: Path
) -> None:
    """The Review header checkbox selects/clears every loaded proposal and reflects state."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    for index in range(2):
        _seed_review_candidate(session_factory, tmp_path / f"song{index}.mp3")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table
    header = window.review_page.review_header

    header.toggled_all.emit(True)
    assert len(table.selectionModel().selectedRows()) == 2
    window.review_queue_controller.sync_review_header_checkbox()
    assert header._checked is True

    header.toggled_all.emit(False)
    assert len(table.selectionModel().selectedRows()) == 0
    window.review_queue_controller.sync_review_header_checkbox()
    assert header._checked is False

    window.review_page.review_model.removeRows(0, window.review_page.review_model.rowCount())
    qtbot.mouseClick(
        header.viewport(),
        Qt.MouseButton.LeftButton,
        pos=header._checkbox_rect().center(),
    )
    assert header._checked is False


def test_review_queue_loads_beyond_one_five_hundred_row_page(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review remains operable when a library has more than one queue page.

    0.7.74: the whole queue is read in one query (``list_full_queue``); paging it re-ran the
    projection per page (139 s for production's 20,374 rows).
    """

    items = [
        ReviewQueueItem(
            inventory_record_id=index + 1,
            path=str(tmp_path / f"track-{index:04d}.mp3"),
            current_title=None,
            current_artist=None,
            current_album=None,
            current_album_artist=None,
            current_track_number=None,
            current_track_total=None,
            current_disc_number=None,
            current_disc_total=None,
            top_candidate_id=f"candidate-{index}",
            proposed_title=f"Track {index}",
            proposed_artist="Synthetic artist",
            proposed_album="Synthetic album",
            confidence_score=0.9,
            candidate_count=1,
            review_state="required",
            provider="Synthetic",
            reason="Synthetic scalability evidence",
        )
        for index in range(1_205)
    ]
    reads: list[str] = []

    class PagedReviewRepository(IdentificationReviewRepository):
        def list_queue(self, *, limit: int, offset: int) -> list[ReviewQueueItem]:
            raise AssertionError("Review must not page the whole queue")

        def list_full_queue(self, **_filters: object) -> list[ReviewQueueItem]:
            reads.append("full")
            return list(items)

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            del limit
            return ()

    monkeypatch.setattr(
        review_queue_controller, "IdentificationReviewRepository", PagedReviewRepository
    )
    session_factory = create_session_factory(create_database(tmp_path / "review-scale.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    assert window.review_page.review_model.rowCount() == 1_205
    assert reads == ["full"]
    window.review_page.review_table.selectionModel().selectionChanged.disconnect(
        window.review_selection_controller.on_review_selection_changed
    )
    window.review_page.review_header.toggled_all.emit(True)
    assert len(window.review_page.review_table.selectionModel().selectedRows()) == 1_205


@pytest.mark.skip(reason="Retired checkbox selection interaction")
def test_review_row_checkbox_click_toggles_the_target_without_losing_other_rows(
    qtbot: object, tmp_path: Path
) -> None:
    """Real checkbox clicks preserve unrelated Review selections."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    for index in range(2):
        _seed_review_candidate(session_factory, tmp_path / f"song{index}.mp3")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    window.activateWindow()
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table

    first_checkbox = table.indexWidget(table.model().index(0, 0))
    second_checkbox = table.indexWidget(table.model().index(1, 0))
    assert isinstance(first_checkbox, RowSelectionCheckBox)
    assert isinstance(second_checkbox, RowSelectionCheckBox)
    qtbot.mouseClick(first_checkbox, Qt.MouseButton.LeftButton, pos=first_checkbox.rect().center())
    qtbot.wait(30)
    assert first_checkbox.isChecked()
    assert [index.row() for index in table.selectionModel().selectedRows()] == [0]
    qtbot.mouseClick(
        second_checkbox,
        Qt.MouseButton.LeftButton,
        pos=second_checkbox.rect().center(),
    )

    assert [index.row() for index in table.selectionModel().selectedRows()] == [0, 1]


def test_main_window_exposes_transaction_safe_scan_shell(qtbot: object, tmp_path: Path) -> None:
    """The first screen has navigation, command buttons, scope editor, and inventory table."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    assert window.windowTitle() == "BeatNeat"
    assert window.findChild(QPushButton, "addFolderButton") is not None
    assert window.findChild(QPushButton, "removeRootButton") is not None
    assert window.findChild(QPushButton, "scanButton") is not None
    cancel = window.findChild(QPushButton, "cancelScanButton")
    assert cancel is not None
    assert not cancel.isEnabled()

    table = window.findChild(QTableView, "inventoryTable")
    assert table is not None
    assert table.isSortingEnabled()
    assert window.library_page.approve_all_proposals_button.isHidden()
    assert window.library_page.deep_research_selected_button.isHidden()
    assert window.library_page.research_selected_button.text() == "Research album"
    assert not window.library_page.full_auto_process_button.isEnabled()
    assert "disabled" in window.library_page.full_auto_process_button.toolTip().casefold()
    assert window.findChild(QLabel, "helpText") is None
    assert window.findChild(QPushButton, "processLibraryButton") is not None
    assert window.findChild(QPushButton, "documentationLinkButton") is not None
    assert window.findChild(QAction, "recheckFilenameConflictsAction") is not None


def test_design_shell_exposes_permanent_controls_and_nonoperational_p2_surfaces(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    top_bar = window.findChild(QWidget, "topBar")
    # 0.8.4 (part B): the design system's top bar (size-topbar; the name in sentence case).
    assert top_bar is not None and top_bar.height() == 56
    assert window.findChild(QLabel, "topBarWordmark").text() == "BeatNeat"
    # 0.8.61: Back and Forward are back, as tool buttons, greyed until a navigation.
    assert window.findChild(QPushButton, "workspaceBackButton") is None
    assert not window.findChild(QToolButton, "workspaceBackButton").isEnabled()
    assert not window.findChild(QToolButton, "workspaceForwardButton").isEnabled()
    assert window.findChild(QLabel, "versionChip").text().startswith("v")
    assert window.findChild(QLabel, "readOnlyChip") is None
    assert window.findChild(QComboBox, "topBarThemeSwitch").count() == 3
    # 0.8.4 (part D): Help replaced Legend in the top bar.
    assert window.findChild(QPushButton, "legendButton") is None
    assert window.findChild(QPushButton, "helpButton") is not None
    assert window.findChild(QWidget, "environmentCard") is not None

    navigation = window.findChild(QListWidget, "navigationRail")
    navigation.setCurrentRow(Workspace.RESEARCH)
    research = window.findChild(QWidget, "researchWorkspace")
    assert research is not None
    assert any(button.isEnabled() for button in research.findChildren(QPushButton))
    assert window.findChild(QWidget, "designSpecWorkspace") is None


def test_startup_recovery_uses_only_actionable_dismissible_notice(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.show_startup_recovery_notice(SessionRecoveryNotice(abandoned_sessions=1))
    assert window.findChild(QStatusBar) is None
    assert window.banners.area.banners() == ()

    window.show_startup_recovery_notice(
        SessionRecoveryNotice(abandoned_sessions=1, crash_report_available=True)
    )
    # 0.8.15: a banner (no box) with the way to the report.
    [notice] = window.banners.area.banners()
    assert "crash report" in notice.title()
    assert not window._operation_message_boxes
    [button] = notice.action_buttons()
    button.click()
    assert window.navigation.currentRow() == Workspace.SETTINGS
    notice.dismiss()
    assert window.banners.area.banners() == ()


def test_navigation_rows_match_and_library_review_panels_resize_and_collapse(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()

    navigation = window.findChild(QListWidget, "navigationRail")
    row_heights = [navigation.sizeHintForRow(row) for row in range(navigation.count())]
    assert len(set(row_heights)) == 1
    navigation.setCurrentRow(Workspace.LIBRARY)  # 0.8.4: the window opens on Home

    library_splitter = window.findChild(QSplitter, "libraryWorkspaceSplitter")
    assert library_splitter is not None
    folders = window.findChild(QWidget, "libraryScopePanel")
    assert folders is not None and folders.isVisible()
    library_splitter.setSizes((420, 700))
    qtbot.wait(20)
    assert library_splitter.sizes()[0] > 0
    assert library_splitter.handleWidth() > 0
    window.findChild(QPushButton, "toggleScanScopeButton").click()
    assert folders.isHidden()
    folder_menu = window.library_workspace.folder_button.folder_menu
    folder_menu.aboutToShow.emit()
    show_folders = folder_menu.findChild(QAction, "libraryFolderListAction")
    assert show_folders is not None and show_folders.text() == "Show the folder list"
    show_folders.trigger()
    assert folders.isVisible()

    navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.wait(20)
    review_splitter = window.findChild(QSplitter, "reviewWorkspaceSplitter")
    assert review_splitter is not None
    initial_queue_width = review_splitter.sizes()[0]
    review_splitter.setSizes((480, 720))
    qtbot.wait(20)
    assert review_splitter.sizes()[0] != initial_queue_width
    window.findChild(QPushButton, "toggleReviewQueueButton").click()
    assert window.findChild(QWidget, "reviewQueuePanel").isHidden()
    window.findChild(QPushButton, "toggleReviewQueueButton").click()
    assert not window.findChild(QWidget, "reviewQueuePanel").isHidden()
    review_queue = window.findChild(QTableView, "reviewQueueTable")
    assert review_queue.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    assert review_queue.horizontalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel


def test_mouse_and_keyboard_back_and_forward_walk_the_visited_workspaces(
    qtbot: object, tmp_path: Path
) -> None:
    """0.8.4 (part B): the mouse's back and forward buttons and Alt+Left / Alt+Right walk the
    visit history (0.8.61: as the top bar's Back and Forward do; Forward goes only where Back
    left)."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    navigation = window.findChild(QListWidget, "navigationRail")
    shortcuts = {shortcut.key().toString(): shortcut for shortcut in window.findChildren(QShortcut)}

    assert navigation.currentRow() == Workspace.HOME
    shortcuts["Alt+Left"].activated.emit()
    assert navigation.currentRow() == Workspace.HOME
    # 0.8.61: Forward without forward history stays (it no longer advances along the rail).
    shortcuts["Alt+Right"].activated.emit()
    assert navigation.currentRow() == Workspace.HOME
    navigation.setCurrentRow(Workspace.LIBRARY)
    shortcuts["Alt+Left"].activated.emit()
    assert navigation.currentRow() == Workspace.HOME
    shortcuts["Alt+Right"].activated.emit()
    assert navigation.currentRow() == Workspace.LIBRARY
    navigation.setCurrentRow(Workspace.HISTORY)

    # The mouse's back button over a page, and its forward button over a table's viewport.
    QTest.mouseClick(window.workspace_stack.currentWidget(), Qt.MouseButton.BackButton)
    assert navigation.currentRow() == Workspace.LIBRARY
    QTest.mouseClick(window.library_page.inventory_table.viewport(), Qt.MouseButton.ForwardButton)
    assert navigation.currentRow() == Workspace.HISTORY

    # Documentation (0.8.61: its rail row, below Settings) takes part in the history too.
    window.show_documentation("overview")
    assert navigation.currentRow() == Workspace.DOCUMENTATION
    assert window.current_workspace() == Workspace.DOCUMENTATION
    shortcuts["Alt+Left"].activated.emit()
    assert navigation.currentRow() == Workspace.HISTORY
    shortcuts["Alt+Right"].activated.emit()
    assert window.current_workspace() == Workspace.DOCUMENTATION


def test_scan_scope_has_accessible_multiselect_checkboxes_and_selected_operations(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    first_root = tmp_path / "First"
    second_root = tmp_path / "Second"
    first_root.mkdir()
    second_root.mkdir()
    selected_file = tmp_path / "single.mp3"
    selected_file.write_bytes(b"mp3")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.add_scope_root(first_root, recursive=True)
    window.add_scope_root(second_root, recursive=False)
    window.add_scope_files((selected_file,))

    table = window.library_page.scope_view
    assert isinstance(table, SelectionCheckBoxTableView)
    assert table.selectionMode() is QAbstractItemView.SelectionMode.NoSelection
    assert table.isSortingEnabled()
    assert table.horizontalHeader().sectionsClickable()
    assert isinstance(window.library_page.scope_header, CheckableHeaderView)
    assert table.model().rowCount() == 3

    window.library_page.scope_header.toggled_all.emit(True)
    assert len(table.selectionModel().selectedRows()) == 3
    assert window.library_page.remove_button.isEnabled()
    assert window.library_page.scan_button.text() == "Scan 3 folders now"

    table.clearSelection()
    wanted_rows = {
        row
        for row in range(table.model().rowCount())
        if Path(table.model().index(row, 0).data()) in {first_root, selected_file}
    }
    for row in wanted_rows:
        checkbox = table.indexWidget(table.model().index(row, 0))
        assert isinstance(checkbox, QCheckBox)
        checkbox.click()
    roots, files = window._operation_scope_from_selection()
    assert roots == [ScanRoot(first_root, recursive=True)]
    assert files == (selected_file,)

    window.library_page.remove_button.click()
    assert table.model().rowCount() == 1
    with session_factory() as session:
        assert [root.path for root in RootRepository(session).list_roots()] == [second_root]


def test_legend_setup_history_and_settings_follow_the_design_vocabulary(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    # 0.8.4 (part D): the Legend is Help's "What each state badge means".
    window.navigation_controller.show_legend()
    window.navigation_controller.show_legend()
    assert window.help_panel.topic_id == "state-badges"
    # 0.8.59: Help builds a page's later parts (the Legend among them) after the first frame,
    # or when it first shows; the window is not shown here.
    window.help_panel.ensure_built()
    assert len(window.help_panel.findChildren(LegendView)) == 1
    # A badge shows its glyph and its word; its accessible name is the word alone.
    legend_words = {label.accessibleName() for label in window.help_panel.findChildren(QLabel)}
    assert {
        "Read",
        "Not started",
        "Blocked",
        "No match",
        "Retryable",
        "Unresolved",
        "Ready",
        "Approved",
        "Applied",
        "Failed",
    } <= legend_words
    # The guided setup needs no command line (it replaced the checklist's commands).
    dialog = window.navigation_controller.show_setup_checklist()
    assert not dialog.findChildren(QLabel, "setupCommand")
    dialog.reject()

    history_tabs = window.findChild(QTabWidget, "historyTabs")
    # 0.8.9: the journal (Activity's All journal entries) adds the former drawer's table.
    assert [history_tabs.tabText(index) for index in range(history_tabs.count())] == [
        "Decisions",
        "Operations",
        "File transactions",
        "Filename transactions",
        "Batch transactions",
        "Artwork transactions",
        "Recovery attention",
        "Recent jobs",
    ]
    assert window.findChild(QListWidget, "namingPresetList").count() == 10
    assert window.findChild(QPushButton, "namingPart_year").text() == "Year"
    for object_name in (
        "requiredApicConfirmation",
        "requiredOccupiedDestinationRefusal",
        "requiredSourceRemovalAuthorization",
    ):
        assert window.findChild(QLabel, object_name).text().startswith("Required ·")


def test_write_confirmation_dialog_lists_every_authorization_section(qtbot: object) -> None:
    dialog = WriteConfirmationDialog(
        WriteDialogSpec(
            title="Apply reviewed changes",
            operation="Update one reviewed MP3",
            scope="C:/Music/song.mp3",
            changes=("Title: Old → New",),
            unchanged=("Audio frames",),
            sequence=("Verify source", "Create backup", "Promote staged file"),
            reversibility="Undo restores the verified backup.",
            confirm_label="Apply reviewed changes",
        )
    )
    qtbot.addWidget(dialog)

    assert dialog.findChild(QLabel, "writeChanges").text() == "• Title: Old → New"
    assert dialog.findChild(QLabel, "writeUnchanged").text() == "• Audio frames"
    assert "1. Verify source" in dialog.findChild(QLabel, "writeSequence").text()
    assert "Undo restores" in dialog.findChild(QLabel, "writeReversibility").text()
    confirm = dialog.findChild(QPushButton, "confirmWriteButton")
    assert confirm.text() == "Apply reviewed changes"
    assert confirm.property("writeAction") is True


def test_library_workspace_is_extracted_and_pipeline_action_filters_inventory(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "pending.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="pending",
        )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    workspace = window.findChild(LibraryWorkspace, "libraryPage")
    assert workspace is window.library_workspace
    # 0.8.10: the pipeline counts are one line in the header; each opens a filter.
    assert workspace.findChild(QPushButton, "libraryCountScanned").text() == "1 scanned"
    fingerprinted = workspace.findChild(QPushButton, "libraryCountFingerprinted")
    assert fingerprinted.text() == "0 fingerprinted"
    assert workspace.findChild(QPushButton, "libraryCountIdentified").text() == "0 identified"
    assert workspace.findChild(QPushButton, "libraryCountToReview").text() == "0 to review"

    fingerprinted.click()

    assert window.library_page.inventory_pipeline_filter.currentData() == "fingerprinted"


def test_visual_system_uses_real_depth_and_visible_keyboard_focus(
    qtbot: object, tmp_path: Path
) -> None:
    """Polish includes restrained elevation without suppressing keyboard focus."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    # 0.8.10: the Library's summary cards are now the header's counts (flat).
    assert window.findChildren(QLabel, "summaryCard") == []
    stylesheet = app_stylesheet()
    assert "* {\n        outline:" not in stylesheet
    assert "QPushButton:focus" in stylesheet
    assert "QTableView:focus" in stylesheet
    assert "QListWidget#navigationRail::item:focus" in stylesheet
    assert "QPushButton#rejectProposalButton:disabled" in stylesheet


def test_saving_theme_applies_it_to_running_application(qtbot: object, tmp_path: Path) -> None:
    """Appearance changes become visible immediately instead of requiring a restart."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    application = QApplication.instance()
    assert application is not None
    original_stylesheet = application.styleSheet()
    try:
        window.settings_controls.theme_setting.setCurrentText("Daylight")
        window.save_settings()
        assert application.styleSheet() == stylesheet_for_theme("light")
    finally:
        application.setStyleSheet(original_stylesheet)


def test_five_saved_font_sizes_resize_all_table_rows_immediately(
    qtbot: object, tmp_path: Path
) -> None:
    """Appearance font scaling keeps tables dense without clipping larger text."""

    session_factory = create_session_factory(create_database(tmp_path / "font-size.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    application = QApplication.instance()
    assert application is not None
    original_stylesheet = application.styleSheet()
    try:
        assert window.settings_controls.font_size_setting.count() == 5
        tables = window.findChildren(QTableView)
        assert tables
        assert all(table.verticalHeader().defaultSectionSize() == 28 for table in tables)

        window.settings_controls.font_size_setting.setCurrentIndex(
            window.settings_controls.font_size_setting.findData("large")
        )
        window.save_settings()

        assert "font-size: 12pt" in application.styleSheet()
        # Standard rows at Large text: 28 x 1.2, rounded up.
        assert all(table.verticalHeader().defaultSectionSize() == 34 for table in tables)
        assert all(table.verticalHeader().minimumSectionSize() == 34 for table in tables)
        with session_factory() as session:
            assert UserSettingsRepository(session).load().font_size == "large"

        window.settings_controls.font_size_setting.setCurrentIndex(
            window.settings_controls.font_size_setting.findData("small")
        )
        window.save_settings()
        assert all(table.verticalHeader().defaultSectionSize() == 26 for table in tables)
    finally:
        application.setStyleSheet(original_stylesheet)


def test_disabling_diagnostics_removes_active_file_handler_immediately(
    qtbot: object, tmp_path: Path
) -> None:
    log_path = tmp_path / "logs" / "beatneat.jsonl"
    log_path.parent.mkdir()
    configure_logging(log_path=log_path)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(diagnostics_enabled=True),
        diagnostics_log_path=log_path,
    )
    qtbot.addWidget(window)
    try:
        assert any(
            isinstance(handler, RotatingFileHandler)
            for handler in logging.getLogger("beatneat").handlers
        )

        window.settings_controls.diagnostics_enabled_setting.setChecked(False)
        window.save_settings()

        assert not any(
            isinstance(handler, RotatingFileHandler)
            for handler in logging.getLogger("beatneat").handlers
        )
    finally:
        configure_logging(log_path=None)


def test_add_scope_root_persists_recursion_state(qtbot: object, tmp_path: Path) -> None:
    """Adding a folder through the window stores the explicit recursion option."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.add_scope_root(tmp_path / "Music", recursive=False)

    with session_factory() as session:
        roots = RootRepository(session).list_roots()
    assert len(roots) == 1
    assert roots[0].path == tmp_path / "Music"
    assert roots[0].recursive is False
    assert window.scope_model.rowCount() == 1
    assert not (window.scope_model.item(0, 0).flags() & Qt.ItemFlag.ItemIsEditable)
    assert not (window.scope_model.item(0, 1).flags() & Qt.ItemFlag.ItemIsEditable)


def test_remove_selected_scope_root_updates_persistence(qtbot: object, tmp_path: Path) -> None:
    """Removing a folder from the scope editor also removes it from saved scan roots."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.add_scope_root(tmp_path / "Music", recursive=True)
    window.library_page.scope_view.selectRow(0)

    window.remove_selected_root()

    with session_factory() as session:
        assert RootRepository(session).list_roots() == []
    assert window.scope_model.rowCount() == 0


def test_inventory_table_model_pages_required_columns(tmp_path: Path) -> None:
    """The table model presents a bounded page instead of materializing all rows."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for index in range(5):
            inventory.upsert_discovered_file(
                path=tmp_path / f"song-{index}.mp3",
                size_bytes=10,
                modified_time_ns=index,
                status="ok",
            )
        session.commit()
    model = InventoryTableModel(session_factory, page_size=2)

    assert model.rowCount() == 2
    headers = [
        model.headerData(column, model.orientation, model.display_role)
        for column in range(model.columnCount())
    ]
    assert headers == [
        "File",
        "Path",
        "Metadata",
        "Integrity",
        "Fingerprint",
        "Provider",
        "Identification",
        "Confidence",
        "Review",
        "Candidates",
        "Album Art",
        # 0.8.10: the Library's own columns (shown first; the ones above are hidden).
        "Title",
        "Artist",
        "Album",
        "Year",
        "Length",
        "Quality",
        "State",
        "Folder",
        "Select",
        "Cover",
        "Needs",
    ]
    assert model.data(model.index(0, 10)) == "Not Checked"
    assert model.total_rows == 5
    assert model.data(model.index(0, 0), int(Qt.ItemDataRole.DisplayRole)) == "song-0.mp3"
    assert model.data(model.index(0, 1), int(Qt.ItemDataRole.DisplayRole)) == str(tmp_path)
    model.sort(0, Qt.SortOrder.DescendingOrder)
    assert model.data(model.index(0, 0), int(Qt.ItemDataRole.DisplayRole)) == "song-4.mp3"


def test_inventory_table_exposes_each_pipeline_stage_without_claiming_work_ran(
    tmp_path: Path,
) -> None:
    """The Library makes tag reading, fingerprinting, lookup, and review unambiguous."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=10,
            modified_time_ns=1,
            status="pending",
        )
        session.commit()

    model = InventoryTableModel(session_factory)
    headers = [
        model.headerData(column, model.orientation, model.display_role)
        for column in range(model.columnCount())
    ]

    assert headers == [
        "File",
        "Path",
        "Metadata",
        "Integrity",
        "Fingerprint",
        "Provider",
        "Identification",
        "Confidence",
        "Review",
        "Candidates",
        "Album Art",
        # 0.8.10: the Library's own columns (shown first; the ones above are hidden).
        "Title",
        "Artist",
        "Album",
        "Year",
        "Length",
        "Quality",
        "State",
        "Folder",
        "Select",
        "Cover",
        "Needs",
    ]
    assert model.data(model.index(0, 1), model.display_role) == str(tmp_path)
    assert model.data(model.index(0, 2), model.display_role) == "Pending"
    assert model.data(model.index(0, 3), model.display_role) == "Not checked"
    assert model.data(model.index(0, 4), model.display_role) == "Not started"
    assert model.data(model.index(0, 5), model.display_role) == "Not started"
    assert model.data(model.index(0, 6), model.display_role) == "Not started"
    assert model.data(model.index(0, 7), model.display_role) == "—"
    assert model.data(model.index(0, 8), model.display_role) == "Not ready"
    assert model.data(model.index(0, 9), model.display_role) == "0"
    assert model.data(model.index(0, 10), model.display_role) == "Not Checked"


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        (
            "Filename-only identification created after exhaustive Deep Research.",
            "Filename only",
        ),
        (
            "Duration-supported filename identification created after exhaustive Deep Research.",
            "Filename + duration",
        ),
    ],
)
def test_inventory_identification_status_exposes_filename_fallback_provenance(
    tmp_path: Path,
    note: str,
    expected: str,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "Artist - Song.mp3"
    now = datetime(2026, 8, 10, tzinfo=UTC)
    with session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=10,
            modified_time_ns=1,
            status="ok",
        )
        IdentificationReviewRepository(session).replace_candidates(
            path,
            (
                CandidateProposal(
                    provider="Filename only · Deep Research fallback",
                    provider_recording_id=None,
                    provider_release_id=None,
                    title="Song",
                    artist="Artist",
                    album=None,
                    release_group_id=None,
                    release_date=None,
                    original_release_date=None,
                    edition="Review required",
                    source_url=None,
                    confidence_score=0.42,
                    rank=1,
                    query_summary=note,
                    retrieved_at=now,
                ),
            ),
            identification_note=note,
        )
    model = InventoryTableModel(session_factory)

    assert model.data(model.index(0, 6), model.display_role) == expected
    assert model.data(model.index(0, 6), int(Qt.ItemDataRole.ToolTipRole)) == note


def test_review_and_apply_pipeline_clicks_highlight_their_destination(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "pipeline.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    # 0.8.58 (option D): Review has no pipeline band; the stage comes from Library's counts.
    window.library_page.handle_pipeline_stage(5)

    assert window.findChild(QListWidget, "navigationRail").currentRow() == Workspace.REVIEW
    assert window.review_workspace.decision_bar.property("phaseActive") is True
    assert window.review_workspace.queue_panel.property("phaseActive") is False
    assert not window.review_workspace.inspector_panel.isHidden()
    assert window.review_page.review_apply_title.text() == "Review operator"
    assert "Apply stage" in window.review_page.review_action_status.text()
    assert 'QPushButton[stageState="danger"]' in stylesheet_for_theme("midnight")

    window.review_page.open_apply_history_button.click()

    assert window.findChild(QListWidget, "navigationRail").currentRow() == Workspace.HISTORY
    assert window.history_controller.history_tabs.currentIndex() == 2

    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)

    window.library_page.handle_pipeline_stage(4)

    assert window.review_workspace.queue_panel.property("phaseActive") is True
    assert window.review_workspace.decision_bar.property("phaseActive") is False


def test_library_audio_integrity_audit_persists_selected_read_only_result(
    qtbot: object, tmp_path: Path
) -> None:
    source = tmp_path / "structurally-invalid.mp3"
    source.write_bytes(b"not-an-mp3")
    identity = source.stat()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=source,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    integrity_header_help = window.inventory_model.headerData(
        3,
        Qt.Orientation.Horizontal,
        int(Qt.ItemDataRole.ToolTipRole),
    )
    assert integrity_header_help is not None
    assert "not proven by Scan" in integrity_header_help
    assert window.inventory_model.data(window.inventory_model.index(0, 3)) == "Not checked"

    audit_button = window.findChild(QPushButton, "auditSelectedButton")
    assert audit_button.isEnabled()
    audit_button.click()
    qtbot.waitUntil(
        lambda: window.audio_tools_controller.integrity_job.thread is None, timeout=30_000
    )

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(source)
    assert record is not None
    assert record.audio_integrity_state == "fail"
    assert "Checked:" in str(
        window.inventory_model.data(
            window.inventory_model.index(0, 3), int(Qt.ItemDataRole.ToolTipRole)
        )
    )
    assert "Integrity audit complete" in window.findChild(QLabel, "audioIntegrityStatus").text()
    assert source.read_bytes() == b"not-an-mp3"


def test_library_selection_explains_persisted_integrity_attention_inline(
    qtbot: object, tmp_path: Path
) -> None:
    source = tmp_path / "attention.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        record = inventory.upsert_discovered_file(
            path=source,
            size_bytes=100,
            modified_time_ns=42,
            status="ok",
        )
        inventory.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=100,
            expected_modified_time_ns=42,
            state="attention",
            summary="Duration differs materially from fingerprint evidence.",
            findings_document=json.dumps(
                [
                    {
                        "code": "duration_mismatch",
                        "severity": "attention",
                        "summary": "Track may be truncated or extended.",
                    }
                ]
            ),
            audit_version=AUDIT_VERSION,
            checked_at=datetime(2026, 8, 9, tzinfo=UTC),
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.library_page.inventory_table.selectRow(0)

    status = window.findChild(QLabel, "audioIntegrityStatus").text()
    assert "Attention" in status
    assert "Duration differs materially" in status
    assert "Audit selected" in status


def test_scan_all_is_named_rescan_when_inventory_already_exists(
    qtbot: object, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        InventoryRepository(session).upsert_discovered_file(
            path=library / "existing.mp3",
            size_bytes=100,
            modified_time_ns=1,
            status="ok",
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    # 0.8.10: one plain name; the accessible name still says it rescans.
    assert window.library_page.scan_button.text() == "Scan now"
    assert window.library_page.scan_button.accessibleName() == "Scan all scope items"
    assert "new, changed and missing" in window.library_page.scan_button.toolTip()


def test_review_and_settings_navigation_open_functional_workspaces(
    qtbot: object, tmp_path: Path
) -> None:
    """Review and Settings navigation must switch to inspectable operational pages."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    nav = window.findChild(QListWidget, "navigationRail")
    pages = window.findChild(QStackedWidget, "workspaceStack")
    assert nav is not None
    assert pages is not None

    nav.setCurrentRow(Workspace.REVIEW)
    assert pages.currentWidget().objectName() == "reviewPage"
    assert window.findChild(QTableView, "reviewQueueTable") is not None
    # 0.8.5: the proposal names its song; the evidence sits in a drawer, closed by default.
    assert window.findChild(QLabel, "reviewProposalTitle").text() == "Select a proposal"
    assert window.findChild(QWidget, "reviewEvidenceDrawer").isHidden()
    assert "No identification proposals" in window.findChild(QLabel, "reviewEmptyState").text()

    nav.setCurrentRow(Workspace.SETTINGS)
    assert pages.currentWidget().objectName() == "settingsPage"
    assert isinstance(pages.currentWidget(), SettingsWorkspace)
    assert window.settings_workspace is pages.currentWidget()
    # The category rail follows the approved order.
    groups = window.findChild(QListWidget, "settingsGroupIndex")
    assert groups is not None
    assert [groups.item(row).text() for row in range(groups.count())] == [
        "Library and scanning",
        "Identification and research",
        "Albums and releases",
        "Tags and names",
        "Covers and art",
        "Duplicates",
        "Audio and formats",
        "Plex and media servers",
        "AI providers",
        "Automation",
        "Plugins",
        "Backups and recovery",
        "Appearance",
        "Updates and diagnostics",
    ]
    assert window.findChild(QLineEdit, "plexServerUrlEdit") is not None
    assert window.findChild(QPushButton, "testPlexConnectionButton") is not None
    assert window.findChild(QPushButton, "syncPlexButton") is not None
    assert window.findChild(QPushButton, "syncPlexFolderButton") is not None


def test_settings_search_updates_live_and_opens_the_matching_section(
    qtbot: object, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    status = window.findChild(QLabel, "settingsSearchStatus")
    assert search is not None
    assert results is not None
    assert status is not None

    search.setText("pl")

    assert results.count() > 0
    assert not results.isHidden()
    assert "match" in status.text()
    labels = [results.item(row).text() for row in range(results.count())]
    assert any(label.startswith("Plex") and "Plex integration" in label for label in labels)
    root_result = next(
        results.item(row)
        for row in range(results.count())
        if "Windows music root" in results.item(row).text()
    )

    results.itemClicked.emit(root_result)

    assert window.settings_workspace.current_group() == "plex"
    assert results.isHidden()
    assert status.text() == "Opened Plex and media servers → Windows music root"

    search.clear()
    assert results.isHidden()
    assert status.text() == ""

    search.setText("cache retention")
    search.setFocus()
    qtbot.keyClick(search, Qt.Key.Key_Return)

    assert results.isHidden()
    assert status.text().startswith("Opened ")


def test_plex_sync_requires_secure_token_and_current_verified_setup(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "Music" / "track.mp3"
    song.parent.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(
            ScanRoot(path=song.parent, recursive=True), available=True
        )
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=100,
            modified_time_ns=1,
            status="ok",
        )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            plex_enabled=True,
            plex_library_key="1",
            plex_windows_root=str(song.parent),
            plex_server_root="/music",
        ),
    )
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)

    assert not window.library_page.sync_plex_button.isEnabled()
    assert not window.library_page.sync_plex_folder_button.isEnabled()
    assert "Store a Plex token securely" in window.library_page.sync_plex_button.toolTip()
    assert not window.library_page.plex_setup_button.isHidden()

    window._user_settings = window._user_settings.model_copy(
        update={"plex_credential_ref": "keyring:beatneat/plex"}
    )
    window.library_actions_controller.update_library_actions()

    assert not window.library_page.sync_plex_button.isEnabled()
    assert "Test the saved Plex configuration" in window.library_page.sync_plex_button.toolTip()
    window.library_page.plex_setup_button.click()
    assert window.navigation.currentRow() == Workspace.SETTINGS
    assert window.settings_workspace.current_group() == "plex"

    window._plex_verified_configuration = window._plex_configuration_signature(
        window._user_settings
    )
    window.library_actions_controller.update_library_actions()

    assert window.library_page.sync_plex_button.isEnabled()
    assert window.library_page.sync_plex_folder_button.isEnabled()
    assert window.library_page.plex_setup_button.isHidden()


def test_persisted_live_plex_verification_enables_and_dispatches_both_sync_controls(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "Music" / "track.mp3"
    song.parent.mkdir()
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:beatneat/plex",
        plex_library_key="1",
        plex_windows_root=str(song.parent),
        plex_server_root="/music",
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    signature = MainWindow._plex_configuration_signature(settings)
    with session_factory.begin() as session:
        UserSettingsRepository(session).save(settings)
        PlexVerificationRepository(session).save_digest(plex_configuration_digest(signature))
        RootRepository(session).upsert_root(
            ScanRoot(path=song.parent, recursive=True), available=True
        )
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=100,
            modified_time_ns=1,
            status="ok",
        )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    dispatched: list[tuple[str, tuple[Path, ...], tuple[Path, ...], bool]] = []

    def record_dispatch(
        phase: str,
        paths: tuple[Path, ...],
        _confirmation_id: str | None = None,
        *,
        roots: tuple[Path, ...] = (),
        folder_mode: bool = False,
        **_values: object,
    ) -> None:
        dispatched.append((phase, paths, roots, folder_mode))

    monkeypatch.setattr(window.plex_sync_controller, "start_plex_sync_worker", record_dispatch)
    window.library_page.inventory_table.selectRow(0)

    assert window.library_page.sync_plex_button.isEnabled()
    assert window.library_page.sync_plex_folder_button.isEnabled()
    assert window.settings_controls.plex_connection_status.text().startswith("Previously verified")

    window.library_page.sync_plex_button.click()
    window.library_page.sync_plex_folder_button.click()

    assert dispatched == [
        ("preview", (song,), (), False),
        ("preview", (), (song.parent.absolute(),), True),
    ]


def test_saving_verified_plex_setup_persists_restart_readiness_and_edits_revoke_it(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:beatneat/plex",
        plex_library_key="1",
        plex_windows_root=str(tmp_path / "Music"),
        plex_server_root="/music",
    )
    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)
    signature = window._plex_configuration_signature(settings)
    window._plex_verified_configuration = signature

    window.settings_form.persist_and_activate_settings(
        settings,
        previous_cache_ttl=settings.cache_ttl_days,
        status="Saved just now",
    )

    with session_factory() as session:
        assert PlexVerificationRepository(session).load_digest() == plex_configuration_digest(
            signature
        )

    changed_settings = settings.model_copy(update={"plex_library_key": "2"})
    window.settings_form.persist_and_activate_settings(
        changed_settings,
        previous_cache_ttl=settings.cache_ttl_days,
        status="Saved just now",
    )

    assert window._plex_verified_configuration is None
    assert "Test the saved Plex configuration" in window.library_page.sync_plex_button.toolTip()
    with session_factory() as session:
        assert PlexVerificationRepository(session).load_digest() is None


def test_replacing_plex_token_immediately_revokes_persisted_sync_readiness(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:beatneat/plex",
        plex_library_key="1",
        plex_windows_root=str(tmp_path / "Music"),
        plex_server_root="/music",
    )
    signature = MainWindow._plex_configuration_signature(settings)
    with session_factory.begin() as session:
        UserSettingsRepository(session).save(settings)
        PlexVerificationRepository(session).save_digest(plex_configuration_digest(signature))
    monkeypatch.setattr(
        QInputDialog,
        "getText",
        lambda *_args, **_kwargs: ("replacement-token", True),
    )
    stored: list[tuple[str, str]] = []
    monkeypatch.setattr(
        maintenance_controller,
        "store_keyring_secret",
        lambda reference, secret: stored.append((reference, secret)),
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    assert window._plex_verified_configuration == signature
    window.findChild(QPushButton, "storePlexCredentialButton").click()

    assert stored == [("keyring:beatneat/plex", "replacement-token")]
    assert window._plex_verified_configuration is None
    assert not window.library_page.sync_plex_button.isEnabled()
    with session_factory() as session:
        assert PlexVerificationRepository(session).load_digest() is None


def test_plex_progress_renders_verbose_eta_and_automatic_queue_has_no_256_limit(
    qtbot: object, tmp_path: Path
) -> None:
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(
            plex_enabled=True,
            plex_sync_mode="automatic",
            plex_library_key="1",
            plex_windows_root=str(tmp_path / "Music"),
            plex_server_root="/music",
            # 0.8.20: an automatic sync without a stored token is reported, not queued.
            plex_credential_ref="keyring:beatneat/plex",
        ),
    )
    qtbot.addWidget(window)
    paths = tuple(tmp_path / "Music" / f"track-{index:03d}.mp3" for index in range(400))

    window.plex_sync_controller.queue_automatic_plex_sync(paths, scan_required=True)
    # The queue starts the sync on its own timer (0.8.20); this test reads the queue only.
    window.plex_sync_controller._automatic_timer.stop()
    window.plex_sync_controller._on_plex_sync_progress(
        125,
        1000,
        "Updating · Direct Plex metadata · 125/1,000 · ETA 2m 10s",
    )

    assert len(window.plex_sync_controller._pending_automatic_plex_paths) == 400
    assert window.plex_sync_controller._pending_automatic_plex_scan_required is True
    assert window.progress_bar.maximum() == 1000
    assert window.progress_bar.value() == 125
    assert "ETA 2m 10s" in window.status_label.text()
    assert window.status_label.toolTip() == window.status_label.text()


def test_plex_sync_confirmation_shows_exact_mp3_and_plex_values(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    preview = {
        "target_directories": ["/music/Artist"],
        "comparisons": [
            {
                "source_path": r"M:\Music\Artist\Track.mp3",
                "status": "different",
                "differences": {
                    "album": ["Original Album", "Old Plex Album"],
                    "date": ["1982", "2004-01-01"],
                },
            }
        ],
    }

    def inspect_dialog(dialog: QDialog) -> QDialog.DialogCode:
        assert dialog.findChild(QLabel, "plexComparisonSummary").text() == (
            "1 track compared · 1 track with differences · "
            "2 metadata fields differ · 0 awaiting automatic match · 1 folder scan"
        )
        table = dialog.findChild(QTableView, "plexComparisonTable")
        assert table is not None
        model = table.model()
        assert model.rowCount() == 2
        assert [model.headerData(column, Qt.Orientation.Horizontal) for column in range(4)] == [
            "File",
            "Field",
            "MP3 Track",
            "Plex Database",
        ]
        assert [model.index(0, column).data() for column in range(4)] == [
            "Track.mp3",
            "Album",
            "Original Album",
            "Old Plex Album",
        ]
        assert (
            "one full music-library scan"
            in dialog.findChild(QLabel, "plexComparisonExplanation").text()
        )
        assert dialog.findChild(QPushButton, "confirmPlexSyncButton").text() == (
            "Scan And Synchronize"
        )
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect_dialog)

    assert not window.plex_sync_controller._confirm_plex_sync_preview(preview, track_count=1)


def test_plex_sync_preview_labels_unresolved_paths_as_retryable_not_definitively_missing(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    preview = {
        "target_directories": ["/music/Artist"],
        "comparisons": [
            {
                "source_path": r"M:\Music\Artist\Track.mp3",
                "status": "not_in_plex",
                "differences": {},
                "match_diagnostic": (
                    "No unique Plex path match yet; Synchronize will refresh and retry."
                ),
            }
        ],
    }

    def inspect_dialog(dialog: QDialog) -> QDialog.DialogCode:
        summary = dialog.findChild(QLabel, "plexComparisonSummary").text()
        assert "1 awaiting automatic match" in summary
        assert "not found in Plex" not in summary
        model = dialog.findChild(QTableView, "plexComparisonTable").model()
        assert model.index(0, 1).data() == "Track Match"
        assert model.index(0, 3).data() == "Pending automatic scan and match"
        explanation = dialog.findChild(QLabel, "plexComparisonExplanation").text()
        assert "No manual rescan or retry is required" in explanation
        assert dialog.findChild(QPushButton, "confirmPlexSyncButton").text() == (
            "Scan And Synchronize"
        )
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect_dialog)

    assert not window.plex_sync_controller._confirm_plex_sync_preview(preview, track_count=1)


def test_plex_sync_confirmation_promises_direct_fast_path_for_matched_track(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    preview = {
        "target_directories": [],
        "refresh_metadata": True,
        "comparisons": [
            {
                "source_path": r"M:\Music\Artist\Track.mp3",
                "status": "different",
                "differences": {"artist": ["Correct Artist", "Wrong Plex Artist"]},
            }
        ],
    }

    def inspect_dialog(dialog: QDialog) -> QDialog.DialogCode:
        explanation = dialog.findChild(QLabel, "plexComparisonExplanation").text()
        assert "physical path already matched" in explanation
        assert "without a library scan" in explanation
        assert dialog.findChild(QPushButton, "confirmPlexSyncButton").text() == "Synchronize"
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect_dialog)

    assert not window.plex_sync_controller._confirm_plex_sync_preview(preview, track_count=1)


def test_active_plex_sync_exposes_cooperative_cancel_control(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "Music" / "track.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    monkeypatch.setattr(QThread, "start", lambda _thread: None)

    window.plex_sync_controller.start_plex_sync_worker("preview", (song,))

    assert window._plex_sync_cancellation is not None
    assert window.cancel_button.isEnabled()
    assert window.cancel_button.text() == "Cancel Plex Sync"

    window.cancel_scan()

    assert window._plex_sync_cancellation.is_cancelled()
    assert not window.cancel_button.isEnabled()
    assert "Cancelling Plex Sync" in window.status_label.text()


def test_plex_sync_attention_notice_names_the_track_and_recovery_step(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    notices: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(
        window,
        "show_startup_notice",
        lambda title, detail, *, warning=False: notices.append((title, detail, warning)),
    )
    monkeypatch.setattr(window.history_controller, "reload_all_history", lambda: None)
    window.plex_sync_controller._plex_sync_phase = "execute"
    window.plex_sync_controller._plex_sync_result = {
        "targeted_scan_count": 1,
        "library_scan_fallback_count": 1,
        "item_refresh_count": 0,
        "metadata_update_count": 0,
        "attention_count": 1,
        "failed_count": 0,
        "failed_items": [],
        "attention_items": [
            {
                "path": r"M:\Music\Artist\Track.mp3",
                "status": "not_in_plex",
                "message": (
                    "No unique Plex item matched Track.mp3. Verify the selected Plex music "
                    "library and Windows/server root mapping, then retry."
                ),
            }
        ],
    }

    window.plex_sync_controller._on_plex_sync_thread_finished()

    assert notices == [
        (
            "Plex synchronization needs attention",
            "0 direct update(s) completed. After bounded verification, 1 track(s) remain "
            "unmatched or different and 0 request(s) failed. Activity keeps the "
            "operation, and the recovery steps for the first affected tracks are shown below.\n\n"
            "• No unique Plex item matched Track.mp3. Verify the selected Plex music library and "
            "Windows/server root mapping, then retry.",
            True,
        )
    ]


def test_shell_uses_global_job_drawer_and_three_keyboard_workspaces(
    qtbot: object, tmp_path: Path
) -> None:
    """Scan work stays globally visible without occupying a weak standalone page."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        ScanJobRepository(session).create_queued(
            OperationScope(roots=(ScanRoot(tmp_path / "Music"),))
        )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    navigation = window.findChild(QListWidget, "navigationRail")
    pages = window.findChild(QStackedWidget, "workspaceStack")
    # 0.8.4 (part B): Home first. 0.8.9: Tools and Activity in History's place. 0.8.61:
    # Documentation is back, directly below Settings.
    assert [navigation.item(row).text() for row in range(navigation.count())] == [
        "Home",
        "Library",
        "Review",
        "Duplicates",
        "Tools",
        "Activity",
        "Research",
        "Analytics",
        "Settings",
        "Documentation",
    ]
    assert navigation.item(Workspace.RESEARCH).isHidden()
    collapse = window.findChild(QPushButton, "navigationCollapseButton")
    collapse.click()
    assert navigation.parentWidget().width() == 76
    # 0.8.36 (V-14): collapsed, icons only; each full name is the row's tool tip.
    assert [navigation.item(row).text() for row in range(navigation.count())] == [""] * 10
    assert navigation.item(Workspace.DUPLICATES).toolTip().startswith("Duplicates")
    assert navigation.item(Workspace.ANALYTICS).toolTip().startswith("Analytics")
    collapse.click()
    assert navigation.item(Workspace.LIBRARY).text() == "Library"
    assert window.findChild(QWidget, "scanQueuePage") is None

    # 0.8.9: the strip opens Activity; the former drawer's table is the journal's Recent jobs.
    job_strip = window.findChild(QWidget, "jobStatusStrip")
    job_table = window.findChild(QTableView, "jobDrawerTable")
    assert job_strip is not None
    assert window.findChild(QWidget, "jobDrawer") is None
    assert job_table.model().rowCount() == 1
    window.findChild(QPushButton, "activityStripButton").click()
    assert pages.currentWidget().objectName() == "activityPage"
    window.activity_controller.open_journal("jobs")
    assert job_table.isVisibleTo(window)

    # 0.8.4 (part B): Ctrl+1 onwards follow the rail order (0.8.6: Analytics before Settings;
    # 0.8.9: Tools and Activity in History's place; 0.8.61: Documentation last, on Ctrl+9).
    shortcuts = {shortcut.key().toString(): shortcut for shortcut in window.findChildren(QShortcut)}
    assert set(shortcuts) >= {f"Ctrl+{number}" for number in range(1, 10)}
    assert "Ctrl+0" not in shortcuts
    shortcuts["Ctrl+2"].activated.emit()
    assert pages.currentWidget().objectName() == "libraryPage"
    shortcuts["Ctrl+3"].activated.emit()
    assert pages.currentWidget().objectName() == "reviewPage"
    shortcuts["Ctrl+4"].activated.emit()
    assert pages.currentWidget().objectName() == "duplicatesPage"
    shortcuts["Ctrl+5"].activated.emit()
    assert pages.currentWidget().objectName() == "toolsPage"
    shortcuts["Ctrl+6"].activated.emit()
    assert pages.currentWidget().objectName() == "activityPage"
    shortcuts["Ctrl+7"].activated.emit()
    assert pages.currentWidget().objectName() == "analyticsWorkspace"
    shortcuts["Ctrl+8"].activated.emit()
    assert pages.currentWidget().objectName() == "settingsPage"
    shortcuts["Ctrl+9"].activated.emit()
    assert pages.currentWidget().objectName() == "documentationPage"
    shortcuts["Ctrl+1"].activated.emit()
    assert pages.currentWidget().objectName() == "homeWorkspace"


def test_duplicates_workspace_lists_bounded_groups_with_expandable_safe_file_actions(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 7, 26, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for index, name in enumerate(("copy-a.mp3", "copy-b.mp3")):
            record = inventory.upsert_discovered_file(
                path=tmp_path / name,
                size_bytes=100 + index,
                modified_time_ns=10 + index,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-fingerprint",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    table = window.findChild(QTableView, "duplicateGroupsTable")

    assert table.model().rowCount() == 1
    assert table.model().data(table.model().index(0, 0)) == 2
    # 0.8.64: no cap: the groups take the height under the actions, the member table beside them.
    assert table.maximumHeight() > 10_000
    assert window.look_alikes_controller.exact_duplicate_table.isHidden()
    assert "1 candidate group" in window.findChild(QLabel, "duplicateStatusLabel").text()
    # 0.8.58: the note follows Where removed local files go (the recovery folder by default).
    safety = window.findChild(QLabel, "duplicateSafetyLabel").text()
    assert "BeatNeat recovery folder" in safety and "Recycle Bin" not in safety
    assert table.selectionMode() is QAbstractItemView.SelectionMode.ExtendedSelection
    qtbot.waitUntil(lambda: len(table.selectionModel().selectedRows()) == 1)
    assert not window.findChild(QTableView, "duplicateMemberTable").isHidden()
    assert window.findChild(QPushButton, "autoDeduplicateAllButton").isEnabled()
    assert window.findChild(QPushButton, "autoDeduplicateButton").isEnabled()
    members = window.findChild(QTableView, "duplicateMemberTable")
    evidence = window.findChild(QSplitter, "lookAlikesEvidenceSplitter")
    assert evidence is not None and evidence.widget(0) is table
    assert evidence.widget(1).isAncestorOf(members)
    assert members.model().rowCount() == 2
    assert not members.isHidden()
    assert "Showing 2 files" in window.findChild(QLabel, "duplicateMemberHelp").text()
    assert members.model().headerData(1, Qt.Orientation.Horizontal) == "Path"
    assert members.model().headerData(2, Qt.Orientation.Horizontal) == "Identified title"
    assert members.model().headerData(3, Qt.Orientation.Horizontal) == "Identified artist"
    assert members.model().headerData(4, Qt.Orientation.Horizontal) == "Identified album"
    assert members.model().headerData(12, Qt.Orientation.Horizontal) == "Keep guidance"
    assert members.model().headerData(13, Qt.Orientation.Horizontal) == "Why"
    assert (
        "never authorize removal" in window.findChild(QLabel, "duplicateKeepExplanation").toolTip()
    )
    members.selectRow(0)
    explanation = window.findChild(QLabel, "duplicateKeepExplanation").text()
    assert "Advisory only" in explanation
    assert members.model().item(0, 1).text() in explanation
    assert window.findChild(QPushButton, "playDuplicateMemberButton") is not None
    assert window.findChild(QPushButton, "recycleDuplicateMemberButton") is not None


def test_lookalikes_have_one_selected_group_removal_action(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 7, 26, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for group_index in range(2):
            for copy_index in range(2):
                source = tmp_path / f"group-{group_index}-copy-{copy_index}.mp3"
                source.write_bytes(b"audio")
                identity = source.stat()
                record = inventory.upsert_discovered_file(
                    path=source,
                    size_bytes=identity.st_size,
                    modified_time_ns=identity.st_mtime_ns,
                    status="ok",
                )
                work.attach_fingerprint(
                    inventory_record_id=record.id,
                    fingerprint_payload=f"shared-fingerprint-{group_index}",
                    duration_seconds=180.0 + group_index,
                    generated_at=now,
                    algorithm_version="2",
                )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    assert window.findChild(QPushButton, "recycleLowerScoredGroupsButton") is None
    action = window.findChild(QPushButton, "autoDeduplicateButton")
    window.look_alikes_controller.duplicate_groups_table.clearSelection()
    assert action is not None and not action.isEnabled()
    window.look_alikes_controller.duplicate_groups_table.selectRow(0)
    assert action.isEnabled()
    second = window.look_alikes_controller.duplicate_groups_model.index(1, 0)
    window.look_alikes_controller.duplicate_groups_table.selectionModel().select(
        second,
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )

    assert action.isEnabled()
    assert window.look_alikes_controller.duplicate_member_table.isHidden()
    assert "2 groups selected" in window.look_alikes_controller.duplicate_member_help.text()


def test_duplicates_workspace_verifies_selected_group_bytes_without_mutation(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 7, 26, tzinfo=UTC)
    sources = (tmp_path / "copy-a.mp3", tmp_path / "copy-b.mp3")
    original = b"identical source bytes"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for source in sources:
            source.write_bytes(original)
            identity = source.stat()
            record = inventory.upsert_discovered_file(
                path=source,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-fingerprint",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    table = window.findChild(QTableView, "duplicateGroupsTable")
    table.selectRow(0)
    verify = window.findChild(QPushButton, "verifyExactDuplicatesButton")

    assert verify.isEnabled()
    verify.click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: "exact-byte" in window.findChild(QLabel, "exactDuplicateStatus").text().lower(),
        timeout=30_000,
    )

    assert "1 exact-byte group" in window.findChild(QLabel, "exactDuplicateStatus").text()
    assert all(source.read_bytes() == original for source in sources)
    assert (
        window.findChild(QTableView, "duplicateMemberTable")
        .model()
        .data(window.findChild(QTableView, "duplicateMemberTable").model().index(0, 14))
        .startswith("Exact byte match")
    )


@pytest.mark.parametrize("job", ["scan", "duplicate_removal"])
def test_selected_duplicate_removal_names_the_job_waiting_ahead(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job: str
) -> None:
    from beatneat.ui.home_workspace import RunningJob

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for name in ("first.mp3", "second.mp3"):
            path = tmp_path / name
            path.write_bytes(b"synthetic audio")
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=path.stat().st_size,
                modified_time_ns=path.stat().st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-test-fingerprint",
                duration_seconds=180.0,
                generated_at=datetime(2026, 7, 26, tzinfo=UTC),
                algorithm_version="2",
            )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.DUPLICATES)
    window.duplicates_workspace.show_look_alikes(True)
    controller = window.look_alikes_controller
    window.findChild(QTableView, "duplicateGroupsTable").selectRow(0)
    button = controller.auto_deduplicate_button
    assert button.isEnabled()

    held = True
    label = "Scanning folders" if job == "scan" else "Removing duplicate copies"
    if job == "duplicate_removal":
        monkeypatch.setattr(window.duplicates_controller, "write_running", lambda: held)
    monkeypatch.setattr(window, "_has_active_job", lambda **_options: held)
    monkeypatch.setattr(
        window.shell,
        "running_jobs",
        lambda: (RunningJob(label, key="scan" if job == "scan" else ""),) if held else (),
    )
    previews = []
    monkeypatch.setattr(
        controller, "_preview_auto_deduplicate", lambda groups, **_options: previews.append(groups)
    )
    timer = window.job_surface_controller.strip_jobs.timer
    timer.timeout.emit()
    assert not button.isEnabled()
    reason = window.findChild(QLabel, "selectedDuplicateRemovalBlocked")
    assert reason is not None and reason.text() == f"Available when {label} finishes."
    controller._auto_deduplicate_selected_groups()
    assert label in window.status_label.text()
    assert not previews

    held = False
    timer.timeout.emit()
    assert reason.isHidden() and button.isEnabled()
    button.click()
    assert len(previews) == 1


def test_auto_deduplicate_keeps_highest_score_and_records_recoverable_move(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 7, 26, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for index, name in enumerate(("lower.mp3", "higher.mp3")):
            source = tmp_path / name
            source.write_bytes(b"x" * (100 + index))
            identity = source.stat()
            record = inventory.upsert_discovered_file(
                path=source,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-fingerprint",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()

    removed: list[Path] = []

    def recycle(_service: object, *, fingerprint_digest: str, path: Path, **_kw: object) -> object:
        assert len(fingerprint_digest) == 64
        journal = _kw["journal"]
        assert isinstance(journal, look_alikes_controller.RemovalJournal)
        journal.start()
        removed.append(path)
        return look_alikes_controller.DuplicateRecycleReceipt(
            path=path,
            size_bytes=path.stat().st_size,
            remaining_group_members=1,
            destination="windows_recycle_bin",
        )

    monkeypatch.setattr(look_alikes_controller.DuplicateRecycleService, "recycle", recycle)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)
    window = MainWindow(
        session_factory, user_settings=UserSettings(local_removal_destination="windows_recycle_bin")
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    table = window.findChild(QTableView, "duplicateGroupsTable")
    table.selectRow(0)
    group = window.look_alikes_controller._duplicate_groups[0]
    highest = max(assessment.score for assessment in group.keep_assessments)
    expected_keeper_ids = {
        assessment.inventory_record_id
        for assessment in group.keep_assessments
        if assessment.score == highest
    }

    window.findChild(QPushButton, "autoDeduplicateButton").click()
    look_alikes = window.duplicates_workspace.look_alikes
    assert look_alikes.steps.names[look_alikes.steps.current] == "Preview"
    assert look_alikes.apply_button.parentWidget() is look_alikes.preview_footer
    assert look_alikes.apply_button.isEnabled()
    assert "KEEP" in look_alikes.preview_text.toPlainText()
    assert "MOVE" in look_alikes.preview_text.toPlainText()
    assert window._auto_deduplicate_thread is None
    assert not removed
    look_alikes.audit_button.click()
    assert look_alikes.preview_panel.isHidden()
    assert not look_alikes.apply_button.isEnabled()
    look_alikes.apply_button.click()
    assert not removed
    table.selectRow(0)
    window.findChild(QPushButton, "autoDeduplicateButton").click()
    window._user_settings = window._user_settings.model_copy(
        update={"backup_directory": str(tmp_path / "recovery")}
    )
    look_alikes.apply_button.click()
    assert (
        "Preview the removal again" in window.look_alikes_controller.duplicate_status_label.text()
    )
    assert look_alikes.preview_panel.isHidden()
    assert not removed
    window.findChild(QPushButton, "autoDeduplicateButton").click()
    look_alikes.apply_button.click()
    qtbot.waitUntil(lambda: window._auto_deduplicate_thread is None, timeout=30_000)

    assert len(removed) == 1
    removed_id = next(
        member.inventory_record_id for member in group.members if member.path == removed[0]
    )
    assert removed_id not in expected_keeper_ids
    completion = DuplicateRecoveryEventStore(session_factory).list_recent(limit=2)[0]
    assert completion.event_type == "COMPLETED"
    details = completion.payload["details"]
    assert isinstance(details, dict)
    assert details["path"] == str(removed[0])
    assert details["destination"] == "windows_recycle_bin"
    assert len(details["batch_operation_id"]) == 32


@pytest.mark.parametrize(
    ("payloads", "identical"),
    [((b"first", b"second"), False), ((b"same", b"same"), True)],
)
def test_duplicate_byte_verification_shows_only_exact_matches_in_the_results_table(
    qtbot: object, tmp_path: Path, payloads: tuple[bytes, bytes], identical: bool
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 7, 26, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for index, payload in enumerate(payloads):
            source = tmp_path / f"copy-{index}.mp3"
            source.write_bytes(payload)
            identity = source.stat()
            record = inventory.upsert_discovered_file(
                path=source,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-fingerprint",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    window.look_alikes_controller.duplicate_groups_table.selectRow(0)
    window.look_alikes_controller.verify_exact_duplicates_button.click()
    qtbot.waitUntil(lambda: window._exact_duplicate_thread is None, timeout=30_000)

    summary = window.look_alikes_controller.exact_duplicate_status.text()
    assert window.look_alikes_controller.exact_duplicate_table.isHidden() is not identical
    if identical:
        assert "1 exact-byte group" in summary
        assert window.look_alikes_controller.exact_duplicate_model.rowCount() == 1
        return
    assert "No byte-identical files found" in summary
    assert "acoustic duplicate candidate" in summary
    assert all(
        "not byte-identical"
        in window.look_alikes_controller.duplicate_member_model.item(row, 14).text()
        for row in range(window.look_alikes_controller.duplicate_member_model.rowCount())
    )


def test_duplicate_member_playback_opens_only_the_explicit_selected_file(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 7, 26, tzinfo=UTC)
    paths = (tmp_path / "copy-a.mp3", tmp_path / "copy-b.mp3")
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for path in paths:
            path.write_bytes(b"audio")
            identity = path.stat()
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-fingerprint",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()
    opened: list[str] = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    played: list[tuple[Path, str]] = []

    class Engine:
        state = "idle"

        def status(self) -> dict[str, object]:
            return {"state": self.state, "path": str(paths[1]), "position_seconds": 1.0}

        def close(self) -> None:
            return None

    class Operations:
        engine_object = Engine()

        def engine(self) -> Engine:
            return self.engine_object

        def play(self, *, path: str, player: str) -> dict[str, object]:
            played.append((Path(path), player))
            self.engine_object.state = "playing"
            return {}

    operations = Operations()
    monkeypatch.setattr(MainWindow, "_playback_operations", lambda self: operations)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    window.look_alikes_controller.duplicate_groups_table.selectRow(0)
    window.look_alikes_controller.duplicate_member_table.selectRow(1)

    # 0.7.47: Play uses the built-in player (one copy at a time); double-click still opens the
    # registered player.
    window.look_alikes_controller.play_duplicate_member_button.click()
    qtbot.waitUntil(lambda: played == [(paths[1], "builtin")], timeout=30_000)
    qtbot.waitUntil(
        lambda: window.look_alikes_controller.exact_duplicate_status.text().startswith(
            "Playing copy-b.mp3"
        ),
        timeout=30_000,
    )
    assert opened == []
    assert window.look_alikes_controller.stop_duplicate_playback_button.isEnabled()

    file_index = window.look_alikes_controller.duplicate_member_model.index(1, 0)
    qtbot.mouseDClick(
        window.look_alikes_controller.duplicate_member_table.viewport(),
        Qt.MouseButton.LeftButton,
        pos=window.look_alikes_controller.duplicate_member_table.visualRect(file_index).center(),
    )

    assert len(opened) == 1 and Path(opened[0]) == paths[1]


def test_duplicate_recycle_runs_in_background_and_removes_collapsed_group(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 8, 4, tzinfo=UTC)
    paths = (tmp_path / "copy-a.mp3", tmp_path / "copy-b.mp3")
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for path in paths:
            path.write_bytes(b"identical audio")
            identity = path.stat()
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-fingerprint",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: int(QMessageBox.StandardButton.Yes),
    )
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, title, message: notices.append((title, message)),
    )
    recycle_started = Event()
    release_recycle = Event()

    def delayed_recycle(value: str) -> None:
        recycle_started.set()
        # Released by the test only after the click returned: a click that ran the recycle on
        # the GUI thread would wait here in vain and the recycle would fail.
        assert release_recycle.wait(10)
        Path(value).unlink()

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", delayed_recycle)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window._user_settings = window._user_settings.model_copy(
        update={"local_removal_destination": "windows_recycle_bin"}
    )
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    window.look_alikes_controller.duplicate_groups_table.selectRow(0)
    window.look_alikes_controller.duplicate_member_table.selectRow(0)
    selected_path = window.look_alikes_controller._selected_duplicate_member_path()
    assert selected_path is not None

    window.look_alikes_controller.recycle_duplicate_member_button.click()
    window.duplicates_workspace.look_alikes.apply_button.click()
    # The click returned while the recycle is still held by the worker: the UI shows the
    # in-progress state and the file is still there (0.7.62: deterministic, where a wall-clock
    # bound of 0.2 s failed under coverage tracing on a loaded machine).
    assert (
        window.look_alikes_controller.recycle_duplicate_member_button.text()
        == "Moving to recoverable storage…"
    )
    assert (
        window.look_alikes_controller.duplicate_status_label.text()
        == window.look_alikes_controller.exact_duplicate_status.text()
    )
    qtbot.waitUntil(recycle_started.is_set, timeout=30_000)
    assert getattr(window, "_duplicate_recycle_thread", None) is not None
    assert selected_path.exists()
    release_recycle.set()
    qtbot.waitUntil(
        lambda: getattr(window, "_duplicate_recycle_thread", None) is None,
        timeout=30_000,
    )

    assert recycle_started.is_set()
    assert not selected_path.exists()
    assert window.look_alikes_controller.duplicate_groups_model.rowCount() == 0
    assert window.look_alikes_controller.duplicate_member_model.rowCount() == 0
    assert "group removed" in window.look_alikes_controller.exact_duplicate_status.text().casefold()
    # 0.8.4 (part B): a completion message reports it instead of a dialog.
    assert not [title for title, _message in notices if title == "Duplicate operation completed"]
    assert window.toast_host.toasts[-1].message.title == "Removed 1 duplicate copy."
    assert "Windows Recycle Bin" in window.toast_host.toasts[-1].message.detail
    assert DuplicateRecoveryEventStore(session_factory).list_recent()[0].event_type == "COMPLETED"
    assert any(
        window.job_surface_controller.job_model.item(row, 0)
        .text()
        .startswith("Duplicate recovery ·")
        and window.job_surface_controller.job_model.item(row, 1).text() == "Completed"
        for row in range(window.job_surface_controller.job_model.rowCount())
    )


def test_network_duplicate_recovery_is_visible_and_session_undoable(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 8, 4, tzinfo=UTC)
    paths = (tmp_path / "network-a.mp3", tmp_path / "network-b.mp3")
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for path in paths:
            path.write_bytes(b"identical network audio")
            identity = path.stat()
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-network-fingerprint",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, title, message: notices.append((title, message)),
    )
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            backup_directory=str(tmp_path / "backups"),
            local_removal_destination="windows_recycle_bin",
        ),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    window.look_alikes_controller.duplicate_groups_table.selectRow(0)
    window.look_alikes_controller.duplicate_member_table.selectRow(0)
    selected_path = window.look_alikes_controller._selected_duplicate_member_path()
    assert selected_path is not None

    window.look_alikes_controller.recycle_duplicate_member_button.click()
    window.duplicates_workspace.look_alikes.apply_button.click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._duplicate_recycle_thread is None,
        timeout=30_000,
    )

    assert not selected_path.exists()
    assert window.look_alikes_controller.duplicate_groups_model.rowCount() == 0
    assert "the recovery folder" in window.look_alikes_controller.duplicate_status_label.text()
    assert window.look_alikes_controller.undo_duplicate_recovery_button.isEnabled()

    window.look_alikes_controller.undo_duplicate_recovery_button.click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._duplicate_recycle_thread is None,
        timeout=30_000,
    )

    assert selected_path.read_bytes() == b"identical network audio"
    assert window.look_alikes_controller.duplicate_groups_model.rowCount() == 1
    assert "Restored" in window.look_alikes_controller.duplicate_status_label.text()
    assert not window.look_alikes_controller.undo_duplicate_recovery_button.isEnabled()
    assert [
        event.event_type for event in DuplicateRecoveryEventStore(session_factory).list_recent()
    ][:2] == ["COMPLETED", "STARTED"]
    # 0.8.4 (part B): completion messages report both instead of dialogs; the removal's
    # offered Undo, the restore's none.
    assert notices == []
    assert [toast.message.title for toast in window.toast_host.toasts] == [
        "Removed 1 duplicate copy.",
        "Restored 1 duplicate copy.",
    ]
    assert window.toast_host.toasts[0].undo_button is not None
    assert window.toast_host.toasts[1].undo_button is None


def test_duplicate_removal_cancellation_pops_up_and_appears_in_recent_activity(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 8, 4, tzinfo=UTC)
    paths = (tmp_path / "copy-a.mp3", tmp_path / "copy-b.mp3")
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for path in paths:
            path.write_bytes(b"identical")
            identity = path.stat()
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="cancelled-shared-fingerprint",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.No,
    )
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, title, message: notices.append((title, message)),
    )
    window = MainWindow(
        session_factory, user_settings=UserSettings(local_removal_destination="windows_recycle_bin")
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    window.look_alikes_controller.duplicate_groups_table.selectRow(0)
    window.look_alikes_controller.duplicate_member_table.selectRow(0)

    window.look_alikes_controller.recycle_duplicate_member_button.click()
    window.duplicates_workspace.look_alikes.apply_button.click()

    assert all(path.exists() for path in paths)
    assert notices == [
        ("Recoverable removal cancelled", "Recoverable removal cancelled · file unchanged")
    ]
    event = DuplicateRecoveryEventStore(session_factory).list_recent()[0]
    assert event.event_type == "CANCELLED"
    assert window.job_surface_controller.job_model.item(0, 1).text() == "Cancelled"


def test_exact_duplicate_result_is_discarded_after_group_selection_changes(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 7, 26, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for group_name in ("first", "second"):
            for member in range(2):
                source = tmp_path / f"{group_name}-{member}.mp3"
                source.write_bytes(group_name.encode())
                identity = source.stat()
                record = inventory.upsert_discovered_file(
                    path=source,
                    size_bytes=identity.st_size,
                    modified_time_ns=identity.st_mtime_ns,
                    status="ok",
                )
                work.attach_fingerprint(
                    inventory_record_id=record.id,
                    fingerprint_payload=f"{group_name}-fingerprint",
                    duration_seconds=180.0,
                    generated_at=now,
                    algorithm_version="2",
                )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.DUPLICATES)
    # 0.8.10: the look-alikes are read when their view opens.
    window.duplicates_workspace.show_look_alikes(True)
    table = window.findChild(QTableView, "duplicateGroupsTable")
    table.selectRow(0)
    first_digest = table.model().index(0, 0).data(Qt.ItemDataRole.UserRole)
    assert isinstance(first_digest, str)
    window.look_alikes_controller._exact_duplicate_request_digest = first_digest
    table.selectRow(1)

    window.look_alikes_controller._on_exact_duplicate_finished(
        ExactDuplicateAnalysis(
            fingerprint_digest=first_digest,
            total_candidates=2,
            hashed_members=2,
            exact_groups=(),
            stale_paths=(),
            unavailable_paths=(),
            cancelled=False,
        )
    )

    assert window.findChild(QTableView, "exactDuplicateGroupsTable").model().rowCount() == 0
    assert "selection changed" in window.findChild(QLabel, "exactDuplicateStatus").text().lower()


def test_review_bulk_approval_uses_explicit_multi_selection_and_changes_no_files(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = (tmp_path / "one.mp3", tmp_path / "two.mp3")
    for song in songs:
        _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    table = window.findChild(QTableView, "reviewQueueTable")
    selection = table.selectionModel()
    selection.select(
        table.model().index(0, 0),
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )
    selection.select(
        table.model().index(1, 0),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )

    assert len(selection.selectedRows()) == 2
    approve = window.findChild(QPushButton, "approveProposalButton")
    assert approve.text() == "Approve"
    assert window.review_page.approve_and_apply_button.text() == "Approve && Apply"
    keep_unresolved = window.findChild(QAction, "keepSelectedUnresolvedAction")
    assert keep_unresolved is not None
    assert keep_unresolved.text() == "Set aside selected proposals (2)"
    approve.click()

    assert table.model().rowCount() == 2
    assert window.findChild(QLabel, "reviewActionStatus").text() == (
        "Approved 2 proposals · current tags unchanged"
    )
    assert all(not song.exists() for song in songs)


def test_review_approval_refreshes_existing_file_cell_without_blanking_it(
    qtbot: object, tmp_path: Path
) -> None:
    """A state-only Review refresh keeps the visible filename cell stable in place (0.8.33:
    the queue model's row keeps its place and its file name)."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "stable-name.mp3"
    _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    table = window.findChild(QTableView, "reviewQueueTable")
    model = table.model()
    assert isinstance(model, ReviewQueueModel)
    original_file_item = model.item(0, 0)
    assert original_file_item is not None and original_file_item.text() == song.name

    table.selectRow(0)
    window.findChild(QPushButton, "approveProposalButton").click()

    assert model.rowCount() == 1
    assert model.item(0, 0) is not None and model.item(0, 0).text() == song.name
    assert window.review_queue_controller.review_item_at_row(0).path == str(song)


def test_review_operator_bar_consolidates_decision_batch_and_recovery_actions(
    qtbot: object, tmp_path: Path
) -> None:
    """The decision row groups Approve, Keep as is, Skip and More (0.8.58: at the foot of the
    right column, with the guidance above it)."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    assert window.review_page.review_apply_title.text() == "Review operator"
    assert window.review_page.review_apply_title.isHidden()
    guidance = window.findChild(QLabel, "reviewOperatorGuidance")
    assert "approve" in guidance.text().lower()
    assert "written" in guidance.text().lower()
    # 0.8.21: a push button with a menu (the size of the buttons beside it).
    group_tools = window.findChild(QPushButton, "reviewGroupToolsButton")
    assert group_tools is not None and group_tools.menu() is not None
    assert group_tools.property("menuButton") is True
    assert group_tools.text() == "More"
    assert "More actions" in group_tools.accessibleName()
    assert window.findChild(QToolButton, "reviewMoreActionsButton") is None
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.show()
    qtbot.wait(0)  # type: ignore[attr-defined]
    # 0.8.36 (2A): More has no icon (none fits); unstyled here, Approve's 18 px icon makes it
    # up to 4 px taller. The window's style sheet gives every push button one height.
    assert abs(group_tools.height() - window.review_page.approve_button.height()) <= 4
    action_labels = {action.text() for action in group_tools.menu().actions()}
    assert {
        "Apply the selected changes…",
        "Rename only…",
        "Remove files…",
        "Undo the last tag or path change",
        "Undo the last bulk apply",
        "Activity && Undo",
    }.issubset(action_labels)
    assert "Bulk Apply selected…" not in action_labels
    assert {
        "Analyze the album group",
        "Research again",
        "Recheck all original albums",
        "Recheck filename conflicts",
        "Set aside selected proposals (0)",
    }.issubset(action_labels)
    assert not window.review_page.bulk_apply_button.isVisible()
    assert not window.review_page.undo_bulk_file_changes_button.isVisible()
    assert window.findChild(QAction, "applySelectedReviewGroupAction") is None
    assert window.review_page.apply_file_changes_button.text() == "Apply"
    assert window.review_page.approve_and_apply_button.text() == "Approve && Apply"
    # The writes are menu entries now (each opens the one confirmation); no amber in the row.
    for button in (
        window.review_page.apply_file_changes_button,
        window.review_page.approve_and_apply_button,
        window.review_page.rename_selected_files_button,
        window.review_page.delete_review_files_button,
    ):
        assert button.isHidden(), button.objectName()
    row = window.review_workspace.decision_layout
    order = [
        window.review_page.reject_button,
        window.review_page.review_skip_button,
        group_tools,
    ]
    assert [row.indexOf(widget) for widget in order] == sorted(
        row.indexOf(widget) for widget in order
    )
    assert window.review_page.approve_button.property("kind") == "primary"
    assert window.review_page.approve_menu_button.menu() is not None
    assert window.review_workspace.decision_bar.isAncestorOf(
        window.review_page.review_action_status
    )
    assert window.review_workspace.decision_bar.isAncestorOf(guidance)
    assert row.indexOf(window.review_workspace.inspector_toggle_button) == -1


def test_review_apply_accepts_available_configured_plex_library_boundary(
    qtbot: object, tmp_path: Path
) -> None:
    """A narrow temporary scan root does not strand current Plex-library proposals."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    library = tmp_path / "Music"
    song = library / "Main Library" / "Barbara Mandrell" / "'Til You're Gone.mp3"
    song.parent.mkdir(parents=True)
    song.write_bytes(b"synthetic supported-media payload")
    backup = tmp_path / "backups"
    backup.mkdir()
    _inventory_id, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        title="'Till You're Gone",
        artist="Barbara Mandrell",
        album="...In Black & White",
    )
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(song, candidate_id)

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            backup_directory=str(backup),
            path_update_mode="keep_current",
            plex_enabled=True,
            plex_windows_root=str(library),
        ),
    )
    qtbot.addWidget(window)

    manifest, target, skipped, path_hold = window.review_apply_controller._build_file_manifest(
        path=song,
        candidate_id=candidate_id,
        lock_filename=False,
        lock_title=False,
        lock_artist=False,
        lock_album=False,
    )

    assert manifest.library_root == library.absolute()
    assert target.path == song.absolute()
    assert skipped is None
    assert path_hold is None


def test_successful_review_delete_continues_to_next_track_without_acknowledgement(
    monkeypatch: pytest.MonkeyPatch,
    qtbot: object,
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = tuple(tmp_path / f"{name}.mp3" for name in ("A", "B", "C"))
    for song in songs:
        _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(1)
    continuation = window.review_queue_controller.make_review_continuation()
    assert continuation is not None and continuation.next_path == songs[2].absolute()

    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *_args, **_kwargs: pytest.fail("successful Delete must not require a second OK"),
    )
    window._library_delete_origin = "review"
    window._library_delete_continuation = continuation
    window.library_delete_controller._library_delete_phase = "execute"
    window.library_delete_controller._library_delete_result = {
        "completed_count": 1,
        "failed_count": 0,
    }

    window.library_delete_controller._on_library_delete_thread_finished()

    selected = window.review_page.review_table.selectionModel().selectedRows()
    assert len(selected) == 1
    assert (
        Path(window.review_queue_controller.review_item_at_row(selected[0].row()).path) == songs[2]
    )
    assert "transaction is recorded" not in window.status_label.text().lower()


def test_review_candidate_and_proposed_path_use_compact_grouped_layout(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.show()
    window.review_page.review_table.selectRow(0)
    qtbot.wait(0)  # type: ignore[attr-defined]

    candidate_row = window.findChild(QWidget, "candidatePickerRow")
    candidate_label = window.findChild(QLabel, "candidatePickerLabel")
    candidate_combo = window.findChild(QComboBox, "reviewCandidateComboBox")
    filename_pair = window.findChild(QWidget, "filenameComparisonPair")
    filename_lock = window.findChild(QCheckBox, "lockFilenameFieldCheckBox")
    current_filename = window.findChild(QLabel, "reviewFilenameValue")
    current_path = window.findChild(QLabel, "reviewPathValue")
    target_path = window.findChild(QLabel, "targetPathPreviewValue")

    assert candidate_row is not None and filename_pair is not None
    assert candidate_label.text() == "Release"
    assert candidate_combo.isEnabled()
    assert candidate_combo.x() <= candidate_label.x() + candidate_label.width() + 12
    pane = window.review_workspace.proposal_content
    assert pane.isAncestorOf(candidate_row)
    assert pane.isAncestorOf(filename_pair)
    assert (
        candidate_row.mapTo(pane, candidate_row.rect().topLeft()).y()
        < filename_pair.mapTo(pane, filename_pair.rect().topLeft()).y()
    )
    assert window.review_workspace.evidence_drawer.isAncestorOf(current_path)
    assert current_path.text() == str(song.parent)
    assert current_filename.text() == song.name
    assert target_path.text() == "Unknown Track - Candidate.mp3"
    assert filename_lock.isEnabled()
    assert "QComboBox::down-arrow" in stylesheet_for_theme("midnight")


def test_candidate_picker_exposes_release_differences_and_alternate_recording_ids(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _seed_review_candidate(session_factory, song, album="Original Album")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    base = window.review_selection.candidates[0]
    release_alternative = replace(
        base,
        id="alternative-release",
        rank=2,
        provider_recording_id="recording-2",
        album="Later Album",
        release_date="2001-01-01",
    )
    labels = candidate_choice_presentations((base, release_alternative))

    assert "Original Album" in labels[0][0]
    assert "Later Album" in labels[1][0]
    assert "Date:" in labels[0][0]
    assert "Provider:" not in labels[0][0]
    assert "Research score (your threshold" in labels[0][1]

    same_tags_alternative = replace(
        base,
        id="alternate-recording",
        rank=2,
        provider_recording_id="different-recording-id",
    )
    same_tag_labels = candidate_choice_presentations((base, same_tags_alternative))
    assert "Recording:" in same_tag_labels[0][0]
    assert "Recording:" in same_tag_labels[1][0]


def test_library_actions_use_compact_inventory_heading_without_legacy_banners(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)  # 0.8.4: the window opens on Home
    qtbot.wait(0)  # type: ignore[attr-defined]

    panel = window.findChild(QWidget, "libraryInventoryPanel")
    table = window.findChild(QTableView, "inventoryTable")
    assert panel is not None and table is not None
    actions = panel.findChild(QWidget, "librarySelectionBar")
    assert actions is not None
    assert actions.mapTo(panel, QPoint()).y() > table.mapTo(panel, QPoint()).y()
    for object_name in (
        "processLibraryButton",
        "fullAutoProcessButton",
        "exportLibraryButton",
        "fingerprintSelectedButton",
        "identifySelectedButton",
        "researchSelectedButton",
        "auditSelectedButton",
        "deleteLibraryFilesButton",
    ):
        button = window.findChild(QPushButton, object_name)
        assert button is not None
        # 0.8.36 (2A): an icon where one fits ("Process to approval" has none), never the
        # generic plus-in-a-circle.
        assert button.icon().isNull() == (button.property("actionIconKey") is None)
        assert button.accessibleName()
    assert not window.findChild(QPushButton, "deleteReviewFilesButton").icon().isNull()
    assert window.findChild(QLabel, "helpText") is None
    assert all(
        "Backup-first artwork write mode" not in label.text()
        and "SAFE TRANSACTION LOOKUP MODE" not in label.text()
        for label in panel.findChildren(QLabel)
    )


def test_automatic_library_processing_worker_reports_progress_and_opens_review(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = (tmp_path / "automatic.mp3").absolute()
    with session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=100,
            modified_time_ns=10,
            status="ok",
        )

    class CompleteProcessingService:
        def process(
            self,
            paths: object,
            _cancellation: object,
            *,
            progress: object,
            resume_completed_units: int = 0,
        ) -> LibraryProcessingResult:
            assert resume_completed_units == 0
            selected = tuple(paths)
            progress(
                LibraryProcessingProgress(
                    "Artwork", 5, 5, selected[0], "Retained 3 artwork candidates."
                )
            )
            return LibraryProcessingResult(
                requested=1,
                audited=1,
                fingerprinted=1,
                identified=1,
                deep_researched=1,
                review_candidates=1,
                unresolved=0,
                blocked_or_failed=0,
                cancelled=False,
                artwork_researched=1,
                artwork_candidates=3,
            )

    monkeypatch.setattr(
        library_processing_controller,
        "LibraryProcessingService",
        lambda **_kwargs: CompleteProcessingService(),
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.library_processing_controller.start_automatic_processing_from_inventory()
    qtbot.waitUntil(lambda: window._library_processing_thread is None, timeout=30_000)

    assert "Processing complete" in window.status_label.text()
    assert "1 artwork search retained with 3 candidates" in window.status_label.text()
    assert window.navigation.currentRow() == Workspace.REVIEW
    assert window.library_processing_controller._library_processing_operation_id is None
    activity = WorkflowActivityEventStore(session_factory).list_recent(limit=10)
    assert {event.event_type for event in activity} >= {"STARTED", "COMPLETED"}


def test_selected_library_processing_displays_elapsed_time_and_eta(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "existing.mp3",
            size_bytes=1,
            modified_time_ns=1,
            status="ok",
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.library_processing_controller._library_processing_path_count = 2
    window.library_processing_controller._library_processing_scope_label = "selected Library files"
    window.library_processing_controller._library_processing_started_at = 100.0
    now = [130.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    window.library_processing_controller._on_library_processing_progress(
        LibraryProcessingProgress(
            "Fingerprint", 4, 8, tmp_path / "second.mp3", "Fingerprint stage 2 of 2."
        )
    )

    assert "0:30 elapsed" in window.status_label.text()
    assert "ETA calculating" in window.status_label.text()
    assert "ETA calculating" in window.library_page.identification_activity_status.text()

    now[0] = 136.0
    window.library_processing_controller._on_library_processing_progress(
        LibraryProcessingProgress(
            "Identify & research", 5, 8, tmp_path / "first.mp3", "Research stage 1 of 2."
        )
    )

    assert "0:36 elapsed" in window.status_label.text()
    assert "ETA ~0:18" in window.status_label.text()
    assert "ETA ~0:18" in window.library_page.identification_activity_status.text()
    assert "ETA ~0:18" in window.progress_bar.format()


def test_batch_eta_starts_from_history_and_blends_current_progress() -> None:
    initial = batch_eta_label(
        started_at=100.0,
        completed=0,
        total=5,
        now=100.0,
        historical_seconds_per_unit=12.0,
    )
    recalibrated = batch_eta_label(
        started_at=100.0,
        completed=1,
        total=5,
        now=160.0,
        historical_seconds_per_unit=12.0,
    )
    counting_down = batch_eta_label(
        started_at=100.0,
        completed=1,
        total=5,
        now=172.0,
        historical_seconds_per_unit=12.0,
        completed_elapsed_seconds=60.0,
    )

    assert initial == "ETA ~1:00"
    assert recalibrated == "ETA ~1:00"
    assert counting_down == "ETA ~0:48"


def test_review_and_apply_continue_beside_library_processing_with_active_path_guard(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.application.uat_seed import _write_synthetic_mp3

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    library = tmp_path / "library"
    library.mkdir()
    active_path = library / "active.mp3"
    review_path = library / "review-now.mp3"
    _write_synthetic_mp3(active_path)
    _write_synthetic_mp3(review_path)
    active_before = active_path.read_bytes()
    _, active_candidate_id = _seed_review_candidate(
        session_factory,
        active_path,
        title="Active title",
        artist="Active artist",
        album="Active album",
    )
    _, review_candidate_id = _seed_review_candidate(
        session_factory,
        review_path,
        title="Review title",
        artist="Review artist",
        album="Review album",
    )
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        for path in (active_path, review_path):
            snapshot = path.stat()
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(path))
                .values(size_bytes=snapshot.st_size, modified_time_ns=snapshot.st_mtime_ns)
            )
        IdentificationReviewRepository(session).approve_candidates(
            (ReviewDecisionTarget(path=active_path, candidate_id=active_candidate_id),)
        )

    # 0.8.58: every state, so the approved or applied proposal is listed.
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            review_start_state="all",
            backup_directory=str(tmp_path / "recovery"),
            path_update_mode="keep_current",
            apply_changes_immediately=False,
        ),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window._library_processing_thread = QThread(window)
    window.library_processing_controller._library_processing_current_path = active_path
    confirmations: list[Path | None] = []

    def confirm(*_args: object, **_kwargs: object) -> bool:
        confirmations.append(window.library_processing_controller._library_processing_current_path)
        return True

    monkeypatch.setattr("beatneat.ui.review_apply_controller.confirm_write", confirm)

    assert window.review_queue_controller.select_review_path(review_path)
    window.approve_selected_candidate()
    with session_factory() as session:
        approved = IdentificationReviewRepository(session).get_approved_decision(
            review_path.absolute(), review_candidate_id
        )
    assert approved is not None
    assert window.review_queue_controller.select_review_path(review_path)
    window.review_selection_controller.update_file_write_actions()
    assert window.review_page.apply_file_changes_button.isEnabled()

    window.review_apply_controller.apply_selected_file_changes()

    def reviewed() -> None:
        assert window._last_file_receipt is not None, (
            window.review_page.review_action_status.text(),
            window.review_page.review_action_status.toolTip(),
            window.status_label.text(),
            confirmations,
        )

    qtbot.waitUntil(reviewed, timeout=15_000)  # type: ignore[attr-defined]
    reviewed_receipt = window._last_file_receipt
    assert str(ID3(review_path)["TIT2"]) == "Review title"
    assert active_path.read_bytes() == active_before
    assert confirmations == [active_path]
    window.review_apply_controller._file_mutation_started_at = time.monotonic()
    window.review_apply_controller._on_file_mutation_progress(1, 2, str(review_path))
    assert review_path in window._live_list_refresh_paths
    assert window._live_list_refresh_surfaces == {"history"}

    assert window.review_queue_controller.select_review_path(active_path)
    window.review_selection_controller.update_file_write_actions()
    assert not window.review_page.apply_file_changes_button.isEnabled()
    window.review_apply_controller.apply_selected_file_changes()
    assert "starts when the selected track has finished processing (1 waiting)" in (
        window.review_page.review_action_status.text()
    )
    assert window.review_apply_controller.has_queued_review_actions()

    qtbot.waitUntil(lambda: confirmations == [active_path, active_path], timeout=30_000)  # type: ignore[attr-defined]
    assert window._last_file_receipt is reviewed_receipt
    assert active_path.read_bytes() == active_before
    window.library_processing_controller._library_processing_current_path = None
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            window._last_file_receipt is not None
            and window._last_file_receipt is not reviewed_receipt
        ),
        timeout=30_000,
    )
    assert str(ID3(active_path)["TIT2"]) == "Active title"
    assert confirmations == [active_path, active_path]
    assert not window.review_apply_controller.has_queued_review_actions()
    window._library_processing_thread = None


def test_live_processing_refreshes_changed_rows_without_resetting_selection(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = (tmp_path / "live.mp3").absolute()
    with session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=10, modified_time_ns=1, status="ok"
        )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    row = next(
        index
        for index in range(window.inventory_model.rowCount())
        if window.inventory_model.record_at(index).path == path
    )
    window.library_page.inventory_table.selectRow(row)

    window.library_processing_controller._on_library_processing_progress(
        LibraryProcessingProgress(
            "Fingerprint", 0, 4, path, "Fingerprinting file 1 of 1.", active=True
        )
    )
    assert window.inventory_model.data(window.inventory_model.index(row, 4)) == "Fingerprinting…"
    assert (
        window.inventory_model.data(window.inventory_model.index(row, 0), PIPELINE_ROW_TONE_ROLE)
        == "progress"
    )

    with session_factory.begin() as session:
        InventoryRepository(session).mark_fingerprint_ready(
            path, fingerprint="synthetic-fingerprint", duration_seconds=180
        )
    window.library_processing_controller._on_library_processing_progress(
        LibraryProcessingProgress("Fingerprint", 1, 4, path, "Fingerprint stage 1 of 1.")
    )
    qtbot.waitUntil(
        lambda: window.inventory_model.data(window.inventory_model.index(row, 4)) == "Completed"
    )
    assert [
        index.row() for index in window.library_page.inventory_table.selectionModel().selectedRows()
    ] == [row]


def test_live_projection_refreshes_are_coalesced_for_visible_review(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    refreshes: list[None] = []
    monkeypatch.setattr(
        window.review_queue_controller, "reload_review_queue", lambda: refreshes.append(None)
    )

    for index in range(50):
        window._queue_live_list_refresh(tmp_path / f"track-{index}.mp3", review=True)

    qtbot.waitUntil(lambda: len(refreshes) == 1)
    assert refreshes == [None]


def test_scan_process_action_uses_exact_inventory_selection_instead_of_all_paths(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = tuple((tmp_path / name).absolute() for name in ("selected.mp3", "other.mp3"))
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        for index, song in enumerate(songs, start=1):
            inventory.upsert_discovered_file(
                path=song,
                size_bytes=100 + index,
                modified_time_ns=10 + index,
                status="ok",
            )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    selected_path = window.inventory_model.record_at(0).path
    window.library_page.inventory_table.selectRow(0)
    monkeypatch.setattr(window, "_provider_settings_ready", lambda: True)
    monkeypatch.setattr(window, "_deep_research_settings_ready", lambda: True)
    captured: list[tuple[tuple[Path, ...] | None, bool]] = []
    monkeypatch.setattr(
        window.library_processing_controller,
        "start_automatic_processing_from_inventory",
        lambda paths=None, *, selected_scope=False: captured.append((paths, selected_scope)),
    )
    window.library_actions_controller.update_library_actions()

    assert window.library_page.process_library_button.text() == "Process to approval (1)"
    assert "only" in window.library_page.process_library_button.toolTip().casefold()
    window.library_page.process_library_button.click()

    assert captured == [((selected_path,), True)]


def test_disjoint_process_and_full_auto_batches_remain_available_in_parallel(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = tuple((tmp_path / name).absolute() for name in ("process.mp3", "full-auto.mp3"))
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        for index, song in enumerate(songs, start=1):
            inventory.upsert_discovered_file(
                path=song,
                size_bytes=100 + index,
                modified_time_ns=10 + index,
                status="ok",
            )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            full_auto_processing_enabled=True,
            online_lookup_enabled=True,
            embed_artwork=True,
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    process_path = window.inventory_model.record_at(0).path.absolute()
    full_auto_path = window.inventory_model.record_at(1).path.absolute()

    window._library_processing_thread = QThread(window)
    window.library_processing_controller._library_processing_paths = frozenset({process_path})
    window.library_page.inventory_table.selectRow(1)
    window.library_actions_controller.update_library_actions()

    assert window.library_page.full_auto_process_button.isEnabled()
    assert "disjoint" in window.library_page.full_auto_process_button.toolTip().casefold()
    assert window.library_page.process_library_button.isEnabled()
    assert window.library_page.process_library_button.text() == "Queue process to approval (1)"
    window.library_page.process_library_button.click()
    assert window._pending_library_processing_batches == [(full_auto_path,)]
    assert window.library_page.background_queue_status.text() == "1 Active · 1 Queued"

    window.library_page.inventory_table.selectRow(0)
    window.library_actions_controller.update_library_actions()

    assert not window.library_page.full_auto_process_button.isEnabled()
    assert "overlaps" in window.library_page.full_auto_process_button.toolTip().casefold()

    window._library_processing_thread = None
    window.library_processing_controller._library_processing_paths = frozenset()
    window.full_auto_controller.job.thread = QThread(window)
    window.full_auto_controller._full_auto_paths = frozenset({full_auto_path})
    window.library_page.inventory_table.selectRow(0)
    window.library_actions_controller.update_library_actions()

    assert window.library_page.process_library_button.isEnabled()
    assert "disjoint" in window.library_page.process_library_button.toolTip().casefold()
    window.full_auto_controller.job.thread = None
    window.full_auto_controller._full_auto_paths = frozenset()
    window._pending_library_processing_batches.clear()


def test_disabled_full_auto_opens_setup_studio_instead_of_discarding_click(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = (tmp_path / "selected.mp3").absolute()
    with session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=100,
            modified_time_ns=10,
            status="ok",
        )
    window = MainWindow(session_factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    window.library_actions_controller.update_library_actions()

    assert window.library_page.full_auto_process_button.isEnabled()
    assert "click" in window.library_page.full_auto_process_button.toolTip().casefold()
    window.library_page.full_auto_process_button.click()

    assert window.full_auto_controller.job.thread is None
    assert not window.library_page.full_auto_decision_panel.isHidden()
    assert window.library_page.full_auto_decision_panel.state_badge.text() == "Setup Needed"
    assert not window.library_page.full_auto_decision_panel.setup_button.isHidden()


def test_queued_process_batch_starts_automatically_and_cancel_clears_waiting_work(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    queued = (tmp_path / "queued.mp3",)
    window._pending_library_processing_batches.append(queued)
    started: list[tuple[tuple[Path, ...], bool]] = []
    monkeypatch.setattr(
        window.library_processing_controller,
        "start_automatic_processing_from_inventory",
        lambda paths, *, selected_scope=False: started.append((paths, selected_scope)),
    )

    window.library_processing_controller._start_next_queued_library_processing()

    assert started == [(queued, True)]
    assert window._pending_library_processing_batches == []

    window._pending_library_processing_batches.extend(
        [((tmp_path / "two.mp3"),), ((tmp_path / "three.mp3"),)]
    )
    window.cancel_scan()

    assert window._pending_library_processing_batches == []


@pytest.mark.parametrize(
    ("second_provider", "approved"),
    [("acoustid+musicbrainz", 2), ("fake-musicbrainz-x", 1)],
)
def test_approve_all_proposals_records_decisions_without_writing_files(
    qtbot: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    second_provider: str,
    approved: int,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = (tmp_path / "one.mp3", tmp_path / "two.mp3")
    _seed_review_candidate(
        session_factory, songs[0], album="Example Album", provider="acoustid+musicbrainz"
    )
    _seed_review_candidate(
        session_factory, songs[1], album="Example Album", provider=second_provider
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    original_read = IdentificationReviewRepository.list_full_queue

    def background_read(
        repository: IdentificationReviewRepository, **kwargs: Any
    ) -> list[ReviewQueueItem]:
        if kwargs.get("undecided_only"):
            assert QThread.currentThread() != window.thread()
        return original_read(repository, **kwargs)

    monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", background_read)
    window.review_approvals_controller.approve_all_proposals()

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: f"Approved {approved} proposals" in window.status_label.text(), timeout=15_000
    )
    if approved == 1:
        assert "unrecognized source" in window.status_label.text()
    assert all(not song.exists() for song in songs)
    with session_factory() as session:
        history = IdentificationReviewRepository(session).list_decision_history(limit=10, offset=0)
    assert len(history) == approved
    assert {decision.provider for decision in history} == {"acoustid+musicbrainz"}


def test_approve_all_skips_explicit_filename_identity_conflicts(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        tmp_path / "Peter Frampton - Shine On.mp3",
        title="Shine On",
        artist="Jeff Carson",
        album="Jeff Carson",
        provider="acoustid+musicbrainz",
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.review_approvals_controller.approve_all_proposals()

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: "No metadata-changing proposals" in window.status_label.text(), timeout=15_000
    )
    with session_factory() as session:
        history = IdentificationReviewRepository(session).list_decision_history(limit=10, offset=0)
    assert history == []


def test_a_review_row_with_nothing_to_change_offers_approve_as_is(
    qtbot: object, tmp_path: Path
) -> None:
    # 0.8.65: Approve was disabled here ("approval is unnecessary") and the row could only wait.
    song = tmp_path / "artwork-only.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Same title"]))
    tags.add(TPE1(encoding=3, text=["Same artist"]))
    tags.add(TALB(encoding=3, text=["Same album"]))
    tags.add(TDRC(encoding=3, text=["1998"]))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        song,
        title="Same title",
        artist="Same artist",
        album="Same album",
        original_release_date="1998",
    )
    with session_factory.begin() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Same title",
            artist="Same artist",
            album="Same album",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=1998,
            date="1998",
            genre=None,
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(path_update_mode="keep_current"),
    )
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)

    assert window.review_page.approve_button.isEnabled()
    assert window.review_page.approve_button.text() == "Approve as is"
    assert window.review_page.review_model.item(0, 6).text() == "Artwork Needed"
    assert "approve as is" in window.review_page.review_operator_guidance.text().lower()


def test_existing_researched_credits_do_not_create_a_false_ready_state(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "existing-credits.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Same title"]))
    tags.add(TPE1(encoding=3, text=["Same artist"]))
    tags.add(TALB(encoding=3, text=["Same album"]))
    tags.add(TCOM(encoding=3, text=["Same composer"]))
    tags.add(TIPL(encoding=3, people=[["producer", "Same producer"]]))
    tags.add(TPUB(encoding=3, text=["Same publisher"]))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "credits.sqlite3"))
    _seed_review_candidate(
        session_factory,
        song,
        title="Same title",
        artist="Same artist",
        album="Same album",
        composer="Same composer",
        producer="Same producer",
        publisher="Same publisher",
    )
    with session_factory.begin() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Same title",
            artist="Same artist",
            album="Same album",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            composer="Same composer",
            producer="Same producer",
            publisher="Same publisher",
            artwork_count=1,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(path_update_mode="keep_current"),
    )
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)

    assert window.review_page.review_model.item(0, 6).text() == "No Changes"
    assert window.review_page.approve_button.isEnabled()
    # 0.8.65: nothing would be written, so Approve only confirms the file as it is (before, it
    # was disabled and the row could only wait).
    assert window.review_page.approve_button.text() == "Approve as is"
    guidance = window.review_page.review_operator_guidance.text()
    assert guidance.startswith("Nothing to change") and "nothing is written" in guidance


def test_approved_metadata_changes_switch_from_pending_to_approved_color_state(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "approval-color.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song, title="New title", artist="New artist")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    proposed = window.review_page.proposed_title_value
    assert proposed.property("changed") is True
    assert proposed.property("approved") is not True

    window.review_page.approve_button.click()

    assert proposed.property("changed") is True
    assert proposed.property("approved") is True


@pytest.mark.parametrize(
    ("apply_changes_immediately", "use_combined_action"),
    ((False, False), (True, True)),
)
def test_review_apply_keep_current_updates_tags_and_supports_restart_safe_undo(
    qtbot: object,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    apply_changes_immediately: bool,
    use_combined_action: bool,
) -> None:
    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.add(TDRC(encoding=3, text=["1999"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    original = song.read_bytes()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(
        session_factory,
        song,
        title="Reviewed title",
        artist="Reviewed artist",
        album="Reviewed album",
        release_date="1974-09-13",
        original_release_date="1974-09-13",
        genre="Power pop",
        composer="Test Composer",
        producer="Test Producer",
        publisher="Test Records",
    )
    confirmations: list[str] = []

    def confirm(
        _parent: object,
        _title: str,
        message: str,
        _buttons: object,
        _default: object,
    ) -> QMessageBox.StandardButton:
        confirmations.append(message)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    settings = UserSettings(
        path_update_mode="keep_current",
        backup_directory=str(tmp_path / "backups"),
        apply_changes_immediately=apply_changes_immediately,
    )
    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    embed = window.findChild(QPushButton, "embedSelectedArtworkButton")
    assert not embed.isEnabled()
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")

    assert apply_button is not None and not apply_button.isEnabled()
    if use_combined_action:
        combined = window.findChild(QPushButton, "approveAndApplyChangesButton")
        assert combined is not None and combined.isEnabled()
        combined.click()
    else:
        _approve_current_review_for_apply(window).click()

    def apply_has_released_the_updated_file() -> bool:
        try:
            return ID3(song).getall("TIT2")[0].text == ["Reviewed title"]
        except (OSError, MutagenError):
            # Windows can briefly deny a concurrent read while the worker atomically promotes
            # the verified replacement. Keep polling the terminal tag state instead of treating
            # that expected sharing window as a product failure.
            return False

    qtbot.waitUntil(apply_has_released_the_updated_file, timeout=30_000)
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=30_000,
    )

    assert song.is_file()
    status = window.findChild(QLabel, "reviewActionStatus")
    assert ID3(song).getall("TIT2")[0].text == ["Reviewed title"], (
        status.text(),
        status.toolTip(),
        FileTransactionEventStore(session_factory).list_recent(limit=3),
    )
    assert ID3(song).getall("TPE1")[0].text == ["Reviewed artist"]
    assert [str(value) for value in ID3(song).getall("TDRC")[0].text] == ["1974-09-13"]
    assert ID3(song).getall("TCON")[0].text == ["Power pop"]
    assert ID3(song).getall("TCOM")[0].text == ["Test Composer"]
    assert ID3(song).getall("TPUB")[0].text == ["Test Records"]
    involved_people = ID3(song).getall("TIPL") or ID3(song).getall("IPLS")
    assert involved_people[0].people == [["producer", "Test Producer"]]
    assert tuple((tmp_path / "backups").glob("*/*.mp3"))
    assert FileTransactionEventStore(session_factory).list_recent(limit=1)[0].event_type == (
        "COMMITTED"
    )
    if apply_changes_immediately:
        assert confirmations == []
    else:
        assert confirmations and "the file name and folder" in confirmations[0]

    restarted = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(restarted)
    undo = restarted.findChild(QPushButton, "undoFileChangesButton")
    assert undo is not None and undo.isEnabled()
    assert restarted.history_controller.undo_file_transaction_button.isEnabled()
    undo.click()
    qtbot.waitUntil(
        lambda: (
            restarted._file_preflight_thread is None and restarted._file_mutation_thread is None
        ),
        timeout=30_000,
    )

    assert song.read_bytes() == original
    assert FileTransactionEventStore(session_factory).list_recent(limit=1)[0].transaction_kind == (
        "file_undo"
    )


def test_review_apply_upgrades_legacy_preserve_current_approval_before_snapshot(
    qtbot: object, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    song = library / "legacy-approved.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Current title"]))
    tags.add(TPE1(encoding=3, text=["Current artist"]))
    tags.add(TALB(encoding=3, text=["Current album"]))
    tags.add(TDRC(encoding=3, text=["1984"]))
    tags.add(TCON(encoding=3, text=["Jazz"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        title="Approved title",
        artist="Approved artist",
        album=None,
    )
    with session_factory.begin() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Current title",
            artist="Current artist",
            album="Current album",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=1984,
            date="1984",
            genre="Jazz",
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        IdentificationReviewRepository(session).approve_candidates(
            (ReviewDecisionTarget(path=song, candidate_id=candidate_id),),
            values_by_candidate={
                candidate_id: ReviewDecisionValues(
                    title="Approved title",
                    artist="Approved artist",
                    album=None,
                    date=None,
                    genre=None,
                    composer=None,
                    producer=None,
                    publisher=None,
                )
            },
        )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="keep_current",
            review_start_state="all",  # 0.8.58: every state
            backup_directory=str(tmp_path / "backups"),
            apply_changes_immediately=True,
        ),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)

    window.review_apply_controller.apply_selected_file_changes()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=60_000,
    )

    updated = ID3(song)
    assert updated.getall("TIT2")[0].text == ["Approved title"]
    assert updated.getall("TALB")[0].text == ["Current album"]
    assert [str(value) for value in updated.getall("TDRC")[0].text] == ["1984"]
    assert updated.getall("TCON")[0].text == ["Jazz"]
    assert "execution snapshot" not in window.review_page.review_action_status.toolTip().casefold()


@pytest.mark.parametrize("use_combined_action", [False, True])
def test_review_bulk_apply_and_restart_safe_bulk_undo_cover_every_selected_file(
    qtbot: object,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    use_combined_action: bool,
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    songs = (library / "first.mp3", library / "second.mp3")
    originals: dict[Path, bytes] = {}
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    for index, song in enumerate(songs, start=1):
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[f"Old title {index}"]))
        tags.add(TPE1(encoding=3, text=["Old artist"]))
        tags.save(song, v2_version=3)
        song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
        originals[song] = song.read_bytes()
        _seed_review_candidate(
            session_factory,
            song,
            title=f"Reviewed title {index}",
            artist="Reviewed artist",
            album="Reviewed album",
        )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    settings = UserSettings(
        path_update_mode="keep_current",
        backup_directory=str(tmp_path / "backups"),
    )
    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    queue = window.findChild(QTableView, "reviewQueueTable")
    for row in range(2):
        queue.selectionModel().select(
            queue.model().index(row, 0),
            (
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                if row == 0
                else QItemSelectionModel.SelectionFlag.Select
            )
            | QItemSelectionModel.SelectionFlag.Rows,
        )
    if use_combined_action:
        combined = window.findChild(QPushButton, "approveAndApplyChangesButton")
        assert combined is not None and combined.text() == "Approve && Apply"
        combined.click()
    else:
        window.findChild(QPushButton, "approveProposalButton").click()
        for row in range(2):
            queue.selectionModel().select(
                queue.model().index(row, 0),
                (
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    if row == 0
                    else QItemSelectionModel.SelectionFlag.Select
                )
                | QItemSelectionModel.SelectionFlag.Rows,
            )
        bulk_apply = window.findChild(QPushButton, "bulkApplyButton")
        assert bulk_apply is not None and bulk_apply.isEnabled()
        assert window.findChild(QAction, "applySelectedReviewGroupAction") is None
        window.library_page.handle_pipeline_stage(5)
        primary_apply = window.findChild(QPushButton, "applySelectedChangesButton")
        assert primary_apply.text() == "Apply"
        primary_apply.click()

    def apply_completed() -> bool:
        try:
            titles = [ID3(song).getall("TIT2")[0].text[0] for song in songs]
        except (MutagenError, PermissionError):
            return False
        return (
            window._file_preflight_thread is None
            and window._file_mutation_thread is None
            and titles == ["Reviewed title 1", "Reviewed title 2"]
        )

    qtbot.waitUntil(apply_completed, timeout=30_000)

    assert [ID3(song).getall("TIT2")[0].text[0] for song in songs] == [
        "Reviewed title 1",
        "Reviewed title 2",
    ]
    latest = BulkFileTransactionEventStore(session_factory).latest_undoable_apply()
    assert latest is not None and latest.event_type == "COMMITTED"
    activity = WorkflowActivityEventStore(session_factory).list_recent(limit=10)
    assert {(event.operation_kind, event.event_type) for event in activity} >= {
        ("bulk_apply", "STARTED"),
        ("bulk_apply", "COMPLETED"),
    }
    window.history_controller.reload_all_history()
    bulk_history = window.findChild(QTableView, "bulkFileTransactionHistoryTable")
    assert bulk_history is not None and bulk_history.model().rowCount() >= 3

    restarted = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(restarted)
    bulk_undo = restarted.findChild(QPushButton, "undoBulkFileChangesButton")
    assert bulk_undo is not None and bulk_undo.isEnabled()
    assert restarted.history_controller.undo_bulk_file_transaction_button.isEnabled()
    bulk_undo.click()
    qtbot.waitUntil(lambda: restarted._file_mutation_thread is None, timeout=60_000)

    assert all(song.read_bytes() == originals[song] for song in songs)
    assert BulkFileTransactionEventStore(session_factory).latest_undoable_apply() is None


def test_review_apply_failure_keeps_candidate_retryable_in_current_and_restarted_ui(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    original = song.read_bytes()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(session_factory, song, title="Reviewed title")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    def fail_apply(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        raise MetadataMutationError("injected Apply failure")

    monkeypatch.setattr(MetadataMutationExecutor, "apply", fail_apply)
    settings = UserSettings(
        path_update_mode="keep_current",
        review_start_state="all",  # 0.8.58: every state
        backup_directory=str(tmp_path / "backups"),
    )
    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    queue = window.findChild(QTableView, "reviewQueueTable")
    queue.selectRow(0)

    _approve_current_review_for_apply(window).click()
    qtbot.waitUntil(
        lambda: (
            window._cover_art_thread is None
            and window._file_preflight_thread is None
            and window._file_mutation_thread is None
        ),
        timeout=60_000,
    )

    assert song.read_bytes() == original
    assert queue.model().rowCount() == 1
    restarted = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(restarted)
    restarted_queue = restarted.findChild(QTableView, "reviewQueueTable")
    assert restarted_queue.model().rowCount() == 1
    restarted_queue.selectRow(0)
    assert restarted.findChild(QPushButton, "applySelectedChangesButton").isEnabled()


def test_review_projection_failure_leaves_durable_pending_file_and_retryable_candidate(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    original = song.read_bytes()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(session_factory, song, title="Reviewed title")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    settings = UserSettings(
        path_update_mode="keep_current",
        review_start_state="all",  # 0.8.58: every state
        backup_directory=str(tmp_path / "backups"),
    )
    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)

    monkeypatch.setattr(
        main_window_module.FileProjectionService,
        "project",
        lambda _self, _operation_id: (_ for _ in ()).throw(
            OSError("injected inventory projection failure")
        ),
    )
    _approve_current_review_for_apply(window).click()
    qtbot.waitUntil(
        lambda: (
            window._cover_art_thread is None
            and window._file_preflight_thread is None
            and window._file_mutation_thread is None
        ),
        timeout=60_000,
    )

    assert song.read_bytes() != original
    pending = FileTransactionEventStore(session_factory).list_incomplete()
    assert len(pending) == 1
    assert pending[0].event_type == "FILESYSTEM_COMMITTED"
    restarted = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(restarted)
    assert restarted.findChild(QTableView, "reviewQueueTable").model().rowCount() == 1


def test_review_apply_refuses_source_outside_saved_library_root(
    qtbot: object,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "unregistered" / "source.mp3"
    source.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.save(source, v2_version=3)
    source.write_bytes(source.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    original = source.read_bytes()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        source,
        title="Reviewed title",
        artist="Reviewed artist",
    )
    confirmations: list[str] = []

    def unexpected_confirmation(
        _parent: object,
        _title: str,
        message: str,
        _buttons: object,
        _default: object,
    ) -> QMessageBox.StandardButton:
        confirmations.append(message)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", unexpected_confirmation)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="keep_current",
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    _approve_current_review_for_apply(window).click()
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=30_000,
    )

    status = window.findChild(QLabel, "reviewActionStatus")
    assert status.text() == "Apply unavailable · source unchanged"
    assert "saved library root" in status.toolTip()
    assert confirmations == []
    assert source.read_bytes() == original
    assert FileTransactionEventStore(session_factory).list_recent(limit=1) == ()


@pytest.mark.parametrize(
    ("template", "expected_relative"),
    (
        (
            "{album_artist}/{album}/{disc_track} - {title}.mp3",
            Path("Reviewed artist/Reviewed album/01-02 - Reviewed title.mp3"),
        ),
        (
            "{title} - {artist}.mp3",
            Path("incoming/Reviewed title - Reviewed artist.mp3"),
        ),
    ),
)
@pytest.mark.parametrize("authorize_source_removal", [True, False])
@pytest.mark.parametrize("destination_occupied", [False, True])
def test_review_apply_standardized_presets_move_or_respect_declined_removal(
    qtbot: object,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    template: str,
    expected_relative: Path,
    authorize_source_removal: bool,
    destination_occupied: bool,
) -> None:
    library = tmp_path / "library"
    source = library / "incoming" / "source.mp3"
    source.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.save(source, v2_version=3)
    source.write_bytes(source.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    original = source.read_bytes()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(
        session_factory,
        source,
        title="Reviewed title",
        artist="Reviewed artist",
        album="Reviewed album",
    )
    with session_factory() as session:
        InventoryRepository(session).mark_inspected(
            path=source,
            status="ok",
            error_message=None,
            title="Old title",
            artist="Old artist",
            album="Old album",
            album_artist="Old artist",
            track_number=2,
            track_total=10,
            disc_number=1,
            disc_total=1,
            year=2026,
            date="2026",
            genre="Rock",
            artwork_count=0,
            duration_seconds=180.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        session.commit()
    target = library / expected_relative
    collision = b"existing destination must survive"
    if destination_occupied:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(collision)
    confirmations: list[str] = []
    confirmation_titles: list[str] = []

    def confirm(
        _parent: object,
        title: str,
        message: str,
        _buttons: object,
        _default: object,
    ) -> QMessageBox.StandardButton:
        confirmation_titles.append(title)
        confirmations.append(message)
        # 0.8.5: the one confirmation authorizes the write and the move together (with an
        # occupied destination it writes the tags only, so it is confirmed).
        if not authorize_source_removal and not destination_occupied:
            return QMessageBox.StandardButton.No
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template=template,
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    _approve_current_review_for_apply(window).click()
    qtbot.waitUntil(lambda: bool(confirmations), timeout=30_000)  # type: ignore[attr-defined]
    qtbot.waitUntil(
        lambda: (
            window._cover_art_thread is None
            and window._file_preflight_thread is None
            and window._file_mutation_thread is None
        ),
        timeout=60_000,
    )

    if destination_occupied:
        status = window.findChild(QLabel, "reviewActionStatus")
        assert "applied" in status.text().casefold()
        assert "rename skipped" in status.toolTip().casefold()
        assert len(confirmations) == 1
        assert str(target) in confirmations[0]
        assert ID3(source).getall("TIT2")[0].text == ["Reviewed title"]
        assert target.read_bytes() == collision
        assert FileTransactionEventStore(session_factory).list_recent(limit=1)
        return
    # 0.8.5: one confirmation; the rename or the move is a row of its change table.
    assert len(confirmations) == 1
    assert confirmation_titles == ["Apply 1 change"]
    assert "Authorize source removal" not in confirmations[0]
    if len(PureWindowsPath(template).parts) > 1:
        assert f"Location: {source} → {target}" in confirmations[0]
    else:
        assert f"File name: {source.name} → {target.name}" in confirmations[0]
    if not authorize_source_removal:
        assert source.read_bytes() == original
        assert not target.exists()
        assert FileTransactionEventStore(session_factory).list_recent(limit=1) == ()
        return
    assert not source.exists(), (
        window.findChild(QLabel, "reviewActionStatus").text(),
        window.findChild(QLabel, "reviewActionStatus").toolTip(),
        target.exists(),
        [event.event_type for event in FileTransactionEventStore(session_factory).list_recent()],
    )
    assert target.is_file()
    assert ID3(target).getall("TIT2")[0].text == ["Reviewed title"]
    with session_factory() as session:
        inventory = InventoryRepository(session)
        assert inventory.get_by_path(source) is None
        assert inventory.get_by_path(target) is not None

    window.findChild(QPushButton, "undoFileChangesButton").click()
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=30_000,
    )

    assert source.read_bytes() == original
    assert not target.exists()
    with session_factory() as session:
        inventory = InventoryRepository(session)
        assert inventory.get_by_path(source) is not None
        assert inventory.get_by_path(target) is None


def test_review_cohort_analysis_uses_only_explicit_selected_rows(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    selected_songs = (tmp_path / "album-01.mp3", tmp_path / "album-02.mp3")
    unrelated = tmp_path / "other.mp3"
    for song in (*selected_songs, unrelated):
        _seed_review_candidate(session_factory, song)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for track_number, song in enumerate(selected_songs, start=1):
            inventory.mark_inspected(
                path=song,
                status="ok",
                error_message=None,
                title=f"Track {track_number}",
                artist="Band",
                album="Selected Album",
                album_artist="Band",
                track_number=track_number,
                track_total=2,
                disc_number=1,
                disc_total=1,
                year=2026,
                date="2026",
                genre="Rock",
                artwork_count=0,
                duration_seconds=180.0,
                bitrate=320000,
                sample_rate=44100,
                channels=2,
            )
        inventory.mark_inspected(
            path=unrelated,
            status="ok",
            error_message=None,
            title="Other",
            artist="Other",
            album="Different Album",
            album_artist="Other",
            track_number=1,
            track_total=1,
            disc_number=1,
            disc_total=1,
            year=2020,
            date="2020",
            genre="Jazz",
            artwork_count=0,
            duration_seconds=180.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    table = window.findChild(QTableView, "reviewQueueTable")
    selection = table.selectionModel()
    album_rows = [
        row
        for row in range(table.model().rowCount())
        if "Selected Album" in str(table.model().data(table.model().index(row, 3)))
    ]
    assert len(album_rows) == 2
    for index, row in enumerate(album_rows):
        flags = (
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            if index == 0
            else QItemSelectionModel.SelectionFlag.Select
        )
        selection.select(
            table.model().index(row, 0),
            flags | QItemSelectionModel.SelectionFlag.Rows,
        )

    group_tools = window.findChild(QPushButton, "reviewGroupToolsButton")
    analyze = window.findChild(QAction, "analyzeCohortAction")
    assert group_tools.isEnabled()
    assert analyze.isEnabled()
    analyze.trigger()

    status = window.findChild(QLabel, "cohortAnalysisStatus").text()
    cohort_table = window.findChild(QTableView, "cohortEvidenceTable")
    assert "1 cohort from 2 selected rows" in status
    assert cohort_table.model().rowCount() == 1
    assert cohort_table.model().data(cohort_table.model().index(0, 1)) == 2
    assert "track total 2" in str(cohort_table.model().data(cohort_table.model().index(0, 2)))
    assert all(not song.exists() for song in (*selected_songs, unrelated))

    research_group = window.findChild(QAction, "researchReviewGroupAction")
    assert research_group is not None
    research_group.trigger()
    assert window.navigation.currentRow() == Workspace.REVIEW
    assert window._research_paths == selected_songs
    assert "deep research" in window.review_page.review_action_status.text().lower()


def test_library_research_selected_opens_detailed_persisted_results(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "researched.mp3"
    _seed_review_candidate(
        session_factory,
        song,
        release_id="87654321-4321-4321-8321-cba987654321",
        title="Original recording",
        artist="The Artist",
        album="First Album",
        confidence_score=0.93,
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)

    research = window.findChild(QPushButton, "researchSelectedButton")
    assert research is not None and research.isEnabled()
    research.click()

    assert window.navigation.currentRow() == Workspace.TOOLS
    assert window.tools_workspace.pages.currentWidget() is window.research_workspace
    # 0.8.58: research writes no file, so it shows the three read-only steps.
    assert window.research_workspace.steps.names == (
        "Choose what to check",
        "Run",
        "Results",
    )
    assert window.research_workspace.steps.current == 2
    results = window.findChild(QTableView, "researchResultsTable")
    assert results.model().rowCount() == 1
    assert results.model().headerData(3, Qt.Orientation.Horizontal) == "Original album"
    assert results.model().data(results.model().index(0, 1)) == "Original recording"
    assert results.model().data(results.model().index(0, 3)) == "First Album"
    assert "Release-linked" in str(results.model().data(results.model().index(0, 6)))
    assert window.findChild(QPushButton, "openResearchProposalButton").isEnabled()
    window.research_workspace.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY


def test_research_workspace_explains_empty_blocked_and_unresolved_states(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    unresolved = tmp_path / "unresolved.mp3"
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=unresolved,
            size_bytes=100,
            modified_time_ns=1,
            status="ok",
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.LIBRARY)  # 0.8.4: the window opens on Home

    window.identification_controller.start_research_workspace()
    assert window.navigation.currentRow() == Workspace.LIBRARY
    assert "Fingerprint every selected file" in window.research_workspace.status.text()
    assert window._research_paths == (unresolved,)
    window._research_paths = ()

    unknown = tmp_path / "unknown.mp3"
    window._research_paths = (unresolved, unknown)
    window.identification_controller.refresh_research_results()
    assert window.research_workspace.results_model.rowCount() == 2
    assert all(
        window.research_workspace.results_model.item(row, 1).text() == "Unresolved"
        for row in range(2)
    )
    details = {window.research_workspace.results_model.item(row, 7).text() for row in range(2)}
    assert details == {"No accepted provider proposal", "No current proposal"}

    window.library_page.inventory_table.selectRow(0)
    window._research_paths = ()
    window.identification_controller.start_research_workspace()
    assert "Fingerprint every selected file" in window.research_workspace.status.text()
    with session_factory() as session:
        InventoryRepository(session).mark_fingerprint_ready(
            unresolved,
            fingerprint="research-fingerprint",
            duration_seconds=180.0,
        )
        session.commit()
    window.inventory_model.reload()
    window.library_page.inventory_table.selectRow(0)
    window._research_paths = ()
    window.identification_controller.start_research_workspace()
    assert "Configure online providers" in window.research_workspace.status.text()

    monkeypatch.setattr(window.review_queue_controller, "select_review_path", lambda _path: False)
    window.identification_controller.open_research_proposal(str(unresolved))
    assert window.navigation.currentRow() == Workspace.REVIEW
    window.review_page.lookup_cover_art_button.setEnabled(True)
    monkeypatch.setattr(window.review_queue_controller, "select_review_path", lambda _path: True)
    monkeypatch.setattr(
        window.artwork_lookup_controller, "lookup_selected_cover_art_metadata", lambda: None
    )
    window.identification_controller.open_research_proposal(str(unresolved))
    window.identification_controller._on_identification_failed("synthetic provider failure")
    assert "Research failed" in window.research_workspace.status.text()


def test_artwork_embed_prerequisite_failures_are_audited(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window._safe_mode = True
    window.artwork_apply_controller.begin_artwork_embed()
    window._safe_mode = False
    monkeypatch.setattr(window, "_has_active_job", lambda **_kwargs: True)
    window.artwork_apply_controller.begin_artwork_embed()
    monkeypatch.setattr(window, "_has_active_job", lambda **_kwargs: False)
    window.artwork_apply_controller.begin_artwork_embed()

    window.review_selection.review_path = tmp_path / "song.mp3"
    window.review_selection.candidate_id = "candidate"
    window.artwork_apply_controller.begin_artwork_embed()
    window._user_settings = UserSettings(embed_artwork=True)
    window.artwork_apply_controller.begin_artwork_embed()
    window._user_settings = UserSettings(
        embed_artwork=True,
        backup_directory=str(tmp_path / "backups"),
    )
    window.artwork_apply_controller.begin_artwork_embed()

    events = WorkflowActivityEventStore(session_factory).list_recent(limit=10)
    assert len(events) == 6
    assert {event.event_type for event in events} == {"BLOCKED"}
    assert "select one candidate" in window.review_page.cover_art_metadata_status.text().lower()


def test_workflow_history_and_file_preflight_failures_remain_visible(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    def reject_history(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("history unavailable")

    monkeypatch.setattr(main_window_module.WorkflowActivityEventStore, "append", reject_history)
    operation_id = window._record_workflow_activity(
        operation_kind="metadata_apply",
        event_type="FAILED",
        source_path=tmp_path / "song.mp3",
        message="Apply stopped",
    )
    assert operation_id
    assert "Recording in Activity failed" in window.review_page.review_action_status.toolTip()
    monkeypatch.undo()

    window.review_apply_controller._file_workflow_operation_id = "b" * 32
    monkeypatch.setattr(window, "_has_active_job", lambda **_kwargs: True)
    window.review_apply_controller._start_file_preflight(
        lambda: object(), action="apply", status="Preparing"
    )
    assert window.review_apply_controller._file_workflow_operation_id is None
    assert "another task became active" in window.review_page.review_action_status.text()
    monkeypatch.setattr(window, "_has_active_job", lambda **_kwargs: False)

    window.review_apply_controller._file_workflow_operation_id = "c" * 32
    window.review_apply_controller._file_preflight_action = "apply"
    window.review_apply_controller._on_file_preflight_finished(object())
    assert window.review_apply_controller._file_workflow_operation_id is None
    assert "no usable result" in window.review_page.review_action_status.text()

    window.review_apply_controller._file_workflow_operation_id = "d" * 32
    window.review_apply_controller._file_preflight_action = "bulk_apply"
    window.review_apply_controller._on_file_preflight_failed("synthetic preflight failure")
    assert window.review_apply_controller._file_workflow_operation_id is None
    assert "Bulk Apply unavailable" in window.review_page.review_action_status.text()


def test_artwork_scaling_request_identity_and_approval_restore_paths(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(artwork_max_dimension=300),
    )
    qtbot.addWidget(window)

    with pytest.raises(ValueError, match="could not be decoded"):
        window.artwork_apply_controller._embedded_artwork_for_settings(
            ArtworkImageBytes("https://example.test/bad", "image/png", b"bad", 1, 1)
        )
    small = window.artwork_apply_controller._embedded_artwork_for_settings(
        ArtworkImageBytes("https://example.test/small", "image/png", _ONE_PIXEL_PNG, 1, 1)
    )
    assert small.data == _ONE_PIXEL_PNG

    large_pixmap = QPixmap(512, 320)
    large_pixmap.fill(QColor("#336699"))
    encoded = QByteArray()
    buffer = QBuffer(encoded)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert large_pixmap.save(buffer, "PNG")
    buffer.close()
    scaled = window.artwork_apply_controller._embedded_artwork_for_settings(
        ArtworkImageBytes(
            "https://example.test/large",
            "image/png",
            bytes(encoded.data()),
            512,
            320,
        )
    )
    decoded = QPixmap()
    assert decoded.loadFromData(scaled.data)
    assert max(decoded.width(), decoded.height()) == 300
    jpeg_bytes = QByteArray()
    jpeg_buffer = QBuffer(jpeg_bytes)
    assert jpeg_buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert large_pixmap.save(jpeg_buffer, "JPEG")
    jpeg_buffer.close()
    scaled_jpeg = window.artwork_apply_controller._embedded_artwork_for_settings(
        ArtworkImageBytes(
            "https://example.test/large.jpg",
            "image/jpeg",
            bytes(jpeg_bytes.data()),
            512,
            320,
        )
    )
    assert scaled_jpeg.mime_type == "image/jpeg"

    release_id = "87654321-4321-4321-8321-cba987654321"
    images = tuple(
        CoverArtImage(
            image_id=image_id,
            image_url=f"https://coverartarchive.org/release/{release_id}/{image_id}",
            thumbnail_urls=(),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
        )
        for image_id in (1, 2)
    )
    candidates = (
        ArtworkCandidate(
            image=images[0],
            thumbnail=ArtworkImageBytes(images[0].image_url, "image/png", _ONE_PIXEL_PNG, 1, 1),
        ),
        ArtworkCandidate(image=images[1], thumbnail=None),
    )
    discovery = ArtworkDiscovery(
        release=CoverArtRelease(
            release_id=release_id,
            images=images,
            retrieved_at=datetime(2026, 8, 5, tzinfo=UTC),
            from_cache=False,
        ),
        candidates=candidates,
        context_id="candidate",
    )
    window.artwork_lookup_controller.restore_artwork_selection(
        ArtworkSelectionSnapshot(discovery, candidates[1], None, None)
    )
    assert window.review_page.artwork_thumbnail_list.count() == 2
    assert window.review_page.artwork_thumbnail_list.currentRow() == 1
    assert "1 x 1 px" in window.review_page.artwork_thumbnail_list.item(0).text()
    assert "dimension unavailable" in window.review_page.artwork_thumbnail_list.item(1).text()

    window.review_selection.review_path = tmp_path / "song.mp3"
    window.review_selection.candidate_id = "candidate"
    window.review_selection.cover_art_release_id = release_id
    window._artwork_discovery = discovery
    window.review_selection.artwork_candidate = candidates[1]
    token = ArtworkRequestToken(
        generation=window.review_selection.artwork_generation,
        operation="embed",
        review_path=window.review_selection.review_path,
        review_candidate_id="candidate",
        release_id=release_id,
        image_id=2,
        expected_url=images[1].image_url,
        provider_key=images[1].provider_key,
        provider_name=images[1].provider_name,
        provider_url=images[1].provider_url,
        context_id=discovery.identity,
    )
    window.artwork_lookup_controller._cover_art_request_token = token
    assert window.artwork_lookup_controller._artwork_request_is_current(
        token=token, operation="embed"
    )
    assert not window.artwork_lookup_controller._artwork_request_is_current(
        token=None, operation="embed"
    )
    assert not window.artwork_lookup_controller._artwork_request_is_current(
        token=token, operation="full"
    )

    window._cover_art_operation = "embed"
    window._artwork_workflow_operation_id = "e" * 32
    window.artwork_lookup_controller._on_cover_art_metadata_failed(
        token, "synthetic artwork failure"
    )
    assert window._artwork_workflow_operation_id is None
    assert "candidate and media unchanged" in window.review_page.cover_art_metadata_status.text()
    assert WorkflowActivityEventStore(session_factory).list_recent(limit=1)[0].event_type == (
        "FAILED"
    )

    discovery_token = ArtworkRequestToken(
        generation=window.review_selection.artwork_generation,
        operation="discovery",
        review_path=window.review_selection.review_path,
        review_candidate_id="candidate",
        release_id=release_id,
    )
    window.artwork_lookup_controller._cover_art_request_token = discovery_token
    window._cover_art_operation = "discovery"
    window.artwork_lookup_controller._on_cover_art_metadata_failed(
        discovery_token, "synthetic discovery failure"
    )
    assert window._artwork_discovery is None
    window.artwork_lookup_controller._on_cover_art_metadata_failed(object(), "stale failure")


def test_artwork_gallery_follows_new_best_until_user_pins_a_choice(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    release_id = "87654321-4321-4321-8321-cba987654321"
    weak_image = CoverArtImage(
        image_id=1,
        image_url=f"https://coverartarchive.org/release/{release_id}/1",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=False,
        comment=None,
    )
    best_image = CoverArtImage(
        image_id=2,
        image_url=f"https://coverartarchive.org/release/{release_id}/2",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    weak = ArtworkCandidate(
        image=weak_image,
        thumbnail=ArtworkImageBytes(weak_image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1),
    )
    best = ArtworkCandidate(
        image=best_image,
        thumbnail=ArtworkImageBytes(best_image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1),
    )

    window.artwork_lookup_controller._render_artwork_candidate_gallery((weak,))
    assert window.review_selection.artwork_candidate == weak
    window.artwork_lookup_controller._render_artwork_candidate_gallery((best, weak))
    assert window.review_selection.artwork_candidate == best
    assert window.review_page.artwork_thumbnail_list.currentRow() == 0
    assert window.review_page.artwork_thumbnail_list.property("proposalState") == "pending"
    assert "Proposed cover art" in str(
        window.review_page.artwork_thumbnail_list.item(0).data(Qt.ItemDataRole.AccessibleTextRole)
    )
    assert (
        "safe rendition" not in window.review_page.artwork_thumbnail_list.item(0).text().casefold()
    )

    window._artwork_discovery = ArtworkDiscovery(
        release=None,
        candidates=(best, weak),
        context_id="candidate",
    )
    window.review_page.artwork_thumbnail_list.setCurrentRow(1)
    assert window.review_selection.artwork_candidate == weak
    assert not window.artwork_lookup_controller._artwork_selection_follows_best
    assert "Proposed cover art" in str(
        window.review_page.artwork_thumbnail_list.item(1).data(Qt.ItemDataRole.AccessibleTextRole)
    )
    window.artwork_lookup_controller._render_artwork_candidate_gallery((best, weak))
    assert window.review_selection.artwork_candidate == weak
    assert window.review_page.artwork_thumbnail_list.currentRow() == 1


def test_review_loads_ranked_cover_art_candidates_without_media_write(
    qtbot: object, tmp_path: Path
) -> None:
    release_id = "87654321-4321-4321-8321-cba987654321"
    song = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song, release_id=release_id)
    looked_up: list[str] = []
    release = CoverArtRelease(
        release_id=release_id,
        images=(
            CoverArtImage(
                image_id=100,
                image_url=f"https://coverartarchive.org/release/{release_id}/front",
                thumbnail_urls=(),
                types=("Front",),
                front=True,
                back=False,
                approved=True,
                comment="Front scan",
            ),
            CoverArtImage(
                image_id=200,
                image_url=f"https://coverartarchive.org/release/{release_id}/back",
                thumbnail_urls=(),
                types=("Back",),
                front=False,
                back=True,
                approved=True,
                comment=None,
            ),
        ),
        retrieved_at=datetime(2026, 7, 26, tzinfo=UTC),
        from_cache=False,
    )

    class FakeGateway:
        def release(
            self,
            requested_release_id: str,
            *,
            is_cancelled: object = None,
        ) -> CoverArtRelease:
            del is_cancelled
            looked_up.append(requested_release_id)
            return release

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=True),
        cover_art_gateway_factory=lambda _settings: FakeGateway(),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    lookup = window.findChild(QPushButton, "lookupCoverArtMetadataButton")

    assert lookup.isEnabled()
    lookup.click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: "2 artwork candidates" in window.findChild(QLabel, "coverArtMetadataStatus").text(),
        timeout=30_000,
    )

    assert looked_up == [release_id]
    assert window.findChild(QTableView, "coverArtMetadataTable") is None
    thumbnails = window.findChild(QListWidget, "artworkThumbnailList")
    assert thumbnails.count() == 2
    assert thumbnails.currentRow() == 0
    assert "Front" in thumbnails.item(0).text()
    assert "dimension unavailable" in thumbnails.item(0).text()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.findChild(QPushButton, "viewFullArtworkButton").isEnabled(),
        timeout=30_000,
    )
    assert (
        "coverartarchive.org/release"
        in window.findChild(QLabel, "coverArtMetadataStatus").toolTip()
    )
    progress_panel = window.review_page.cover_art_search_progress
    assert "Search complete" in progress_panel.detail.text()
    assert progress_panel.candidate_count.text() == "2 candidates"
    assert all(row.property("stageState") == "complete" for row in progress_panel._rows.values())
    assert not song.exists()
    assert not window.review_page.apply_file_changes_button.isEnabled()


def test_legacy_compilation_proposal_keeps_primary_approval_actions_and_offers_recheck(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        tmp_path / "Touch - When The Spirit Moves You.mp3",
        title="When The Spirit Moves You",
        artist="Touch",
        album="The Complete Works",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)

    assert window.review_page.review_model.item(0, 6).text() == "Album Recheck Needed"
    assert window.review_page.approve_button.isEnabled()
    assert window.review_page.approve_button.text() == "Approve"
    assert window.review_page.approve_and_apply_button.isEnabled()
    assert window.review_page.approve_and_apply_button.text() == "Approve && Apply"
    assert "recheck recommended" in window.review_page.review_operator_guidance.text().casefold()
    assert window.review_page.recheck_selected_albums_action.isEnabled()

    started: list[tuple[tuple[Path, ...], str]] = []

    def start_recheck(paths: tuple[Path, ...], *, purpose: str = "original albums") -> bool:
        started.append((paths, purpose))
        return True

    monkeypatch.setattr(
        window.review_selection_controller, "start_review_deep_research", start_recheck
    )
    window.review_page.recheck_selected_albums_action.trigger()

    qtbot.waitUntil(lambda: len(started) == 1, timeout=2_000)  # type: ignore[attr-defined]
    assert started == [
        ((tmp_path / "Touch - When The Spirit Moves You.mp3",), "selected original albums")
    ]

    window.review_page.approve_button.click()

    assert window.review_page.review_model.item(0, 6).text() == "Approved"
    assert window.review_page.apply_file_changes_button.isEnabled()


def test_explicit_filename_artist_conflict_is_presented_as_file_name_disagrees(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.ui.review_approvals_controller import ReviewApprovalsController
    from beatneat.ui.review_selection_controller import ReviewSelectionController

    actions: list[str] = []
    monkeypatch.setattr(
        ReviewApprovalsController,
        "approve_selected_candidate",
        lambda self: actions.append("approve"),
    )
    monkeypatch.setattr(
        ReviewSelectionController,
        "research_selected_review_group",
        lambda self: actions.append("research"),
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        tmp_path / "Peter Frampton - Shine On.mp3",
        title="Shine On",
        artist="Jeff Carson",
        album="Jeff Carson",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)

    assert window.review_page.review_model.item(0, 6).text() == "File name disagrees"
    assert window.review_page.review_model.item(0, 0).data(PIPELINE_ROW_TONE_ROLE) == "attention"
    assert "File name disagrees" in window.review_page.review_operator_guidance.text()
    page = window.review_page
    page.filename_disagreement_approve.click()
    page.filename_disagreement_research.click()
    assert actions == ["approve", "research"]
    page.filename_disagreement_keep.click()
    assert page.lock_filename_field_checkbox.isChecked()
    assert "kept when you approve" in page.review_operator_guidance.text()
    assert "kept when you approve" in page.filename_disagreement_keep.toolTip()

    page.approve_button.setEnabled(False)
    page.research_selected_review_action.setEnabled(False)
    window.review_selection_controller.update_review_operator_guidance()
    assert not page.filename_disagreement_approve.isEnabled()
    assert not page.filename_disagreement_research.isEnabled()
    assert page.filename_disagreement_approve.toolTip()
    assert page.filename_disagreement_research.toolTip()


def test_separate_album_recheck_action_recovers_when_another_foreground_task_is_active(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        tmp_path / "collection-risk.mp3",
        title="Original Song",
        artist="Original Artist",
        album="The Platinum Collection",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    monkeypatch.setattr(window, "_reject_start_while_busy", lambda: True)

    window.review_page.recheck_selected_albums_action.trigger()

    assert window.review_page.approve_and_apply_button.text() == "Approve && Apply"
    assert window.review_page.approve_and_apply_button.isEnabled()
    assert window.review_page.review_action_status.text().startswith("Album recheck not started")


def test_album_recheck_progress_survives_a_live_review_refresh(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        tmp_path / "collection-risk.mp3",
        title="Original Song",
        artist="Original Artist",
        album="The Platinum Collection",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    window._review_research_purpose = "selected original albums"
    window.review_page.review_action_status.setText("Album recheck 1 of 1 · Searching MusicBrainz")

    window.review_queue_controller.reload_review_queue()

    assert (
        window.review_page.review_action_status.text()
        == "Album recheck 1 of 1 · Searching MusicBrainz"
    )


def test_unchanged_compilation_album_does_not_block_other_approved_changes(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "Manfred Mann - Blinded By The Light.mp3"
    _, candidate_id = _seed_review_candidate(
        session_factory,
        path,
        title="Blinded by the Light",
        artist="Manfred Mann's Earth Band",
        album="The Best Of Manfred Mann's Earth Band",
        current_album="The Best Of Manfred Mann's Earth Band",
    )
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(path, candidate_id)

    # 0.8.58: every state, so the approved proposal is listed.
    window = MainWindow(session_factory, user_settings=UserSettings(review_start_state="all"))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)

    assert window.review_page.review_model.item(0, 6).text() == "Approved"
    assert "album recheck" not in window.review_page.review_operator_guidance.text().casefold()
    assert window.review_page.apply_file_changes_button.isEnabled()


def test_artwork_search_shows_live_elapsed_queue_while_provider_is_working(
    qtbot: object, tmp_path: Path
) -> None:
    release_id = "87654321-4321-4321-8321-cba987654321"
    song = tmp_path / "slow-artwork.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song, release_id=release_id)
    started = Event()
    finish = Event()

    class SlowGateway:
        def release(
            self,
            requested_release_id: str,
            *,
            is_cancelled: object = None,
        ) -> CoverArtRelease:
            del is_cancelled
            assert requested_release_id == release_id
            started.set()
            assert finish.wait(4)
            return CoverArtRelease(
                release_id=release_id,
                images=(),
                retrieved_at=datetime(2026, 8, 14, tzinfo=UTC),
                from_cache=False,
            )

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=True),
        cover_art_gateway_factory=lambda _settings: SlowGateway(),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)

    window.review_page.lookup_cover_art_button.click()
    assert started.wait(2)
    try:
        active_thread = window._cover_art_thread
        active_cancellation = window._cover_art_cancellation
        assert active_thread is not None
        assert active_cancellation is not None

        window.review_queue_controller.reload_review_queue()

        assert window._cover_art_thread is active_thread
        assert window._cover_art_cancellation is active_cancellation
        assert not active_cancellation.is_cancelled()
        progress_panel = window.review_page.cover_art_search_progress
        qtbot.waitUntil(lambda: progress_panel.elapsed.text() != "0s", timeout=3_000)  # type: ignore[attr-defined]
        statuses = [row.status.text() for row in progress_panel._rows.values()]

        assert not progress_panel.isHidden()
        assert progress_panel.elapsed.text() != "0s"
        assert any(status.startswith("Searching · ") for status in statuses)
    finally:
        finish.set()
        qtbot.waitUntil(lambda: window._cover_art_thread is None, timeout=30_000)  # type: ignore[attr-defined]


def test_artwork_previews_stream_and_remain_ranked_while_search_continues(
    qtbot: object, tmp_path: Path
) -> None:
    release_id = "87654321-4321-4321-8321-cba987654321"
    song = tmp_path / "streamed-artwork.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song, release_id=release_id)
    release_second = Event()
    images = (
        CoverArtImage(
            image_id=1,
            image_url="https://archive.org/download/release/front.png",
            thumbnail_urls=(("1200", "https://archive.org/download/release/front-1200.png"),),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
        ),
        CoverArtImage(
            image_id=2,
            image_url="https://archive.org/download/release/back.png",
            thumbnail_urls=(("250", "https://archive.org/download/release/back-250.png"),),
            types=("Back",),
            front=False,
            back=True,
            approved=False,
            comment=None,
        ),
    )
    release = CoverArtRelease(
        release_id=release_id,
        images=images,
        retrieved_at=datetime(2026, 8, 14, tzinfo=UTC),
        from_cache=False,
    )

    class Gateway:
        def release(self, _release_id: str, *, is_cancelled: object = None) -> CoverArtRelease:
            del is_cancelled
            return release

    class ImageTransport:
        def __init__(self) -> None:
            self.requests = 0

        def send(self, request: HttpRequest) -> HttpResponse:
            self.requests += 1
            if "back-250.png" in request.url:
                assert release_second.wait(4)
            return HttpResponse(
                status=200,
                headers={"content-type": "image/png"},
                body=_ONE_PIXEL_PNG,
                final_url=request.url,
            )

    image_transport = ImageTransport()
    image_client = ArtworkImageClient(
        transport=image_transport,
        rate_limiter=RateLimiter(requests_per_second=1_000),
        url_policy=RedirectPolicy(
            allowed_hosts=frozenset({"archive.org"}),
            maximum_redirects=1,
        ),
    )
    service = ArtworkDiscoveryService(Gateway(), image_client)  # type: ignore[arg-type]
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=True),
        artwork_service_factory=lambda _settings: service,
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    window.review_page.lookup_cover_art_button.click()
    try:
        assert window.review_page.cover_art_metadata_status.textFormat() is Qt.TextFormat.PlainText
        assert window.review_page.proposed_cover_art_preview.textFormat() is Qt.TextFormat.PlainText
        assert window.review_page.proposed_cover_art_status.textFormat() is Qt.TextFormat.PlainText
        assert (
            window.review_page.cover_art_search_progress.detail.textFormat()
            is Qt.TextFormat.PlainText
        )
        assert all(
            row.status.textFormat() is Qt.TextFormat.PlainText
            for row in window.review_page.cover_art_search_progress._rows.values()
        )
        qtbot.waitUntil(  # type: ignore[attr-defined]
            lambda: window.review_page.artwork_thumbnail_list.count() == 1,
            timeout=3_000,
        )
        assert window._cover_art_thread is not None
        assert window.review_page.cover_art_search_progress.candidate_count.text() == "1 preview"
        assert window._artwork_discovery is not None
        assert window._artwork_discovery.candidates[0].image.image_id == 1
        discovery_thread = window._cover_art_thread

        qtbot.mouseDClick(window.review_page.proposed_cover_art_preview, Qt.MouseButton.LeftButton)

        dialog = window.artwork_lookup_controller._artwork_preview_dialog
        assert dialog is not None
        assert dialog.windowTitle() == "Proposed cover art preview"
        assert dialog.findChild(FitPixmapLabel, "fullResolutionArtworkImage") is not None
        assert window._cover_art_thread is discovery_thread
        assert window._cover_art_operation == "discovery"
        assert "search continues" in window.review_page.cover_art_metadata_status.text().casefold()
    finally:
        release_second.set()
        qtbot.waitUntil(  # type: ignore[attr-defined]
            lambda: window._cover_art_thread is None,
            timeout=30_000,
        )

    assert window.review_page.artwork_thumbnail_list.count() == 2, (
        window.review_page.cover_art_metadata_status.text(),
        window.review_page.cover_art_metadata_status.toolTip(),
        window.review_page.cover_art_search_progress.detail.text(),
        image_transport.requests,
    )
    assert window._artwork_discovery is not None
    assert [candidate.image.image_id for candidate in window._artwork_discovery.candidates] == [
        1,
        2,
    ]


def test_review_catalog_only_artwork_preserves_context_and_shows_apple_provenance(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "catalog-only.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        release_id=None,
        artist="Nirvana",
        album="Nevermind",
        title="Smells Like Teen Spirit",
    )
    image_url = "https://is1-ssl.mzstatic.com/image/thumb/Music/example/3000x3000bb.jpg"
    thumbnail_url = "https://is1-ssl.mzstatic.com/image/thumb/Music/example/100x100bb.jpg"
    provider_url = "https://music.apple.com/us/album/nevermind/1440783617"
    image = CoverArtImage(
        image_id=1440783617,
        image_url=image_url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Apple catalog album artwork",
        provider_key="itunes",
        provider_name="Apple iTunes",
        provider_url=provider_url,
    )
    calls: list[tuple[object, ...]] = []

    class Service:
        def discover(
            self,
            release_id: str | None,
            *,
            artist: str | None,
            album: str | None,
            title: str | None,
            context_id: str | None,
        ) -> ArtworkDiscovery:
            calls.append((release_id, artist, album, title, context_id))
            return ArtworkDiscovery(
                release=None,
                candidates=(
                    ArtworkCandidate(
                        image=image,
                        thumbnail=ArtworkImageBytes(
                            thumbnail_url,
                            "image/png",
                            _ONE_PIXEL_PNG,
                            100,
                            100,
                            final_url=thumbnail_url,
                        ),
                    ),
                ),
                context_id=context_id,
                sources=("Apple iTunes",),
            )

        def fetch_full_resolution(
            self, _discovery: ArtworkDiscovery, _candidate: ArtworkCandidate
        ) -> ArtworkImageBytes:
            raise AssertionError("Full image is not fetched until explicitly requested.")

    service = Service()
    factory_on_gui_thread: list[bool] = []
    gui_thread = QThread.currentThread()

    def service_factory(_settings: UserSettings) -> Service:
        factory_on_gui_thread.append(QThread.currentThread() == gui_thread)
        return service

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=True),
        artwork_service_factory=service_factory,
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    lookup = window.findChild(QPushButton, "lookupCoverArtMetadataButton")

    assert lookup.isEnabled()
    lookup.click()
    qtbot.waitUntil(
        lambda: window.findChild(QListWidget, "artworkThumbnailList").count() == 1,
        timeout=30_000,
    )

    assert calls == [(None, "Nirvana", "Nevermind", "Smells Like Teen Spirit", candidate_id)]
    # 0.8.35 (part QB): the lookup's worker builds the service, never the GUI thread.
    assert factory_on_gui_thread == [False]
    assert window.findChild(QTableView, "coverArtMetadataTable") is None
    assert provider_url in window.findChild(QLabel, "coverArtMetadataStatus").toolTip()
    thumbnails = window.findChild(QListWidget, "artworkThumbnailList")
    assert thumbnails.currentRow() == 0
    assert "Apple iTunes" in thumbnails.item(0).text()
    assert "3000 x 3000 px available" in thumbnails.item(0).text()
    assert "100 x 100 px preview" in thumbnails.item(0).text()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.findChild(QPushButton, "viewFullArtworkButton").isEnabled(),
        timeout=30_000,
    )
    assert not song.exists()


def test_changed_album_proposal_automatically_starts_ranked_artwork_discovery(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "album-change.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        artist="Chicago",
        album="Chicago 13",
        title="Alive Again",
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=True),
    )
    qtbot.addWidget(window)
    started: list[tuple[Path | None, str | None]] = []
    monkeypatch.setattr(
        window.artwork_lookup_controller,
        "lookup_selected_cover_art_metadata",
        lambda: started.append(
            (window.review_selection.review_path, window.review_selection.candidate_id)
        ),
    )

    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    qtbot.waitUntil(lambda: bool(started), timeout=2_000)  # type: ignore[attr-defined]

    assert started == [(song.resolve(), candidate_id)]
    assert (
        "best approved high-resolution front cover"
        in window.review_page.cover_art_metadata_status.text()
    )


def test_missing_embedded_art_automatically_starts_ranked_artwork_discovery(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "missing-cover.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        artist="MAGIC!",
        album="Don't Kill the Magic",
        title="Rude",
    )
    # Keep the current album equal to the proposal so missing artwork is the only trigger.
    with session_factory.begin() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Rude",
            artist="MAGIC!",
            album="Don't Kill the Magic",
            album_artist="MAGIC!",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=2014,
            date="2014",
            genre=None,
            artwork_count=0,
            duration_seconds=224.0,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=True),
    )
    qtbot.addWidget(window)
    started: list[tuple[Path | None, str | None]] = []
    monkeypatch.setattr(
        window.artwork_lookup_controller,
        "lookup_selected_cover_art_metadata",
        lambda: started.append(
            (window.review_selection.review_path, window.review_selection.candidate_id)
        ),
    )

    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    qtbot.waitUntil(lambda: bool(started), timeout=2_000)  # type: ignore[attr-defined]

    assert started == [(song.resolve(), candidate_id)]
    assert "missing cover" in window.review_page.cover_art_metadata_status.text().lower()


def test_selected_artwork_is_shown_as_pending_then_approved_beside_current_cover(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "artwork-approval.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        artist="Scandal featuring Patty Smyth",
        album="Warrior",
        title="The Warrior",
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=False),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.show()
    qtbot.wait(0)  # type: ignore[attr-defined]
    window.review_page.review_table.selectRow(0)
    image = CoverArtImage(
        image_id=84,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    candidate = ArtworkCandidate(
        image=image,
        thumbnail=ArtworkImageBytes(image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1),
    )
    window._artwork_discovery = ArtworkDiscovery(
        release=None,
        candidates=(candidate,),
        context_id=candidate_id,
    )

    window.artwork_lookup_controller.on_artwork_candidate_selected(0)
    window.review_selection.artwork_payload = ArtworkImageBytes(
        image.image_url,
        "image/png",
        _ONE_PIXEL_PNG,
        1,
        1,
        final_url=image.image_url,
    )
    window.review_selection.artwork_provenance = ArtworkProvenance(
        provider_key=image.provider_key,
        provider_name=image.provider_name,
        candidate_id=str(image.image_id),
        context_id=candidate_id,
        expected_url=image.image_url,
        final_url=image.image_url,
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )

    proposed = window.findChild(QLabel, "proposedCoverArtPreview")
    assert proposed is not None and proposed.pixmap() is not None
    assert proposed.property("approvalState") == "pending"
    current = window.review_page.current_cover_art_preview
    assert (
        proposed.mapToGlobal(proposed.rect().center()).x()
        > current.mapToGlobal(current.rect().center()).x()
    )

    window.approve_selected_candidate()

    assert proposed.property("approvalState") == "approved"
    assert window.review_page.artwork_thumbnail_list.property("proposalState") == "approved"


def test_approve_and_apply_preserves_selected_artwork_and_starts_apply(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "combined-artwork.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(session_factory, song, title="Reviewed title")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    image = CoverArtImage(
        image_id=85,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    artwork = ArtworkCandidate(image=image, thumbnail=None)
    window._artwork_discovery = ArtworkDiscovery(
        release=None,
        candidates=(artwork,),
        context_id=candidate_id,
    )
    window.review_selection.artwork_candidate = artwork
    window.review_selection.artwork_payload = ArtworkImageBytes(
        image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1, final_url=image.image_url
    )
    window.review_selection.artwork_provenance = ArtworkProvenance(
        provider_key=image.provider_key,
        provider_name=image.provider_name,
        candidate_id=str(image.image_id),
        context_id=candidate_id,
        expected_url=image.image_url,
        final_url=image.image_url,
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )
    started: list[bool] = []
    inventory_reloads: list[None] = []
    review_reloads: list[None] = []
    monkeypatch.setattr(
        window.review_apply_controller, "apply_review_selection", lambda: started.append(True)
    )
    monkeypatch.setattr(window.inventory_model, "reload", lambda: inventory_reloads.append(None))
    monkeypatch.setattr(
        window.review_queue_controller, "reload_review_queue", lambda: review_reloads.append(None)
    )
    window.review_selection_controller.on_review_selection_changed()

    assert window.review_page.approve_and_apply_button.text() == "Approve && Apply"
    assert window.review_page.approve_and_apply_button.isEnabled()
    window.review_page.approve_and_apply_button.click()
    qtbot.waitUntil(lambda: started == [True], timeout=2_000)  # type: ignore[attr-defined]

    assert window.review_selection.artwork_candidate == artwork
    assert window.review_selection.artwork_payload is not None
    assert window.review_page.proposed_cover_art_preview.property("approvalState") == "approved"
    assert inventory_reloads == []
    assert review_reloads == []


def test_approve_and_apply_directly_applies_an_already_approved_selection(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "already-approved.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    window.approve_selected_candidate()
    started: list[bool] = []
    monkeypatch.setattr(
        window.review_apply_controller, "apply_review_selection", lambda: started.append(True)
    )
    window.review_selection_controller.on_review_selection_changed()

    assert window.review_page.approve_and_apply_button.isEnabled()
    window.review_page.approve_and_apply_button.click()
    qtbot.waitUntil(lambda: started == [True], timeout=2_000)  # type: ignore[attr-defined]


def test_approve_and_apply_paints_acceptance_before_durable_approval(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "immediate-approval-feedback.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song, title="Reviewed title")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    window.review_selection_controller.on_review_selection_changed()
    observed: list[tuple[str, object]] = []

    def observe_feedback(*, refresh_models: bool, then: object = None) -> bool:
        assert not refresh_models
        observed.append(
            (
                window.review_page.review_action_status.text(),
                window.review_page.proposed_title_value.property("approved"),
            )
        )
        return False

    monkeypatch.setattr(
        window.review_approvals_controller, "approve_selected_candidates", observe_feedback
    )

    window.review_page.approve_and_apply_button.click()

    assert observed == [
        (
            "Approve & Apply accepted.",
            True,
        )
    ]


def test_approve_and_apply_never_exposes_an_unrelated_selection_during_sorted_refresh(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The approval refresh is atomic before Apply advances to the next work item."""
    touch = tmp_path / "Touch - When the spirit moves you.mp3"
    working = tmp_path / "Bloodrock - DOA ( long cut ).mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, touch, title="When the Spirit Moves You")
    _seed_review_candidate(session_factory, working, title="D.O.A.")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    touch_row = next(
        row
        for row in range(window.review_page.review_model.rowCount())
        if Path(window.review_queue_controller.review_item_at_row(row).path) == touch
    )
    window.review_page.review_table.selectRow(touch_row)
    window.approve_selected_candidate()
    window.review_page.review_table.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    working_row = next(
        row
        for row in range(window.review_page.review_model.rowCount())
        if Path(window.review_queue_controller.review_item_at_row(row).path) == working
    )
    window.review_page.review_table.selectRow(working_row)

    observed_paths: list[Path] = []

    def record_selection() -> None:
        selected = window.review_page.review_table.selectionModel().selectedRows()
        if selected:
            observed_paths.append(
                Path(window.review_queue_controller.review_item_at_row(selected[0].row()).path)
            )

    window.review_page.review_table.selectionModel().selectionChanged.connect(record_selection)
    started: list[Path] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "apply_review_selection",
        lambda: started.extend(
            target.path for target in window.review_approvals_controller.selected_review_targets()
        ),
    )

    window.review_page.approve_and_apply_button.click()
    qtbot.waitUntil(lambda: started == [working], timeout=2_000)  # type: ignore[attr-defined]

    assert touch not in observed_paths


def test_apply_completion_never_renders_state_sorted_row_zero_before_continuation(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Applied-state resort and next-row continuation are one visible transition."""
    touch = tmp_path / "Touch - When the spirit moves you.mp3"
    working = tmp_path / "Bloodrock - DOA ( long cut ).mp3"
    following = tmp_path / "ZZ Top - Next Track.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, touch_candidate_id = _seed_review_candidate(
        session_factory, touch, title="When the Spirit Moves You"
    )
    _, working_candidate_id = _seed_review_candidate(session_factory, working, title="D.O.A.")
    _seed_review_candidate(session_factory, following, title="Next Track")
    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidate(touch, touch_candidate_id)
        touch_decision = review.get_approved_decision(touch, touch_candidate_id)
        assert touch_decision is not None
        review.mark_decision_applied(touch, decision_id=touch_decision.id)

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    working_row = next(
        row
        for row in range(window.review_page.review_model.rowCount())
        if Path(window.review_queue_controller.review_item_at_row(row).path) == working
    )
    window.review_page.review_table.selectRow(working_row)
    window.review_queue_controller.capture_review_continuation()
    window.approve_selected_candidate()

    rendered_paths: list[Path] = []
    original_show = window.review_selection_controller.show_review_candidate

    def record_render(item: ReviewQueueItem, candidate: CandidateRecord) -> None:
        rendered_paths.append(Path(item.path))
        original_show(item, candidate)

    monkeypatch.setattr(window.review_selection_controller, "show_review_candidate", record_render)
    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        working_decision = review.get_approved_decision(working, working_candidate_id)
        assert working_decision is not None
        review.mark_decision_applied(working, decision_id=working_decision.id)

    window.review_queue_controller.reload_review_queue(
        defer_selection_render=True,
        restore_selection=False,
    )
    assert window.review_page.review_table.selectionModel().selectedRows() == []
    window.review_queue_controller.continue_review_after_apply()

    assert rendered_paths == [following]
    selected = window.review_page.review_table.selectionModel().selectedRows()
    assert len(selected) == 1
    assert (
        Path(window.review_queue_controller.review_item_at_row(selected[0].row()).path) == following
    )


def test_real_apply_completion_keeps_the_pre_captured_next_track_selected(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The complete worker callback chain must not follow the row that just changed state."""

    library = tmp_path / "library"
    library.mkdir()
    songs = tuple(library / name for name in ("first.mp3", "second.mp3", "third.mp3"))
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    for index, song in enumerate(songs, start=1):
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[f"Old title {index}"]))
        tags.add(TPE1(encoding=3, text=["Old artist"]))
        tags.save(song, v2_version=3)
        song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
        _seed_review_candidate(
            session_factory,
            song,
            title=f"Reviewed title {index}",
            artist="Reviewed artist",
            album=f"Reviewed album {index}",
            release_id=f"reviewed-album-{index}",
        )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template="{artist} - {title}.mp3",
            backup_directory=str(tmp_path / "backups"),
            # 0.7.71 (part D): Apply embeds the selected cover only while embedding is on.
            embed_artwork=True,
        ),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    second_row = next(
        row
        for row in range(window.review_page.review_model.rowCount())
        if Path(window.review_queue_controller.review_item_at_row(row).path) == songs[1]
    )
    window.review_page.review_table.selectRow(second_row)
    selected_candidate = window.review_selection.candidates[0]
    image = CoverArtImage(
        image_id=1,
        image_url="https://coverartarchive.org/release/reviewed-album-2/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    artwork_candidate = ArtworkCandidate(
        image=image,
        thumbnail=ArtworkImageBytes(image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1),
    )
    window.artwork_lookup_controller.restore_artwork_selection(
        ArtworkSelectionSnapshot(
            ArtworkDiscovery(
                release=CoverArtRelease(
                    release_id="reviewed-album-2",
                    images=(image,),
                    retrieved_at=datetime(2026, 8, 25, tzinfo=UTC),
                    from_cache=False,
                ),
                candidates=(artwork_candidate,),
                context_id=selected_candidate.id,
            ),
            artwork_candidate,
            ArtworkImageBytes(image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1),
            ArtworkProvenance(
                provider_key="coverartarchive",
                provider_name="Cover Art Archive",
                candidate_id="1",
                context_id=selected_candidate.id,
                expected_url=image.image_url,
                final_url=image.image_url,
                payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
            ),
        )
    )
    window.review_page.approve_button.click()
    selected_after_approval = window.review_page.review_table.selectionModel().selectedRows()
    assert len(selected_after_approval) == 1
    assert (
        Path(
            window.review_queue_controller.review_item_at_row(selected_after_approval[0].row()).path
        )
        == songs[1]
    )
    expected_next = window.review_queue_controller.make_review_continuation()
    assert expected_next is not None and expected_next.next_path is not None
    applied_target = library / "Reviewed artist - Reviewed title 2.mp3"

    window.review_page.apply_file_changes_button.click()
    # Metadata completion starts a separate artwork transaction. Its exclusive source
    # handle must be closed before this assertion opens the target on Windows.
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            window._cover_art_thread is None
            and window._file_preflight_thread is None
            and window._file_mutation_thread is None
            and window._artwork_preflight_thread is None
            and window._artwork_mutation_thread is None
            and applied_target.exists()
            and ID3(applied_target).getall("TIT2")[0].text[0] == "Reviewed title 2"
            and bool(ID3(applied_target).getall("APIC"))
        ),
        timeout=60_000,
    )
    qtbot.wait(100)  # type: ignore[attr-defined]

    selected = window.review_page.review_table.selectionModel().selectedRows()
    assert len(selected) == 1
    assert (
        Path(window.review_queue_controller.review_item_at_row(selected[0].row()).path).absolute()
        == expected_next.next_path
    )


def test_immediate_queued_apply_keeps_the_selected_row_when_it_finishes(
    qtbot: object, tmp_path: Path
) -> None:
    """A queued write leaves the selection in place even if that row is still selected."""
    from beatneat.db.models import InventoryRecordModel

    songs = tuple(tmp_path / name for name in ("first.mp3", "second.mp3", "third.mp3"))
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    candidate_ids: dict[Path, str] = {}
    for index, song in enumerate(songs, start=1):
        _, candidate_ids[song] = _seed_review_candidate(
            session_factory,
            song,
            title=f"Title {index}",
        )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(apply_changes_immediately=True, review_start_state="all"),
    )
    qtbot.addWidget(window)
    window.review_page.review_table.sortByColumn(6, Qt.SortOrder.DescendingOrder)
    second_row = next(
        row
        for row in range(window.review_page.review_model.rowCount())
        if Path(window.review_queue_controller.review_item_at_row(row).path) == songs[1]
    )
    window.review_page.review_table.selectRow(second_row)
    window.review_page.approve_button.click()
    window._file_mutation_thread = QThread(window)
    window.review_page.apply_file_changes_button.click()
    assert len(window.review_apply_controller._queued_review_applies) == 1
    queued = window.review_apply_controller._queued_review_applies.pop()
    assert queued.target.path == songs[1]
    window._file_mutation_thread = None

    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        decision = review.get_approved_decision(songs[1], candidate_ids[songs[1]])
        assert decision is not None
        review.mark_decision_applied(songs[1], decision_id=decision.id)
        inventory = session.get(InventoryRecordModel, decision.inventory_record_id)
        assert inventory is not None
        inventory.review_state = ReviewState.NOT_READY.value
    window.review_apply_controller._file_mutation_action = "queued_apply"
    window.review_apply_controller._on_file_mutation_finished(
        QueuedReviewApplyResult(
            path=songs[1],
            result={"backup_retained": True},
        )
    )
    qtbot.wait(50)  # type: ignore[attr-defined]

    selected = window.review_page.review_table.selectionModel().selectedRows()
    assert len(selected) == 1
    assert (
        Path(window.review_queue_controller.review_item_at_row(selected[0].row()).path).absolute()
        == songs[1]
    )


def test_review_reload_does_not_render_top_row_while_selected_path_leaves_projection(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A rebuild clears a removed selection atomically instead of flashing row zero."""
    touch = tmp_path / "Touch - When the spirit moves you.mp3"
    working = tmp_path / "Bloodrock - DOA ( long cut ).mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, touch, title="When the Spirit Moves You")
    _seed_review_candidate(session_factory, working, title="D.O.A.")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    working_row = next(
        row
        for row in range(window.review_page.review_model.rowCount())
        if Path(window.review_queue_controller.review_item_at_row(row).path) == working
    )
    window.review_page.review_table.selectRow(working_row)

    rendered_paths: list[Path] = []
    original_show = window.review_selection_controller.show_review_candidate

    def record_render(item: ReviewQueueItem, candidate: CandidateRecord) -> None:
        rendered_paths.append(Path(item.path))
        original_show(item, candidate)

    monkeypatch.setattr(window.review_selection_controller, "show_review_candidate", record_render)
    window.review_page.review_search_box.blockSignals(True)
    window.review_page.review_search_box.setText("Touch")
    window.review_page.review_search_box.blockSignals(False)

    window.review_queue_controller.reload_review_queue()

    assert touch not in rendered_paths
    assert window.review_selection.review_path is None


@pytest.mark.parametrize("another_job", [False, True], ids=["cover-only", "cover-and-plex"])
def test_approve_and_apply_cancels_remaining_artwork_search_then_continues(
    qtbot: object, tmp_path: Path, another_job: bool
) -> None:
    from beatneat.audio.synthetic_media import write_mp2
    from beatneat.db.models import InventoryRecordModel

    library = tmp_path / "library"
    library.mkdir()
    song = write_mp2(
        library / "search-then-combined-apply.mp3",
        layer=3,
        tags={"title": "Old title", "artist": "Old artist"},
    )
    original = song.read_bytes()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    inventory_id, candidate_id = _seed_review_candidate(
        session_factory, song, title="Reviewed title"
    )
    source_stat = song.stat()
    with session_factory.begin() as session:
        inventory = session.get(InventoryRecordModel, inventory_id)
        assert inventory is not None
        inventory.size_bytes = source_stat.st_size
        inventory.modified_time_ns = source_stat.st_mtime_ns
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="keep_current",
            backup_directory=str(tmp_path / "backups"),
            online_lookup_enabled=False,
            apply_changes_immediately=True,
        ),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    cancellation = ScanCancellationToken()
    window._cover_art_thread = QThread(window)
    window._cover_art_operation = "discovery"
    window._cover_art_cancellation = cancellation
    window.artwork_lookup_controller._cover_art_request_token = ArtworkRequestToken(
        generation=0,
        operation="discovery",
        review_path=song,
        review_candidate_id=candidate_id,
        release_id=None,
    )

    def approval_saved() -> bool:
        with session_factory() as session:
            return (
                IdentificationReviewRepository(session).get_approved_decision(song, candidate_id)
                is not None
            )

    def tags_applied() -> bool:
        with contextlib.suppress(OSError, MutagenError):
            return ID3(song)["TIT2"].text == ["Reviewed title"]
        return False

    def search_cancelled() -> None:
        assert cancellation.is_cancelled(), window.review_page.review_action_status.text()

    if another_job:
        window.plex_sync_controller.sync_job.thread = QThread(window)
    try:
        window.review_page.approve_and_apply_button.click()
        qtbot.waitUntil(approval_saved, timeout=15_000)  # type: ignore[attr-defined]
        if another_job:
            assert not cancellation.is_cancelled()
            assert "Syncing Plex" in window.review_page.review_action_status.text()
            window.plex_sync_controller.sync_job.thread = None

        qtbot.waitUntil(search_cancelled, timeout=15_000)  # type: ignore[attr-defined]
        assert window._queued_approve_and_apply_after_artwork_discovery is not None
        assert "artwork search stops" in window.review_page.review_action_status.text()
        window.review_approvals_controller.approve_and_apply_selected()
        assert len(window.review_apply_controller._queued_review_actions) == 1
        assert song.read_bytes() == original

        window.artwork_lookup_controller._finalize_cover_art_thread_finished()
        qtbot.waitUntil(tags_applied, timeout=30_000)  # type: ignore[attr-defined]
        qtbot.waitUntil(  # type: ignore[attr-defined]
            lambda: window._file_mutation_thread is None, timeout=15_000
        )
        assert window._queued_approve_and_apply_after_artwork_discovery is None
    finally:
        window.plex_sync_controller.sync_job.thread = None
        window._cover_art_thread = None
        window._cover_art_cancellation = None
        window.close()


def test_double_clicking_proposed_artwork_opens_the_full_preview(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "proposed-artwork-preview.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(session_factory, song)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=False),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    image = CoverArtImage(
        image_id=85,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    candidate = ArtworkCandidate(
        image=image,
        thumbnail=ArtworkImageBytes(image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1),
    )
    window._artwork_discovery = ArtworkDiscovery(
        release=None,
        candidates=(candidate,),
        context_id=candidate_id,
    )
    window.artwork_lookup_controller.on_artwork_candidate_selected(0)
    operations: list[str] = []
    monkeypatch.setattr(
        window.artwork_lookup_controller,
        "start_selected_artwork_fetch",
        lambda operation: operations.append(operation),
    )

    proposed = window.findChild(InteractiveArtworkLabel, "proposedCoverArtPreview")
    assert proposed is not None and proposed.isEnabled()
    qtbot.mouseDClick(proposed, Qt.MouseButton.LeftButton)

    assert operations == ["full"]


def test_multi_selection_does_not_start_background_artwork_that_blocks_bulk_apply(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    for name in ("one.mp3", "two.mp3"):
        _seed_review_candidate(
            session_factory,
            tmp_path / name,
            artist="Genesis",
            album="We Can't Dance",
            title=name.removesuffix(".mp3"),
        )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=True),
    )
    qtbot.addWidget(window)
    started: list[Path | None] = []
    monkeypatch.setattr(
        window.artwork_lookup_controller,
        "lookup_selected_cover_art_metadata",
        lambda: started.append(window.review_selection.review_path),
    )

    window.navigation.setCurrentRow(Workspace.REVIEW)
    selection = window.review_page.review_table.selectionModel()
    selection.select(
        window.review_page.review_model.index(0, 0),
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )
    selection.select(
        window.review_page.review_model.index(1, 0),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )
    qtbot.wait(700)  # type: ignore[attr-defined]

    assert sorted(index.row() for index in selection.selectedRows()) == [0, 1]
    assert started == []
    cancellation = ScanCancellationToken()
    window._cover_art_thread = QThread(window)
    window._cover_art_operation = "discovery"
    window._cover_art_cancellation = cancellation
    window.review_selection_controller.update_file_write_actions()

    assert not window.review_page.apply_file_changes_button.isEnabled()
    assert window.review_page.approve_and_apply_button.isEnabled()
    window.review_apply_controller.bulk_apply_selected_file_changes()

    assert cancellation.is_cancelled()
    assert window._queued_bulk_apply_after_artwork_discovery is True
    assert "start automatically" in window.review_page.review_action_status.text()
    window._cover_art_thread = None


def test_bulk_apply_cancels_and_queues_an_active_background_artwork_discovery(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    cancellation = ScanCancellationToken()
    window._cover_art_thread = QThread(window)
    window._cover_art_operation = "discovery"
    window._cover_art_cancellation = cancellation

    window.review_apply_controller.bulk_apply_selected_file_changes()

    assert cancellation.is_cancelled()
    assert window._queued_bulk_apply_after_artwork_discovery is True
    assert "start automatically" in window.review_page.review_action_status.text()
    window._cover_art_thread = None


def test_find_cover_art_joins_provider_buttons_and_status_moves_into_progress_panel(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        tmp_path / "compact-artwork-actions.mp3",
        album="Original album",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    window.show()
    # 0.8.5: the provider buttons and the artwork search sit in the evidence drawer.
    window.review_workspace.set_evidence_visible(True)
    qtbot.wait(0)  # type: ignore[attr-defined]

    discogs = window.review_page.search_discogs_button
    lookup = window.review_page.lookup_cover_art_button
    assert lookup.parentWidget() is discogs.parentWidget()
    assert lookup.geometry().left() >= discogs.geometry().right()
    assert abs(lookup.geometry().center().y() - discogs.geometry().center().y()) <= 2
    assert window.review_page.cover_art_metadata_status.isHidden()
    assert not window.review_page.cover_art_search_progress.isHidden()
    assert (
        window.review_page.cover_art_metadata_status.text()
        in window.review_page.cover_art_search_progress.detail.text()
    )


def test_embed_fetches_full_artwork_automatically_without_opening_preview(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    release_id = "87654321-4321-4321-8321-cba987654321"
    song = tmp_path / "music" / "auto-fetch.mp3"
    song.parent.mkdir()
    tags = ID3()
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song, release_id=release_id)
    image = CoverArtImage(
        image_id=7,
        image_url=f"https://coverartarchive.org/release/{release_id}/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    candidate = ArtworkCandidate(image=image, thumbnail=None)
    discovery = ArtworkDiscovery(
        release=CoverArtRelease(
            release_id=release_id,
            images=(image,),
            retrieved_at=datetime(2026, 8, 4, tzinfo=UTC),
            from_cache=False,
        ),
        candidates=(candidate,),
    )

    class Service:
        def fetch_full_resolution(
            self, _discovery: ArtworkDiscovery, _candidate: ArtworkCandidate
        ) -> ArtworkImageBytes:
            return ArtworkImageBytes(
                image.image_url,
                "image/png",
                _ONE_PIXEL_PNG,
                1,
                1,
                final_url=image.image_url,
            )

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            online_lookup_enabled=True,
            embed_artwork=True,
            backup_directory=str(tmp_path / "backups"),
        ),
        artwork_service_factory=lambda _settings: Service(),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    window.review_selection.artwork_candidate = candidate
    window._artwork_discovery = ArtworkDiscovery(
        release=discovery.release,
        candidates=discovery.candidates,
        context_id=window.review_selection.candidate_id,
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    window.artwork_lookup_controller.update_artwork_write_actions()

    window.findChild(QPushButton, "embedSelectedArtworkButton").click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            window._cover_art_thread is None
            and window._artwork_preflight_thread is None
            and window._artwork_mutation_thread is None
            and bool(ID3(song).getall("APIC"))
            and ID3(song).getall("APIC")[0].data == _ONE_PIXEL_PNG
        ),
        timeout=60_000,
    )

    assert window.artwork_lookup_controller._artwork_preview_dialog is None
    assert ID3(song).getall("APIC")[0].data == _ONE_PIXEL_PNG, (
        window.review_page.cover_art_metadata_status.text(),
        window.review_page.cover_art_metadata_status.toolTip(),
    )
    assert window.review_page.current_cover_art_preview.pixmap() is not None
    assert window.review_page.review_model.rowCount() == 1
    assert window.review_selection.review_path == song.resolve()
    assert [
        index.row() for index in window.review_page.review_table.selectionModel().selectedRows()
    ] == [0]
    assert any(
        event.transaction_kind == "artwork_apply" and event.event_type == "COMMITTED"
        for event in ArtworkTransactionEventStore(session_factory).list_recent(limit=20)
    )
    window.navigation.setCurrentRow(Workspace.HISTORY)
    assert window.history_controller.artwork_transaction_model.rowCount() > 0
    window.job_surface_controller.refresh_job_drawer()
    assert any(
        window.job_surface_controller.job_model.item(row, 0).text().startswith("Artwork")
        for row in range(window.job_surface_controller.job_model.rowCount())
    )


def test_apply_keeps_the_exact_persisted_inventory_path_through_authorization(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A filesystem alias must leave the Review source and backup spelling intact."""

    library = tmp_path / "library"
    song = library / "reviewed.mp3"
    library.mkdir()
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    _seed_review_candidate(
        session_factory,
        song,
        title="Applied title",
        artist="Applied artist",
        album="Applied album",
    )
    before = song.read_bytes()
    backup = tmp_path / "backups"
    entered = tmp_path / "unused" / ".." / "backups"
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="keep_current",
            backup_directory=str(entered),
        ),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    apply_button = _approve_current_review_for_apply(window)
    real_resolve = Path.resolve
    unexpected_alias = tmp_path / "canonicalized-elsewhere" / song.name
    backup_alias = tmp_path / "alternate-recovery-spelling"
    backup_alias.mkdir()

    def aliasing_resolve(path: Path, strict: bool = False) -> Path:
        if path == song:
            return unexpected_alias
        if path == entered:
            return backup_alias
        return real_resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", aliasing_resolve)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    apply_button.click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=60_000,
    )

    assert str(ID3(song).get("TIT2")) == "Applied title", (
        window.review_page.review_action_status.text(),
        window.review_page.review_action_status.toolTip(),
    )
    committed = next(
        event
        for event in FileTransactionEventStore(session_factory).list_recent(limit=20)
        if event.transaction_kind == "file_apply" and event.event_type == "COMMITTED"
    )
    saved = Path(str(committed.payload["backup"]))
    assert saved.parent.parent == backup
    assert saved.read_bytes() == before
    assert not tuple(backup_alias.iterdir())
    assert window.review_page.current_title_value.text() == "Applied title"
    assert window.history_controller.file_transaction_model.rowCount() > 0


def test_history_recovery_attention_explains_and_highlights_exact_current_operations(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    report = RecoveryAttentionReport(
        (
            RecoveryAttention(
                category="file",
                operation_id="a" * 32,
                transaction_kind="file_apply",
                event_type="PROJECTION_INTENT",
                stage="Inventory projection blocked",
                severity="attention",
                occurred_at=datetime(2026, 8, 19, 12, tzinfo=UTC),
                path="C:/Music/Artist - Song.mp3",
                detail="The file write is durable but inventory projection is blocked.",
                affected_paths=("C:/Music/Artist - Song.mp3",),
                resolution_options=("reconcile_inventory", "open_in_review"),
            ),
            RecoveryAttention(
                category="artwork",
                operation_id="b" * 32,
                transaction_kind="artwork_apply",
                event_type="RECOVERY_REQUIRED",
                stage="Recovery required",
                severity="failure",
                occurred_at=datetime(2026, 8, 19, 11, tzinfo=UTC),
                path="C:/Music/Other.mp3",
                detail="The latest filesystem state could not be classified safely.",
                affected_paths=("C:/Music/Other.mp3",),
                resolution_options=("open_in_review",),
            ),
        )
    )

    window.history_controller.render_recovery_attention(report)

    assert not window.history_controller.recovery_attention_banner.isHidden()
    assert (
        "2 current transactions need attention"
        in window.history_controller.recovery_attention_banner_text.text()
    )
    assert window.history_controller.recovery_attention_model.rowCount() == 2
    assert (
        window.history_controller.recovery_attention_model.item(0, 1).text()
        == "Inventory projection blocked"
    )
    for row in range(window.history_controller.recovery_attention_model.rowCount()):
        backgrounds = [
            window.history_controller.recovery_attention_model.item(row, column).data(
                Qt.ItemDataRole.BackgroundRole
            )
            for column in range(window.history_controller.recovery_attention_model.columnCount())
        ]
        # 0.8.36 (part RD): neutral rows (TrackTable); the Event column says what happened.
        assert all(color is None for color in backgrounds)
    window.history_controller.history_workspace.open_recovery_attention_button.click()
    assert (
        window.history_controller.history_tabs.currentWidget()
        is window.history_controller.history_workspace.recovery_attention_tab
    )

    first = window.history_controller.recovery_attention_model.index(0, 0)
    second = window.history_controller.recovery_attention_model.index(1, 0)
    selection = window.history_controller.recovery_attention_table.selectionModel()
    selection.select(
        first,
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )
    selection.select(
        second,
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )

    assert (
        window.history_controller.open_recovery_items_in_review_button.text()
        == "Open in Review (2)"
    )
    assert (
        window.history_controller.reconcile_recovery_inventory_button.text()
        == "Reconcile inventory (1)"
    )
    assert window.history_controller.open_recovery_items_in_review_button.isEnabled()
    assert window.history_controller.reconcile_recovery_inventory_button.isEnabled()
    assert "without writing media" in window.history_controller.recovery_resolution_guidance.text()


def test_startup_recovery_notice_opens_exact_recovery_attention_tab(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    report = RecoveryAttentionReport(
        (
            RecoveryAttention(
                category="file",
                operation_id="c" * 32,
                transaction_kind="file_apply",
                event_type="PROJECTION_INTENT",
                stage="Inventory projection blocked",
                severity="attention",
                occurred_at=datetime(2026, 8, 19, 12, tzinfo=UTC),
                path="C:/Music/Artist - Song.mp3",
                detail="The verified write is durable but inventory projection is blocked.",
            ),
        )
    )

    window.show_transaction_recovery_notice(report)
    # 0.8.15: a banner with Open in Activity (no box).
    banner = window.banners.banner("transaction-recovery")
    assert banner is not None and not window._operation_message_boxes
    assert banner.title() == "Transaction recovery needs attention"
    open_button = next(
        button for button in banner.action_buttons() if button.text() == "Open in Activity"
    )

    open_button.click()

    assert window.navigation.currentRow() == Workspace.HISTORY
    assert (
        window.history_controller.history_tabs.currentWidget()
        is window.history_controller.history_workspace.recovery_attention_tab
    )
    banner.dismiss()


def test_history_transaction_tables_fill_tabs_and_expose_restart_safe_undo(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    assert window.history_controller.artwork_transaction_table.maximumHeight() == 16_777_215
    assert window.history_controller.file_transaction_table.maximumHeight() == 16_777_215
    assert window.history_controller.bulk_file_transaction_table.maximumHeight() == 16_777_215
    assert not window.history_controller.undo_artwork_transaction_button.isEnabled()
    assert not window.history_controller.undo_file_transaction_button.isEnabled()
    assert not window.history_controller.undo_bulk_file_transaction_button.isEnabled()
    assert "verified" in window.history_controller.undo_artwork_transaction_button.toolTip()
    assert "backup" in window.history_controller.undo_artwork_transaction_button.toolTip()
    assert "verified" in window.history_controller.undo_file_transaction_button.toolTip()


def test_artwork_authorization_failure_is_visible_and_recorded(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "song.mp3"
    tags = ID3()
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            embed_artwork=True,
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    candidate_id = window.review_selection.candidate_id
    assert candidate_id is not None
    image = CoverArtImage(
        image_id=91,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    window.review_selection.artwork_candidate = ArtworkCandidate(image=image, thumbnail=None)
    window.review_selection.artwork_payload = ArtworkImageBytes(
        url=image.image_url,
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
        width=1,
        height=1,
        final_url=image.image_url,
    )
    window.review_selection.artwork_provenance = ArtworkProvenance(
        provider_key=image.provider_key,
        provider_name=image.provider_name,
        candidate_id=str(image.image_id),
        context_id=candidate_id,
        expected_url=image.image_url,
        final_url=image.image_url,
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    def fail_authorization(*_args: object, **_kwargs: object) -> None:
        raise ValueError("synthetic exact authorization mismatch")

    monkeypatch.setattr(ArtworkAuthorizationRepository, "authorize", fail_authorization)
    visible_warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window,
        "_show_operation_warning",
        lambda title, message: visible_warnings.append((title, message)),
    )
    monkeypatch.setattr(
        window.artwork_apply_controller,
        "_start_artwork_preflight",
        lambda action: window.artwork_apply_controller._on_artwork_preflight_finished(action()),
    )
    window.artwork_lookup_controller.update_artwork_write_actions()

    window.review_page.embed_selected_artwork_button.click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._artwork_preflight_thread is None and bool(visible_warnings),
        timeout=60_000,
    )

    assert visible_warnings == [
        (
            "Artwork replacement unavailable",
            "The artwork was not changed.\n\nsynthetic exact authorization mismatch",
        )
    ]
    assert ID3(song).getall("APIC")[0].data == b"old-art"
    latest = WorkflowActivityEventStore(session_factory).list_recent(limit=1)[0]
    assert latest.operation_kind == "artwork_embed"
    assert latest.event_type == "FAILED"
    assert "authorization mismatch" in latest.message
    assert window.history_controller.operation_history_model.rowCount() > 0


@pytest.mark.parametrize("keep", [True, False])
def test_previewed_artwork_can_be_embedded_and_undone_through_verified_backup(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keep: bool
) -> None:
    release_id = "87654321-4321-4321-8321-cba987654321"
    song = tmp_path / "music" / "song.mp3"
    song.parent.mkdir()
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Current title"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    original = song.read_bytes()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song, release_id=release_id)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            online_lookup_enabled=True,
            embed_artwork=True,
            confirm_artwork_replacement=True,
            backup_strategy="full_file" if keep else "database_history",
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    refresh_receipts: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        window, "queue_media_server_refresh", refresh_receipts.append, raising=False
    )
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    _approve_current_review_for_apply(window)
    image = CoverArtImage(
        image_id=1,
        image_url=f"https://coverartarchive.org/release/{release_id}/front",
        thumbnail_urls=(("1200", f"https://coverartarchive.org/release/{release_id}/front-1200"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    selected_candidate = ArtworkCandidate(image=image, thumbnail=None)
    window.review_selection.artwork_candidate = selected_candidate
    window._artwork_discovery = ArtworkDiscovery(
        release=CoverArtRelease(
            release_id=release_id,
            images=(image,),
            retrieved_at=datetime(2026, 7, 29, tzinfo=UTC),
            from_cache=False,
        ),
        candidates=(selected_candidate,),
        context_id=window.review_selection.candidate_id,
    )
    assert window.review_selection.review_path is not None
    assert window.review_selection.candidate_id is not None
    assert window.review_selection.cover_art_release_id is not None
    artwork_context_id = window.review_selection.candidate_id
    window._cover_art_operation = "full"
    window.artwork_lookup_controller._cover_art_request_token = ArtworkRequestToken(
        generation=window.review_selection.artwork_generation,
        operation="full",
        review_path=window.review_selection.review_path,
        review_candidate_id=window.review_selection.candidate_id,
        release_id=window.review_selection.cover_art_release_id,
        image_id=image.image_id,
        expected_url=image.image_url,
        provider_key=image.provider_key,
        provider_name=image.provider_name,
        provider_url=image.provider_url,
        context_id=artwork_context_id,
    )
    window.artwork_lookup_controller._on_full_artwork_finished(
        window.artwork_lookup_controller._cover_art_request_token,
        ArtworkImageBytes(
            url=image.image_url,
            content_type="image/png",
            data=_ONE_PIXEL_PNG,
            width=1,
            height=1,
            final_url=image.image_url,
        ),
    )

    embed = window.findChild(QPushButton, "embedSelectedArtworkButton")
    assert embed.isEnabled()
    confirmations: list[str] = []

    def confirm(
        _parent: object,
        _title: str,
        message: str,
        _buttons: object,
        _default: object,
    ) -> QMessageBox.StandardButton:
        confirmations.append(message)
        window._user_settings = window._user_settings.model_copy(
            update={"backup_strategy": "database_history" if keep else "full_file"}
        )
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    real_inspect = artwork_apply_controller.inspect_media
    inspection_started = Event()
    release_inspection = Event()

    def delayed_inspect(path: Path):  # type: ignore[no-untyped-def]
        inspection_started.set()
        # Released only after the click returned (a click that inspected on the GUI thread
        # would wait here in vain and the embed would fail).
        assert release_inspection.wait(10)
        return real_inspect(path)

    monkeypatch.setattr(artwork_apply_controller, "inspect_media", delayed_inspect)
    embed.click()
    qtbot.waitUntil(inspection_started.is_set, timeout=30_000)  # type: ignore[attr-defined]
    # 0.7.62: the click returned while the preflight inspection is still held by its worker
    # (deterministic, instead of a wall-clock bound).
    assert getattr(window, "_artwork_preflight_thread", None) is not None
    assert not ID3(song).getall("APIC") or ID3(song).getall("APIC")[0].data != _ONE_PIXEL_PNG
    release_inspection.set()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            getattr(window, "_artwork_preflight_thread", None) is None
            and window._artwork_mutation_thread is None
        ),
        timeout=60_000,
    )
    assert inspection_started.is_set()
    assert ID3(song).getall("APIC")[0].data == _ONE_PIXEL_PNG, (
        window.review_page.cover_art_metadata_status.text(),
        window.review_page.cover_art_metadata_status.toolTip(),
    )
    committed = next(
        event
        for event in ArtworkTransactionEventStore(session_factory).list_recent(limit=10)
        if event.transaction_kind == "artwork_apply" and event.event_type == "COMMITTED"
    )
    assert refresh_receipts == [(committed.operation_id,)]
    assert committed.payload["artwork_provenance"] == {
        "provider_key": "coverartarchive",
        "provider_name": "Cover Art Archive",
        "candidate_id": "1",
        "context_id": artwork_context_id,
        "expected_url": image.image_url,
        "final_url": image.image_url,
        "payload_sha256": hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
        "provider_url": None,
    }
    assert confirmations and "replace 1 existing artwork" in confirmations[0]
    assert len(tuple((tmp_path / "backups").glob("*/*.mp3"))) == int(keep)
    assert window.findChild(QLabel, "coverArtMetadataStatus").text().startswith("Artwork embedded")
    undo = window.findChild(QPushButton, "undoArtworkButton")
    qtbot.wait(100)  # type: ignore[attr-defined]
    failure_detail = window.findChild(QLabel, "coverArtMetadataStatus").toolTip()
    assert not failure_detail, failure_detail
    if not keep:
        assert "cannot be undone" in confirmations[0]
        assert not undo.isEnabled() and window._last_artwork_receipt is None
        return
    assert undo.isEnabled(), (
        window._last_artwork_receipt,
        window._has_active_job(),
        window.scan_controller.job.thread,
        window._cover_art_thread,
        window._artwork_mutation_thread,
        window.findChild(QLabel, "coverArtMetadataStatus").text(),
        window.findChild(QLabel, "coverArtMetadataStatus").toolTip(),
    )

    undo.click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._artwork_mutation_thread is None,
        timeout=60_000,
    )
    assert song.read_bytes() == original
    assert not undo.isEnabled()
    undone = ArtworkTransactionEventStore(session_factory).list_recent(limit=1)[0]
    assert undone.event_type == "COMMITTED"
    assert undone.parent_operation_id == committed.operation_id
    assert refresh_receipts == [(committed.operation_id,), (undone.operation_id,)]


def test_high_resolution_artwork_preview_scales_to_fit_available_window(qtbot: object) -> None:
    label = FitPixmapLabel()
    qtbot.addWidget(label)
    label.resize(500, 300)
    label.set_source_pixmap(QPixmap(2400, 1200))
    label.show()
    qtbot.wait(0)  # type: ignore[attr-defined]

    rendered = label.pixmap()
    assert rendered is not None
    assert rendered.width() <= label.width()
    assert rendered.height() <= label.height()
    assert rendered.width() / rendered.height() == pytest.approx(2.0, rel=0.02)

    fitted_width = rendered.width()
    label.zoom_by(1.25)
    zoomed = label.pixmap()
    assert zoomed is not None and zoomed.width() > fitted_width
    label.show_actual_size()
    actual = label.pixmap()
    assert actual is not None and actual.size() == QPixmap(2400, 1200).size()
    label.resize(500, 300)
    label.fit_to_window()
    refitted = label.pixmap()
    assert refitted is not None and refitted.width() <= 500


def test_artwork_preview_mouse_wheel_zooms_in_and_out(qtbot: object) -> None:
    label = FitPixmapLabel()
    qtbot.addWidget(label)
    label.resize(500, 300)
    label.set_source_pixmap(QPixmap(1200, 1200))
    label.show()
    qtbot.wait(0)  # type: ignore[attr-defined]
    before = label.zoom_percent

    def wheel(delta: int) -> None:
        event = QWheelEvent(
            QPointF(100, 100),
            QPointF(100, 100),
            QPoint(),
            QPoint(0, delta),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        QApplication.sendEvent(label, event)

    wheel(120)
    zoomed = label.zoom_percent
    wheel(-120)

    assert zoomed > before
    assert label.zoom_percent == pytest.approx(before, abs=1)


def test_approved_artwork_is_proposed_to_matching_album_siblings(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "album track 1.mp3"
    sibling = tmp_path / "album track 2.mp3"
    source.write_bytes(b"source")
    sibling.write_bytes(b"sibling")
    _seed_review_candidate(
        session_factory,
        source,
        title="Track One",
        artist="Album Artist",
        album="Album",
        release_id="release-album",
    )
    _seed_review_candidate(
        session_factory,
        sibling,
        title="Track Two",
        artist="Album Artist",
        album="Album",
        release_id="release-album",
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=False),
    )
    qtbot.addWidget(window)
    assert window.review_queue_controller.select_review_path(source)
    candidate = window.review_selection.candidates[0]
    image = CoverArtImage(
        image_id=1,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    artwork_candidate = ArtworkCandidate(
        image=image,
        thumbnail=ArtworkImageBytes(image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1),
    )
    snapshot = ArtworkSelectionSnapshot(
        ArtworkDiscovery(
            release=CoverArtRelease(
                release_id="test",
                images=(image,),
                retrieved_at=datetime(2026, 8, 22, tzinfo=UTC),
                from_cache=False,
            ),
            candidates=(artwork_candidate,),
            context_id=candidate.id,
        ),
        artwork_candidate,
        ArtworkImageBytes(image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1),
        ArtworkProvenance(
            provider_key="coverartarchive",
            provider_name="Cover Art Archive",
            candidate_id="1",
            context_id=candidate.id,
            expected_url=image.image_url,
            final_url=image.image_url,
            payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
        ),
    )

    assert window.artwork_lookup_controller.share_approved_artwork(source, candidate, snapshot) == 1
    assert sibling in window.artwork_apply_controller._shared_artwork_proposals
    assert window.review_queue_controller.select_review_path(sibling)
    assert window.review_selection.artwork_payload is not None
    assert window.review_selection.artwork_payload.data == _ONE_PIXEL_PNG
    assert "approved artwork" in window.review_page.cover_art_metadata_status.text().lower()


def test_artwork_cohort_commits_primary_then_overlaps_independent_siblings(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    sources = tuple(tmp_path / f"track-{index}.mp3" for index in range(4))
    primary = sources[0]
    authorization = ArtworkMutationAuthorization(
        decision_id=str(uuid4()),
        review_candidate_id="candidate-1",
        apply_authorized=True,
    )
    artwork = EmbeddedArtwork(_ONE_PIXEL_PNG, "image/png")
    provenance = ArtworkProvenance(
        provider_key="coverartarchive",
        provider_name="Cover Art Archive",
        candidate_id="1",
        context_id="candidate-1",
        expected_url="https://coverartarchive.org/release/test/front",
        final_url="https://coverartarchive.org/release/test/front",
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )
    state_lock = Lock()
    sibling_gate = Event()
    active_siblings = 0
    maximum_active = 0
    call_order: list[Path] = []
    progress_events: list[dict[str, object]] = []

    class FakeExecutor:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def apply(self, *, source: Path, **_kwargs: object) -> object:
            nonlocal active_siblings, maximum_active
            with state_lock:
                call_order.append(source)
                if source != primary:
                    active_siblings += 1
                    maximum_active = max(maximum_active, active_siblings)
                    if active_siblings >= 2:
                        sibling_gate.set()
            if source != primary:
                assert sibling_gate.wait(2)
                with state_lock:
                    active_siblings -= 1
            return SimpleNamespace(
                operation_id=uuid4().hex,
                source_path=source,
                backup_path=tmp_path / "backup" / source.name,
            )

    class FakeProjection:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def project(self, _operation_id: object) -> None:
            pass

    monkeypatch.setattr(artwork_apply_controller, "ArtworkMutationExecutor", FakeExecutor)
    monkeypatch.setattr(artwork_apply_controller, "ArtworkProjectionService", FakeProjection)
    result = window.artwork_apply_controller._execute_authorized_artwork_cohort(
        authorizations=tuple((source, authorization) for source in sources),
        artwork=artwork,
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        primary_source=primary,
        retain_backup=True,
        progress_callback=lambda value: progress_events.append(value),
    )

    assert call_order[0] == primary
    assert maximum_active >= 2
    assert {receipt.source_path for receipt in result.cohort_receipts} == set(sources)
    assert {(event["event"], Path(str(event["path"]))) for event in progress_events} >= {
        *(("file_started", source) for source in sources),
        *(("file_completed", source) for source in sources),
    }
    assert all(
        isinstance(event.get("operation_id"), str)
        for event in progress_events
        if event["event"] == "file_completed"
    )


def test_artwork_cohort_progress_is_visible_in_durable_activity(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    path = tmp_path / "album" / "track.mp3"

    page = window.review_page
    page.review_action_status.setText("Earlier Apply completed")
    page.review_progress.start("Applying artwork", "The cover is being written")
    controller = window.artwork_apply_controller
    controller._shows_mutation_progress = True

    controller._on_artwork_mutation_progress(
        {
            "event": "file_completed",
            "path": str(path),
            "completed": 2,
            "total": 4,
            "operation_id": "2" * 32,
            "projection_pending": False,
        }
    )

    assert "2 of 4" in page.cover_art_metadata_status.text()
    assert "2 of 4" in page.review_progress.text()
    assert path.name in page.review_progress.text()
    assert page.review_action_status.text() == "Earlier Apply completed"
    events = WorkflowActivityEventStore(session_factory).list_recent(limit=5)
    assert events[0].source_path == str(path)
    assert events[0].operation_id == "2" * 32
    assert events[0].event_type == "COMPLETED"


def test_artwork_cohort_matches_primary_by_canonical_path_identity(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    primary = tmp_path / "track.mp3"
    lexical_primary = tmp_path / "unused" / ".." / primary.name
    authorization = ArtworkMutationAuthorization(
        decision_id=str(uuid4()),
        review_candidate_id="candidate-1",
        apply_authorized=True,
    )
    artwork = EmbeddedArtwork(_ONE_PIXEL_PNG, "image/png")
    provenance = ArtworkProvenance(
        provider_key="coverartarchive",
        provider_name="Cover Art Archive",
        candidate_id="1",
        context_id="candidate-1",
        expected_url="https://coverartarchive.org/release/test/front",
        final_url="https://coverartarchive.org/release/test/front",
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )
    committed: list[Path] = []

    class FakeExecutor:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def apply(self, *, source: Path, **_kwargs: object) -> object:
            committed.append(source)
            return SimpleNamespace(
                operation_id=uuid4().hex,
                source_path=source,
                backup_path=tmp_path / "backup" / source.name,
            )

    class FakeProjection:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def project(self, _operation_id: object) -> None:
            pass

    monkeypatch.setattr(artwork_apply_controller, "ArtworkMutationExecutor", FakeExecutor)
    monkeypatch.setattr(artwork_apply_controller, "ArtworkProjectionService", FakeProjection)

    result = window.artwork_apply_controller._execute_authorized_artwork_cohort(
        authorizations=((primary, authorization),),
        artwork=artwork,
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        primary_source=lexical_primary,
        retain_backup=True,
    )

    assert committed == [primary]
    assert result.receipt.source_path == primary


def test_shared_artwork_scope_requires_explicit_album_cohort_confirmation(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    source = tmp_path / "track-1.mp3"
    sibling = tmp_path / "track-2.mp3"
    prompts: list[str] = []

    def approve(box: QMessageBox) -> int:
        prompts.append(f"{box.text()} {box.informativeText()}")
        return int(QMessageBox.StandardButton.Yes)

    monkeypatch.setattr(QMessageBox, "exec", approve)
    confirmed = window.artwork_apply_controller._confirm_shared_artwork_scope(
        source,
        cohort=AlbumArtworkCohort(
            album="Album",
            artist="Artist",
            paths=(source, sibling),
            candidate_id="candidate-1",
        ),
    )

    assert confirmed == (source, sibling)
    assert "1 other track" in prompts[0]
    assert "Artist — Album" in prompts[0]
    assert source.name in prompts[0]

    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda _box: int(QMessageBox.StandardButton.No),
    )
    assert window.artwork_apply_controller._confirm_shared_artwork_scope(
        source,
        cohort=AlbumArtworkCohort(
            album="Album",
            artist="Artist",
            paths=(source, sibling),
            candidate_id="candidate-1",
        ),
    ) == (source,)

    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda _box: pytest.fail("An unsafe album scope must not open a sharing prompt."),
    )
    assert window.artwork_apply_controller._confirm_shared_artwork_scope(
        source,
        cohort=AlbumArtworkCohort(
            album="The Best of Artist",
            artist="Artist",
            paths=(source, sibling),
            candidate_id="candidate-1",
            shareable=False,
            scope_reason="Collection proposal needs recheck.",
        ),
    ) == (source,)


def test_automatic_artwork_lookup_retries_after_previous_selection_thread_closes(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "Mike + the Mechanics - The Living Years.mp3"
    _, candidate_id = _seed_review_candidate(
        session_factory,
        source,
        title="The Living Years",
        artist="Mike + the Mechanics",
        album="Living Years",
        release_id="living-years-release",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    assert window.review_queue_controller.select_review_path(source)
    key = (source, candidate_id, "living years")
    window.artwork_lookup_controller._automatic_artwork_attempts.add(key)
    window._cover_art_thread = QThread(window)

    window.artwork_lookup_controller._start_changed_album_artwork_lookup(key)

    assert window.artwork_lookup_controller._pending_automatic_artwork_key == key
    assert key not in window.artwork_lookup_controller._automatic_artwork_attempts
    window._cover_art_thread = None
    starts: list[tuple[Path, str, str]] = []
    monkeypatch.setattr(
        window.artwork_lookup_controller,
        "lookup_selected_cover_art_metadata",
        lambda: starts.append(key),
    )
    window.artwork_lookup_controller._retry_automatic_artwork_lookup(key)

    assert starts == [key]
    assert window.artwork_lookup_controller._pending_automatic_artwork_key is None
    assert key in window.artwork_lookup_controller._automatic_artwork_attempts


def test_automatic_artwork_retry_timer_is_owned_by_window(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    assert window.artwork_lookup_controller._automatic_artwork_retry_timer.parent() is window
    assert window.artwork_lookup_controller._automatic_artwork_retry_timer.isSingleShot()


def test_immediate_apply_can_queue_an_approved_file_behind_active_write(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "queued.mp3"
    song.write_bytes(b"synthetic")
    _, candidate_id = _seed_review_candidate(
        session_factory, song, title="Queued", artist="Artist", album="Album"
    )
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(song, candidate_id)
    window = MainWindow(
        session_factory,
        # 0.8.58: every state, so the approved proposal is listed.
        user_settings=UserSettings(apply_changes_immediately=True, review_start_state="all"),
    )
    qtbot.addWidget(window)
    assert window.review_queue_controller.select_review_path(song)
    monkeypatch.setattr(window, "_has_active_job", lambda **_kwargs: True)
    window._file_mutation_thread = QThread(window)
    window.review_apply_controller.apply_selected_file_changes()

    assert len(window.review_apply_controller._queued_review_applies) == 1
    queued = window.review_apply_controller._queued_review_applies[0]
    assert queued.target == ReviewDecisionTarget(path=song, candidate_id=candidate_id)
    assert "Apply queued" in window.review_page.review_action_status.text()
    window._file_mutation_thread = None


def test_immediate_apply_can_queue_behind_album_artwork_propagation(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "queued-behind-artwork.mp3"
    song.write_bytes(b"synthetic")
    _, candidate_id = _seed_review_candidate(
        session_factory, song, title="Queued", artist="Artist", album="Album"
    )
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(song, candidate_id)
    window = MainWindow(
        session_factory,
        # 0.8.58: every state, so the approved proposal is listed.
        user_settings=UserSettings(apply_changes_immediately=True, review_start_state="all"),
    )
    qtbot.addWidget(window)
    assert window.review_queue_controller.select_review_path(song)
    window._artwork_mutation_thread = QThread(window)
    window.review_apply_controller.apply_selected_file_changes()

    assert len(window.review_apply_controller._queued_review_applies) == 1
    queued = window.review_apply_controller._queued_review_applies[0]
    assert queued.target == ReviewDecisionTarget(path=song, candidate_id=candidate_id)
    assert "Apply queued" in window.review_page.review_action_status.text()
    window._artwork_mutation_thread = None


def test_double_clicking_current_cover_art_opens_embedded_image_viewer(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "current-cover.mp3"
    tags = ID3()
    tags.add(APIC(mime="image/png", type=3, desc="Current cover", data=_ONE_PIXEL_PNG))
    tags.save(song, v2_version=3)
    _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    window.show()
    assert window.review_page.current_cover_art_preview.pixmap() is not None

    qtbot.mouseDClick(window.review_page.current_cover_art_preview, Qt.MouseButton.LeftButton)

    dialog = window.artwork_lookup_controller._artwork_preview_dialog
    assert dialog is not None
    # 0.8.65: the viewer this test opened is closed with it. Closing the window leaves its
    # child dialog shown, and a later test in the same process could not take the keyboard
    # focus (the Plex playlists test in Linux CI's qt-4 lane, twice).
    qtbot.addWidget(dialog)  # type: ignore[attr-defined]
    assert dialog.objectName() == "fullResolutionArtworkDialog"
    assert dialog.windowTitle() == "Current embedded cover art"
    assert dialog.findChild(FitPixmapLabel, "fullResolutionArtworkImage") is not None
    assert dialog.findChild(QPushButton, "artworkZoomOutButton") is not None
    assert dialog.findChild(QPushButton, "artworkZoomInButton") is not None
    assert dialog.findChild(QPushButton, "artworkActualSizeButton") is not None
    assert dialog.findChild(QPushButton, "artworkFitButton") is not None


def test_artwork_embed_uses_artwork_only_authority_without_approving_metadata(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    release_id = "87654321-4321-4321-8321-cba987654321"
    song = tmp_path / "music" / "song.mp3"
    song.parent.mkdir()
    ID3().save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song, release_id=release_id)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            embed_artwork=True,
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    refresh_receipts: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        window, "queue_media_server_refresh", refresh_receipts.append, raising=False
    )
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    embed = window.findChild(QPushButton, "embedSelectedArtworkButton")
    assert not embed.isEnabled()
    image = CoverArtImage(
        image_id=1,
        image_url=f"https://coverartarchive.org/release/{release_id}/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    window.review_selection.artwork_candidate = ArtworkCandidate(image=image, thumbnail=None)
    window.review_selection.artwork_payload = ArtworkImageBytes(
        url=image.image_url,
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
        width=1,
        height=1,
        final_url=image.image_url,
    )
    window.review_selection.artwork_provenance = ArtworkProvenance(
        provider_key=image.provider_key,
        provider_name=image.provider_name,
        candidate_id=str(image.image_id),
        context_id=window.review_selection.candidate_id or "",
        expected_url=image.image_url,
        final_url=image.image_url,
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )

    window.artwork_lookup_controller.update_artwork_write_actions()

    assert embed.isEnabled()
    assert "confirm the exact artwork change" in embed.toolTip()
    candidate_id = window.review_selection.candidate_id
    assert candidate_id is not None
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args: QMessageBox.StandardButton.Yes,
    )

    def projection_pending(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("synthetic inventory projection outage")

    monkeypatch.setattr(
        artwork_apply_controller.ArtworkProjectionService,
        "project",
        projection_pending,
    )

    embed.click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            window._artwork_preflight_thread is None and window._artwork_mutation_thread is None
        ),
        timeout=60_000,
    )

    assert ID3(song).getall("APIC")[0].data == _ONE_PIXEL_PNG
    assert "embedded and verified" in window.review_page.cover_art_metadata_status.text().lower()
    assert "pending recovery" in window.review_page.cover_art_metadata_status.text().lower()
    assert refresh_receipts == []
    assert window.review_page.current_cover_art_preview.pixmap() is not None
    activity = WorkflowActivityEventStore(session_factory).list_recent(limit=1)
    assert activity and activity[0].event_type == "COMPLETED"
    assert "recover on restart" in activity[0].message
    with session_factory() as session:
        assert (
            IdentificationReviewRepository(session).get_approved_decision(song, candidate_id)
            is None
        )


def test_artwork_confirmation_cancellation_preserves_existing_file(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "song.mp3"
    tags = ID3()
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="existing", data=b"existing"))
    tags.save(song, v2_version=3)
    original = song.read_bytes()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    messages: list[str] = []

    def cancel(
        _parent: object,
        _title: str,
        message: str,
        _buttons: object,
        _default: object,
    ) -> QMessageBox.StandardButton:
        messages.append(message)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", cancel)

    assert not window.artwork_apply_controller._confirm_artwork_embedding(song)
    assert messages and "replace 1 existing artwork" in messages[0]
    assert song.read_bytes() == original


def test_approved_metadata_preserves_selected_artwork_and_applies_both(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    song = library / "song.mp3"
    library.mkdir()
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(
        session_factory,
        song,
        title="Reviewed title",
        artist="Reviewed artist",
        album="Reviewed album",
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="keep_current",
            embed_artwork=True,
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    candidate_id = window.review_selection.candidate_id
    assert candidate_id is not None
    image = CoverArtImage(
        image_id=77,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    selected_artwork = ArtworkCandidate(image=image, thumbnail=None)
    window._artwork_discovery = ArtworkDiscovery(
        release=None,
        candidates=(selected_artwork,),
        context_id=candidate_id,
    )
    window.review_selection.artwork_candidate = selected_artwork
    window.review_selection.artwork_payload = ArtworkImageBytes(
        url=image.image_url,
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
        width=1,
        height=1,
        final_url=image.image_url,
    )
    window.review_selection.artwork_provenance = ArtworkProvenance(
        provider_key=image.provider_key,
        provider_name=image.provider_name,
        candidate_id=str(image.image_id),
        context_id=candidate_id,
        expected_url=image.image_url,
        final_url=image.image_url,
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )
    confirmations: list[WriteConfirmationSpec] = []

    def confirm(_window: MainWindow, spec: WriteConfirmationSpec, **_options: object) -> bool:
        confirmations.append(spec)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    apply_button = _approve_current_review_for_apply(window)

    assert window.review_selection.artwork_candidate == selected_artwork
    assert window.review_selection.artwork_payload is not None
    assert "selected artwork" in window.review_page.review_action_status.text()

    apply_button.click()

    def artwork_and_workers_are_complete() -> bool:
        try:
            embedded = ID3(song).getall("APIC")
        except (OSError, MutagenError):
            # Mutagen wraps Windows' transient sharing violation before Qt's worker releases the
            # atomically replaced path; keep polling the real terminal condition.
            return False
        return (
            bool(embedded)
            and embedded[0].data == _ONE_PIXEL_PNG
            and window._file_mutation_thread is None
            and window._artwork_mutation_thread is None
        )

    qtbot.waitUntil(  # type: ignore[attr-defined]
        artwork_and_workers_are_complete,
        timeout=60_000,
    )

    assert str(ID3(song).get("TIT2")) == "Reviewed title"
    (cover,) = [row for row in confirmations[0].rows if row.kind == "covers"]
    assert cover.file == str(song)
    assert cover.after and "1 x 1 px" in cover.after and "Cover Art Archive" in cover.after
    assert window.review_page.review_model.item(0, 6).text() == "Applied · Undo available"
    assert window.review_selection.review_path == song.resolve()
    assert [
        index.row() for index in window.review_page.review_table.selectionModel().selectedRows()
    ] == [0]
    assert window.review_page.current_cover_art_preview.pixmap() is not None
    assert window.review_page.undo_file_changes_button.isEnabled()
    assert window.review_page.undo_artwork_button.isEnabled()


def test_apply_queues_behind_artwork_retained_during_approval(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A quick Apply click after approval resumes when its artwork fetch finishes."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _, candidate_id = _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    image = CoverArtImage(
        image_id=88,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    window.review_selection.artwork_candidate = ArtworkCandidate(image=image, thumbnail=None)
    window.review_selection.artwork_payload = ArtworkImageBytes(
        url=image.image_url,
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
        width=1,
        height=1,
        final_url=image.image_url,
    )
    window.review_selection.artwork_provenance = ArtworkProvenance(
        provider_key=image.provider_key,
        provider_name=image.provider_name,
        candidate_id=str(image.image_id),
        context_id=candidate_id,
        expected_url=image.image_url,
        final_url=image.image_url,
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )
    window._cover_art_thread = QThread(window)
    window._cover_art_operation = "bundle"

    window.review_apply_controller.apply_selected_file_changes()

    assert (
        window._queued_file_apply_after_artwork_generation
        == window.review_selection.artwork_generation
    )
    assert "Apply will open automatically" in window.review_page.review_action_status.text()

    resumed: list[bool] = []
    monkeypatch.setattr(
        window.review_apply_controller, "apply_selected_file_changes", lambda: resumed.append(True)
    )
    window.artwork_lookup_controller._on_cover_art_thread_finished()
    qtbot.waitUntil(lambda: resumed == [True], timeout=2_000)  # type: ignore[attr-defined]

    assert window._queued_file_apply_after_artwork_generation is None


def test_completed_artwork_apply_can_be_undone_after_window_restart(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "music" / "song.mp3"
    song.parent.mkdir()
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Current title"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    original = song.read_bytes()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(session_factory, song)
    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidate(song, candidate_id)
        decision = review.get_approved_decision(song, candidate_id)
    assert decision is not None
    provenance = ArtworkProvenance(
        provider_key="coverartarchive",
        provider_name="Cover Art Archive",
        candidate_id="1",
        context_id=candidate_id,
        expected_url="https://coverartarchive.org/release/87654321-4321-4321-8321-cba987654321/front",
        final_url="https://coverartarchive.org/release/87654321-4321-4321-8321-cba987654321/front",
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
        provider_url=None,
    )
    authorization = ArtworkMutationAuthorization(
        decision_id=decision.id,
        review_candidate_id=candidate_id,
        apply_authorized=True,
    )
    with session_factory.begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=song,
            provenance=provenance,
            authorization=authorization,
        )
    store = ArtworkTransactionEventStore(session_factory)
    receipt = ArtworkMutationExecutor(event_store=store).apply(
        source=song,
        artwork=EmbeddedArtwork(_ONE_PIXEL_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    ArtworkProjectionService(session_factory=session_factory).project(receipt.operation_id)

    restarted = MainWindow(session_factory)
    qtbot.addWidget(restarted)
    undo = restarted.findChild(QPushButton, "undoArtworkButton")

    assert restarted._last_artwork_receipt is not None
    assert restarted._last_artwork_receipt.operation_id == receipt.operation_id
    assert undo.isEnabled()
    assert restarted.history_controller.undo_artwork_transaction_button.isEnabled()
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    undo.click()
    qtbot.waitUntil(lambda: restarted._artwork_mutation_thread is None, timeout=30_000)  # type: ignore[attr-defined]
    assert song.read_bytes() == original

    second_restart = MainWindow(session_factory)
    qtbot.addWidget(second_restart)
    assert second_restart._last_artwork_receipt is None
    assert not second_restart.findChild(QPushButton, "undoArtworkButton").isEnabled()


def test_cover_art_result_is_discarded_after_review_selection_changes(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    release_ids = (
        "11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222",
    )
    for index, release_id in enumerate(release_ids):
        _seed_review_candidate(
            session_factory,
            tmp_path / f"song-{index}.mp3",
            release_id=release_id,
        )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=True),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    table = window.findChild(QTableView, "reviewQueueTable")
    table.selectRow(0)
    first_release_id = window.review_selection.cover_art_release_id
    assert isinstance(first_release_id, str)
    window.artwork_lookup_controller._cover_art_request_release_id = first_release_id
    assert window.review_selection.review_path is not None
    assert window.review_selection.candidate_id is not None
    stale_token = ArtworkRequestToken(
        generation=window.review_selection.artwork_generation,
        operation="discovery",
        review_path=window.review_selection.review_path,
        review_candidate_id=window.review_selection.candidate_id,
        release_id=first_release_id,
    )
    window.artwork_lookup_controller._cover_art_request_token = stale_token
    table.clearSelection()
    table.selectRow(1)
    assert window.review_selection.cover_art_release_id != first_release_id
    status = window.findChild(QLabel, "coverArtMetadataStatus")
    current_status = status.text()
    current_tooltip = status.toolTip()

    window.artwork_lookup_controller._on_cover_art_metadata_finished(
        stale_token,
        CoverArtRelease(
            release_id=first_release_id,
            images=(),
            retrieved_at=datetime(2026, 7, 26, tzinfo=UTC),
            from_cache=False,
        ),
    )
    window.artwork_lookup_controller._on_cover_art_metadata_failed(
        stale_token, "stale provider failure"
    )

    assert window.findChild(QListWidget, "artworkThumbnailList").count() == 0
    assert status.text() == current_status
    assert status.toolTip() == current_tooltip


def test_late_full_artwork_result_is_discarded_after_same_release_review_change(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    release_id = "11111111-1111-4111-8111-111111111111"
    for index in range(2):
        _seed_review_candidate(
            session_factory,
            tmp_path / f"song-{index}.mp3",
            release_id=release_id,
        )
    started = Event()
    complete = Event()
    image = CoverArtImage(
        image_id=1,
        image_url=f"https://coverartarchive.org/release/{release_id}/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    candidate = ArtworkCandidate(image=image, thumbnail=None)
    discovery = ArtworkDiscovery(
        release=CoverArtRelease(
            release_id=release_id,
            images=(image,),
            retrieved_at=datetime(2026, 7, 29, tzinfo=UTC),
            from_cache=False,
        ),
        candidates=(candidate,),
    )

    class Service:
        def discover(self, _release_id: str) -> ArtworkDiscovery:
            return discovery

        def fetch_full_resolution(
            self, _discovery: ArtworkDiscovery, _candidate: ArtworkCandidate
        ) -> ArtworkImageBytes:
            started.set()
            assert complete.wait(3)
            return ArtworkImageBytes(image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1)

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(online_lookup_enabled=True),
        artwork_service_factory=lambda _settings: Service(),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    table = window.findChild(QTableView, "reviewQueueTable")
    table.selectRow(0)
    window._artwork_discovery = discovery
    window.review_selection.artwork_candidate = candidate
    window.artwork_lookup_controller.show_selected_artwork_full_resolution()
    assert started.wait(2)

    # Only the old fetch may finish during this assertion. The new row's independent
    # 500 ms lookup can legitimately replace its status on a busy desktop. Its retry
    # after the first thread closes is covered separately above.
    monkeypatch.setattr(
        window.artwork_lookup_controller, "_start_changed_album_artwork_lookup", lambda _key: None
    )
    table.selectRow(1)
    assert window._cover_art_cancellation is not None
    assert window._cover_art_cancellation.is_cancelled()
    status = window.findChild(QLabel, "coverArtMetadataStatus")
    current_status = status.text()
    current_tooltip = status.toolTip()
    complete.set()
    qtbot.waitUntil(lambda: window._cover_art_thread is None, timeout=30_000)  # type: ignore[attr-defined]

    assert window.review_selection.artwork_payload is None
    assert window.artwork_lookup_controller._artwork_preview_dialog is None
    embed = window.findChild(QPushButton, "embedSelectedArtworkButton")
    assert not embed.isEnabled()
    assert "Find cover art and select a candidate" in embed.toolTip()
    assert status.text() == current_status
    assert status.toolTip() == current_tooltip


def test_history_workspace_shows_read_only_review_decision_snapshot(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    navigation = window.findChild(QListWidget, "navigationRail")

    navigation.setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    window.findChild(QPushButton, "approveProposalButton").click()
    navigation.setCurrentRow(Workspace.HISTORY)

    # 0.8.9: Activity replaced History; the decisions table is its journal's Decisions tab.
    assert navigation.item(Workspace.HISTORY).text() == "Activity"
    table = window.findChild(QTableView, "reviewHistoryTable")
    assert table.model().rowCount() == 1
    assert table.model().data(table.model().index(0, 0)) == "Approved"
    assert table.model().data(table.model().index(0, 2)) == str(song)
    assert "Candidate — Artist" in table.model().data(table.model().index(0, 3))
    assert "1 decision" in window.findChild(QLabel, "reviewHistoryStatus").text()
    assert "immutable" in window.findChild(QLabel, "reviewHistorySafety").text().lower()
    assert all(
        button.text() not in {"Delete", "Apply", "Undo Decision"}
        for button in window.history_controller.history_workspace.findChildren(QPushButton)
    )
    assert not song.exists()


def test_history_workspace_shows_artwork_transaction_events(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    store = ArtworkTransactionEventStore(session_factory)
    source = tmp_path / "music" / "song.mp3"
    _, candidate_id = _seed_review_candidate(session_factory, source)
    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidate(source, candidate_id)
        decision = review.get_approved_decision(source, candidate_id)
    assert decision is not None
    payload: dict[str, object] = {
        "schema_version": 2,
        "source_path": str(source),
        "backup_path": str(tmp_path / "backup" / "song.mp3"),
        "staged_path": str(tmp_path / "music" / ".song.stage.mp3"),
        "before": {
            "size_bytes": 10,
            "modified_time_ns": 20,
            "sha256": "1" * 64,
            "device_id": 30,
            "file_id": 40,
        },
        "after": {
            "size_bytes": 11,
            "modified_time_ns": 21,
            "sha256": "2" * 64,
            "device_id": 30,
            "file_id": 41,
        },
        "artwork_provenance": {
            "provider_key": "coverartarchive",
            "provider_name": "Cover Art Archive",
            "candidate_id": "1",
            "context_id": candidate_id,
            "expected_url": "https://coverartarchive.org/release/87654321-4321-4321-8321-cba987654321/front",
            "final_url": "https://coverartarchive.org/release/87654321-4321-4321-8321-cba987654321/front",
            "payload_sha256": "3" * 64,
            "provider_url": None,
        },
        "review_decision_id": decision.id,
        "review_candidate_id": candidate_id,
        "apply_authorized": True,
    }
    provenance_payload = payload["artwork_provenance"]
    assert isinstance(provenance_payload, dict)
    with session_factory.begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=source,
            provenance=ArtworkProvenance(**provenance_payload),
            authorization=ArtworkMutationAuthorization(
                decision_id=decision.id,
                review_candidate_id=candidate_id,
                apply_authorized=True,
            ),
        )
    operation_id = "a" * 32
    for event_type in (
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "RECOVERY_REQUIRED",
    ):
        store.append(
            operation_id=operation_id,
            transaction_kind="artwork_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
            occurred_at=datetime(2026, 7, 29, tzinfo=UTC),
        )

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.HISTORY)
    table = window.findChild(QTableView, "artworkTransactionHistoryTable")

    assert table.model().rowCount() == 4
    assert table.model().index(0, 0).data() == "RECOVERY REQUIRED"
    assert table.model().index(0, 2).data() == str(source)


def test_history_workspace_shows_file_transaction_events(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    store = FileTransactionEventStore(session_factory)
    source = tmp_path / "music" / "song.mp3"
    target = tmp_path / "music" / "Artist" / "song.mp3"
    _, candidate_id = _seed_review_candidate(session_factory, source)
    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidate(source, candidate_id)
        decision = review.get_approved_decision(source, candidate_id)
    assert decision is not None
    source_identity = SourceIdentity(
        path=source.resolve(),
        size_bytes=1,
        modified_time_ns=1,
        sha256_hex="a" * 64,
    )
    manifest = build_mutation_manifest(
        decision_id=decision.id,
        source=source_identity,
        managed_values=ManagedID3Values(
            title=decision.proposed_title,
            artist=decision.proposed_artist,
            album_artist=decision.proposed_artist,
            album=decision.proposed_album,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
        library_root=(tmp_path / "music").resolve(),
        target_relative_path=PureWindowsPath("Artist/song.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    authorization = MutationAuthorization(manifest.manifest_id, True, True, candidate_id)
    with session_factory.begin() as session:
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    identity = {
        "path": str(source.resolve()),
        "size_bytes": 1,
        "modified_time_ns": 1,
        "sha256_hex": "a" * 64,
    }
    payload: dict[str, object] = {
        "manifest_document": serialize_mutation_manifest(manifest),
        "review_candidate_id": candidate_id,
        "apply_authorized": True,
        "source_removal_authorized": True,
        "source": str(manifest.source.path),
        "target": str(manifest.target_path),
        "backup": str(manifest.backup_path),
        "staged": str(manifest.staging_path),
        "before": identity,
        "after": dict(identity),
    }
    operation_id = "b" * 32
    for event_type in (
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "RECOVERY_REQUIRED",
    ):
        store.append(
            operation_id=operation_id,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
            occurred_at=datetime(2026, 7, 29, tzinfo=UTC),
        )

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.HISTORY)
    table = window.findChild(QTableView, "fileTransactionHistoryTable")

    assert table is not None
    assert table.model().rowCount() == 4
    assert table.model().index(0, 0).data() == "RECOVERY REQUIRED"
    assert table.model().index(0, 2).data() == str(source)
    assert table.model().index(0, 3).data() == str(target)
    assert "1 requires attention" in window.findChild(QLabel, "fileTransactionHistoryStatus").text()


def test_history_workspace_pages_through_all_immutable_decisions(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """History remains bounded while every decision stays reachable."""
    records = list(
        ReviewDecisionRecord(
            id=f"decision-{index}",
            batch_id="batch-1",
            inventory_record_id=index,
            candidate_id=f"candidate-{index}",
            path=Path(f"C:/Music/song-{index:03}.mp3"),
            decision="approved",
            reason=None,
            provider="synthetic",
            provider_recording_id=f"recording-{index}",
            provider_release_id=None,
            proposed_title=f"Song {index:03}",
            proposed_artist="Artist",
            proposed_album=None,
            confidence_score=0.9,
            decided_at=datetime(2026, 7, 26, 12, 0, tzinfo=UTC),
        )
        for index in range(101)
    )

    class HistoryRepository:
        def __init__(self, _session: object) -> None:
            pass

        def list_queue(self, *, limit: int, offset: int):  # type: ignore[no-untyped-def]
            return []

        def list_full_queue(self, **_filters: object) -> list[object]:
            return []

        def count_decision_history(self) -> int:
            return len(records)

        def count_applied(self) -> int:
            return 0

        def decision_history_snapshot(self) -> ReviewHistorySnapshot:
            return ReviewHistorySnapshot(total=len(records), max_sequence=len(records))

        def list_decision_history(
            self,
            *,
            limit: int,
            offset: int,
            snapshot_max_sequence: int | None = None,
            sort_column: int = 1,
            descending: bool = True,
        ) -> list[ReviewDecisionRecord]:
            del sort_column, descending
            ceiling = len(records) if snapshot_max_sequence is None else snapshot_max_sequence
            return list(records[:ceiling][offset : offset + limit])

    monkeypatch.setattr(
        "beatneat.ui.history_controller.IdentificationReviewRepository", HistoryRepository
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.HISTORY)
    table = window.findChild(QTableView, "reviewHistoryTable")
    status = window.findChild(QLabel, "reviewHistoryStatus")
    from PySide6.QtWidgets import QToolButton

    pager = window.history_controller.history_workspace.review_history_pager
    previous = pager.findChild(QToolButton, "pageControlsBack")
    next_page = pager.findChild(QToolButton, "pageControlsLast")

    assert table.model().rowCount() == 100
    assert window.findChild(QLabel, "reviewHistoryStatus").text() == "1-100 of 101 decisions"
    assert previous is not None and next_page is not None
    assert not previous.isEnabled()
    assert next_page.isEnabled()

    oldest_path = str(records[-1].path)
    records.append(
        ReviewDecisionRecord(
            id="newer",
            batch_id="newer-batch",
            inventory_record_id=999,
            candidate_id="newer-candidate",
            path=Path("C:/Music/newer.mp3"),
            decision="approved",
            reason=None,
            provider="synthetic",
            provider_recording_id="newer-recording",
            provider_release_id=None,
            proposed_title="Newer",
            proposed_artist="Artist",
            proposed_album=None,
            confidence_score=0.99,
            decided_at=datetime(2026, 7, 26, 12, 0, tzinfo=UTC),
        ),
    )
    next_page.click()

    assert table.model().rowCount() == 1
    assert table.model().data(table.model().index(0, 2)) == oldest_path
    assert "101-101 of 101 decisions" in status.text()
    assert previous.isEnabled()
    assert not next_page.isEnabled()

    picker = pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(25))
    assert table.model().rowCount() == 25
    assert status.text() == "1-25 of 102 decisions"
    window.history_controller.history_workspace.review_history_layout.flush()
    reopened = MainWindow(session_factory)
    qtbot.addWidget(reopened)
    reopened.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.HISTORY)
    restored = reopened.history_controller.history_workspace
    assert restored.review_history_table.model().rowCount() == 25
    assert restored.review_history_pager.findChild(QComboBox).currentData() == 25


def test_settings_controls_save_and_reload_validated_operational_values(
    qtbot: object, tmp_path: Path
) -> None:
    """Settings is an operational persisted workflow rather than a decorative page."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    default_library = str(tmp_path / "Network Music")
    window.findChild(QLineEdit, "defaultLibraryLocationEdit").setText(default_library)
    window.findChild(QCheckBox, "defaultRecursiveCheckBox").setChecked(False)
    window.findChild(QSpinBox, "scanBatchSizeSpinBox").setValue(250)
    window.findChild(QLineEdit, "fingerprintExecutableEdit").setText(r"C:\Tools\fpcalc.exe")
    automatic = window.findChild(QCheckBox, "automaticFingerprintingCheckBox")
    assert automatic.isEnabled()
    automatic.setChecked(True)
    window.findChild(QCheckBox, "onlineLookupCheckBox").setChecked(True)
    window.findChild(QCheckBox, "acoustidEnabledCheckBox").setChecked(True)
    window.findChild(QLineEdit, "acoustidCredentialRefEdit").setText("keyring:beatneat/acoustid")
    window.findChild(QDoubleSpinBox, "providerRateSpinBox").setValue(1.5)
    window.findChild(QLineEdit, "namingTemplateEdit").setText(
        "{album_artist}/{album}/{disc_track} - {title}.mp3"
    )
    window.findChild(QComboBox, "originalAlbumPolicyComboBox").setCurrentText(
        "Original artist album · Recommended"
    )
    window.findChild(QComboBox, "featuredArtistPolicyComboBox").setCurrentIndex(1)
    window.findChild(QComboBox, "featuredArtistJoinStyleComboBox").setCurrentIndex(2)
    window.findChild(QComboBox, "durationDisplayComboBox").setCurrentText(
        "Minutes:seconds (for example 3:05)"
    )
    window.findChild(QSpinBox, "artworkMaxDimensionSpinBox").setValue(2400)
    window.findChild(QCheckBox, "artworkReleaseGroupCheckBox").setChecked(False)
    window.findChild(QCheckBox, "artworkLocalSourcesCheckBox").setChecked(False)
    window.findChild(QSpinBox, "artworkParallelSourcesSpinBox").setValue(4)
    window.findChild(QCheckBox, "fanarttvArtworkEnabledCheckBox").setChecked(True)
    window.findChild(QLineEdit, "fanarttvArtworkCredentialRefEdit").setText(
        "keyring:beatneat/fanarttv"
    )
    window.findChild(QLineEdit, "backupDirectoryEdit").setText(str(tmp_path / "Backups"))
    window.findChild(QComboBox, "backupStrategyComboBox").setCurrentIndex(1)
    window.findChild(QSpinBox, "backupRetentionSpinBox").setValue(60)
    window.findChild(QComboBox, "recoveryLimitModeComboBox").setCurrentIndex(1)
    window.findChild(QSpinBox, "recoveryMaxFileCountSpinBox").setValue(4321)
    window.findChild(QComboBox, "themeComboBox").setCurrentText("Follow Windows")
    window.findChild(QCheckBox, "reducedMotionCheckBox").setChecked(True)
    window.findChild(QCheckBox, "diagnosticsEnabledCheckBox").setChecked(False)

    window.findChild(QPushButton, "saveSettingsButton").click()
    assert window.findChild(QLabel, "settingsSaveStatus").text() == "Saved just now"

    reopened = MainWindow(session_factory)
    qtbot.addWidget(reopened)
    assert reopened.findChild(QLineEdit, "defaultLibraryLocationEdit").text() == default_library
    assert not reopened.findChild(QCheckBox, "defaultRecursiveCheckBox").isChecked()
    assert reopened.findChild(QSpinBox, "scanBatchSizeSpinBox").value() == 250
    assert reopened.findChild(QLineEdit, "fingerprintExecutableEdit").text() == (
        r"C:\Tools\fpcalc.exe"
    )
    assert reopened.findChild(QCheckBox, "automaticFingerprintingCheckBox").isChecked()
    assert reopened.findChild(QCheckBox, "onlineLookupCheckBox").isChecked()
    assert reopened.findChild(QCheckBox, "acoustidEnabledCheckBox").isChecked()
    assert reopened.findChild(QComboBox, "originalAlbumPolicyComboBox").currentText() == (
        "Original artist album · Recommended"
    )
    assert reopened.findChild(QComboBox, "featuredArtistPolicyComboBox").currentData() == (
        "include_featured"
    )
    assert reopened.findChild(QComboBox, "featuredArtistJoinStyleComboBox").currentData() == "ft."
    assert reopened.findChild(QComboBox, "durationDisplayComboBox").currentData() == (
        "minutes_seconds"
    )
    assert reopened.findChild(QComboBox, "themeComboBox").currentText() == "Follow Windows"
    assert not reopened.findChild(QCheckBox, "artworkReleaseGroupCheckBox").isChecked()
    assert not reopened.findChild(QCheckBox, "artworkLocalSourcesCheckBox").isChecked()
    assert reopened.findChild(QSpinBox, "artworkParallelSourcesSpinBox").value() == 4
    assert reopened.findChild(QCheckBox, "fanarttvArtworkEnabledCheckBox").isChecked()
    assert reopened.findChild(QLineEdit, "fanarttvArtworkCredentialRefEdit").text() == (
        "keyring:beatneat/fanarttv"
    )
    assert reopened.findChild(QComboBox, "recoveryLimitModeComboBox").currentData() == (
        "file_count"
    )
    assert reopened.findChild(QComboBox, "backupStrategyComboBox").currentData() == (
        "database_history"
    )
    assert reopened.findChild(QSpinBox, "recoveryMaxFileCountSpinBox").value() == 4321


def test_settings_profile_import_previews_and_preserves_machine_local_values(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    current = UserSettings(
        default_library_location=r"\\server\music",
        fingerprint_executable="custom-fpcalc",
        acoustid_credential_ref="keyring:beatneat/acoustid",
        backup_directory=str(tmp_path / "Backups"),
    )
    with session_factory() as session:
        UserSettingsRepository(session).save(current)
        session.commit()
    profile = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light", scan_batch_size=750), profile)
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *_args, **_kwargs: (str(profile), "JSON settings profile (*.json)"),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    window = MainWindow(session_factory, user_settings=current)
    qtbot.addWidget(window)
    form = window.settings_workspace
    profile_button = window.findChild(QPushButton, "importSettingsProfileButton")
    fingerprint = window.findChild(QLineEdit, "fingerprintExecutableEdit")

    fingerprint.setText("pending-fpcalc")
    profile_button.click()

    with session_factory() as session:
        assert UserSettingsRepository(session).load() == current
    changes = {change.field: change for change in form.pending_changes}
    assert changes["scan_batch_size"].label == "Database batch size"
    assert form.save_status.text() == "Profile ready to review"
    assert fingerprint.text() == "pending-fpcalc"
    assert form.discard_button.isEnabled()
    form.discard_button.click()
    assert form.pending_changes == ()
    assert form.save_status.text() == "Changes discarded"
    assert fingerprint.text() == current.fingerprint_executable

    profile_button.click()
    form.save_button.click()

    with session_factory() as session:
        imported = UserSettingsRepository(session).load()
    assert imported.theme == "light"
    assert imported.scan_batch_size == 750
    assert imported.default_library_location == current.default_library_location
    assert imported.fingerprint_executable == current.fingerprint_executable
    assert imported.acoustid_credential_ref == current.acoustid_credential_ref
    assert imported.backup_directory == current.backup_directory
    assert form.pending_changes == ()


def test_provider_settings_store_acoustid_key_without_persisting_secret_text(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    stored: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QInputDialog,
        "getText",
        lambda *_args, **_kwargs: ("synthetic-client-key", True),
    )
    monkeypatch.setattr(
        maintenance_controller,
        "store_keyring_secret",
        lambda reference, secret: stored.append((reference, secret)),
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.findChild(QPushButton, "storeAcoustidCredentialButton").click()

    reference = window.findChild(QLineEdit, "acoustidCredentialRefEdit")
    assert reference.text() == "keyring:beatneat/acoustid"
    assert stored == [("keyring:beatneat/acoustid", "synthetic-client-key")]
    assert (
        "synthetic-client-key"
        not in window.findChild(QLabel, "acoustidCredentialStatusLabel").text()
    )


def test_naming_preset_saves_and_updates_review_target_preview(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    preset = window.findChild(QComboBox, "namingPresetComboBox")

    preset.setCurrentText("Title - Artist")
    assert window.findChild(QLineEdit, "namingTemplateEdit").text() == ("{title} - {artist}.mp3")
    assert window.findChild(QLabel, "namingPatternPreview").text() == (
        "Keep current folder → Example Song - Example Artist.mp3"
    )
    window.findChild(QPushButton, "saveSettingsButton").click()
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)

    target_path = window.findChild(QLabel, "targetPathPreviewValue")
    assert target_path.text() == "Candidate - Artist.mp3"
    assert target_path.property("changed") is True
    # Inactive dynamic properties are deliberately removed rather than stored as false so
    # Windows Qt styles cannot retain the previous row's approved palette.
    assert target_path.property("approved") is None
    _approve_current_review_for_apply(window)
    assert target_path.property("changed") is True
    assert target_path.property("approved") is True
    assert not song.exists()

    reopened = MainWindow(session_factory)
    qtbot.addWidget(reopened)
    assert reopened.findChild(QComboBox, "namingPresetComboBox").currentText() == ("Title - Artist")


def test_settings_save_confirmation_is_adjacent_accessible_and_visibly_successful(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    window.show()

    save_button = window.findChild(QPushButton, "saveSettingsButton")
    status = window.findChild(QLabel, "settingsSaveStatus")
    window.findChild(QComboBox, "namingPresetComboBox").setCurrentText("Title - Artist")
    save_button.click()

    assert status.text() == "Saved just now"
    assert status.property("tone") == "ok"
    assert "saved" in status.accessibleDescription().casefold()
    assert status.x() > save_button.x()


def test_full_auto_settings_default_off_and_persist_independent_confirmation(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    assert not window.settings_controls.full_auto_processing_setting.isChecked()
    assert window.settings_controls.confirm_full_auto_processing_setting.isChecked()
    assert not window.settings_controls.confirm_full_auto_processing_setting.isEnabled()

    window.settings_controls.full_auto_processing_setting.setChecked(True)
    window.settings_controls.confirm_full_auto_processing_setting.setChecked(False)
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.full_auto_processing_enabled
    assert not settings.confirm_full_auto_processing


def test_full_auto_moderate_evidence_defaults_to_confident_fields_and_persists(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    combo = window.settings_controls.full_auto_moderate_evidence_setting

    assert combo.objectName() == "fullAutoModerateEvidenceComboBox"
    assert combo.currentData() == "apply_confident_fields"
    assert not combo.isEnabled()  # follows the Full Auto Process switch
    window.settings_controls.full_auto_processing_setting.setChecked(True)
    assert combo.isEnabled()

    combo.setCurrentIndex(combo.findData("hold_track"))
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.full_auto_moderate_evidence == "hold_track"


def test_album_change_track_numbers_and_discogs_catalog_settings_persist(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    combo = window.settings_controls.album_change_track_numbers_setting

    assert combo.objectName() == "albumChangeTrackNumbersComboBox"
    assert combo.currentData() == "release_or_clear"
    assert (
        window.settings_controls.discogs_research_enabled_setting.objectName()
        == "discogsResearchEnabledCheckBox"
    )
    assert not window.settings_controls.discogs_research_enabled_setting.isChecked()
    # the artwork providers keep their existing object names
    assert (
        window.settings_controls.fanarttv_artwork_enabled_setting.objectName()
        == "fanarttvArtworkEnabledCheckBox"
    )

    combo.setCurrentIndex(combo.findData("keep"))
    window.settings_controls.discogs_research_enabled_setting.setChecked(True)
    window.settings_controls.discogs_research_credential_setting.setText("keyring:beatneat/discogs")
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.album_change_track_numbers == "keep"
    assert settings.discogs_search_enabled
    assert settings.discogs_credential_ref == "keyring:beatneat/discogs"


@pytest.mark.parametrize("with_companion", [False, True])
def test_library_rename_selected_uses_saved_naming_format_without_changing_mp3_bytes(
    qtbot: object,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    with_companion: bool,
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    source = library / "old-name.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["New Name"]))
    tags.add(TPE1(encoding=3, text=["Artist"]))
    tags.save(source, v2_version=3)
    original = source.read_bytes()
    sidecar = source.with_suffix(".lrc")
    if with_companion:
        sidecar.write_bytes(b"[00:01.12]Synthetic lyrics")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    stat = source.stat()
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=source,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            status="ok",
        )
        inventory.mark_inspected(
            path=source,
            status="ok",
            error_message=None,
            title="New Name",
            artist="Artist",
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
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
    confirmations: list[str] = []

    def confirm(_window: object, _title: str, detail: str, *_buttons: object):
        if not with_companion:
            pytest.fail("Immediate-change mode must not open a Rename confirmation.")
        confirmations.append(detail)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template="{title} - {artist}.mp3",
            backup_directory=str(tmp_path / "backups"),
            apply_changes_immediately=True,
        ),
    )
    qtbot.addWidget(window)
    refresh_receipts: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        window, "queue_media_server_refresh", refresh_receipts.append, raising=False
    )
    table = window.findChild(QTableView, "inventoryTable")
    table.selectRow(0)
    rename = window.findChild(QPushButton, "renameSelectedFilesButton")

    assert rename.isEnabled()
    assert window.library_workspace.findChild(QPushButton, "renameSelectedFilesButton") is None
    window.library_page.handle_pipeline_stage(5)
    # 0.8.5: Rename only… is a More entry that mirrors the button and presses it.
    assert window.review_page.rename_selected_review_action.isEnabled()
    window.review_page.rename_selected_review_action.trigger()
    qtbot.waitUntil(
        lambda: (
            window._filename_preflight_thread is None and window._filename_mutation_thread is None
        ),
        timeout=60_000,
    )

    target = library / "New Name - Artist.mp3"
    assert target.read_bytes() == original
    assert not source.exists()
    assert "completed" in window.status_label.text().casefold()
    journal = FilenameRenameEventStore(session_factory)
    applied = journal.list_recent(limit=1)[0]
    assert applied.event_type == "COMMITTED"
    assert refresh_receipts == [(applied.operation_id,)]
    if with_companion:
        assert len(confirmations) == 1
        assert str(sidecar) in confirmations[0]
        assert str(target.with_suffix(".lrc")) in confirmations[0]
        assert not sidecar.exists()

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    window.navigation.setCurrentRow(Workspace.HISTORY)
    window.history_controller.history_tabs.setCurrentIndex(3)
    undo = window.findChild(QPushButton, "undoLatestFilenameTransactionButton")
    assert undo.isEnabled()
    undo.click()
    qtbot.waitUntil(lambda: window._filename_mutation_thread is None, timeout=60_000)

    assert source.read_bytes() == original
    assert not target.exists()
    assert "undo completed" in window.status_label.text().casefold()
    undone = journal.list_recent(limit=1)[0]
    assert undone.event_type == "COMMITTED"
    assert undone.parent_operation_id == applied.operation_id
    assert refresh_receipts == [(applied.operation_id,), (undone.operation_id,)]
    if with_companion:
        assert sidecar.read_bytes() == b"[00:01.12]Synthetic lyrics"


def test_apply_rename_uses_checked_proposal_rows_without_a_library_selection(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    sources: list[Path] = []
    for number in (1, 2):
        source = library / f"old-{number}.mp3"
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[f"Current {number}"]))
        tags.add(TPE1(encoding=3, text=["Artist"]))
        tags.save(source, v2_version=3)
        sources.append(source)
        _seed_review_candidate(
            session_factory,
            source,
            title=f"New {number}",
            artist="Artist",
        )
        with session_factory.begin() as session:
            inventory = InventoryRepository(session)
            inventory.mark_inspected(
                path=source,
                status="ok",
                error_message=None,
                title=f"Current {number}",
                artist="Artist",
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
                duration_seconds=None,
                bitrate=None,
                sample_rate=None,
                channels=None,
            )
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template="{title} - {artist}.mp3",
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    refresh_receipts: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        window, "queue_media_server_refresh", refresh_receipts.append, raising=False
    )
    window.show()
    qtbot.waitUntil(
        lambda: (
            [
                index.row()
                for index in window.library_page.inventory_table.selectionModel().selectedRows()
            ]
            == [0]
        )
    )
    window.library_page.handle_pipeline_stage(5)
    window.review_page.review_table.selectRow(0)
    window.review_page.review_table.selectionModel().select(
        window.review_page.review_model.index(1, 0),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )
    rename = window.findChild(QPushButton, "renameSelectedFilesButton")

    assert rename.isEnabled()
    assert rename.text() == "Rename"
    assert "2 selected" in rename.accessibleName()
    rename.click()
    qtbot.waitUntil(
        lambda: (
            window._filename_preflight_thread is None and window._filename_mutation_thread is None
        ),
        timeout=60_000,
    )

    assert not any(source.exists() for source in sources)
    assert (library / "Current 1 - Artist.mp3").exists()
    assert (library / "Current 2 - Artist.mp3").exists()
    assert "completed" in window.review_page.review_action_status.text().casefold()
    applied = FilenameRenameEventStore(session_factory).list_recent(limit=1)[0]
    assert applied.event_type == "COMMITTED"
    assert refresh_receipts == [(applied.operation_id,)]


def test_apply_stage_rename_reports_already_matching_files_as_a_no_op(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    source = library / "Song - Artist.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Song"]))
    tags.add(TPE1(encoding=3, text=["Artist"]))
    tags.save(source, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    stat = source.stat()
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=source,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            status="ok",
        )
        inventory.mark_inspected(
            path=source,
            status="ok",
            error_message=None,
            title="Song",
            artist="Artist",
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
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: pytest.fail("A no-op rename must not request confirmation."),
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template="{title} - {artist}.mp3",
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    refresh_receipts: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        window, "queue_media_server_refresh", refresh_receipts.append, raising=False
    )
    window.library_page.inventory_table.selectRow(0)
    window.library_page.handle_pipeline_stage(5)

    window.findChild(QPushButton, "renameSelectedFilesButton").click()
    qtbot.waitUntil(lambda: window._filename_preflight_thread is None, timeout=60_000)

    assert source.exists()
    assert window._filename_mutation_thread is None
    assert refresh_receipts == []
    assert "no filename updates needed" in window.status_label.text().casefold()
    assert "no filename updates needed" in window.review_page.review_action_status.text().casefold()
    assert "1 already matched" in window.status_label.text().casefold()


def test_review_field_locks_drive_preview_and_exact_apply_manifest(
    qtbot: object, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.add(TPE2(encoding=3, text=["Old album artist"]))
    tags.add(TALB(encoding=3, text=["Old album"]))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(
        session_factory,
        song,
        title="Reviewed title",
        artist="Reviewed artist",
        album="Reviewed album",
    )
    with session_factory() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Old title",
            artist="Old artist",
            album="Old album",
            album_artist="Old album artist",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            naming_template="{artist}/{album}/{title}.mp3",
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    title_lock = window.findChild(QCheckBox, "lockTitleFieldCheckBox")
    album_lock = window.findChild(QCheckBox, "lockAlbumFieldCheckBox")

    assert title_lock.isEnabled() and album_lock.isEnabled()
    title_lock.click()
    album_lock.click()
    _approve_current_review_for_apply(window)
    assert title_lock.isEnabled() and album_lock.isEnabled()
    manifest, _target = window.review_apply_controller._selected_file_manifest()

    assert window.findChild(QLabel, "targetPathPreviewValue").text() == "Old title.mp3"
    assert manifest.managed_values.title == "Old title"
    assert manifest.managed_values.artist == "Reviewed artist"
    assert manifest.managed_values.album == "Old album"
    assert manifest.managed_values.album_artist == "Old album artist"
    proposed_title = window.findChild(QLabel, "proposedTitleValue")
    assert proposed_title.text() == "Reviewed title"
    assert proposed_title.property("proposalKept") is True


def test_flat_naming_preset_keeps_review_apply_target_in_current_folder(
    qtbot: object, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    _seed_review_candidate(
        session_factory,
        song,
        title="Reviewed title",
        artist="Reviewed artist",
        album="Reviewed album",
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template="{artist} - {title}.mp3",
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)

    _approve_current_review_for_apply(window)
    manifest, _target = window.review_apply_controller._selected_file_manifest()

    assert window.findChild(QLabel, "targetPathPreviewValue").text() == (
        "Reviewed artist - Reviewed title.mp3"
    )
    assert manifest.target_path == song.with_name("Reviewed artist - Reviewed title.mp3")


def test_review_apply_confirms_exact_companion_paths_even_when_immediate(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    song = library / "song.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.save(song, v2_version=3)
    from beatneat.audio.synthetic_media import mpeg_frames

    with song.open("ab") as stream:
        stream.write(mpeg_frames(layer=3, frames=20, kbps=128))
    companion = song.with_suffix(".lrc")
    companion.write_bytes(b"[00:00.00]Synthetic lyrics")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    _seed_review_candidate(session_factory, song, title="Reviewed title")
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template="{artist} - {title}.mp3",
            backup_directory=str(tmp_path / "backups"),
            apply_changes_immediately=True,
        ),
    )
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    apply_button = _approve_current_review_for_apply(window)
    target = song.with_name("Artist - Reviewed title.mp3")
    planned_companion = target.with_suffix(".lrc")
    confirmations: list[str] = []

    def confirm(
        _parent: object, _title: str, message: str, _buttons: object, _default: object
    ) -> QMessageBox.StandardButton:
        confirmations.append(message)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    apply_button.click()
    # 0.8.64: 60 s like the other applies here. The write flushes the renamed file, its
    # companion and their recovery copies to disk: 3 s alone, 11 s and 18 s under the matrix's
    # disk load (0864c, 0864k); it decodes no picture.
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            target.is_file()
            and window._file_preflight_thread is None
            and window._file_mutation_thread is None
        ),
        timeout=60_000,
    )
    assert len(confirmations) == 1
    assert "Companion file" in confirmations[0]
    assert str(companion) in confirmations[0] and str(planned_companion) in confirmations[0]
    assert str(ID3(target)["TIT2"]) == "Reviewed title"
    assert not song.exists() and not companion.exists()
    assert planned_companion.read_bytes() == b"[00:00.00]Synthetic lyrics"


def test_every_proposed_tag_can_be_kept_current_in_the_approval_snapshot(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "all-current.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Current title"]))
    tags.add(TPE1(encoding=3, text=["Current artist"]))
    tags.add(TALB(encoding=3, text=["Current album"]))
    tags.add(TDRC(encoding=3, text=["1991"]))
    tags.add(TCON(encoding=3, text=["Current genre"]))
    tags.add(TCOM(encoding=3, text=["Current composer"]))
    tags.add(TIPL(encoding=3, people=[["producer", "Current producer"]]))
    tags.add(TPUB(encoding=3, text=["Current publisher"]))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        song,
        title="Proposed title",
        artist="Proposed artist",
        album="Proposed album",
        original_release_date="1971",
        genre="Proposed genre",
        composer="Proposed composer",
        producer="Proposed producer",
        publisher="Proposed publisher",
    )
    with session_factory.begin() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Current title",
            artist="Current artist",
            album="Current album",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=1991,
            date="1991",
            genre="Current genre",
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    lock_names = (
        "lockTitleFieldCheckBox",
        "lockArtistFieldCheckBox",
        "lockAlbumFieldCheckBox",
        "lockDateFieldCheckBox",
        "lockGenreFieldCheckBox",
        "lockComposerFieldCheckBox",
        "lockProducerFieldCheckBox",
        "lockPublisherFieldCheckBox",
        "lockFilenameFieldCheckBox",
    )
    locks = [window.findChild(QCheckBox, name) for name in lock_names]
    assert all(lock is not None and not lock.isHidden() and lock.isEnabled() for lock in locks)
    for lock in locks[1:]:
        lock.click()
    window.review_page.approve_button.click()

    with session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(
            song.absolute(), window.review_selection.candidate_id or ""
        )
    assert decision is not None
    assert decision.keep_current_filename is True
    assert (
        decision.proposed_title,
        decision.proposed_artist,
        decision.proposed_album,
        decision.proposed_date,
        decision.proposed_genre,
        decision.proposed_composer,
        decision.proposed_producer,
        decision.proposed_publisher,
    ) == (
        "Proposed title",
        "Current artist",
        "Current album",
        "1991",
        "Current genre",
        "Current composer",
        "Current producer",
        "Current publisher",
    )


def test_keep_selected_persists_no_changes_and_restores_field_choices(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "durable-keep-selected.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Current title"]))
    tags.add(TPE1(encoding=3, text=["Current artist"]))
    tags.add(TALB(encoding=3, text=["Current album"]))
    tags.add(
        APIC(
            encoding=3,
            mime="image/png",
            type=3,
            desc="Cover",
            data=_ONE_PIXEL_PNG,
        )
    )
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        song,
        title="Proposed title",
        artist="Proposed artist",
        album="Proposed album",
    )
    with session_factory.begin() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Current title",
            artist="Current artist",
            album="Current album",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=1,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        # As the last scan read the file: Approve as is refuses a file changed since its scan.
        status = song.stat()
        scanned = session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(song))
            .values(size_bytes=status.st_size, modified_time_ns=status.st_mtime_ns)
        )
        assert scanned.rowcount == 1

    # 0.8.58: every state, so the decided proposal is listed after the restart.
    settings = UserSettings(path_update_mode="keep_current", review_start_state="all")
    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    locks = (
        window.review_page.lock_title_field_checkbox,
        window.review_page.lock_artist_field_checkbox,
        window.review_page.lock_album_field_checkbox,
    )
    for field_lock in locks:
        field_lock.click()

    # Completing the final Keep current choice offers Approve as is.
    # Before, Approve recorded the kept tags and the song stayed in Review.
    assert window.review_page.approve_button.text() == "Approve as is"
    assert window.review_page.approve_button.isEnabled()
    assert window.review_page.review_model.item(0, 6).text() == "No Changes"
    assert "Approve as is records" in window.review_page.review_action_status.text()
    window.review_page.approve_button.click()
    assert window.review_page.review_action_status.text().startswith("Approved as is")

    window.close()
    restarted = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(restarted)

    # The song left Review as Up to date and stays out of it after a restart.
    assert restarted.review_page.review_model.rowCount() == 0


def test_keep_current_metadata_retains_pending_filename_change(
    qtbot: object, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    song = library / "old-name.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Current title"]))
    tags.add(TPE1(encoding=3, text=["Current artist"]))
    tags.add(TALB(encoding=3, text=["Current album"]))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    _seed_review_candidate(
        session_factory,
        song,
        title="Proposed title",
        artist="Proposed artist",
        album="Proposed album",
    )
    with session_factory.begin() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Current title",
            artist="Current artist",
            album="Current album",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template="{artist} - {title}.mp3",
        ),
    )
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    for field_lock in (
        window.review_page.lock_title_field_checkbox,
        window.review_page.lock_artist_field_checkbox,
        window.review_page.lock_album_field_checkbox,
    ):
        field_lock.click()

    assert window.review_page.review_model.item(0, 6).text() == "Ready · Filename/Path Change"
    assert window.review_page.approve_button.text() == "Approve"
    assert window.review_page.approve_button.isEnabled()
    assert "Approve to record your choice" in window.review_page.review_action_status.text()
    assert (
        window.review_queue_controller.review_item_at_row(0).review_state
        == ReviewState.REQUIRED.value
    )

    window.review_page.approve_button.click()
    assert window.review_page.review_model.item(0, 6).text() == "Approved"
    assert not window.review_page.approve_button.isEnabled()
    window.close()

    restarted = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template="{artist} - {title}.mp3",
            review_start_state="all",  # 0.8.58: every state, so the approved one is listed
        ),
    )
    qtbot.addWidget(restarted)
    assert restarted.review_page.review_model.item(0, 6).text() == "Approved"


def test_process_to_approval_checkpoint_restores_and_routes_resume(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = (tmp_path / "one.mp3", tmp_path / "two.m4a")
    with session_factory.begin() as session:
        repository = LibraryProcessingCheckpointRepository(session)
        repository.begin(paths, selected_scope=True)
        repository.update(stage="Deep Research", completed_units=7, total_units=10)
        repository.mark_resumable()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    assert window.library_page.resume_identification_button.isEnabled()
    assert (
        "Interrupted Process to approval checkpoint"
        in window.library_page.identification_activity_status.text()
    )
    started: list[tuple[tuple[Path, ...], bool, int, str]] = []

    def record_start(
        selected: tuple[Path, ...],
        *,
        selected_scope: bool = False,
        resume_completed_units: int = 0,
        resume_stage: str = "Preparing",
    ) -> None:
        started.append((selected, selected_scope, resume_completed_units, resume_stage))

    monkeypatch.setattr(
        window.library_processing_controller,
        "start_automatic_processing_from_inventory",
        record_start,
    )

    window.identification_controller.resume_identification()

    assert started == [(tuple(path.absolute() for path in paths), True, 7, "Deep Research")]
    assert window._resumable_library_processing_paths == ()


def test_durable_no_changes_state_is_not_reclassified_by_kept_collection_album() -> None:
    item = ReviewQueueItem(
        inventory_record_id=1,
        path="kept.mp3",
        current_title="Title",
        current_artist="Artist",
        current_album="Greatest Hits",
        current_album_artist="Artist",
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id="candidate",
        proposed_title="Title",
        proposed_artist="Artist",
        proposed_album="Greatest Hits",
        confidence_score=0.9,
        candidate_count=1,
        review_state=ReviewState.APPROVED.value,
        provider="synthetic",
        reason="User kept the current values.",
        candidate_status="selected",
        duration_integrity=None,
        effective_change_state="no_changes",
    )

    assert not review_item_requires_album_recheck(item)
    assert (
        review_state_word(
            item,
            has_metadata_changes=False,
            artwork_updated=False,
        )
        == "No Changes"
    )
    assert not review_item_requires_user_action(item)
    assert review_item_requires_user_action(
        replace(
            item,
            review_state=ReviewState.REQUIRED.value,
            effective_change_state="metadata_changes",
        )
    )
    assert review_item_requires_user_action(
        replace(
            item,
            review_state=ReviewState.REQUIRED.value,
            effective_change_state="no_changes",
            current_artwork_count=0,
        )
    )


def test_legacy_applied_compilation_is_reclassified_for_album_recheck() -> None:
    item = ReviewQueueItem(
        inventory_record_id=1,
        path="Johnny Cash - I Walk the Line.mp3",
        current_title="I Walk the Line",
        current_artist="Johnny Cash",
        current_album="Super Hits",
        current_album_artist="Johnny Cash",
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id="legacy-candidate",
        proposed_title="I Walk the Line",
        proposed_artist="Johnny Cash",
        proposed_album="Super Hits",
        confidence_score=0.9,
        candidate_count=1,
        review_state=ReviewState.NOT_READY.value,
        provider="musicbrainz-deep-research",
        reason="Deep Research completed original-album verification v5.",
        candidate_status="applied",
        duration_integrity=None,
        effective_change_state="no_changes",
    )

    assert review_item_requires_album_recheck(item)
    assert (
        review_state_word(
            item,
            has_metadata_changes=False,
            artwork_updated=False,
        )
        == "Album Recheck Needed"
    )


def test_keep_current_artwork_excludes_selected_cover_without_losing_preview(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "keep-current-cover.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(session_factory, song, title="Reviewed title")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    image = CoverArtImage(
        image_id=91,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    artwork = ArtworkCandidate(
        image=image,
        thumbnail=ArtworkImageBytes(
            image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1, final_url=image.image_url
        ),
    )
    window._artwork_discovery = ArtworkDiscovery(
        release=None, candidates=(artwork,), context_id=candidate_id
    )
    window.artwork_lookup_controller.on_artwork_candidate_selected(0)

    keep = window.findChild(QCheckBox, "keepCurrentArtworkCheckBox")
    assert keep.isEnabled()
    keep.click()

    assert keep.isChecked()
    assert window.review_page.proposed_cover_art_preview.pixmap() is not None
    assert window.review_page.proposed_cover_art_preview.property("approvalState") == "kept"
    assert not window.review_page.embed_selected_artwork_button.isEnabled()
    assert "excluded" in window.review_page.proposed_cover_art_status.text().lower()
    assert "1 x 1 px" in window.review_page.proposed_cover_art_status.text()
    assert window.review_page.approve_button.isEnabled()


def _renewal_of_preflight(prepare: Callable[[], object], started: list[bool]) -> None:
    """A stand-in for the Apply preflight: its first step renews the approval as fresh
    execution-time authority (0.8.20: on the preflight's worker, not the GUI thread); the rest
    (the manifest, which needs a backup folder these tests leave out) may refuse."""

    started.append(True)
    with contextlib.suppress(Exception):
        prepare()


def test_keep_current_on_approved_row_renews_exact_apply_values(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "approved-keep-current.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(
        session_factory, song, title="Proposed title", artist="Proposed artist"
    )
    with session_factory.begin() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Current title",
            artist="Current artist",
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
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    window.review_page.approve_button.click()
    title_lock = window.findChild(QCheckBox, "lockTitleFieldCheckBox")
    assert title_lock.isEnabled()
    title_lock.click()
    started: list[bool] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "_start_file_preflight",
        lambda prepare, **_kwargs: _renewal_of_preflight(prepare, started),
    )

    window.review_apply_controller.apply_selected_file_changes()

    assert started == [True]
    with session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(
            song.absolute(), candidate_id
        )
    assert decision is not None
    assert decision.proposed_title == "Current title"


def test_plain_apply_on_approved_row_records_fresh_execution_authority(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "approved-apply-retry.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        title="Approved title",
        artist="Approved artist",
        album="Approved album",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    window.review_page.approve_button.click()
    with session_factory() as session:
        before = IdentificationReviewRepository(session).get_approved_decision(
            song.absolute(), candidate_id
        )
    assert before is not None
    started: list[bool] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "_start_file_preflight",
        lambda prepare, **_kwargs: _renewal_of_preflight(prepare, started),
    )

    window.review_apply_controller.apply_selected_file_changes()

    assert started == [True]
    with session_factory() as session:
        after = IdentificationReviewRepository(session).get_approved_decision(
            song.absolute(), candidate_id
        )
    # 0.8.5: the approval just made, unused and unchanged, is the execution-time authority.
    assert after is not None and after.id == before.id
    # Once an Apply used it (its execution snapshot is bound), the next Apply renews it.
    _bind_execution_snapshot(session_factory, song, candidate_id, after.id, tmp_path)
    window.review_apply_controller.apply_selected_file_changes()
    assert started == [True, True]
    with session_factory() as session:
        renewed = IdentificationReviewRepository(session).get_approved_decision(
            song.absolute(), candidate_id
        )
    assert renewed is not None
    assert renewed.id != before.id
    assert (renewed.proposed_title, renewed.proposed_artist, renewed.proposed_album) == (
        before.proposed_title,
        before.proposed_artist,
        before.proposed_album,
    )


def test_plain_apply_normalizes_legacy_preserve_current_approval_values(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "legacy-approved-apply.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        title="Approved title",
        artist="Approved artist",
        album=None,
    )
    with session_factory.begin() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Current title",
            artist="Current artist",
            album="Current album",
            album_artist="Current artist",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=1984,
            date="1984",
            genre="Jazz",
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        IdentificationReviewRepository(session).approve_candidates(
            (ReviewDecisionTarget(path=song, candidate_id=candidate_id),),
            values_by_candidate={
                candidate_id: ReviewDecisionValues(
                    title="Approved title",
                    artist="Approved artist",
                    album=None,
                    date=None,
                    genre=None,
                    composer=None,
                    producer=None,
                    publisher=None,
                )
            },
        )
    # 0.8.58: every state, so the approved proposal is listed.
    window = MainWindow(session_factory, user_settings=UserSettings(review_start_state="all"))
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    started: list[bool] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "_start_file_preflight",
        lambda prepare, **_kwargs: _renewal_of_preflight(prepare, started),
    )

    window.review_apply_controller.apply_selected_file_changes()

    assert started == [True]
    with session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(
            song.absolute(), candidate_id
        )
    assert decision is not None
    assert decision.proposed_album == "Current album"
    assert decision.proposed_date == "1984"
    assert decision.proposed_genre == "Jazz"


def test_bulk_apply_records_fresh_authority_for_every_approved_row(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seeded = tuple(
        (
            tmp_path / name,
            _seed_review_candidate(
                session_factory,
                tmp_path / name,
                title=name.removesuffix(".mp3"),
                artist="Approved artist",
                album="Approved album",
            )[1],
        )
        for name in ("bulk-one.mp3", "bulk-two.mp3")
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectAll()
    window.approve_selected_candidate()
    window.review_page.review_table.selectAll()
    with session_factory() as session:
        before = {
            candidate_id: IdentificationReviewRepository(session).get_approved_decision(
                path.absolute(), candidate_id
            )
            for path, candidate_id in seeded
        }
    started: list[bool] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "_start_file_preflight",
        lambda prepare, **_kwargs: _renewal_of_preflight(prepare, started),
    )

    class RequestedRowsOnly(tuple):
        def __iter__(self):
            pytest.fail("Bulk Apply must not enumerate the whole displayed Review queue.")

    with monkeypatch.context() as displayed:
        displayed.setattr(window, "_review_items", RequestedRowsOnly(window._review_items))
        window.review_apply_controller.bulk_apply_selected_file_changes()

    assert started == [True]
    with session_factory() as session:
        after = {
            candidate_id: IdentificationReviewRepository(session).get_approved_decision(
                path.absolute(), candidate_id
            )
            for path, candidate_id in seeded
        }
    assert all(before[candidate_id] is not None for _, candidate_id in seeded)
    assert all(after[candidate_id] is not None for _, candidate_id in seeded)
    # 0.8.5: approvals no Apply has used yet are the batch's authority themselves.
    assert all(
        after[candidate_id].id == before[candidate_id].id  # type: ignore[union-attr]
        for _, candidate_id in seeded
    )
    # Once an Apply used them, the next Bulk Apply renews every one.
    for path, candidate_id in seeded:
        _bind_execution_snapshot(
            session_factory,
            path,
            candidate_id,
            after[candidate_id].id,  # type: ignore[union-attr]
            tmp_path,
        )
    window.review_page.review_table.selectAll()
    window.review_apply_controller.bulk_apply_selected_file_changes()
    with session_factory() as session:
        renewed = {
            candidate_id: IdentificationReviewRepository(session).get_approved_decision(
                path.absolute(), candidate_id
            )
            for path, candidate_id in seeded
        }
    assert all(
        renewed[candidate_id].id != before[candidate_id].id  # type: ignore[union-attr]
        for _, candidate_id in seeded
    )


def test_approved_proposal_can_be_reapproved_when_information_is_actionable(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "approved-new-information.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        title="Researched title",
        artist="Researched artist",
        album="Original album",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    window.review_page.approve_button.click()
    with session_factory() as session:
        before = IdentificationReviewRepository(session).get_approved_decision(
            song.absolute(), candidate_id
        )
    assert before is not None
    assert not window.review_page.approve_button.isEnabled()
    updated_candidate = replace(
        window.review_selection.candidates[0], album="Newly researched original album"
    )
    window.review_selection.candidates = (updated_candidate,)
    window.review_selection_controller.show_review_candidate(
        window.review_queue_controller.review_item_at_row(0), updated_candidate
    )
    window.review_selection_controller.update_review_decision_actions()
    assert window.review_page.approve_button.isEnabled()

    window.review_page.approve_button.click()

    with session_factory() as session:
        after = IdentificationReviewRepository(session).get_approved_decision(
            song.absolute(), candidate_id
        )
    assert after is not None
    assert after.id != before.id
    assert after.proposed_album == "Newly researched original album"
    assert "Approved" in window.review_page.review_action_status.text()


def test_approved_artwork_only_change_enables_repeatable_approval(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    song = tmp_path / "approved-artwork-only.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _, candidate_id = _seed_review_candidate(
        session_factory,
        song,
        title="Current title",
        artist="Current artist",
        album="Current album",
    )
    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidate(song, candidate_id)
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Current title",
            artist="Current artist",
            album="Current album",
            album_artist="Current artist",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=1,
            duration_seconds=180,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
    # 0.8.58: every state, so the approved proposal is listed.
    window = MainWindow(session_factory, user_settings=UserSettings(review_start_state="all"))
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    assert not window.review_page.approve_button.isEnabled()
    image = CoverArtImage(
        image_id=93,
        image_url="https://coverartarchive.org/release/test/new-front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    artwork = ArtworkCandidate(
        image=image,
        thumbnail=ArtworkImageBytes(
            image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1, final_url=image.image_url
        ),
    )
    window._artwork_discovery = ArtworkDiscovery(
        release=None,
        candidates=(artwork,),
        context_id=candidate_id,
    )
    monkeypatch.setattr(
        window.artwork_lookup_controller, "start_selected_artwork_fetch", lambda _operation: None
    )

    window.artwork_lookup_controller.on_artwork_candidate_selected(0)

    assert window.review_page.approve_button.isEnabled()
    window.review_page.approve_button.click()
    assert window.review_page.proposed_cover_art_preview.property("approvalState") == "approved"


def test_review_search_filters_all_visible_proposal_fields(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        tmp_path / "genesis-track.mp3",
        artist="Genesis",
        title="I Can't Dance",
        album="We Can't Dance",
    )
    _seed_review_candidate(
        session_factory,
        tmp_path / "abba-track.mp3",
        artist="ABBA",
        title="Knowing Me, Knowing You",
        album="Arrival",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    search = window.findChild(QLineEdit, "reviewSearchBox")

    search.setText("genesis dance")

    assert window.review_page.review_model.rowCount() == 1
    assert window.review_page.review_model.item(0, 0).text() == "genesis-track.mp3"
    assert window.review_page.review_filter_count.text() == "1 of 2 proposals"
    search.clear()
    assert window.review_page.review_model.rowCount() == 2


def test_review_refresh_reapplies_active_state_sort(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seeded = tuple(
        _seed_review_candidate(
            session_factory,
            tmp_path / name,
            title=name.removesuffix(".mp3"),
        )
        for name in ("approved.mp3", "pending-a.mp3", "pending-b.mp3")
    )
    with session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(
            tmp_path / "approved.mp3", seeded[0][1]
        )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    pending_row = next(
        row
        for row in range(window.review_page.review_model.rowCount())
        if window.review_page.review_model.item(row, 0).text() == "pending-a.mp3"
    )
    window.review_page.review_table.selectRow(pending_row)

    window.review_page.approve_button.click()

    states = [
        window.review_page.review_model.item(row, 6).text()
        for row in range(window.review_page.review_model.rowCount())
    ]
    assert window.review_page.review_header.sortIndicatorSection() == 6
    assert window.review_page.review_header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
    assert states == sorted(states)


def test_live_review_growth_preserves_the_selected_path(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, tmp_path / "first.mp3", title="First")
    _seed_review_candidate(session_factory, tmp_path / "second.mp3", title="Second")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    selected_row = next(
        row
        for row in range(window.review_page.review_model.rowCount())
        if window.review_page.review_model.item(row, 0).text() == "second.mp3"
    )
    window.review_page.review_table.selectRow(selected_row)

    _seed_review_candidate(session_factory, tmp_path / "third.mp3", title="Third")
    window.review_queue_controller.reload_review_queue()

    selected = window.review_page.review_table.selectionModel().selectedRows()
    assert len(selected) == 1
    assert (
        Path(window.review_queue_controller.review_item_at_row(selected[0].row()).path).name
        == "second.mp3"
    )


def test_current_metadata_inspection_state_survives_review_reload_without_selection(
    qtbot: object, tmp_path: Path
) -> None:
    """Version-three rescans remain durable instead of reverting after a queue refresh."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        tmp_path / "Ray Charles - Hit The Road Jack.mp3",
        title="Hit the Road Jack",
        artist="Ray Charles",
        album="The Genius Hits the Road",
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.clearSelection()

    window.review_queue_controller.reload_review_queue()

    assert window.review_page.review_model.item(0, 6).text() == "Ready · Metadata Changes"
    window.review_queue_controller.reload_review_queue()
    assert window.review_page.review_model.item(0, 6).text() == "Ready · Metadata Changes"


def test_review_refresh_restores_scrolled_viewport_after_state_sort(
    qtbot: object, tmp_path: Path
) -> None:
    """Approval may update sort data, but must not move the user's viewport to row zero."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    for index in range(80):
        _seed_review_candidate(
            session_factory,
            tmp_path / f"track-{index:03d}.mp3",
            title=f"Title {index:03d}",
        )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.resize(1200, 760)
    window.show()
    qtbot.wait(0)  # type: ignore[attr-defined]
    window.review_page.review_table.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    target_row = 40
    window.review_page.review_table.selectRow(target_row)
    scroll_bar = window.review_page.review_table.verticalScrollBar()
    scroll_bar.setValue(max(1, scroll_bar.maximum() // 2))
    original_scroll = scroll_bar.value()

    window.review_page.approve_button.click()
    qtbot.wait(0)  # type: ignore[attr-defined]

    assert original_scroll > 0
    assert scroll_bar.value() == original_scroll


def test_apply_continuation_selects_next_pre_refresh_row_without_following_reorder(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    for name in ("first.mp3", "second.mp3", "third.mp3"):
        _seed_review_candidate(session_factory, tmp_path / name, title=name.removesuffix(".mp3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.sortByColumn(6, Qt.SortOrder.AscendingOrder)
    second_row = next(
        row
        for row in range(window.review_page.review_model.rowCount())
        if window.review_page.review_model.item(row, 0).text() == "second.mp3"
    )
    window.review_page.review_table.selectRow(second_row)
    next_row = (
        second_row + 1
        if second_row + 1 < window.review_page.review_model.rowCount()
        else second_row - 1
    )
    expected_next_path = Path(
        window.review_queue_controller.review_item_at_row(next_row).path
    ).absolute()
    window.review_queue_controller.capture_review_continuation()

    window.approve_selected_candidate()
    window.review_queue_controller.continue_review_after_apply()

    selected = window.review_page.review_table.selectionModel().selectedRows()
    assert len(selected) == 1
    assert (
        Path(window.review_queue_controller.review_item_at_row(selected[0].row()).path).absolute()
        == expected_next_path
    )


def test_review_field_locks_reset_when_the_selected_file_changes(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, tmp_path / "first.mp3")
    _seed_review_candidate(session_factory, tmp_path / "second.mp3")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    table = window.findChild(QTableView, "reviewQueueTable")
    title_lock = window.findChild(QCheckBox, "lockTitleFieldCheckBox")
    table.selectRow(0)
    title_lock.click()
    assert title_lock.isChecked()

    table.selectRow(1)

    assert not title_lock.isChecked()


def test_review_shows_current_embedded_cover_beside_candidate_fields(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "cover.mp3"
    tags = ID3()
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Current", data=_ONE_PIXEL_PNG))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.findChild(QTableView, "reviewQueueTable").selectRow(0)

    preview = window.findChild(QLabel, "currentCoverArtPreview")
    assert preview.pixmap() is not None and not preview.pixmap().isNull()
    assert window.findChild(QLabel, "currentCoverArtStatus").text().startswith("1 x 1")
    assert "currently embedded" in preview.toolTip()


def test_keep_current_path_mode_persists_and_previews_tag_only_apply(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "Existing folder" / "Original filename.mp3"
    _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    preset = window.findChild(QComboBox, "namingPresetComboBox")

    preset.setCurrentText("Keep current path and filename (tags/artwork only)")

    assert not window.findChild(QLineEdit, "namingTemplateEdit").isEnabled()
    assert window.findChild(QCheckBox, "includeDiscWhenSingleCheckBox").isEnabled()
    assert window.findChild(QLabel, "namingPatternPreview").text() == (
        "Current path and filename will be kept; only reviewed tags/artwork can change."
    )
    window.findChild(QPushButton, "saveSettingsButton").click()
    assert window.findChild(QLabel, "settingsSaveStatus").text() == "Saved just now"
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)

    assert window.findChild(QLabel, "targetPathPreviewValue").text() == song.name

    reopened = MainWindow(session_factory)
    qtbot.addWidget(reopened)
    assert reopened.findChild(QComboBox, "namingPresetComboBox").currentText() == (
        "Keep current path and filename (tags/artwork only)"
    )


def test_writable_artwork_settings_are_enabled_and_safety_labeled(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    # 0.8.11: a section index of groups replaced the tab bar.
    assert window.findChild(QTabWidget, "settingsTabs") is None
    assert window.findChild(QListWidget, "settingsGroupIndex") is not None

    for object_name in (
        "artworkMaxDimensionSpinBox",
        "embedArtworkCheckBox",
        "confirmArtworkReplacementCheckBox",
        "backupDirectoryEdit",
        "backupRetentionSpinBox",
        "recoveryMaxFileCountSpinBox",
        "recoveryMaxGiBSpinBox",
        "recoveryMinFreePercentSpinBox",
    ):
        control = window.findChild(QWidget, object_name)
        assert control is not None
        assert control.isEnabled()

    assert window.findChild(QComboBox, "recoveryLimitModeComboBox").currentData() == "both"
    assert window.findChild(QSpinBox, "recoveryMaxFileCountSpinBox").value() == 3_000
    assert window.findChild(QSpinBox, "recoveryMaxGiBSpinBox").value() == 5
    assert window.findChild(QSpinBox, "recoveryMinFreePercentSpinBox").value() == 5
    assert "Choose a backup directory" in window.findChild(QLabel, "backupUsageStatus").text()
    assert not window.findChild(QPushButton, "clearAllBackupsButton").isEnabled()

    reduced_motion = window.findChild(QWidget, "reducedMotionCheckBox")
    assert reduced_motion is not None
    assert reduced_motion.isEnabled()
    assert not window.findChild(QCheckBox, "confirmArtworkReplacementCheckBox").isChecked()
    artwork_status = window.findChild(QLabel, "artworkAvailabilityLabel")
    backup_status = window.findChild(QLabel, "backupAvailabilityLabel")
    assert "Status" in artwork_status.text()
    assert "Status" in backup_status.text()
    assert artwork_status.property("readOnlyStatus") is True
    assert backup_status.property("readOnlyStatus") is True
    policy_panel = window.findChild(QFrame, "requiredSafetyPolicies")
    assert policy_panel is not None
    assert policy_panel.findChild(QLabel, "safetyPolicyHeading").text() == (
        "Enforced safety policies"
    )
    assert policy_panel.findChild(QLabel, "safetyPolicyStateBadge").text() == "Always on"
    assert len(policy_panel.findChildren(QFrame, "safetyPolicyRow")) == 5
    assert {label.text() for label in policy_panel.findChildren(QLabel, "safetyPolicyTitle")} == {
        "Verified backup before every write",
        "Atomic Apply with exact Undo",
        "Explicit artwork selection",
        "Refuse occupied destination",
        "Exact reviewed path scope",
    }
    dimension = window.findChild(QSpinBox, "artworkMaxDimensionSpinBox")
    original_dimension = dimension.value()
    dimension.stepUp()
    assert dimension.value() == original_dimension + 100
    dimension.stepDown()
    assert dimension.value() == original_dimension
    reduced_label = window.findChild(QLabel, "reducedMotionAvailabilityLabel")
    assert reduced_label is not None
    # 0.7.71 (part D): the status names what Reduced motion changes (off by default).
    assert "standard: busy indicators move" in reduced_label.text().lower()


def test_backup_retention_requires_dry_run_confirmation_and_reports_exact_reclaim(
    qtbot: object,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    operation_id = "9" * 32
    operation = tmp_path / "backups" / operation_id
    operation.mkdir(parents=True)
    (operation / "song.mp3").write_bytes(b"before")
    old = datetime.now(UTC) - timedelta(days=90)
    monkeypatch.setattr(
        BackupRetentionService,
        "_load_states",
        lambda _self: (
            BackupTransactionState(
                operation_id=operation_id,
                parent_operation_id=None,
                transaction_kind="file_apply",
                event_type="ABORTED",
                occurred_at=old,
            ),
        ),
    )
    confirmations: list[str] = []

    def confirm(
        _parent: object,
        _title: str,
        message: str,
        _buttons: object,
        _default: object,
    ) -> QMessageBox.StandardButton:
        confirmations.append(message)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            backup_directory=str(tmp_path / "backups"), backup_retention_days=30
        ),
    )
    qtbot.addWidget(window)

    window.findChild(QPushButton, "reviewBackupRetentionButton").click()

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: "Pruned" in window.findChild(QLabel, "backupRetentionStatus").text(),
        timeout=8000,
    )
    assert len(confirmations) == 1
    assert "MP3 library files and folders" in confirmations[0]
    assert not operation.exists()
    status = window.findChild(QLabel, "backupRetentionStatus").text()
    assert "Pruned 1 transaction directories" in status
    assert "6 B reclaimed" in status
    events = WorkflowActivityEventStore(session_factory).list_recent()
    assert [event.event_type for event in reversed(events)] == [
        "STARTED",
        "COMPLETED",
        "STARTED",
        "COMPLETED",
    ]
    assert [event.message for event in reversed(events) if event.event_type == "STARTED"] == [
        "Review eligible backups",
        "Prune reviewed backups",
    ]


def test_clear_all_backups_button_executes_reviewed_terminal_backup_plan(
    qtbot: object,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    operation_id = "8" * 32
    operation = tmp_path / "backups" / operation_id
    operation.mkdir(parents=True)
    (operation / "song.mp3").write_bytes(b"before")
    monkeypatch.setattr(
        BackupRetentionService,
        "_load_states",
        lambda _self: (
            BackupTransactionState(
                operation_id=operation_id,
                parent_operation_id=None,
                transaction_kind="file_apply",
                event_type="COMMITTED",
                occurred_at=datetime.now(UTC) - timedelta(days=90),
                backup_operation_directory=operation,
            ),
        ),
    )
    monkeypatch.setattr(
        WriteConfirmationDialog,
        "confirm",
        staticmethod(lambda _parent, _spec: True),
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(backup_directory=str(tmp_path / "backups")),
    )
    qtbot.addWidget(window)
    destination = window.findChild(QComboBox, "backupClearDestinationComboBox")
    destination.setCurrentIndex(destination.findData("permanent"))

    window.findChild(QPushButton, "clearAllBackupsButton").click()

    status_label = window.findChild(QLabel, "backupRetentionStatus")
    # The status line follows the finished thread on a later event turn: under load the
    # serial lane once read "Clearing 1 reviewed backup files..." after the folder was gone.
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            window._maintenance_thread is None
            and not operation.exists()
            and "Deleted permanently" in status_label.text()
        ),
        timeout=30_000,
    )
    assert not operation.exists()
    status = status_label.text()
    assert "Deleted permanently" in status
    assert "6 B cleared" in status
    progress = window.findChild(QProgressBar, "backupClearProgressBar")
    assert not progress.isHidden()
    assert progress.value() == 100
    activity = WorkflowActivityEventStore(session_factory).list_recent(limit=2)
    assert [event.event_type for event in activity] == ["COMPLETED", "STARTED"]
    assert all(event.operation_kind == "backup_clear" for event in activity)
    events = WorkflowActivityEventStore(session_factory).list_recent()
    assert [(event.event_type, event.message) for event in reversed(events[2:])] == [
        ("STARTED", "Preview clearing backups"),
        ("COMPLETED", "Backup preview checked"),
    ]


def test_writable_artwork_settings_restore_and_persist_existing_values(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    legacy = UserSettings(
        embed_artwork=True,
        confirm_artwork_replacement=True,
        apply_changes_immediately=True,
        backup_directory=r"C:\legacy-backups",
        backup_retention_days=365,
        artwork_max_dimension=9000,
        reduced_motion=True,
    )
    window = MainWindow(session_factory, user_settings=legacy)
    qtbot.addWidget(window)

    assert window.findChild(QCheckBox, "embedArtworkCheckBox").isChecked()
    assert window.findChild(QCheckBox, "confirmArtworkReplacementCheckBox").isChecked()
    assert window.findChild(QCheckBox, "applyChangesImmediatelyCheckBox").isChecked()
    assert window.findChild(QLineEdit, "backupDirectoryEdit").text() == r"C:\legacy-backups"
    assert window.findChild(QSpinBox, "backupRetentionSpinBox").value() == 365
    assert window.findChild(QSpinBox, "artworkMaxDimensionSpinBox").value() == 9000

    window.findChild(QPushButton, "saveSettingsButton").click()
    with session_factory() as session:
        persisted = UserSettingsRepository(session).load()
    assert persisted.embed_artwork
    assert persisted.confirm_artwork_replacement
    assert persisted.apply_changes_immediately
    assert persisted.backup_directory == r"C:\legacy-backups"
    assert persisted.backup_retention_days == 365
    assert persisted.artwork_max_dimension == 9000
    assert persisted.reduced_motion


def test_library_export_prompts_for_path_privacy_and_writes_selected_format(
    qtbot: object,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    target = tmp_path / "library-report.json"

    def accept_default(dialog: QInputDialog) -> int:
        picker = dialog.findChild(QComboBox)
        assert picker.currentData() == "filename"
        assert picker.currentText() == "Filenames only · Recommended"
        return QInputDialog.DialogCode.Accepted

    monkeypatch.setattr(QInputDialog, "exec", accept_default)
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *_args, **_kwargs: (str(target), "JSON report (*.json)"),
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.findChild(QPushButton, "exportLibraryButton").click()

    assert json.loads(target.read_text(encoding="utf-8")) == []
    assert window.status_label.text().startswith("Exported 0 tracks")


def test_naming_custom_template_survives_preset_switching(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    custom_template = "{album}/{title}.mp3"
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(naming_template=custom_template),
    )
    qtbot.addWidget(window)
    preset = window.findChild(QComboBox, "namingPresetComboBox")
    template = window.findChild(QLineEdit, "namingTemplateEdit")

    assert preset.currentText() == "Custom template"
    assert template.isEnabled()
    assert template.text() == custom_template

    preset.setCurrentText("Artist - Title")
    preset.setCurrentText("Custom template")

    assert template.isEnabled()
    assert template.text() == custom_template


def test_naming_custom_template_is_validated_before_save(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QComboBox, "namingPresetComboBox").setCurrentText("Custom template")
    window.findChild(QLineEdit, "namingTemplateEdit").setText("../{title.__class__}.mp3")

    window.findChild(QPushButton, "saveSettingsButton").click()

    assert window.findChild(QLabel, "settingsSaveStatus").text() == (
        "Not saved · check highlighted values"
    )
    reopened = MainWindow(session_factory)
    qtbot.addWidget(reopened)
    assert reopened.findChild(QComboBox, "namingPresetComboBox").currentText() == (
        "Album Artist/Album/Disc-Track - Title"
    )


def test_single_disc_number_preference_updates_preview_and_persists(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    include_disc = window.findChild(QCheckBox, "includeDiscWhenSingleCheckBox")

    assert include_disc.isChecked()
    include_disc.setChecked(False)
    assert window.findChild(QLabel, "namingPatternPreview").text() == (
        "Reorganize from library root → Example Album Artist\\Example Album\\01 - Example Song.mp3"
    )
    window.findChild(QPushButton, "saveSettingsButton").click()

    reopened = MainWindow(session_factory)
    qtbot.addWidget(reopened)
    assert not reopened.findChild(QCheckBox, "includeDiscWhenSingleCheckBox").isChecked()


def test_fingerprint_status_uses_adapter_availability_and_refreshes_on_save(
    qtbot: object, tmp_path: Path
) -> None:
    """The Settings status reflects the configured executable instead of fixed copy."""

    class ConfiguredAdapter:
        def __init__(self, executable: str) -> None:
            self.executable = executable

        def availability(self) -> FingerprintAvailability:
            if self.executable == "ready-fpcalc":
                return FingerprintAvailability(
                    available=True,
                    executable=Path("C:/Tools/ready-fpcalc.exe"),
                    reason=None,
                )
            return FingerprintAvailability(
                available=False,
                executable=None,
                reason=f"{self.executable} is unavailable.",
            )

        def fingerprint(self, path: Path) -> object:
            raise AssertionError(f"not expected in a settings status test: {path}")

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        session_factory,
        fingerprint_adapter_factory=ConfiguredAdapter,
    )
    qtbot.addWidget(window)
    status = window.findChild(QLabel, "chromaprintStatusLabel")
    assert "Blocked" in status.text()

    window.findChild(QLineEdit, "fingerprintExecutableEdit").setText("ready-fpcalc")
    window.findChild(QPushButton, "saveSettingsButton").click()

    assert "Available" in status.text()
    assert "ready-fpcalc.exe" in status.text()


def test_automatic_fingerprinting_drains_pending_inventory_after_scan(
    qtbot: object, tmp_path: Path
) -> None:
    song = tmp_path / "automatic.mp3"
    song.write_bytes(b"synthetic-audio")
    stat = song.stat()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=song,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            status="pending",
        )
        inventory.mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Automatic",
            artist="Artist",
            album="Album",
            album_artist=None,
            track_number=1,
            track_total=1,
            disc_number=1,
            disc_total=1,
            year=2026,
            date="2026",
            genre=None,
            artwork_count=0,
            duration_seconds=180.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        session.commit()

    class Adapter:
        def availability(self) -> FingerprintAvailability:
            return FingerprintAvailability(True, "synthetic-fpcalc", "available")

        def fingerprint(self, path: Path) -> FingerprintResult:
            assert path == song
            return FingerprintResult("automatic-fingerprint", 180.0)

    window = MainWindow(
        session_factory,
        user_settings=UserSettings(automatic_fingerprinting=True),
        fingerprint_adapter_factory=lambda _executable: Adapter(),
    )
    qtbot.addWidget(window)
    window._automatic_fingerprint_cycle = True

    assert window.fingerprint_controller.start_next_automatic_fingerprint_batch()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.fingerprint_controller.job.thread is None,
        timeout=30_000,
    )

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(song)
    assert record is not None
    assert record.fingerprint == "automatic-fingerprint"
    assert window.findChild(QLabel, "scanStatusLabel").text() == (
        "Automatic fingerprinting complete"
    )


def test_start_scan_applies_saved_database_batch_size(
    qtbot: object, monkeypatch: object, tmp_path: Path
) -> None:
    """The operational batch-size setting configures the next ScanService (0.8.36, part RC:
    with the settings' worker processes and read lanes, ``ScanService.for_settings``)."""
    captured: dict[str, int] = {}

    class RecordingScanService(ScanService):
        def __init__(  # type: ignore[no-untyped-def]
            self, *_args: object, batch_size: int, processes: int, read_lanes: int, **_kwargs
        ) -> None:
            captured["batch_size"] = batch_size
            captured["lanes"] = read_lanes
            assert processes >= 1

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.add_scope_root(tmp_path, recursive=False)
    window.findChild(QSpinBox, "scanBatchSizeSpinBox").setValue(321)
    window.findChild(QPushButton, "saveSettingsButton").click()
    monkeypatch.setattr("beatneat.ui.scan_controller.ScanService", RecordingScanService)
    monkeypatch.setattr("PySide6.QtCore.QThread.start", lambda _thread: None)

    window.start_scan()

    assert captured == {"batch_size": 321, "lanes": 8}
    window.scan_controller.job.thread = None
    window.scan_controller.job.worker = None


def test_selected_files_are_visible_and_captured_in_the_immutable_scan_scope(
    qtbot: object, monkeypatch: object, tmp_path: Path
) -> None:
    class RecordingScanService(ScanService):
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

    song = tmp_path / "single.mp3"
    song.write_bytes(b"not-read-by-ui-test")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.add_scope_files((song,))

    assert window.scope_model.rowCount() == 1
    assert window.scope_model.item(0, 0).text() == str(song)
    assert window.scope_model.item(0, 1).text() == "Selected file"
    monkeypatch.setattr("beatneat.ui.scan_controller.ScanService", RecordingScanService)
    monkeypatch.setattr("PySide6.QtCore.QThread.start", lambda _thread: None)

    window.start_scan()

    assert window.scan_controller.job.worker is not None
    assert window.scan_controller.job.worker._scope == OperationScope(
        roots=(), selected_files=(song,)
    )
    window.scan_controller.job.thread = None
    window.scan_controller.job.worker = None


def test_review_workspace_shows_before_after_evidence_and_records_approval(
    qtbot: object, tmp_path: Path
) -> None:
    """Review uses persisted provider evidence and approval never rewrites current tags."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=song, size_bytes=100, modified_time_ns=1, status="pending"
        )
        inventory.mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Old title",
            artist="Old artist",
            album="Later compilation",
            album_artist=None,
            track_number=7,
            track_total=20,
            disc_number=1,
            disc_total=1,
            year=1999,
            date="1999",
            genre="Rock",
            artwork_count=1,
            duration_seconds=180.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        candidate = IdentificationReviewRepository(session).replace_candidates(
            song,
            (
                CandidateProposal(
                    provider="musicbrainz",
                    provider_recording_id="recording-1",
                    provider_release_id="release-1",
                    title="Canonical title",
                    artist="Canonical artist",
                    album="Original LP",
                    release_group_id="group-1",
                    release_date="1974-09-13",
                    original_release_date="1974-09-13",
                    edition="US vinyl · CAT-100",
                    source_url="https://musicbrainz.org/release/release-1",
                    confidence_score=0.91,
                    rank=1,
                    query_summary="Fingerprint and chronology support this release.",
                    retrieved_at=datetime(2026, 7, 25, tzinfo=UTC),
                    evidence=(
                        EvidenceItem(
                            source="AcoustID",
                            kind="fingerprint",
                            supports=True,
                            weight=0.72,
                            summary="Fingerprint matched recording-1.",
                            source_url="https://acoustid.org/track/example",
                            retrieved_at=datetime(2026, 7, 25, tzinfo=UTC),
                        ),
                    ),
                    genre="Funk",
                    composer="Canonical Composer",
                    producer="Canonical Producer",
                    publisher="Canonical Records",
                ),
            ),
        )[0]
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    review_table = window.findChild(QTableView, "reviewQueueTable")
    assert review_table.model().rowCount() == 1
    review_table.selectRow(0)

    assert window.findChild(QLabel, "currentTitleValue").text() == "Old title"
    assert window.findChild(QLabel, "proposedTitleValue").text() == "Canonical title"
    assert window.findChild(QLabel, "proposedTitleValue").property("changed") is True
    assert window.findChild(QLabel, "proposedArtistValue").property("changed") is True
    assert window.findChild(QLabel, "proposedAlbumValue").property("changed") is True
    assert window.findChild(QLabel, "currentDateValue").text() == "1999"
    assert window.findChild(QLabel, "proposedDateValue").text() == "1974-09-13"
    assert window.findChild(QLabel, "proposedDateValue").property("changed") is True
    assert window.findChild(QLabel, "currentGenreValue").text() == "Rock"
    assert window.findChild(QLabel, "proposedGenreValue").text() == "Funk"
    assert window.findChild(QLabel, "proposedComposerValue").text() == "Canonical Composer"
    assert window.findChild(QLabel, "proposedProducerValue").text() == "Canonical Producer"
    assert window.findChild(QLabel, "proposedPublisherValue").text() == "Canonical Records"
    assert window.findChild(QLabel, "originalReleaseValue").text() == "1974-09-13"
    assert window.findChild(QLabel, "targetPathPreviewValue").text() == (
        "01-07 - Canonical title.mp3"
    )
    evidence_table = window.findChild(QTableView, "evidenceTable")
    assert evidence_table.model().rowCount() == 1
    assert evidence_table.model().data(evidence_table.model().index(0, 1)) == "AcoustID"

    window.findChild(QPushButton, "approveProposalButton").click()
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(song)
        dossier = IdentificationReviewRepository(session).get_dossier(candidate.id)
    assert record is not None
    assert record.title == "Old title"
    assert record.review_state.value == "approved"
    assert dossier is not None
    assert dossier.candidate.status == "selected"
    with session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(song, candidate.id)
    assert decision is not None and decision.proposed_date == "1974-09-13"
    assert decision.proposed_genre == "Funk"
    assert decision.proposed_composer == "Canonical Composer"
    assert decision.proposed_producer == "Canonical Producer"
    assert decision.proposed_publisher == "Canonical Records"
    assert review_table.model().rowCount() == 1
    assert not window.findChild(QPushButton, "approveProposalButton").isEnabled()


def test_review_workspace_highlights_spelling_changes_and_leaves_exact_matches_plain(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=song, size_bytes=100, modified_time_ns=1, status="pending"
        )
        inventory.mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Canonical Title",
            artist="canonical artist",
            album="Original LP",
            album_artist=None,
            track_number=7,
            track_total=20,
            disc_number=1,
            disc_total=1,
            year=1999,
            date="1999",
            genre="Rock",
            artwork_count=1,
            duration_seconds=180.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationReviewRepository(session).replace_candidates(
            song,
            (
                CandidateProposal(
                    provider="musicbrainz",
                    provider_recording_id="recording-1",
                    provider_release_id="release-1",
                    title="Canonical title",
                    artist="Canonical Artist",
                    album="Original LP",
                    release_group_id="group-1",
                    release_date="1974-09-13",
                    original_release_date="1974-09-13",
                    edition=None,
                    source_url=None,
                    confidence_score=0.91,
                    rank=1,
                    query_summary="Fingerprint and chronology support this release.",
                    retrieved_at=datetime(2026, 7, 25, tzinfo=UTC),
                    evidence=(),
                ),
            ),
        )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)

    for name in ("proposedTitleValue", "proposedArtistValue"):
        value = window.findChild(QLabel, name)
        assert value.property("changed") is True
        assert value.property("differenceLabel") == "Capitals only"
    assert window.findChild(QLabel, "proposedAlbumValue").property("changed") is not True


@pytest.mark.parametrize(
    ("current", "proposed"),
    (
        ("I can't make you love me", "I can\N{RIGHT SINGLE QUOTATION MARK}t make you love me"),
        (
            "Budgie - Don't Cry",
            "Budgie\N{NO-BREAK SPACE}\N{EM DASH}\N{NO-BREAK SPACE}"
            "Don\N{RIGHT SINGLE QUOTATION MARK}t Cry",
        ),
        ("Nick of Time", "  NICK   OF TIME  "),
        ("Closing Time", "Closing\N{ZERO WIDTH SPACE}Time"),
        ("ABBA", "\N{LEFT-TO-RIGHT MARK}ABBA"),
        ("Caf\N{LATIN SMALL LETTER E WITH ACUTE}", "Cafe\N{COMBINING ACUTE ACCENT}"),
    ),
)
def test_review_labels_exact_differences_even_when_values_look_the_same(
    current: str, proposed: str
) -> None:
    assert review_values_differ(current, proposed)


def test_review_comparison_clears_stale_changed_style(qtbot: object) -> None:
    label = QLabel("Proposal")
    qtbot.addWidget(label)

    ReviewFieldsController.set_comparison_pair_changed(label, changed=True, approved=True)
    assert label.property("changed") is True
    assert label.property("approved") is True

    ReviewFieldsController.set_comparison_pair_changed(label, changed=False)
    assert label.property("changed") is None
    assert label.property("approved") is None


def test_review_workspace_can_approve_a_current_alternative_candidate(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _seed_review_candidate(session_factory, song, include_alternative=True)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    picker = window.findChild(QComboBox, "reviewCandidateComboBox")

    assert picker.count() == 2
    assert "Rank 1" in picker.itemText(0)
    assert "Rank 2" in picker.itemText(1)
    picker.setCurrentIndex(1)

    assert window.findChild(QLabel, "proposedTitleValue").text() == "Alternative candidate"
    assert window.findChild(QLabel, "reviewEvidenceConfidence").text() == "84% · Needs review"
    assert window.findChild(QWidget, "releaseEvidenceSummary") is not None
    window.findChild(QPushButton, "approveProposalButton").click()

    with session_factory() as session:
        history = IdentificationReviewRepository(session).list_decision_history(limit=10, offset=0)
    assert history[0].proposed_title == "Alternative candidate"
    assert not song.exists()


def test_review_queue_and_evidence_surface_reference_duration_anomalies(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    summary = (
        "Strong duration anomaly: local audio is 120.0 s, 60.0 s (33.3%) shorter than the "
        "180.0 s reference. Possible truncated or extended audio; listen before removal."
    )
    _seed_review_candidate(
        session_factory,
        tmp_path / "short.mp3",
        duration_integrity_summary=summary,
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    # 0.7.20: the anomaly's kind leads the cell (a shorter file without an audit finding).
    assert window.review_page.review_model.item(0, 7).text() == f"Shorter edit -33% · {summary}"
    window.review_page.review_table.selectRow(0)

    kinds = {
        window.review_page.evidence_model.item(row, 2).text()
        for row in range(window.review_page.evidence_model.rowCount())
    }
    assert "duration integrity" in kinds
    assert window.review_page.evidence_model.item(0, 0).text() == "Conflicts"


def test_entering_review_workspace_refreshes_queue(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    assert window.review_page.review_table.model().rowCount() == 0

    _seed_review_candidate(session_factory, song)
    window.navigation.setCurrentRow(Workspace.REVIEW)

    assert window.review_page.review_table.model().rowCount() == 1


def test_review_target_preview_fails_closed_for_invalid_template(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _seed_review_candidate(session_factory, song)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(naming_template="{title.__class__}"),
    )
    qtbot.addWidget(window)

    window.review_page.review_table.selectRow(0)

    assert window.findChild(QLabel, "targetPathPreviewValue").text() == (
        "Unavailable — correct Naming settings"
    )
    assert not song.exists()


def test_review_external_links_open_only_after_explicit_click(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    source_url = "https://musicbrainz.org/release/release-1"
    _seed_review_candidate(session_factory, song, source_url=source_url)
    opened: list[str] = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        lambda url: opened.append(url.toString()) or True,
    )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.review_page.review_table.selectRow(0)
    assert opened == []

    source_button = window.findChild(QPushButton, "openProviderSourceButton")
    musicbrainz_button = window.findChild(QPushButton, "searchMusicBrainzButton")
    discogs_button = window.findChild(QPushButton, "searchDiscogsButton")
    assert source_button.isEnabled()
    assert musicbrainz_button.isEnabled()
    assert discogs_button.isEnabled()

    source_button.click()
    musicbrainz_button.click()
    discogs_button.click()

    assert opened[0] == source_url
    assert opened[1].startswith("https://musicbrainz.org/search?")
    assert opened[2].startswith("https://www.discogs.com/search/?")


def test_fingerprint_completion_refreshes_review_queue(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    inventory_id, _candidate_id = _seed_review_candidate(session_factory, song)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    assert window.review_page.review_table.model().rowCount() == 1

    with session_factory() as session:
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory_id,
            fingerprint_payload="new-fingerprint",
            duration_seconds=180,
            generated_at=datetime(2026, 7, 25, tzinfo=UTC),
        )
        session.commit()
        assert IdentificationReviewRepository(session).list_queue(limit=50, offset=0) == []

    window.fingerprint_controller._on_fingerprint_finished(
        ready=1, blocked=0, failed=0, cancelled=False
    )

    assert window.review_page.review_table.model().rowCount() == 0


@pytest.mark.parametrize("action_name", ("approve_selected_candidate", "keep_selected_unresolved"))
def test_stale_review_action_self_heals_without_leaking_repository_error(
    qtbot: object, tmp_path: Path, action_name: str
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=song, size_bytes=100, modified_time_ns=1, status="pending"
        )
        inventory.mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Old title",
            artist="Old artist",
            album="Old album",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        candidate = IdentificationReviewRepository(session).replace_candidates(
            song,
            (
                CandidateProposal(
                    provider="synthetic",
                    provider_recording_id="recording-1",
                    provider_release_id=None,
                    title="Candidate",
                    artist="Artist",
                    album=None,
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
        )[0]
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_page.review_table.selectRow(0)
    assert window.review_selection.candidate_id == candidate.id
    assert window.review_page.approve_button.isEnabled()

    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=100,
            modified_time_ns=2,
            status="ok",
        )
        session.commit()

    getattr(window, action_name)()

    assert window.review_page.review_table.model().rowCount() == 0
    assert not window.review_page.approve_button.isEnabled()
    assert not window.review_page.reject_button.isEnabled()
    assert "changed" in window.review_page.review_action_status.text().lower()


def test_fingerprint_cancel_action_has_fingerprint_specific_semantics(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song, size_bytes=100, modified_time_ns=1, status="ok"
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    monkeypatch.setattr("PySide6.QtCore.QThread.start", lambda _thread: None)

    window.fingerprint_controller.start_fingerprinting_selected()

    assert window.cancel_button.text() == "Cancel Fingerprinting"
    assert window.cancel_button.accessibleName() == "Cancel active fingerprinting"
    assert "fingerprint" in window.cancel_button.toolTip().lower()
    window.cancel_scan()
    assert window.fingerprint_controller.job.cancellation is not None
    assert window.fingerprint_controller.job.cancellation.is_cancelled()
    assert window.status_label.text() == "Cancelling fingerprinting after the current file..."
    window.fingerprint_controller.job.thread = None
    window.fingerprint_controller.job.worker = None
    window.fingerprint_controller.job.cancellation = None


def test_fingerprint_worker_reports_cancel_requested_during_final_item(tmp_path: Path) -> None:
    token = ScanCancellationToken()
    outcomes: list[tuple[int, int, int, bool]] = []
    progress: list[tuple[int, int, str]] = []

    class Service:
        def fingerprint_file(self, _path: Path) -> object:
            token.request_cancel()
            return SimpleNamespace(fingerprint_state=FingerprintState.READY)

    worker = FingerprintWorker(Service(), (tmp_path / "only.mp3",), token)  # type: ignore[arg-type]
    worker.finished.connect(lambda *outcome: outcomes.append(outcome))
    worker.progress.connect(lambda *update: progress.append(update))

    worker.run()

    assert outcomes == [(1, 0, 0, True)]
    assert progress == [(1, 1, str(tmp_path / "only.mp3"))]


def test_fingerprint_selected_persists_blocked_state_and_keeps_identify_honest(
    qtbot: object, tmp_path: Path
) -> None:
    """The local action reports a missing fpcalc prerequisite instead of appearing to work."""

    class MissingAdapter:
        def availability(self) -> FingerprintAvailability:
            return FingerprintAvailability(
                available=False,
                executable=None,
                reason="Test fpcalc is unavailable.",
            )

        def fingerprint(self, path: Path) -> object:
            raise AssertionError(f"fingerprint must not run for unavailable adapter: {path}")

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song, size_bytes=100, modified_time_ns=1, status="pending"
        )
        session.commit()

    window = MainWindow(
        session_factory, fingerprint_adapter_factory=lambda _executable: MissingAdapter()
    )
    qtbot.addWidget(window)
    window.library_page.inventory_table.selectRow(0)
    fingerprint_button = window.findChild(QPushButton, "fingerprintSelectedButton")
    identify_button = window.findChild(QPushButton, "identifySelectedButton")
    assert fingerprint_button.isEnabled()
    assert not identify_button.isEnabled()
    assert "fingerprint" in identify_button.toolTip().lower()

    fingerprint_button.click()
    qtbot.waitUntil(lambda: window.fingerprint_controller.job.thread is None, timeout=30_000)

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(song)
    assert record is not None
    assert record.fingerprint_state.value == "blocked", (
        window.status_label.text(),
        window.status_label.toolTip(),
    )
    assert record.identification_state.value == "blocked"
    assert record.unresolved_reason == "Test fpcalc is unavailable."
    assert "blocked" in window.status_label.text().lower()


def test_inventory_table_model_fetches_additional_bounded_pages(tmp_path: Path) -> None:
    """Scrolling can expose the complete inventory without materializing it at startup."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for index in range(5):
            inventory.upsert_discovered_file(
                path=tmp_path / f"song-{index}.mp3",
                size_bytes=10,
                modified_time_ns=index,
                status="ok",
            )
        session.commit()
    model = InventoryTableModel(session_factory, page_size=2)

    assert model.canFetchMore()
    model.fetchMore()
    assert model.rowCount() == 4
    model.fetchMore()
    assert model.rowCount() == 5
    assert not model.canFetchMore()


def test_inventory_sort_applies_to_all_database_pages(tmp_path: Path) -> None:
    """Sorting a column orders the entire inventory, not only the loaded page."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for filename in ("alpha.mp3", "zulu.mp3", "mike.mp3"):
            inventory.upsert_discovered_file(
                path=tmp_path / filename,
                size_bytes=10,
                modified_time_ns=1,
                status="ok",
            )
        session.commit()
    model = InventoryTableModel(session_factory, page_size=2)

    model.sort(0, Qt.SortOrder.DescendingOrder)
    assert model.data(model.index(0, 0), int(Qt.ItemDataRole.DisplayRole)) == "zulu.mp3"
    model.fetchMore()
    names = [
        model.data(model.index(row, 0), int(Qt.ItemDataRole.DisplayRole))
        for row in range(model.rowCount())
    ]
    assert names == ["zulu.mp3", "mike.mp3", "alpha.mp3"]


def test_inventory_text_filter_applies_to_all_database_pages(tmp_path: Path) -> None:
    """Filtering runs in SQL across unloaded rows while preserving bounded paging."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for filename in (
            "alpha-studio.mp3",
            "beta-live.mp3",
            "delta-live.mp3",
            "gamma-studio.mp3",
        ):
            inventory.upsert_discovered_file(
                path=tmp_path / filename,
                size_bytes=10,
                modified_time_ns=1,
                status="ok",
            )
        session.commit()
    model = InventoryTableModel(session_factory, page_size=1)

    model.set_filter(InventoryFilter(text=" LIVE "))

    assert model.total_rows == 2
    assert model.rowCount() == 1
    model.fetchMore()
    names = [
        model.data(model.index(row, 0), int(Qt.ItemDataRole.DisplayRole))
        for row in range(model.rowCount())
    ]
    assert names == ["beta-live.mp3", "delta-live.mp3"]
    assert not model.canFetchMore()


def test_inventory_pipeline_filter_uses_persisted_stage_state(tmp_path: Path) -> None:
    """Stage filters query durable state rather than interpreting visible labels."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    pending_path = tmp_path / "pending.mp3"
    running_path = tmp_path / "running.mp3"
    ready_path = tmp_path / "ready.mp3"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for path in (pending_path, running_path, ready_path):
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=10,
                modified_time_ns=1,
                status="ok",
            )
        inventory.mark_fingerprint_running(running_path)
        inventory.mark_fingerprint_ready(
            ready_path,
            fingerprint="algorithm-2-fingerprint",
            duration_seconds=180,
        )
        session.commit()
    model = InventoryTableModel(session_factory)

    model.set_filter(InventoryFilter(pipeline="not_fingerprinted"))

    assert model.total_rows == 1
    assert model.record_at(0).path == pending_path


def test_completed_fingerprint_is_labeled_completed(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "fingerprinted.mp3"
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=song,
            size_bytes=10,
            modified_time_ns=1,
            status="ok",
        )
        inventory.mark_fingerprint_ready(
            song,
            fingerprint="algorithm-2-fingerprint",
            duration_seconds=180,
        )

    model = InventoryTableModel(session_factory)

    assert model.data(model.index(0, 4), model.display_role) == "Completed"
    assert "Fingerprint: Completed" in str(
        model.data(model.index(0, 4), int(Qt.ItemDataRole.ToolTipRole))
    )


@pytest.mark.parametrize(
    ("fingerprint", "provider", "identification", "expected"),
    [
        (
            FingerprintState.RUNNING,
            ProviderLookupState.NOT_STARTED,
            IdentificationState.NOT_STARTED,
            "progress",
        ),
        (
            FingerprintState.READY,
            ProviderLookupState.NOT_STARTED,
            IdentificationState.NOT_STARTED,
            "success",
        ),
        (
            FingerprintState.BLOCKED,
            ProviderLookupState.NOT_STARTED,
            IdentificationState.NOT_STARTED,
            "attention",
        ),
        (
            FingerprintState.FAILED,
            ProviderLookupState.NOT_STARTED,
            IdentificationState.NOT_STARTED,
            "failure",
        ),
        (
            FingerprintState.READY,
            ProviderLookupState.RUNNING,
            IdentificationState.QUERYING,
            "progress",
        ),
        (
            FingerprintState.READY,
            ProviderLookupState.COMPLETED,
            IdentificationState.IDENTIFIED,
            "success",
        ),
        (
            FingerprintState.READY,
            ProviderLookupState.NO_MATCH,
            IdentificationState.UNRESOLVED,
            "attention",
        ),
        (
            FingerprintState.READY,
            ProviderLookupState.FAILED_TERMINAL,
            IdentificationState.FAILED,
            "failure",
        ),
    ],
)
def test_inventory_pipeline_tone_reflects_the_most_advanced_processing_state(
    fingerprint: FingerprintState,
    provider: ProviderLookupState,
    identification: IdentificationState,
    expected: str,
) -> None:
    row = SimpleNamespace(
        fingerprint_state=fingerprint,
        provider_lookup_state=provider,
        identification_state=identification,
    )

    assert inventory_pipeline_tone(row) == expected  # type: ignore[arg-type]


def test_filename_derived_identification_remains_visually_attention_not_success() -> None:
    row = SimpleNamespace(
        fingerprint_state=FingerprintState.READY,
        provider_lookup_state=ProviderLookupState.PARTIAL,
        identification_state=IdentificationState.IDENTIFIED,
        unresolved_reason=("Filename-only identification created after exhaustive Deep Research."),
    )

    assert inventory_pipeline_tone(row) == "attention"  # type: ignore[arg-type]


def test_zero_filled_m4a_has_explicit_corrupt_inventory_labels(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "damaged.m4a"
    reason = "The file is zero-filled and contains no recoverable MP4/M4A audio data."
    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=path,
            size_bytes=1_024,
            modified_time_ns=1,
            status="ok",
        )
        inventory.mark_inspected(
            path=path,
            status="error",
            error_message=reason,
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
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()

    model = InventoryTableModel(session_factory)

    assert model.data(model.index(0, 2)) == "Corrupt Media"
    assert model.data(model.index(0, 3)) == "Failed · Corrupt"
    assert model.data(model.index(0, 4)) == "Blocked · Corrupt"
    assert "known-good source" in str(
        model.data(model.index(0, 3), int(Qt.ItemDataRole.ToolTipRole))
    )


def test_inventory_pipeline_badges_preserve_the_neutral_row_and_selection(
    qtbot: object, tmp_path: Path
) -> None:
    """The state badge reflects journaled fingerprint outcomes while selection stays intact."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    ready_path = tmp_path / "ready.mp3"
    failed_path = tmp_path / "failed.mp3"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for path in (ready_path, failed_path):
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=10,
                modified_time_ns=1,
                status="ok",
            )
        inventory.mark_fingerprint_ready(
            ready_path,
            fingerprint="algorithm-2-fingerprint",
            duration_seconds=180,
        )
        inventory.mark_fingerprint_failed(failed_path, reason="Synthetic failure")
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    model = window.inventory_model

    # 0.8.10: rows are neutral (no background wash); the State column carries the
    # state as a badge (its key in STATE_KEY_ROLE), and the tone role stays for the details.
    tones: dict[Path, str] = {}
    states: dict[Path, str] = {}
    for row in range(model.rowCount()):
        record = model.record_at(row)
        tone = model.data(model.index(row, 0), PIPELINE_ROW_TONE_ROLE)
        background = model.data(model.index(row, 4), int(Qt.ItemDataRole.BackgroundRole))
        assert isinstance(tone, str)
        assert background is None
        assert window.library_page.inventory_table.indexWidget(model.index(row, 0)) is None
        tones[record.path] = tone
        states[record.path] = model.data(model.index(row, INVENTORY_STATE_COLUMN), STATE_KEY_ROLE)

    assert tones == {failed_path: "failure", ready_path: "success"}
    # The synthetic rows' tags were never read: the fingerprinted one is Not started.
    assert states == {failed_path: "failed", ready_path: "not_started"}
    assert isinstance(
        window.library_page.inventory_table.itemDelegateForColumn(INVENTORY_STATE_COLUMN),
        LibraryTrackStateDelegate,
    )

    failed_row = next(
        row for row in range(model.rowCount()) if model.record_at(row).path == failed_path
    )
    ready_row = next(
        row for row in range(model.rowCount()) if model.record_at(row).path == ready_path
    )
    assert model.data(model.index(failed_row, INVENTORY_STATE_COLUMN)) == "Failed"

    tooltip = model.data(model.index(ready_row, 4), int(Qt.ItemDataRole.ToolTipRole))
    assert "Fingerprint: Completed" in tooltip
    assert "Audio duration: 180.0 s" in tooltip
    assert "Completed:" in tooltip
    window.library_page.inventory_table.selectRow(ready_row)
    with session_factory() as session:
        InventoryRepository(session).mark_fingerprint_failed(
            ready_path, reason="Later synthetic failure"
        )
        session.commit()

    assert model.refresh_record(ready_path)
    assert [
        index.row() for index in window.library_page.inventory_table.selectionModel().selectedRows()
    ] == [ready_row]
    assert model.data(model.index(ready_row, 0), PIPELINE_ROW_TONE_ROLE) == "failure"
    assert window.library_page.inventory_table.indexWidget(model.index(ready_row, 0)) is None


def test_inventory_pipeline_filter_vocabulary_selects_actionable_states(tmp_path: Path) -> None:
    """Closed stage views select durable actionable, unresolved, and failure states."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    ready_path = tmp_path / "ready.mp3"
    review_path = tmp_path / "review.mp3"
    unresolved_path = tmp_path / "unresolved.mp3"
    failed_path = tmp_path / "failed.mp3"
    attention_path = tmp_path / "integrity-attention.mp3"
    integrity_failed_path = tmp_path / "integrity-failed.mp3"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        records = {}
        for path in (ready_path, failed_path, attention_path, integrity_failed_path):
            records[path] = inventory.upsert_discovered_file(
                path=path,
                size_bytes=10,
                modified_time_ns=1,
                status="ok",
            )
        inventory.mark_fingerprint_ready(
            ready_path,
            fingerprint="algorithm-2-fingerprint",
            duration_seconds=180,
        )
        inventory.mark_fingerprint_failed(failed_path, reason="Synthetic failure")
        for path, state in (
            (attention_path, "attention"),
            (integrity_failed_path, "fail"),
        ):
            record = records[path]
            assert inventory.save_audio_integrity_if_current(
                inventory_record_id=record.id,
                expected_size_bytes=10,
                expected_modified_time_ns=1,
                state=state,
                summary=f"Synthetic {state} result",
                findings_document="[]",
                audit_version=AUDIT_VERSION,
                checked_at=datetime.now(UTC),
            )
        session.commit()
    _seed_review_candidate(session_factory, review_path)
    _, unresolved_candidate_id = _seed_review_candidate(session_factory, unresolved_path)
    with session_factory() as session:
        IdentificationReviewRepository(session).keep_unresolved(
            unresolved_path,
            unresolved_candidate_id,
            reason="User kept this unresolved",
        )
        session.commit()
    model = InventoryTableModel(session_factory)

    expectations: dict[PipelineFilter, Path] = {
        "ready_to_identify": ready_path,
        "review_required": review_path,
        "unresolved": unresolved_path,
        "failures": failed_path,
        "integrity_attention": attention_path,
        "integrity_fail": integrity_failed_path,
    }
    for pipeline, expected_path in expectations.items():
        model.set_filter(InventoryFilter(pipeline=pipeline))
        assert model.total_rows == 1
        assert model.record_at(0).path == expected_path


def test_library_filter_controls_apply_and_clear_global_sql_filters(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    live_path = tmp_path / "live-recording.mp3"
    studio_path = tmp_path / "studio-recording.mp3"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for path in (live_path, studio_path):
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=10,
                modified_time_ns=1,
                status="ok",
            )
        inventory.mark_fingerprint_ready(
            live_path,
            fingerprint="algorithm-2-fingerprint",
            duration_seconds=180,
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    search = window.findChild(QLineEdit, "inventorySearchBox")
    pipeline = window.findChild(QComboBox, "inventoryPipelineFilter")
    count = window.findChild(QLabel, "inventoryFilterCount")
    clear = window.findChild(QPushButton, "clearInventoryFiltersButton")

    search.setText("live")
    assert window.inventory_model.total_rows == 1
    assert window.inventory_model.record_at(0).path == live_path
    assert count.text() == "1 of 2 tracks"

    pipeline.setCurrentIndex(pipeline.findData("not_fingerprinted"))
    assert window.inventory_model.total_rows == 0
    assert count.text() == "0 of 2 tracks"

    window.library_processing_controller._library_processing_current_stage = "Deep Research"
    window._library_processing_active_paths = {studio_path.absolute()}
    clear.click()
    assert search.text() == ""
    assert pipeline.currentData() == "all"
    assert window.inventory_model.total_rows == 2
    assert count.text() == "2 tracks"
    studio_row = next(
        row
        for row in range(window.inventory_model.rowCount())
        if window.inventory_model.record_at(row).path == studio_path
    )
    assert window.inventory_model.data(window.inventory_model.index(studio_row, 6)) == (
        "Deep Research…"
    )


def test_deep_research_eta_reports_remaining_time_from_expensive_stage_history() -> None:
    label = deep_stage_eta_label(
        started_at=100.0,
        completed=2,
        total=10,
        historical_seconds_per_item=90.0,
        completed_elapsed_seconds=180.0,
        active=True,
        now=300.0,
    )

    assert label == "Deep Research ETA ~11:40"


def test_choose_folder_uses_dialog_selection(
    qtbot: object, monkeypatch: object, tmp_path: Path
) -> None:
    """The Add Folder button path goes through the same persisted add method."""
    selected = tmp_path / "Music"
    selected.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(selected))

    window.choose_folder()

    with session_factory() as session:
        roots = RootRepository(session).list_roots()
    assert roots[0].path == selected


def test_choose_folder_respects_visible_recursion_control(
    qtbot: object, monkeypatch: object, tmp_path: Path
) -> None:
    """Users can choose current-folder-only operation before adding each root."""
    selected = tmp_path / "Singles"
    selected.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    checkbox = window.findChild(QCheckBox, "recursiveCheckBox")
    assert checkbox is not None
    checkbox.setChecked(False)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(selected))

    window.choose_folder()

    with session_factory() as session:
        roots = RootRepository(session).list_roots()
    assert roots[0].recursive is False


def test_scan_progress_and_finish_refresh_ui(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Progress and finish slots update status text and refresh all data views."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    review_refreshes: list[None] = []
    monkeypatch.setattr(
        window.review_queue_controller, "reload_review_queue", lambda: review_refreshes.append(None)
    )

    window.scan_controller._on_scan_progress(
        type("Progress", (), {"files_seen": 3, "message": "Scanned"})()
    )
    assert "Scanning Library" in window.status_label.text()
    assert "3 / ~4 files" in window.status_label.text()
    assert "ETA" in window.status_label.text()
    window.scan_controller._on_scan_finished(object())

    assert window.library_page.scan_button.isEnabled()
    assert window.status_label.text() == "Scan complete"
    assert review_refreshes == [None]


def test_scan_shows_history_seeded_time_remaining_before_first_file(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    monkeypatch.setattr(window.scan_controller, "_historical_scan_seconds_per_item", lambda: 2.0)

    window.scan_controller.begin_scan_progress(
        scope_label="5 selected files",
        selected_files=tuple(tmp_path / f"track-{index}.mp3" for index in range(5)),
    )

    assert "Scanning 5 selected files" in window.status_label.text()
    assert "0 / 5 files" in window.status_label.text()
    assert "ETA ~0:10" in window.status_label.text()
    assert "approximate" in window.status_label.toolTip()
    window.scan_controller._scan_eta_timer.stop()


def test_integrations_actions_use_real_single_ellipsis_labels(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    store_token = window.findChild(QPushButton, "storePlexCredentialButton")
    choose_root = window.findChild(QPushButton, "choosePlexWindowsRootButton")

    assert store_token is not None
    assert choose_root is not None
    assert store_token.text() == "Change…"
    assert choose_root.text() == "Choose…"
    update_mode = window.findChild(QComboBox, "plexSyncModeComboBox")
    assert update_mode is not None
    assert update_mode.itemText(0) == "Manual · Recommended while testing"
    empty_policy = window.findChild(QComboBox, "plexEmptyFieldPolicyComboBox")
    assert empty_policy is not None
    assert empty_policy.currentData() == "preserve_plex"
    assert empty_policy.itemText(0) == "Preserve existing Plex value · Recommended"

    integrations = window.findChild(QWidget, "integrationsSettingsTab")
    assert integrations is not None
    visible_strings: list[str] = []
    for widget_type in (QLabel, QPushButton, QCheckBox, QLineEdit, QComboBox):
        for widget in integrations.findChildren(widget_type):
            visible_strings.extend((widget.toolTip(), widget.accessibleName()))
            if isinstance(widget, (QLabel, QPushButton, QCheckBox)):
                visible_strings.append(widget.text())
            if isinstance(widget, QLineEdit):
                visible_strings.append(widget.placeholderText())
            if isinstance(widget, QComboBox):
                visible_strings.extend(widget.itemText(index) for index in range(widget.count()))
    assert not any(marker in value for value in visible_strings for marker in ("Â", "Ã", "â", "�"))


def test_artwork_search_timeout_requests_cooperative_cancel(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    cancellation = ScanCancellationToken()
    window._cover_art_operation = "discovery"
    window._cover_art_cancellation = cancellation
    window.cancel_button.setEnabled(True)

    window.artwork_lookup_controller._timeout_cover_art_search()

    assert cancellation.is_cancelled()
    assert window.artwork_lookup_controller._cover_art_search_timed_out is True
    assert not window.cancel_button.isEnabled()
    assert "90-second limit" in window.review_page.cover_art_metadata_status.text()


def test_terminal_scan_refreshes_persistent_job_drawer(qtbot: object, tmp_path: Path) -> None:
    """Durable activity becomes visible globally without reopening the shell."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    assert window.findChild(QTableView, "jobDrawerTable").model().rowCount() == 0

    with session_factory() as session:
        jobs = ScanJobRepository(session)
        job = jobs.create_queued(OperationScope(roots=(ScanRoot(tmp_path / "Music"),)))
        jobs.finish(job.id, status="completed")
        session.commit()

    window.scan_controller._on_scan_finished(
        ScanResult(files_seen=0, errors=0, job_id=job.id, cancelled=False)
    )

    model = window.findChild(QTableView, "jobDrawerTable").model()
    assert model.rowCount() == 1
    assert model.data(model.index(0, 1)) == "Completed"


def test_recent_jobs_includes_each_durable_transaction_family(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "activity.sqlite3"))
    now = datetime.now(UTC)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    def event(kind: str, operation_id: str, payload: dict[str, object]) -> SimpleNamespace:
        return SimpleNamespace(
            operation_id=operation_id,
            transaction_kind=kind,
            event_type="COMMITTED",
            event_index=4,
            payload=payload,
            occurred_at=now,
        )

    monkeypatch.setattr(
        ArtworkTransactionEventStore,
        "list_recent",
        lambda _self, **_kwargs: (
            event("artwork_apply", "a" * 32, {"source_path": str(tmp_path / "art.mp3")}),
        ),
    )
    monkeypatch.setattr(
        FileTransactionEventStore,
        "list_recent",
        lambda _self, **_kwargs: (
            event("file_apply", "b" * 32, {"target": str(tmp_path / "tags.mp3")}),
        ),
    )
    monkeypatch.setattr(
        BulkFileTransactionEventStore,
        "list_recent",
        lambda _self, **_kwargs: (event("bulk_file_apply", "c" * 32, {"member_count": 3}),),
    )

    window.job_surface_controller.refresh_job_drawer()
    labels = {
        window.job_surface_controller.job_model.item(row, 0).text()
        for row in range(window.job_surface_controller.job_model.rowCount())
    }

    assert labels == {
        "Artwork · aaaaaaaa",
        "Tags/path · bbbbbbbb",
        "Bulk tags/path · cccccccc",
    }


def test_queued_scan_is_explicitly_resumable_from_recent_jobs(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        job = ScanJobRepository(session).create_queued(
            OperationScope(roots=(ScanRoot(tmp_path / "Music"),))
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.job_surface_controller.job_table.selectRow(0)

    assert (
        window.job_surface_controller.job_model.item(0, 0).data(Qt.ItemDataRole.UserRole) == job.id
    )
    assert window.job_surface_controller.resume_scan_job_button.isEnabled()


def test_scan_worker_can_resume_one_durable_job() -> None:
    class ResumeService:
        def __init__(self) -> None:
            self.job_ids: list[str] = []

        def resume(self, job_id: str, **_kwargs: object) -> str:
            self.job_ids.append(job_id)
            return "resumed"

    service = ResumeService()
    results: list[object] = []
    worker = ScanWorker(
        service,  # type: ignore[arg-type]
        None,
        ScanCancellationToken(),
        job_id="durable-job-id",
    )
    worker.finished.connect(results.append)

    worker.run()

    assert service.job_ids == ["durable-job-id"]
    assert results == ["resumed"]


def test_scan_worker_emits_failure_instead_of_leaking_exception(tmp_path: Path) -> None:
    """Worker exceptions cross the thread boundary as a terminal failure signal."""

    class FailingService:
        def scan(self, *_args: object, **_kwargs: object) -> object:
            raise RuntimeError("synthetic worker failure")

    errors: list[str] = []
    worker = ScanWorker(
        FailingService(),  # type: ignore[arg-type]
        OperationScope(roots=(ScanRoot(tmp_path),)),
        ScanCancellationToken(),
    )
    worker.failed.connect(errors.append)

    worker.run()

    assert errors == ["synthetic worker failure"]


def test_cancel_scan_requests_safe_cancellation_and_freezes_scope_controls(
    qtbot: object, tmp_path: Path
) -> None:
    """A visible Cancel action cooperatively stops work while scope controls stay frozen."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    token = ScanCancellationToken()
    window.scan_controller.job.cancellation = token

    window._set_scanning_state(True)

    assert not window.library_page.scan_button.isEnabled()
    assert not window.library_page.add_button.isEnabled()
    assert not window.library_page.remove_button.isEnabled()
    assert not window.library_page.recursive_checkbox.isEnabled()
    assert window.cancel_button.isEnabled()
    window.cancel_scan()
    assert token.is_cancelled()
    assert not window.cancel_button.isEnabled()
    assert window.status_label.text() == "Cancelling after the current file..."


def test_cancelled_and_failed_scans_restore_ui_state(qtbot: object, tmp_path: Path) -> None:
    """Every terminal worker path restores controls and reports an accurate status."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window._set_scanning_state(True)

    window.scan_controller._on_scan_finished(
        ScanResult(files_seen=3, errors=0, job_id="cancelled-job", cancelled=True)
    )
    assert window.status_label.text() == "Scan cancelled after 3 files"
    assert window.library_page.scan_button.isEnabled()
    assert not window.cancel_button.isEnabled()

    window._set_scanning_state(True)
    window.scan_controller._on_scan_failed("synthetic failure")
    assert window.status_label.text() == "Scan failed"
    assert "synthetic failure" in window.status_label.toolTip()
    assert window.library_page.scan_button.isEnabled()


def test_progress_slot_accepts_worker_payload_shape(qtbot: object, tmp_path: Path) -> None:
    """Progress text remains usable with the lightweight queued-signal payload."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.scan_controller._on_scan_progress(SimpleNamespace(files_seen=42))

    assert "42 / ~43 files" in window.status_label.text()
    assert "ETA" in window.status_label.text()


def test_close_during_scan_requests_cancel_and_defers_window_close(
    qtbot: object, tmp_path: Path
) -> None:
    """Closing never destroys an active QThread; it waits for cooperative scan shutdown."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    token = ScanCancellationToken()
    window.scan_controller.job.cancellation = token

    class RunningThread:
        @staticmethod
        def isRunning() -> bool:
            return True

    class FakeCloseEvent:
        ignored = False

        def ignore(self) -> None:
            self.ignored = True

    window.scan_controller.job.thread = RunningThread()  # type: ignore[assignment]
    event = FakeCloseEvent()

    window.closeEvent(event)  # type: ignore[arg-type]

    assert event.ignored
    assert token.is_cancelled()
    assert window._close_after_scan
    assert window.status_label.text() == "Cancelling before exit..."


def test_close_waits_for_active_artwork_transaction(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    class RunningThread:
        @staticmethod
        def isRunning() -> bool:
            return True

    class FakeCloseEvent:
        ignored = False

        def ignore(self) -> None:
            self.ignored = True

    window._artwork_mutation_thread = RunningThread()  # type: ignore[assignment]
    event = FakeCloseEvent()
    closed: list[bool] = []
    monkeypatch.setattr(window, "close", lambda: closed.append(True))

    window.closeEvent(event)  # type: ignore[arg-type]

    assert event.ignored
    assert window._close_after_scan
    assert "artwork transaction" in window.status_label.text().lower()
    window.artwork_apply_controller._on_artwork_mutation_thread_finished()
    assert closed == [True]


def test_review_queue_uses_independent_columns_and_equal_workspace_split(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, tmp_path / "proposal.mp3")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.wait(20)

    table = window.findChild(QTableView, "reviewQueueTable")
    headers = [
        table.model().headerData(column, Qt.Orientation.Horizontal)
        for column in range(table.model().columnCount())
    ]
    assert headers == [
        "File",
        "Artist",
        "Title",
        "Album",
        "Confidence",
        "Provider",
        "State",
        "Integrity",
        "Changes",
        "Evidence",
    ]
    assert table.isSortingEnabled()
    for column in range(table.model().columnCount()):
        assert (
            table.horizontalHeader().sectionResizeMode(column) == QHeaderView.ResizeMode.Interactive
        )

    # 0.8.5: the queue, the proposal and the evidence drawer, closed; 0.8.14: the
    # queue takes three quarters of the width and the proposal one quarter.
    splitter = window.findChild(QSplitter, "reviewWorkspaceSplitter")
    queue, proposal, evidence = splitter.sizes()
    assert proposal > 0 and queue > proposal
    assert evidence == 0 and window.review_workspace.evidence_drawer.isHidden()


def test_documentation_workspace_and_context_help_are_reachable(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.show_documentation("maintenance")

    # 0.8.61: the rail marks Documentation, its row below Settings (0.8.4 had none).
    assert window.navigation.currentRow() == Workspace.DOCUMENTATION
    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert window.workspace_stack.currentWidget().objectName() == "documentationPage"
    assert all(
        button.toolTip().strip()
        for button in window.findChildren(QPushButton)
        if button.isVisibleTo(window)
    )


def test_reducing_cache_retention_prunes_and_reports_results(
    qtbot: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        ProviderCacheRepository(session).upsert(
            provider="provider",
            key="old-result",
            payload={"title": "Old result"},
            retrieved_at=datetime.now(UTC) - timedelta(days=31),
        )
        session.commit()
    window = MainWindow(session_factory, cache_dir=tmp_path / "cache")
    qtbot.addWidget(window)
    notices: list[str] = []
    monkeypatch.setattr(
        window.shell, "announce", lambda _title, detail="", **_kwargs: notices.append(detail)
    )
    window.settings_controls.cache_ttl_setting.setCurrentIndex(
        window.settings_controls.cache_ttl_setting.findData(7)
    )

    window.save_settings()

    qtbot.waitUntil(lambda: bool(notices), timeout=5000)  # type: ignore[attr-defined]
    with session_factory() as session:
        assert ProviderCacheRepository(session).summary().record_count == 0
        assert UserSettingsRepository(session).load().cache_ttl_days == 7
    # 0.8.15: the result is a completion message, not a box.
    assert len(notices) == 1
    assert "1 provider-cache records" in notices[0]
    events = WorkflowActivityEventStore(session_factory).list_recent()
    assert [(event.event_type, event.source_path) for event in reversed(events)] == [
        ("STARTED", "Maintenance · Provider cache"),
        ("COMPLETED", "Maintenance · Provider cache"),
    ]
    assert window.settings_controls.cache_space_status.text().startswith("Cache space ·")


def test_disk_alert_triggers_only_when_usage_exceeds_eighty_five_percent(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 0.8.17: the banner warns below cache_space_warning_percent free (15 %; 10 % before).
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    free = {"percent": 16.0}

    class NearlyFullCache:
        @staticmethod
        def statistics() -> object:
            return SimpleNamespace(
                total_cache_bytes=1024,
                record_count=2,
                cache_file_count=1,
                disk_free_percent=free["percent"],
            )

    window._cache_maintenance = NearlyFullCache()  # type: ignore[assignment]
    window.maintenance_controller.refresh_cache_status(show_alert=True)
    assert window.banners.banner("cache-space") is None  # 16 % free: nothing to say

    free["percent"] = 9.0
    window.maintenance_controller.refresh_cache_status(show_alert=True)
    window.maintenance_controller.refresh_cache_status(show_alert=True)

    # 0.8.15: one banner (a modal box before), updated in place by each measurement.
    banners = [banner for banner in window.banners.area.banners() if banner.key == "cache-space"]
    assert len(banners) == 1
    assert banners[0].text() == (
        "The cache volume is 91.0% used and only 9.0% free. Reduce cache retention or "
        "free disk space before running more provider and artwork operations."
    )
    assert not window.findChildren(QMessageBox)


def test_artwork_gallery_labels_another_acts_album() -> None:
    """0.7.24: a catalog cover of another act's album of the same title is labelled as such."""

    image = CoverArtImage(
        image_id=314135322,
        image_url="https://is1-ssl.mzstatic.com/image/thumb/Music/find-your-way/3000x3000bb.jpg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Acappella · Find Your Way",
        provider_key="itunes",
        provider_name="Apple iTunes",
    )

    labelled = artwork_candidate_list_text(ArtworkCandidate(image, None, another_act=True))
    plain = artwork_candidate_list_text(ArtworkCandidate(image, None))

    assert labelled.splitlines()[0] == "Front · Apple iTunes · another act's album"
    assert plain.splitlines()[0] == "Front · Apple iTunes"


def test_job_refusal_names_the_job_and_home_reports_empty_actions(qtbot, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    held = True
    monkeypatch.setattr(window, "_blocking_job_key", lambda **_: "scan" if held else None)
    monkeypatch.setattr(
        window.shell, "running_jobs", lambda: (SimpleNamespace(key="scan", label="Library scan"),)
    )
    monkeypatch.setattr(window.library_actions_controller, "update_library_actions", lambda: None)

    assert window._reject_start_while_busy()
    expected = "Available when the scan finishes."
    assert window.status_label.text() == expected
    assert window.status_label.toolTip() == expected
    held = False
    assert not window._reject_start_while_busy()

    monkeypatch.setattr(window.shell, "_health_paths", None)
    window.shell._shorten_paths()
    assert "path lengths" in window.status_label.text()
    monkeypatch.setattr(window.shell, "_health_fingerprints", None)
    window.shell._retry_fingerprints()
    assert "fingerprints" in window.status_label.text()
