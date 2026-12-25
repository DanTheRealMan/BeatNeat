"""Recovery and server guidance are display text. Receipts and journal entries are data."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from beatneat.application.duplicate_recycle import DuplicateRecycleReceipt
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.look_alikes_controller import LookAlikesController
from beatneat.ui.plex_sidecars_page import PlexSidecarsPage


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_decline_managed_undo_keeps_evidence_and_never_starts_a_restore(
    language: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = Mock(return_value=QMessageBox.StandardButton.No)
    alert = Mock()
    warning = Mock()
    for name, callback in (("question", question), ("information", alert), ("warning", warning)):
        monkeypatch.setattr(QMessageBox, name, callback)
    path = Path("Folder {n}") / "Song & title.mp3"
    receipt = DuplicateRecycleReceipt(path, 42, 1, "managed_recovery")
    controller = Mock(_last_duplicate_recovery_receipt=receipt)
    with using_catalog(load_catalog(language)):
        LookAlikesController.undo_last_duplicate_recovery(controller)
        _, title, detail, _, default = question.call_args.args
        assert default == QMessageBox.StandardButton.No and str(path) in detail
        assert title != "Undo managed duplicate removal" and "Restore this exact" not in detail
        assert controller._last_duplicate_recovery_receipt is receipt
        event = controller._record_duplicate_operation_event.call_args.kwargs
        assert event["message"] == "Restore cancelled - recovery copy retained"
        assert event["event_type"] == "CANCELLED" and event["source_path"] == path
        assert alert.call_args.args[2] != event["message"]
        assert (
            controller.set_duplicate_operation_status.call_args.args[0] == alert.call_args.args[2]
        )
        controller._last_duplicate_recovery_receipt = None
        LookAlikesController.undo_last_duplicate_recovery(controller)
        assert warning.call_args.args[1] != "Undo unavailable"
        assert (
            controller._record_duplicate_operation_event.call_args.kwargs["event_type"] == "BLOCKED"
        )
        controller._start_duplicate_recycle.assert_not_called()


@pytest.mark.parametrize("language", ["de", "fr", "es"])
@pytest.mark.parametrize(
    "action,destination",
    [
        ("undo", "managed_recovery"),
        ("remove", "managed_recovery"),
        ("remove", "windows_recycle_bin"),
    ],
)
def test_announcements_keep_the_real_destination_and_undo(
    language: str, action: str, destination: str
) -> None:
    filename = "Song {n} & track.mp3"
    receipt = DuplicateRecycleReceipt(Path(filename), 42, 2, destination)
    controller = Mock()
    controller.recycle_job.thread = None
    controller._finish_duplicate_recycle_thread.return_value = (
        False,
        action,
        "receipt",
        receipt.path,
    )
    with using_catalog(load_catalog(language)):
        LookAlikesController._on_duplicate_recycle_finished(controller, receipt)
    call = controller._window.shell.announce.call_args
    title, detail = call.args
    assert filename in detail and "duplicate copy" not in title
    assert "recovery folder" not in detail and "Recycle Bin" not in detail
    assert ("Windows" in detail) == (destination == "windows_recycle_bin")
    assert bool(call.kwargs.get("undo")) == (
        action == "remove" and destination == "managed_recovery"
    )
    if action == "undo":
        event = controller._record_duplicate_operation_event.call_args.kwargs
        assert (
            event["message"] == f"Restored {filename} from the recovery folder - "
            "duplicate evidence is available again"
        )
        assert event["message"] != controller.set_duplicate_operation_status.call_args.args[0]


def test_sidecar_guidance_follows_the_reader(qtbot: QtBot) -> None:
    with using_catalog(load_catalog("de")):
        page = PlexSidecarsPage(lambda: pytest.fail("Nothing is read without a track"))
        qtbot.addWidget(page)
        page.open_for(None)
        assert page.start_note.text() == words.PLEX_SIDECARS_CHOOSE_NOTE()
        assert page.header.back_button.text() != "Back to Tools"
