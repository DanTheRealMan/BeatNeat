"""An explicit clear in desktop Bulk Apply needs the tag and cover backups for Undo."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_review_backup_promise import _strategy
from tests.ui.test_v0865_review_saved_covers import (
    _IMAGE,
    _embedded,
    _picture,
    _select,
    _window,
)
from tests.unit.automation.test_v0796b_cleared_fields import _dated_copy

from beatneat.application.artwork_mutation import receipt_from_committed_event
from beatneat.application.metadata_mutation import receipt_from_event
from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.application.saved_covers import keep_picture, save_approved_cover
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.ui import review_apply_controller
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def _apply_both(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, window: MainWindow, songs: tuple[Path, Path]
) -> str:
    questions: list[WriteConfirmationSpec] = []

    def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
        questions.append(spec)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_kw: QMessageBox.StandardButton.Yes)
    model = window.review_page.review_model
    rows = tuple(
        row
        for row in range(model.rowCount())
        if window.review_selection_controller._row_path(row) in songs
    )
    assert len(rows) == 2
    _select(window, rows)
    window.review_apply_controller.apply_review_selection()
    qtbot.waitUntil(
        lambda: (
            window._file_mutation_thread is None
            and window._artwork_mutation_thread is None
            and all(_embedded(song) == _ONE_PIXEL_PNG for song in songs)
        ),
        timeout=30_000,
    )
    assert len(questions) == 1
    return questions[0].summary


@pytest.mark.parametrize("both_clear", [False, True], ids=["mixed", "both-clear"])
def test_history_only_keeps_the_cover_and_tag_backups_of_each_cleared_track(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, both_clear: bool
) -> None:
    seed = seed_synthetic_uat(tmp_path / "beatneat-uat-clear-covers")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"backup_strategy": "database_history"})
        first = _dated_copy(service, seed, "First")
        second = seed.source_path
        songs = (first, second)
        assert ID3(first).getall("TDRC") and ID3(second).getall("TCON")
        originals = {song: song.read_bytes() for song in songs}
        fields = {first: ["date"], second: ["genre"] if both_clear else []}
        payload = _picture()
        keep_picture(reviewed_cover_store_for(seed.app_paths.data_dir), _IMAGE, payload)
        for index, song in enumerate(songs):
            approval = service.approve_values(
                song,
                title=f"Tone {index}",
                evidence_note="Checked against the synthetic album.",
                clear=fields[song],
                lock_filename=True,
            )
            with service.session_factory.begin() as session:
                save_approved_cover(
                    session,
                    path=song,
                    candidate_id=approval["candidate_id"],
                    image=_IMAGE,
                    payload=payload,
                )

        window = _window(qtbot, service.session_factory, seed.root)
        _strategy(window, False)
        try:
            summary = _apply_both(qtbot, monkeypatch, window, songs)
            batch = window._last_bulk_file_receipt
        finally:
            window.close()
        assert not ID3(first).getall("TDRC")
        if both_clear:
            assert not ID3(second).getall("TCON")
        for index, song in enumerate(songs):
            assert str(ID3(song)["TIT2"]) == f"Tone {index}"

        # The cover supersedes the tag write. Compare its input with the tag transaction's
        # output, then check each physical backup and Undo against those exact bytes.
        file_events = FileTransactionEventStore(service.session_factory).list_recent()
        artwork_events = ArtworkTransactionEventStore(service.session_factory).list_recent()
        tags = {}
        covers = {}
        for event in file_events:
            if event.event_type == "COMMITTED":
                written = receipt_from_event(event, verify_current_files=False)
                tags[written.source_path] = written
        for art_event in artwork_events:
            if art_event.event_type == "COMMITTED":
                picture = receipt_from_committed_event(art_event, verify_current_files=False)
                covers[picture.source_path] = picture
        assert tags.keys() == covers.keys() == set(songs)
        for song in songs:
            tag, cover = tags[song], covers[song]
            assert tag.manifest.managed_values.cleared == tuple(fields[song])
            assert sha256(originals[song]).hexdigest() == tag.before.sha256_hex
            assert tag.after.sha256_hex == cover.before.sha256
            assert sha256(song.read_bytes()).hexdigest() == cover.after.sha256
            keep = bool(fields[song])
            assert (tag.backup_path.exists(), cover.backup_path.exists()) == (keep, keep)
            if keep:
                assert tag.backup_path.read_bytes() == originals[song]
                assert sha256(cover.backup_path.read_bytes()).hexdigest() == tag.after.sha256_hex

        restored: tuple[Path, ...]
        if both_clear:
            assert "Each cover write has its own Undo" in summary
            assert batch is not None
            undone = service.undo_bulk_review_apply(batch.operation_id)
            restored = songs
        else:
            assert "1 of 2 cover" in summary
            assert batch is None
            ordinary = second.read_bytes()
            undone = service.undo_review_apply(tags[first].operation_id)
            assert second.read_bytes() == ordinary
            restored = (first,)
        assert {item["operation_id"] for item in undone["saved_covers_undone"]} == {
            covers[song].operation_id for song in restored
        }
        assert all(song.read_bytes() == originals[song] for song in restored)
