"""Recovery and server guidance are display text. Receipts and journal entries are data."""

from functools import partial
from pathlib import Path
from unittest.mock import Mock

import pytest
from pytestqt.qtbot import QtBot

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.look_alikes_controller import LookAlikesController, Removed
from beatneat.ui.plex_sidecars_page import PlexSidecarsPage


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_undo_asks_through_the_shared_restore_and_an_empty_undo_says_so(
    language: str,
) -> None:
    controller = Mock(_undoable={"1": Path("Folder {n}") / "Song & title.mp3"})
    restore = controller._window.library_delete_controller
    with using_catalog(load_catalog(language)):
        LookAlikesController.undo_last_duplicate_recovery(controller)
        restore.remember_restorable.assert_called_once_with(
            ("1",), {"1": str(Path("Folder {n}") / "Song & title.mp3")}
        )
        restore.undo_library_removal.assert_called_once_with(("1",), duplicate_copies=True)
        # Nothing is forgotten before the copies are back: a declined question keeps Undo.
        assert controller._undoable
        controller._undoable = {}
        LookAlikesController.undo_last_duplicate_recovery(controller)
    event = controller._record_duplicate_operation_event.call_args.kwargs
    assert event["event_type"] == "BLOCKED"
    # The journal keeps English; the page shows the language in use.
    assert event["message"] == "No removal of duplicates can be undone now."
    assert controller._say.call_args.args[0] != event["message"]
    assert restore.undo_library_removal.call_count == 1


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
@pytest.mark.parametrize("destination", ["managed_recovery", "windows_recycle_bin"])
def test_a_finished_removal_names_the_real_place_and_offers_undo_only_for_it(
    language: str, destination: str
) -> None:
    path = Path("Song {n} & track.mp3")
    managed = destination == "managed_recovery"
    controller = Mock(_undoable={"1": path} if managed else {}, _writes=0)
    controller._removal = Mock(changed=0, held=0)
    controller.page.isVisibleTo.return_value = False  # an open page says it itself
    controller.dedupe_job.thread = None
    controller.dedupe_job.cancel_requested = False
    controller._finish_auto_deduplicate_thread.return_value = False
    controller._moved_words = partial(LookAlikesController._moved_words, controller)
    with using_catalog(load_catalog(language)):
        LookAlikesController._on_auto_deduplicate_finished(
            controller, Removed({path: "1" if managed else ""})
        )
        assert ("Windows" in controller._say.call_args.args[0]) == (not managed)
    call = controller._window.shell.announce.call_args
    _title, detail = call.args
    assert ("Windows" in detail) == (not managed)
    assert bool(call.kwargs.get("undo")) == managed


def test_sidecar_guidance_follows_the_reader(qtbot: QtBot) -> None:
    with using_catalog(load_catalog("de")):
        page = PlexSidecarsPage(lambda: pytest.fail("Nothing is read without a track"))
        qtbot.addWidget(page)
        page.open_for(None)
        assert page.start_note.text() == words.PLEX_SIDECARS_CHOOSE_NOTE()
        assert page.header.back_button.text() != "Back to Tools"
