from __future__ import annotations

import wave
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QWidget
from pytestqt.qtbot import QtBot
from sqlalchemy import select

from beatneat.application.metadata_mutation import capture_file_identity
from beatneat.application.recognition_preflight import RecognitionPilot, RecognitionPricing
from beatneat.audio.recognition_excerpt import pcm_wav_excerpt
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.recognition_repository import RecognitionRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.pipeline import IdentificationState
from beatneat.providers.audd_prepaid import AudDMatch, AudDPrepaidReply
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.recognition_preflight import RecognitionPreviewDialog
from beatneat.ui.recognition_review import RecognitionReviewDialog
from beatneat.ui.track_menu_controller import TrackMenuController


def test_review_requires_audition_and_permission_then_shows_saved_attributed_evidence(
    qtbot: QtBot, tmp_path: Path
) -> None:
    path = tmp_path / "synthetic.wav"
    with wave.open(str(path), "wb") as writer:
        writer.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        writer.writeframes(b"\x11\x22" * 16_000)
    engine = create_database(tmp_path / "inventory.sqlite3")
    sessions = create_session_factory(engine)
    parent = QWidget()
    qtbot.addWidget(parent)
    try:
        with sessions.begin() as session:
            stat = path.stat()
            InventoryRepository(session).upsert_discovered_file(
                path=path, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns, status="ok"
            )
            track = session.scalar(select(InventoryRecordModel))
            assert track is not None
            track.identification_state = IdentificationState.UNRESOLVED.value
        auditioned: list[bytes] = []
        uploads: list[bytes] = []

        def dispatch(clip: bytes) -> AudDPrepaidReply:
            uploads.append(clip)
            return AudDPrepaidReply("matched", True, AudDMatch("<b>Test title</b>", "Test artist"))

        pilot = RecognitionPilot(
            sessions,
            consent_enabled=lambda: True,
            network_enabled=lambda: True,
            writer_allowed=lambda: True,
            pricing=lambda: RecognitionPricing.from_settings(
                invoice_microunits=None, limit_microunits=5_000
            ),
            decoder=lambda data, _suffix, start, length: pcm_wav_excerpt(
                data, start_ms=start, length_ms=length
            ),
            make_submission=lambda clip: lambda: dispatch(clip),
        )
        dialog = RecognitionReviewDialog(parent, pilot, path, audition=auditioned.append)
        dialog.open()
        qtbot.waitUntil(dialog.prepare.isEnabled, timeout=5000)
        dialog.length.setValue(1.0)

        seen_prices: list[str] = []
        disclosures: list[str] = []
        attempts = []

        def approve_when_visible() -> None:
            child = dialog.findChild(RecognitionPreviewDialog)
            if child is None or not child.isVisible():
                return
            timer.stop()
            seen_prices.append(child.cost_label.text())
            disclosures.append(child.privacy_label.text())
            assert "AudD" in child.windowTitle()
            assert child.approve_button.text() == "Send excerpt to AudD"
            child.accept()
            attempts.append(child.result())
            child.rights_checkbox.setChecked(True)
            child.accept()
            attempts.append(child.result())
            child.play_button.click()
            child.approve_button.click()

        timer = QTimer(dialog)
        timer.setInterval(5)
        timer.timeout.connect(approve_when_visible)
        timer.start()
        dialog.prepare.click()
        qtbot.waitUntil(lambda: "Test title" in dialog.status.text(), timeout=10000)
        assert attempts == [QDialog.DialogCode.Rejected, QDialog.DialogCode.Rejected]
        assert len(auditioned) == 1 and uploads == auditioned
        assert "2026-11-27" in seen_prices[0] and "US$0.005" in seen_prices[0]
        assert "one prepaid credit" in seen_prices[0]
        assert "de-identified" in disclosures[0] and "unconfirmed" in disclosures[0]
        assert "From AudD paid recognition. Not confirmed" in dialog.status.text()
        assert "<b>Test title</b>" in dialog.status.text()
        assert dialog.status.textFormat() == Qt.TextFormat.PlainText
        assert not dialog.prepare.isEnabled()

        restored = RecognitionReviewDialog(parent, pilot, path, audition=auditioned.append)
        restored.open()
        qtbot.waitUntil(lambda: "Test title" in restored.status.text(), timeout=5000)
        assert not restored.prepare.isEnabled()
        assert len(uploads) == 1
    finally:
        engine.dispose()


