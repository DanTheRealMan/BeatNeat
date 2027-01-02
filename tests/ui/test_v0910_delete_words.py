"""0.9.10: Library's Delete asks and reports in plain words, in the reader's language."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import library_delete_controller as module
from beatneat.ui.duplicates_controller import _removal_detail
from beatneat.ui.path_words import path_end
from beatneat.ui.write_confirmation import WriteConfirmationSpec

NETWORK, LOCAL = Path("N:/Album/01.mp3"), Path("C:/Album/02.mp3")
INNER_WORDS = ("recoverable delete", "failed closed", "managed", "history", "batch", "source")


def _controller(phase: str, result: Any = None, error: str | None = None) -> Mock:
    controller = Mock(
        _library_delete_phase=phase,
        _library_delete_result=result,
        _library_delete_error=error,
        _library_delete_paths=(NETWORK, LOCAL),
        _managed_removals={},
        _using_server=False,
    )
    controller.job.preview_abandoned = controller.job.cancel_requested = False
    controller._hold_continuing.return_value = False
    return controller


def _said(controller: Mock) -> str:
    module.LibraryDeleteController._on_library_delete_thread_finished(controller)
    return str(controller._window.status_label.setText.call_args.args[0])


def _question(monkeypatch: pytest.MonkeyPatch, language: str) -> WriteConfirmationSpec:
    ask = Mock(return_value=False)
    monkeypatch.setattr(module, "confirm_write", ask)
    preview = {
        "file_count": 2,
        "total_bytes": 3_000_000,
        "removal_destinations": {
            str(NETWORK): "managed_recovery",
            str(LOCAL): "windows_recycle_bin",
        },
        "companions": [
            {"path": "N:/Album/01.lrc", "destination": "managed_recovery"},
            {"path": "C:/Album/02.lrc", "destination": "windows_recycle_bin"},
        ],
    }
    with using_catalog(load_catalog(language)):
        _said(_controller("preview", preview))
    spec: WriteConfirmationSpec = ask.call_args.args[1]
    return spec


def _words(spec: WriteConfirmationSpec) -> list[str]:
    fields = [(row.field, row.after) for row in spec.rows]
    return [
        spec.title,
        spec.eyebrow,
        spec.summary,
        spec.reversibility,
        str(spec.confirm_label),
        *spec.steps,
        *spec.unchanged,
        *(word for pair in fields for word in pair),
    ]


def test_the_question_is_plain_and_says_where_each_file_goes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = _question(monkeypatch, "en")
    assert spec.title == spec.confirm_label == "Remove 2 files"
    assert spec.summary.startswith("2 files (")
    assert "move out of their folders and leave the Library." in spec.summary
    assert spec.reversibility == (
        "Undo in Activity brings the files back from the recovery folder. "
        "Files in the Windows Recycle Bin can only be restored there. Undo does not bring them "
        "back."
    )
    assert [(row.track, row.field, row.after) for row in spec.rows] == [
        ("01.mp3", "Location", "Recovery folder"),
        ("02.mp3", "Location", "Windows Recycle Bin"),
        ("01.lrc", "Companion file", "Recovery folder"),
        ("02.lrc", "Companion file", "Windows Recycle Bin with verified backup"),
    ]
    # 0.9.10: the folder's end tells the rows apart; the whole path and the destination on hover.
    first, second, lyrics, _other = spec.rows
    assert lyrics.before == "Album/01.lrc"
    assert lyrics.tooltip == "N:/Album/01.lrc \u2192 Recovery folder"
    assert first.before == path_end(Path(first.tooltip.split(" \u2192 ")[0]).parent)
    assert first.tooltip.endswith(f"{first.track} \u2192 Recovery folder")
    assert second.tooltip.endswith(f"{second.track} \u2192 Windows Recycle Bin")
    assert not [word for word in INNER_WORDS if word in " ".join(_words(spec)).casefold()]


def test_the_question_follows_the_language(monkeypatch: pytest.MonkeyPatch) -> None:
    english, other = (_words(_question(monkeypatch, name)) for name in ("en", "pseudo"))
    assert len(english) == len(other)
    assert not [word for word in english if word in other]


SCENES: dict[str, tuple[dict[str, Any], str]] = {
    "could not start": (
        {"phase": "preview", "error": "Synthetic"},
        "Delete could not start. No file was moved.",
    ),
    "broke off": (
        {"phase": "execute", "error": "Synthetic"},
        "Delete did not finish. Activity shows which files were moved.",
    ),
    "finished": (
        {"phase": "execute", "result": {"completed_count": 2, "failed_count": 1}},
        "Delete finished · 2 moved · 1 failed",
    ),
    "paused": (
        {"phase": "execute", "result": {"completed_count": 1, "remaining": [str(LOCAL)]}},
        "Delete paused · 1 moved · 1 left · Continue moves them",
    ),
}


@pytest.mark.parametrize("scene", SCENES)
def test_the_status_line_is_plain_and_follows_the_language(scene: str) -> None:
    facts, english = SCENES[scene]
    with using_catalog(load_catalog("en")):
        assert _said(_controller(**facts)) == english
    with using_catalog(load_catalog("pseudo")):
        assert _said(_controller(**facts)) != english


def test_a_playlist_that_was_saved_meanwhile_is_named_with_what_to_do() -> None:
    left = {"path": "C:/Album/Evening.m3u8", "code": "playlist_changed"}
    entry = {"operation_id": "a" * 32, "receipt": {}, "playlists_left": [left]}
    controller = _controller("execute", {"completed_count": 1, "completed": [entry]})
    with using_catalog(load_catalog("en")):
        assert _said(controller) == "Delete finished · 1 moved · 0 failed"
        words = controller._window._show_operation_warning.call_args.args[1]
        copies = {"groups": [{"group_id": "1", "removed": [entry]}]}
        assert words.partition("\n\n")[2] in _removal_detail(copies)
    assert "1 playlist stays as it is now" in words and "Evening.m3u8" in words
    assert "take that line out in the program that saved it" in words and "[" not in words


@pytest.mark.parametrize("held", [False, True])
def test_a_declined_question_moved_nothing(monkeypatch: pytest.MonkeyPatch, held: bool) -> None:
    monkeypatch.setattr(module, "confirm_write", lambda *_given, **_options: False)
    controller = _controller("preview", {"file_count": 2})
    controller._hold_continuing.return_value = held
    assert _said(controller) == (
        "Delete is still paused. No more files were moved."
        if held
        else "Delete was cancelled. The files stay where they are."
    )


def test_a_cancel_before_the_question_and_a_paused_delete_whose_files_cant_be_checked() -> None:
    controller = _controller("preview")
    controller.job.cancel_requested = True
    assert _said(controller) == "Delete was cancelled. The files stay where they are."
    controller = _controller("preview", error="Synthetic")
    controller._hold_continuing.return_value = True
    assert _said(controller) == (
        "Delete is still paused. The files left could not be checked. Continue checks them again."
    )
    controller = _controller("execute", {"completed_count": 1, "remaining": [str(LOCAL)]})
    controller.job.cancel_requested = True
    assert _said(controller) == "Delete was cancelled · 1 moved · 1 not moved"


def test_a_large_selection_is_checked_like_a_small_one() -> None:
    """0.9.10: the Library selects across its pages, so Delete has no limit of its own."""

    controller = Mock()
    controller._window._safe_mode = False
    controller._window._background_processing_conflicts.return_value = False
    controller._window.track_menu_controller.server_change_blocker.return_value = None
    controller._window.writer_lease_controller.server_click.return_value = False
    controller.job.thread = None
    paths = tuple(Path(f"{number}.mp3") for number in range(257))
    module.LibraryDeleteController.start_recoverable_library_delete(controller, paths)
    controller._window._show_notice_box.assert_not_called()
    controller._start_removal_preview.assert_called_once()
    assert len(controller._start_removal_preview.call_args.args[0]) == 257
