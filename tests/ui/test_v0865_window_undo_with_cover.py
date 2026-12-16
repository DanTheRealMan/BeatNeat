"""0.8.65: the window's own Undo of an Apply also puts back the cover that Apply wrote.

The window writes a song's cover in a second write, right after its tags. Its Undo button undid
only the tags' write, so it was refused once the cover was in the file ("no longer safely
undoable"), also in 0.8.64. It now runs the Undo that Activity and the server run. Invented names
only.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.ui import test_verify_0865_plex_apply_probes as probes

from beatneat.application.metadata_mutation import MetadataMutationReceipt
from beatneat.application.saved_covers import kept_after_undo_sentence
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.ui import review_apply_controller
from beatneat.ui.main_window import MainWindow

_WAIT_MS = 60_000


class _Applied:
    """A window that applied one song and then wrote its cover."""

    def __init__(self, window: MainWindow, cover: bytes, problems: list[str]) -> None:
        self.window = window
        receipt = window._last_file_receipt
        assert receipt is not None
        self.receipt: MetadataMutationReceipt = receipt
        self.cover = cover
        self.problems = problems
        self.asked: list[Any] = []

    def undo(self, qtbot: Any) -> None:
        """Press the button once no job holds it (a rename's Plex sync does, as before)."""

        button = self.window.review_page.undo_file_changes_button

        def free() -> bool:
            return button.isEnabled() and (
                self.window._blocking_job_key(
                    ignore_identification=True, ignore_cover_discovery=True
                )
                is None
            )

        qtbot.waitUntil(free, timeout=_WAIT_MS)
        button.click()
        self.settle(qtbot)

    def settle(self, qtbot: Any) -> None:
        job = self.window.review_apply_controller.mutation_job
        qtbot.waitUntil(lambda: job.thread is None, timeout=_WAIT_MS)

    def undos(self) -> int:
        store = FileTransactionEventStore(self.window._session_factory)
        return len(store.undo_heads(self.receipt.operation_id))


@pytest.fixture
def applied(qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., _Applied]:
    windows: list[MainWindow] = []

    def build(name: str, **settings: object) -> _Applied:
        seed = probes._seed
        monkeypatch.setattr(
            probes, "_seed", lambda *args, **kwargs: seed(*args, **{**kwargs, **settings})
        )
        window = probes._apply_with_a_cover_that_has_to_wait(qtbot, monkeypatch, tmp_path, name)
        windows.append(window)
        problems: list[str] = []
        monkeypatch.setattr(
            window,
            "_show_operation_failure",
            lambda title, text, **_rest: problems.append(f"{title}: {text}"),
        )
        found = _Applied(window, (tmp_path / "Cover.png").read_bytes(), problems)

        def confirm(_window: object, spec: object, **_options: object) -> bool:
            found.asked.append(spec)
            return True

        monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
        window._library_processing_thread = None
        window.library_processing_controller._library_processing_current_path = None

        # The window says when its cover write is done; the file is not opened while it runs.
        qtbot.waitUntil(
            lambda: (
                window._last_artwork_receipt is not None and window._artwork_mutation_thread is None
            ),
            timeout=_WAIT_MS,
        )
        picture = read_media_embedded_front_cover(found.receipt.target_path)
        assert picture is not None and picture.data == found.cover
        return found

    yield build  # type: ignore[misc]
    for window in windows:
        window.close()


@pytest.mark.parametrize("path_update_mode", ["keep_current", "standardized"])
def test_one_undo_puts_the_tags_the_name_and_the_cover_back(
    qtbot: Any, applied: Callable[..., _Applied], path_update_mode: str
) -> None:
    song = applied(f"undo-{path_update_mode[:4]}", path_update_mode=path_update_mode)
    source, target = song.receipt.source_path, song.receipt.target_path
    renamed = path_update_mode == "standardized"
    assert (source != target) is renamed
    original = song.receipt.backup_path.read_bytes()
    assert song.window._last_artwork_receipt is not None

    song.undo(qtbot)

    assert song.problems == []
    assert source.read_bytes() == original
    assert target.exists() is not renamed
    (asked,) = song.asked
    assert "Cover: the one written with this Apply → the file's cover before it" in asked.changes
    status = song.window.review_page.review_action_status.text()
    assert status == (f"Tag/path change undone from verified backup. {kept_after_undo_sentence()}")
    # The cover went back with the tags: neither has an Undo left, and a second one does nothing.
    assert song.window._last_file_receipt is None
    assert song.window._last_artwork_receipt is None
    assert not song.window.review_page.undo_file_changes_button.isEnabled()
    song.window.review_apply_controller.undo_last_file_changes()
    song.settle(qtbot)
    assert song.undos() == 1 and len(song.asked) == 1
    assert song.window.review_page.review_action_status.text() == "There is no file change to undo."
    assert source.read_bytes() == original


def test_activitys_undo_puts_the_windows_cover_back_too(applied: Callable[..., _Applied]) -> None:
    """The window's cover write names its Apply, so every route finds it."""

    song = applied("undo-activity")
    original = song.receipt.backup_path.read_bytes()
    service = song.window._create_ui_automation_service()
    try:
        undone = service.invoke("review.undo", {"operation_id": song.receipt.operation_id})
        assert len(undone["saved_covers_undone"]) == 1
        assert song.receipt.source_path.read_bytes() == original
        with pytest.raises(Exception, match="undo"):
            service.invoke("review.undo", {"operation_id": song.receipt.operation_id})
    finally:
        service.close()
    assert song.receipt.source_path.read_bytes() == original
    assert song.undos() == 1


def test_a_file_changed_by_another_program_is_left_as_it_is(
    qtbot: Any, applied: Callable[..., _Applied]
) -> None:
    song = applied("undo-changed")
    target = song.receipt.target_path
    target.write_bytes(target.read_bytes() + b"\x00")
    changed = target.read_bytes()

    song.undo(qtbot)

    assert target.read_bytes() == changed
    (problem,) = song.problems
    assert "Nothing was undone." in problem and target.name in problem
    assert song.undos() == 0
    # The Undo stays offered: it works once that change is gone.
    assert song.window._last_file_receipt is not None
    target.write_bytes(changed[:-1])
    song.undo(qtbot)
    assert song.receipt.source_path.read_bytes() == song.receipt.backup_path.read_bytes()
