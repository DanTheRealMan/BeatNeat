"""Every refused Undo says which file stopped it, why, and what to do (0.9.12)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from tests.naming_fixtures import named_library

from beatneat.application.activity_feed import ActivityEntry, read_activity
from beatneat.application.filename_rename import RENAME_RECOVERY, FilenameRenameError
from beatneat.application.system_errors import (
    CONVERTED_FILE_MISSED,
    ORIGINAL_MISSING,
    original_missing,
)
from beatneat.automation import desktop_server as transport
from beatneat.db.writer_lease import LeaseHolder
from beatneat.domain.not_in_library import NO_RECORD, not_in_library
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.activity_wiring import (
    _RENAME_PREVIEW,
    _RENAME_UNDO,
    ActivityController,
    _selected_rename_undo,
    _songs_left,
)
from beatneat.ui.album_notes import rename_failure
from beatneat.ui.library_delete_controller import LibraryDeleteController
from beatneat.ui.review_messages import ACTIVITY_NOTICE_REFUSED
from beatneat.ui.system_error_words import plain_words
from beatneat.ui.window_text import safe_status_error

GONE = r"[Errno 2] No such file or directory: 'C:\\Music\\Harbor\\First Light.flac'"


@pytest.mark.parametrize(
    ("raw", "said"),
    [
        (GONE, '"C:\\Music\\Harbor\\First Light.flac" is not there any more. Put it back'),
        (
            r"[WinError 32] The process cannot access the file: 'C:\\a.mp3' -> 'C:\\b.mp3'",
            "Another program uses the file, or BeatNeat may not change it. Close that program",
        ),
        ("[WinError 5] Zugriff verweigert", "Another program uses the file"),
        ("[Errno 28] No space left on device", "The drive is full. Free some space"),
        ("[WinError 1231] The network location cannot be reached", "Check the connection"),
        (r"[WinError 183] Cannot create a file: 'C:\\a.mp3'", "Another file already has this name"),
        ("[Errno 9999] Something odd: 'x.mp3'", 'Something odd: "x.mp3".'),
    ],
)
def test_a_code_of_the_system_becomes_a_sentence(raw: str, said: str) -> None:
    for text in (raw, f"Undo stopped. {raw}. The rest stays."):
        plain = safe_status_error(text)
        assert said in plain and "Errno" not in plain and "WinError" not in plain
    assert plain.startswith("Undo stopped. ") and plain.endswith(" The rest stays.")


def test_a_sentence_after_the_code_is_never_lost() -> None:
    assert plain_words("[Errno 28] No space left on device Nothing changed.") == (
        "The drive is full. Free some space, then try again. Nothing changed."
    )
    refused = "<urlopen error [WinError 10061] No connection could be made>"
    assert plain_words(refused).startswith("The drive or the network did not answer.")


def test_ordinary_words_stay_as_they_are() -> None:
    for text in ("The song changed.", "[1987] Live: 'First' is not in the album"):
        assert plain_words(text) == text


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_the_reasons_come_in_the_readers_language(language: str) -> None:
    """The server writes English sentences. Only the whole sentence is known, never a part."""

    records = (
        'Undo refused. The original name is in use for "C:\\M\\a.mp3". Undo would also stop at 1 '
        'more file: "b.mp3".',
        'Nothing was undone. "C:\\M\\a.mp3" could not get its earlier name back. The drive is '
        "full. Free some space, then try again.",
        "Undo refused. This Rename has already been undone.",
    )
    with using_catalog(load_catalog(language)):
        for record in records:
            said = rename_failure(record)
            assert "Undo" not in said and "Nothing" not in said and "drive" not in said
            assert "a.mp3" in said or "already" in record
        file, name = "C:\\M\\a.wav", "a.flac"
        lossless = (
            f"The conversion was undone. {CONVERTED_FILE_MISSED}".replace("{file}", file),
            ORIGINAL_MISSING.replace("{file}", file).replace("{name}", name),
        )
        for record in lossless:
            said = plain_words(record)
            assert file in said and not {"there", "missing."} & set(said.split())
        assert name in said and "refused" not in said
        for record in (NO_RECORD, not_in_library("C:\\M\\a.mp3"), GONE):
            said = plain_words(record)
            assert not {"record", "Library", "there"} & set(said.replace('"', " ").split())
        assert plain_words("The song changed.") == "The song changed."


def _two_albums(library: Any) -> tuple[ActivityEntry, list[Path]]:
    songs = library.album("Intake/A", 2) + library.album("Intake/B", 1, album="Wood")
    service = library.service
    plan = service.invoke("library.rename.batch.preview", {"selected_paths": list(map(str, songs))})
    service.invoke(
        "library.rename.batch.execute",
        {"confirmation_id": plan["result"]["copy_confirmation_id"], "keep_copies": True},
    )
    return _row(service), songs


def _row(service: Any) -> ActivityEntry:
    return next(
        row
        for row in read_activity(service.session_factory, head_limit=50).entries
        if row.source == "whole_rename" and row.undo_parts
    )


@pytest.mark.parametrize("blocked", ["Intake/A", "Intake/B"])
def test_one_album_that_cannot_go_back_does_not_keep_the_others(
    tmp_path: Path, blocked: str
) -> None:
    with named_library(tmp_path) as library:
        row, songs = _two_albums(library)
        service = library.service
        taken = next(path for path in songs if path.parent == library.root / blocked)
        taken.parent.mkdir(parents=True, exist_ok=True)
        taken.write_bytes(b"Another file")
        checked = _selected_rename_undo(
            row, _RENAME_PREVIEW, service.preview_filename_undo, lambda *_: None, None
        )
        assert isinstance(checked, dict)
        reply = _selected_rename_undo(
            row, _RENAME_UNDO, service.undo_filename_rename, lambda *_: None, None
        )
        assert isinstance(reply, dict)
        [(count, reason)] = reply["albums_left"].values()
        inside = [path for path in songs if path.parent == taken.parent]
        assert count == len(inside) and reply["restored_count"] == len(songs) - count
        assert "The original name is in use" in reason
        assert taken.read_bytes() == b"Another file"
        assert not any(path.exists() for path in inside if path != taken)
        assert all(path.is_file() for path in songs if path not in inside)
        # What stays keeps its own Undo, and that works once the name is free.
        rest = _row(service)
        assert rest.undo_asked == count
        taken.unlink()
        last = _selected_rename_undo(
            rest, _RENAME_UNDO, service.undo_filename_rename, lambda *_: None, None
        )
        assert isinstance(last, dict) and last["restored_count"] == count
        assert "albums_left" not in last and all(path.is_file() for path in songs)


def test_an_album_named_in_the_question_is_not_tried() -> None:
    parts = [SimpleNamespace(operation_id=name, count=1) for name in ("a", "b")]
    entry: Any = SimpleNamespace(undo_parts=parts, undo_asked=2, undo_operation_id="group")
    asked: list[str] = []

    def call(operation: str) -> dict[str, Any]:
        asked.append(operation)
        return {
            "operation_id": "back",
            "parent_operation_id": operation,
            "restored_count": 1,
            "restored_paths": ["b.mp3"],
        }

    left = {"a": (1, 'Undo refused. The original name is in use for "a.mp3".')}
    reply = _selected_rename_undo(entry, _RENAME_UNDO, call, lambda *_: None, None, left)
    assert asked == ["b"] and isinstance(reply, dict) and reply["albums_left"] == left


def test_when_no_album_can_go_back_the_first_reason_is_shown() -> None:
    parts = [SimpleNamespace(operation_id=name, count=1) for name in ("a", "b")]
    entry: Any = SimpleNamespace(undo_parts=parts, undo_asked=2, undo_operation_id="group")

    def refuse(operation: str) -> object:
        raise FilenameRenameError(f"Undo refused. {operation}")

    with pytest.raises(FilenameRenameError, match=r"Undo refused\. a"):
        _selected_rename_undo(entry, _RENAME_PREVIEW, refuse, lambda *_: None, None)


def test_a_new_reason_is_told_before_the_one_the_question_named() -> None:
    parts = [SimpleNamespace(operation_id=name, count=1) for name in ("a", "b")]
    entry: Any = SimpleNamespace(undo_parts=parts, undo_asked=2, undo_operation_id="group")

    def refuse(operation: str) -> object:
        raise FilenameRenameError(f"Undo refused. {operation}")

    known = {"a": (1, "Undo refused. a")}
    with pytest.raises(FilenameRenameError, match=r"Undo refused\. b"):
        _selected_rename_undo(entry, _RENAME_UNDO, refuse, lambda *_: None, None, known)


def test_an_album_that_stopped_in_the_middle_ends_the_undo() -> None:
    """Some of its songs may have their earlier names: never "keeps its new names"."""

    parts = [SimpleNamespace(operation_id=name, count=2) for name in ("a", "b", "c", "d")]
    entry: Any = SimpleNamespace(undo_parts=parts, undo_asked=8, undo_operation_id="group")
    asked: list[str] = []

    def call(operation: str) -> dict[str, Any]:
        asked.append(operation)
        if operation == "a":
            raise FilenameRenameError("Undo refused. a")
        if operation == "c":
            raise FilenameRenameError(RENAME_RECOVERY, code="filename_rename_recovery_required")
        return {
            "operation_id": "back",
            "parent_operation_id": operation,
            "restored_count": 2,
            "restored_paths": ["b1.mp3", "b2.mp3"],
        }

    reply = _selected_rename_undo(entry, _RENAME_UNDO, call, lambda *_: None, None)
    assert asked == ["a", "b", "c"] and isinstance(reply, dict)
    assert reply["restored_count"] == 2 and _songs_left(reply) == 6
    assert list(reply["albums_left"]) == ["a"]

    controller = _activity()
    controller._undo_entry.undo_asked = 8
    reply.pop("albums_left")
    reply["unfinished"] = (6, reply["unfinished"][1])
    ActivityController._on_tool_undone(controller, _RENAME_UNDO, reply)
    reply_shown = controller._some_albums_back.call_args.args[0]
    ActivityController._some_albums_back(controller, reply_shown)
    _title, text = controller._window._show_operation_warning.call_args.args
    assert text.split("\n") == ["2 songs have their earlier names back.", RENAME_RECOVERY]


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_a_refused_undo_is_refused_in_every_language(language: str) -> None:
    controller = _activity()
    said = original_missing("C:\\B\\Three.wav", "Three.flac")
    with using_catalog(load_catalog(language)):
        ActivityController._on_tool_undo_failed(controller, "library.convert_lossless.undo", said)
        title, text = controller._window._show_operation_warning.call_args.args
        assert title == ACTIVITY_NOTICE_REFUSED() and "Three.wav" in text
        assert controller.workspace.show_notice.call_args.args == (text,)


def _activity() -> Any:
    controller = MagicMock()
    controller._closed = False
    controller._undo_entry = SimpleNamespace(
        key="k",
        source="whole_rename",
        undo_operation=_RENAME_UNDO,
        undo_operation_id="group",
        undo_asked=3,
    )
    return controller


def test_activity_names_the_album_that_stays() -> None:
    controller = _activity()
    reason = 'Undo refused. The original name is in use for "C:\\M\\a.mp3".'
    result = {
        "operation_id": "back",
        "parent_operation_id": "group",
        "restored_count": 2,
        "albums_left": {"a": (1, reason)},
    }
    ActivityController._some_albums_back(controller, result)
    title, text = controller._window._show_operation_warning.call_args.args
    assert title == "Undo did not finish"
    assert text.split("\n") == [
        "2 songs have their earlier names back.",
        "1 album keeps its new names:",
        reason,
    ]
    assert "2 songs" in controller.workspace.show_notice.call_args.args[0]


def test_activity_shows_no_code_of_the_system() -> None:
    controller = _activity()
    ActivityController._on_tool_undo_failed(controller, "library.audio.trim.undo", GONE)
    _title, text = controller._window._show_operation_warning.call_args.args
    assert "First Light.flac" in text and "Put it back, then try again." in text
    assert "Errno" not in text


@pytest.mark.parametrize("status", ["failed", "refused"])
def test_the_background_server_passes_on_which_song_stopped_a_rename(status: str) -> None:
    holder = LeaseHolder(transport.API_SERVER_KIND, os.getpid(), "fixture:1:fixture")
    client = transport.DesktopServer(
        Path("synthetic.sqlite"),
        holder,
        ("127.0.0.1", 1),
        "synthetic-access",
    )
    said = 'Undo refused. The original name is in use for "C:\\Music\\Harbor\\a.mp3".'
    refusal = FilenameRenameError(said)
    run = {
        "run_id": "fixture",
        "status": status,
        "progress": {"events": 1},
        "error": {"message": said, "http_status": 409, "detail": refusal.document()},
    }
    with (
        patch.object(client, "submit", return_value=run),
        pytest.raises(FilenameRenameError) as shown,
    ):
        client.run_operation("library.rename.undo", {}, progress=lambda *_: None)
    assert str(shown.value) == said and shown.value.code == "filename_rename_refused"


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        (original_missing("C:\\B\\Three.wav", "Three.flac"), True),
        (not_in_library("C:\\M\\a.mp3"), True),
        ("Undo refused. C:\\M\\a.mp3 has no reason that BeatNeat knows.", False),
    ],
    ids=["original", "song", "other"],
)
def test_the_background_server_passes_on_which_file_is_missing(said: str, shown: bool) -> None:
    """Its refusals hold no path otherwise, so the window said only that it was refused."""

    client = transport.DesktopServer(
        Path("synthetic.sqlite"),
        LeaseHolder(transport.API_SERVER_KIND, os.getpid(), "fixture:1:fixture"),
        ("127.0.0.1", 1),
        "synthetic-access",
    )
    run = {
        "run_id": "fixture",
        "status": "refused",
        "error": {"error": "refused", "message": said, "http_status": 400},
    }
    with patch.object(client, "submit", return_value=run), pytest.raises(ValueError) as refused:
        client.run_operation("library.convert_lossless.undo", {}, progress=lambda *_: None)
    assert (str(refused.value) == said) is shown


def test_a_restore_that_brought_nothing_back_never_says_restored() -> None:
    controller = MagicMock()
    controller._restore_left = ()
    failed = [{"path": "C:\\M\\First.mp3", "message": GONE, "operation_id": "a"}]
    LibraryDeleteController._finish_restore(
        controller, "restore", {"restored": [], "failed": failed}, None
    )
    _title, text = controller._window._show_operation_warning.call_args.args
    assert text.startswith("No files were restored.")
    assert "First.mp3: " in text and "Errno" not in text and "0 files" not in text
