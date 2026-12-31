"""Explicit field removals keep their original, even with Database history only."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot
from tests.ui.test_review_backup_promise import _strategy
from tests.ui.test_v0865_review_saved_covers import _select, _window
from tests.unit.automation.test_v0796b_cleared_fields import _dated_copy
from tests.unit.automation.test_v0864_preview_reservations import _counted, _reserved

from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.application.recovery_capacity import reserve_recovery_space
from beatneat.application.recovery_reservation import TAG, ApplyReservation
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.ui import review_apply_controller
from beatneat.ui.messages_review import RUN_HISTORY_UNDO
from beatneat.ui.review_items import apply_change_rows
from beatneat.ui.server_review_apply import _review_confirmation
from beatneat.ui.write_confirmation import WriteConfirmationSpec


@pytest.mark.parametrize(
    "kind", ["single", "immediate", "queued", "mixed", "all", "cancel", "server"]
)
def test_desktop_preserves_exact_originals_for_clears(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-clear")
    service = AutomationService.open(seed.app_paths)
    try:
        service.update_settings(
            {"backup_strategy": "database_history", "reviewer_values_clear": "allow"}
        )
        songs = [
            seed.source_path
            if kind in ("immediate", "mixed")
            else _dated_copy(service, seed, "First")
        ]
        fields = {"immediate": "track", "mixed": "disc", "queued": "genre", "server": "genre"}
        field = fields.get(kind, "date")
        if kind in ("mixed", "all", "server"):
            songs.append(_dated_copy(service, seed, "Second"))
        originals = [song.read_bytes() for song in songs]
        selections = []
        for i, song in enumerate(songs):
            approval = service.approve_values(
                song,
                evidence_note="Reviewed the fields against the synthetic release.",
                album=f"Corrected {i}",
                clear=[field] if i == 0 or kind == "all" else [],
                lock_filename=True,
            )
            selections.append({"path": str(song), "candidate_id": approval["candidate_id"]})

        if kind == "server":
            preview = service.preview_bulk_review_apply(selections)
            manifests = tuple(
                deserialize_mutation_manifest(
                    json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                )
                for item in preview["confirmation_manifests"]
            )
            server = _review_confirmation(
                preview,
                manifests,
                {},
                keeping_current_cover=False,
            )
            assert RUN_HISTORY_UNDO.text in server.summary
            assert server.reversibility == RUN_HISTORY_UNDO.text
            assert "genre" in server.summary.lower()
            assert any(row.after == "Removed" for row in server.rows)
            # The translated action is display text. A matching tag is still removed.
            current = replace(inspect_media(songs[0]).metadata, genre="Removed")
            clearing = next(m for m in manifests if m.managed_values.cleared)
            rows = apply_change_rows("First", current, clearing)
            assert any(row.field == "Genre" and row.after == "Removed" for row in rows)
            return

        window = _window(qtbot, service.session_factory, seed.root)
        _strategy(window, False)
        window._user_settings = window._user_settings.model_copy(
            update={"apply_changes_immediately": kind in ("immediate", "mixed", "cancel")}
        )
        model = window.review_page.review_model
        rows = tuple(
            row
            for row in range(model.rowCount())
            if window.review_selection_controller._row_path(row) in songs
        )
        assert len(rows) == len(songs)
        _select(window, rows)
        questions: list[WriteConfirmationSpec] = []

        def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
            questions.append(spec)
            return kind != "cancel"

        monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
        monkeypatch.setattr(
            QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes
        )
        if kind == "queued":
            window._library_processing_thread = QThread(window)
            window.library_processing_controller._library_processing_current_path = songs[0]
        window.review_apply_controller.apply_review_selection()
        if kind == "queued":
            qtbot.waitUntil(lambda: bool(questions), timeout=15000)
            assert songs[0].read_bytes() == originals[0]
            window.library_processing_controller._library_processing_current_path = None
            window._library_processing_thread = None
        qtbot.waitUntil(
            lambda: (
                not window.review_apply_controller.busy()
                and not window.review_apply_controller.has_queued_review_actions()
                and window._file_mutation_thread is None
            ),
            timeout=30000,
        )
        status = window.review_page.review_action_status.text()
        assert len(questions) == 1, status
        assert field in questions[0].summary.lower()
        assert any(
            field in row.field.lower() and row.after == "Removed" for row in questions[0].rows
        )
        if kind == "cancel":
            assert songs[0].read_bytes() == originals[0]
            assert not list(seed.backup_directory.rglob("*.mp3"))
            window.close()
            return
        for i, song in enumerate(songs):
            assert str(ID3(song)["TALB"]) == f"Corrected {i}", status
        frames = {"track": "TRCK", "disc": "TPOS", "date": "TDRC", "genre": "TCON"}
        assert not ID3(songs[0]).getall(frames[field])
        expected = originals[:1] if kind == "mixed" else originals
        kept = [p.read_bytes() for p in seed.backup_directory.rglob("*.mp3")]
        assert len(kept) == len(expected), status
        assert all(data in kept for data in expected)
        if kind == "mixed":
            # One original is kept, and the other song's old tags: one Undo for both.
            assert RUN_HISTORY_UNDO.text in questions[0].summary
            assert questions[0].reversibility == RUN_HISTORY_UNDO.text
            assert "Undo is available for the whole batch" in status
            assert window._last_bulk_file_receipt is not None
            service.undo_bulk_review_apply(window._last_bulk_file_receipt.operation_id)
            assert [song.read_bytes() for song in songs] == originals
        elif kind == "all":
            assert "Undo restores" in questions[0].reversibility
            assert window._last_bulk_file_receipt is not None
            service.undo_bulk_review_apply(window._last_bulk_file_receipt.operation_id)
            assert [song.read_bytes() for song in songs] == originals
        else:
            assert "Undo restores" in questions[0].reversibility
            assert "Undo" in status
            receipt = window._last_file_receipt
            assert receipt is not None
            service.undo_review_apply(receipt.operation_id)
            assert songs[0].read_bytes() == originals[0]
        window.close()
    finally:
        service.close()


def test_reservation_keeps_only_the_retained_part_of_a_mixed_apply(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-mixed-room")
    service = AutomationService.open(seed.app_paths)
    try:
        service.update_settings(
            {"backup_strategy": "database_history", "reviewer_values_clear": "allow"}
        )
        selections = []
        original_size = seed.source_path.stat().st_size
        for i, song in enumerate((seed.source_path, _dated_copy(service, seed, "Other"))):
            approval = service.approve_values(
                song,
                title=f"New title {i}",
                lock_filename=True,
                clear=[] if i else ["track"],
                evidence_note="Verified release",
            )
            selections.append({"path": str(song), "candidate_id": approval["candidate_id"]})
        _counted(service)
        preview = service.preview_bulk_review_apply(selections)
        manifests = tuple(
            deserialize_mutation_manifest(
                json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            for item in preview["confirmation_manifests"]
        )
        root = manifests[0].backup_path.parent.parent
        size = sum(manifest.backup_bytes for manifest in manifests)
        order = reserve_recovery_space(root, 2, size)
        assert order is not None
        reservation = ApplyReservation()
        reservation.splitter(root, {TAG: (2, size)})(order)
        reservation.after_write_succeeded(retained=False, manifests=manifests)
        assert [(files, size) for _, files, size in _reserved(service)] == [(1, original_size)]
    finally:
        service.close()