def test_library_menu_explains_why_audd_is_unavailable_when_network_privacy_is_off(
    tmp_path: Path,
) -> None:
    path = tmp_path / "synthetic.wav"
    selected = SimpleNamespace(
        path=path, identification_state=IdentificationState.UNRESOLVED, candidate_count=0
    )
    controller = SimpleNamespace(
        _window=SimpleNamespace(
            _user_settings=UserSettings(commercial_recognition="on", online_lookup_enabled=False),
            _safe_mode=False,
            database_writer_state="ready",
            library_actions_controller=SimpleNamespace(
                selected_inventory_records=lambda *, limit: [selected]
            ),
        ),
        _open_recognition=lambda _path: None,
    )
    menu = TrackMenuController._recognition_item(controller, (path,))
    assert menu is not None
    assert not menu.enabled
    assert "Network privacy" in menu.tooltip


def test_saved_audd_match_appears_as_unconfirmed_evidence_in_library_and_review(
    qtbot: QtBot, tmp_path: Path
) -> None:
    path = tmp_path / "synthetic.wav"
    with wave.open(str(path), "wb") as writer:
        writer.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        writer.writeframes(b"\x11\x22" * 16_000)
    source = capture_file_identity(path)
    engine = create_database(tmp_path / "inventory.sqlite3")
    sessions = create_session_factory(engine)
    try:
        with sessions.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=path,
                size_bytes=source.size_bytes,
                modified_time_ns=source.modified_time_ns,
                status="ok",
            )
            record = session.scalar(select(InventoryRecordModel))
            assert record is not None
            record.identification_state = IdentificationState.UNRESOLVED.value
            repository = RecognitionRepository(session)
            track = repository.get_track(path)
            assert track is not None
            assert repository.reserve(
                track,
                source=source,
                clip_sha256="b" * 64,
                cost_microunits=5000,
                cost_cap_microunits=5000,
                quote_source="Synthetic invoice",
                quote_date=None,
                currency="USD",
                terms_version="synthetic-terms",
            )
            repository.record_result(
                track, state="matched", charged=True, title="<b>Possible song</b>", artist="Artist"
            )
            IdentificationReviewRepository(session).replace_candidates(
                path,
                (
                    CandidateProposal(
                        provider="musicbrainz",
                        provider_recording_id="synthetic-recording",
                        provider_release_id=None,
                        title="Proposed title",
                        artist="Proposed artist",
                        album=None,
                        release_group_id=None,
                        release_date=None,
                        original_release_date=None,
                        edition=None,
                        source_url=None,
                        confidence_score=0.5,
                        rank=1,
                        query_summary="Synthetic proposal",
                        retrieved_at=datetime(2026, 11, 27, tzinfo=UTC),
                    ),
                ),
            )
        window = MainWindow(
            sessions,
            user_settings=UserSettings(review_why_pane_start="expanded", review_start_state="all"),
        )
        qtbot.addWidget(window)
        window.show()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_page.inventory_table.selectRow(0)
        window.library_workspace.track_details_toggle.setChecked(True)
        panel = window.library_workspace.track_details
        label = panel.findChild(QLabel, "libraryTrackRecognitionEvidence")
        assert label is not None
        qtbot.waitUntil(label.isVisible)
        assert "From AudD paid recognition. Not confirmed" in label.text()
        assert "<b>Possible song</b>" in label.text()
        assert label.textFormat() == Qt.TextFormat.PlainText

        window.navigation.setCurrentRow(Workspace.REVIEW)
        window.review_queue_controller._select_review_row(0)
        why = window.review_page.review_why_panel
        qtbot.waitUntil(
            lambda: any(
                "From AudD paid recognition. Not confirmed" in row.accessibleName()
                and "<b>Possible song</b>" in row.accessibleName()
                for row in why.evidence_row_widgets
            )
        )
        assert window.review_page.proposed_title_value.text() == "Proposed title"
        assert capture_file_identity(path) == source
        window.close()
    finally:
        engine.dispose()
