"""0.8.64 (T1010b): the desktop's single Apply says what is in the file after a put-back.

When a repair Apply made first could not be put back (its Undo failed), the window said "Nothing
was written" and shortened the refusal, so its Undo instruction was lost. Now the refusal keeps
its own words: what is at the file's name and "Undo it from Activity".
"""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_uat_workflow import _accept_confirmations, _select_and_approve
from tests.ui.test_v0861_repair_on_apply_ui import _idle, _sandbox, _window
from tests.unit.automation.test_v0864_put_back import PUT_BACK, _audit_raises_for

from beatneat.automation.service import AutomationService
from beatneat.db.audio_repair_repository import AudioRepairRepository


def _ended_with(qtbot: Any, window: Any, expected: str) -> str:
    """The Apply's status detail once it says ``expected``, then with its threads finished.

    An Apply's checks and its write run on two threads one after the other, so both can be idle
    for a moment before the write starts; waiting for the words (generously, for a loaded
    machine) never reads the status in that moment. Without them the asserts say what it is."""

    status = window.review_page.review_action_status
    with suppress(Exception):  # pytest-qt's TimeoutError: the asserts then show the detail
        qtbot.waitUntil(lambda: expected in status.toolTip(), timeout=120_000)
    _idle(qtbot, window)
    return str(status.toolTip())


def test_an_unexpected_rebuild_error_names_the_left_out_file_still_trimmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    from contextlib import closing

    from tests.unit.automation.test_v0861_repair_on_apply import _candidate
    from tests.unit.automation.test_v0864_put_back import (
        _PARTIAL,
        _damaged,
        _open,
        _undo_fails_for,
    )

    import beatneat.ui.review_apply_controller as controller_module
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.ui.main_window import MainWindow

    service, paths = _damaged(tmp_path, "final_frames", 3)
    with closing(service):
        first, *survivors = paths
        originals = [path.read_bytes() for path in paths]
        for number, path in enumerate(paths):
            _candidate(service, path, f"Approved {number}")
        _accept_confirmations(monkeypatch, [])
        window = MainWindow(service.session_factory, user_settings=service._settings())
        qtbot.addWidget(window)
        _audit_raises_for(monkeypatch, first)
        _undo_fails_for(monkeypatch, first)

        def broken(*_args: Any, **_kwargs: Any) -> None:
            # Not a refusal: an unexpected error while the batch is rebuilt.
            raise MetadataMutationError("Nothing was written: synthetic rebuild failure.")

        monkeypatch.setattr(controller_module, "require_same_write", broken)
        window.review_apply_controller.start_bulk_apply(tuple(paths), scope="selected")
        detail = _ended_with(qtbot, window, "Undo it from Activity")
        assert [path.read_bytes() for path in survivors] == originals[1:]
        assert first.read_bytes() == originals[0][:-_PARTIAL] and len(_open(service, first)) == 1
        assert first.name in detail and "Undo it from Activity" in detail


def test_a_trim_that_could_not_be_put_back_is_named_with_its_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    seeded, original = _sandbox(tmp_path, "undo-fails", "truncated_final_frame")
    _audit_raises_for(monkeypatch, seeded.source_path)

    def fail_undo(_self: AutomationService, _operation_id: str) -> dict[str, Any]:
        raise OSError("synthetic offline recovery folder")

    monkeypatch.setattr(AutomationService, "undo_truncated_frame_repair", fail_undo)
    _accept_confirmations(monkeypatch, [])
    window = _window(qtbot, seeded)
    _select_and_approve(window)
    window.findChild(QPushButton, "applySelectedChangesButton").click()
    detail = _ended_with(qtbot, window, "Undo it from Activity.")
    assert seeded.source_path.read_bytes() == original[:-150]  # the trim stayed
    assert detail.startswith("No tags were written:")
    assert "still the repaired one" in detail and "synthetic offline recovery folder" in detail
    assert detail.endswith("Undo it from Activity.")
    assert PUT_BACK not in detail


def test_bytes_back_with_an_unrecorded_undo_say_back_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    seeded, original = _sandbox(tmp_path, "mark-fails", "truncated_final_frame")
    _audit_raises_for(monkeypatch, seeded.source_path)

    def fail_mark(_self: AudioRepairRepository, _operation_id: str) -> bool:
        assert seeded.source_path.read_bytes() == original  # the bytes are back
        raise OSError("synthetic Undo record failure")

    # Composed 0.8.64: the repair receipts record an Undo's end with ``finish_undo`` once the
    # original is back (its open receipt then stays for the next start or Undo to settle).
    monkeypatch.setattr(AudioRepairRepository, "finish_undo", fail_mark)
    _accept_confirmations(monkeypatch, [])
    window = _window(qtbot, seeded)
    _select_and_approve(window)
    window.findChild(QPushButton, "applySelectedChangesButton").click()
    detail = _ended_with(qtbot, window, "Undo it from Activity")
    assert seeded.source_path.read_bytes() == original
    assert "The file is back as it was, but" in detail
    assert "synthetic Undo record failure" in detail and "Undo it from Activity" in detail
    assert "not back as it was" not in detail


@pytest.mark.parametrize("replaced", [True, False], ids=["replaced", "unchanged"])
def test_a_refusal_before_any_repair_heads_with_what_is_at_the_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any, replaced: bool
) -> None:
    """0.8.64: the trim's receipt fails before anything moves. When another program replaced
    the file meanwhile, the headline says BeatNeat didn't change it; while the confirmed bytes
    are still there, it says the file was left as it is."""

    seeded, original = _sandbox(
        tmp_path, "receipt-replaced" if replaced else "receipt-fails", "truncated_final_frame"
    )
    replacement = b"An unrelated synthetic file at the same name."

    def add(*_args: Any, **_kwargs: Any) -> None:
        if replaced:
            seeded.source_path.write_bytes(replacement)  # another program takes the name
        raise OSError("synthetic receipt failure")

    monkeypatch.setattr(AudioRepairRepository, "add", add)
    _accept_confirmations(monkeypatch, [])
    window = _window(qtbot, seeded)
    _select_and_approve(window)
    window.findChild(QPushButton, "applySelectedChangesButton").click()
    detail = _ended_with(qtbot, window, "could not be recorded")
    name = seeded.source_path.name
    assert "could not be recorded" in detail
    if replaced:
        assert seeded.source_path.read_bytes() == replacement
        assert f"BeatNeat didn't change {name}:" in detail
        assert "no longer the one the preview confirmed" in detail
        assert "was left as it is" not in detail and "The file was not changed" not in detail
    else:
        assert seeded.source_path.read_bytes() == original
        # 0.8.64: the status line keeps the name as it is, never "because synthetic Source.mp3".
        assert f"because {name} was left as it is:" in detail
        assert "The file was not changed." in detail
        assert "BeatNeat didn't change" not in detail
