"""0.8.65: four messages of the write path in plain words.

* a Bulk Apply preview lists a file another program holds without "[Errno 13]";
* a written file that changed before the Library could read it says so;
* a confirmed Bulk Apply that no longer fits names the files that changed since the preview;
* where the app can't remove a file it holds by its handle (Linux, macOS), the words about a
  restart say that a copy a stopped Apply left stays, and Activity names that copy.

Synthetic files only.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0865_apply_safety import _held_open_by_another_program
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0865_asf3_write_path import _beside, _events, _stop_while_away

from beatneat.application import file_recovery, filesystem_safety
from beatneat.application.apply_failure_text import (
    RECOVERY_REQUIRED,
    bulk_failure_message,
    bulk_stopped_message,
    file_failure_message,
    left_copy_note,
    next_step,
    stale_confirmation_message,
)
from beatneat.application.file_projection import FileProjectionError, FileProjectionService
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.write_readiness import member_build_reason
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore

_HELD = "another program has the file open. Close that program, then preview again"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, list[dict[str, str]]]]:
    service, selections = _library(tmp_path, "plain-words", 6)
    with closing(service):
        service.update_settings({"path_update_mode": "keep_current"})
        yield service, selections


def _execute(
    service: AutomationService, selections: list[dict[str, str]], confirmation: str
) -> Any:
    return service.execute_bulk_review_apply(
        selections, confirmation_id=confirmation, synchronize_plex=False
    )


def _names(selections: list[dict[str, str]]) -> list[str]:
    return [Path(selection["path"]).name for selection in selections]


# -- a file another program holds --------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="Only Windows refuses to open a file another holds.")
def test_the_bulk_preview_names_a_held_file_in_plain_words(
    library: tuple[AutomationService, list[dict[str, str]]],
) -> None:
    service, selections = library

    with _held_open_by_another_program(Path(selections[1]["path"]), share=0):
        preview = service.preview_bulk_review_apply(selections)

    (refused,) = preview["refused"]
    assert refused["path"] == str(Path(selections[1]["path"]))
    assert refused["message"] == _HELD
    assert "Errno" not in str(preview["refused"])


def test_every_unreadable_file_has_plain_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = tmp_path / "A Song.mp3"
    denied = PermissionError(errno.EACCES, "Permission denied", str(song))
    monkeypatch.setattr(filesystem_safety, "file_in_use", lambda _path: False)
    assert member_build_reason(denied, song) == (
        "the file can't be read: another program has it open, or you don't have permission to "
        "read it. Close that program or check the permission, then preview again"
    )
    monkeypatch.setattr(filesystem_safety, "file_in_use", lambda _path: True)
    assert member_build_reason(denied, song) == _HELD
    gone = FileNotFoundError(errno.ENOENT, "No such file or directory", str(song))
    assert member_build_reason(gone, song) == (
        "the file is no longer there. Rescan its folder, then approve it again"
    )
    away = OSError(errno.EIO, "The network path was not found", str(song))
    assert member_build_reason(away, song) == (
        "the file can't be read (The network path was not found). Check that its folder is "
        "reachable, then preview again"
    )


# -- a file that changed right after it was written ---------------------------------------------


def test_a_file_changed_right_after_its_write_says_so(
    library: tuple[AutomationService, list[dict[str, str]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = library
    project = FileProjectionService.project
    calls = 0

    def changed_first(self: FileProjectionService, operation_id: str) -> object:
        nonlocal calls
        calls += 1
        if calls == 2:
            store = FileTransactionEventStore(service.session_factory)
            written = Path(str(store.load_transaction(operation_id)[-1].payload["target"]))
            written.write_bytes(written.read_bytes() + b"\x00")  # another program saved it
        return project(self, operation_id)

    preview = service.preview_bulk_review_apply(selections)
    monkeypatch.setattr(FileProjectionService, "project", changed_first)
    with pytest.raises(Exception, match="Bulk Apply stopped") as stopped:
        _execute(service, selections, str(preview["confirmation_id"]))

    assert "the file changed right after it was written, so the Library was not updated" in str(
        stopped.value
    )
    assert "transaction identity" not in str(stopped.value)
    cause = stopped.value.__cause__
    assert isinstance(cause, FileProjectionError)


# -- a confirmation that no longer fits ---------------------------------------------------------


def test_a_stale_bulk_confirmation_names_the_files_that_changed(
    library: tuple[AutomationService, list[dict[str, str]]],
) -> None:
    service, selections = library
    preview = service.preview_bulk_review_apply(selections)
    names = _names(selections)
    before = [Path(selection["path"]).read_bytes() for selection in selections]
    for selection in selections[:4]:
        path = Path(selection["path"])
        path.write_bytes(path.read_bytes() + b"\x00")
    changed = [Path(selection["path"]).read_bytes() for selection in selections]

    result = _execute(service, selections, str(preview["confirmation_id"]))
    assert [Path(row["path"]).name for row in result["refused"]] == names[:4]
    assert all(row["reason"] == "source_changed" for row in result["refused"])
    assert all("leaves the changed file alone" in row["message"] for row in result["refused"])
    after = [Path(selection["path"]).read_bytes() for selection in selections]
    assert after[:4] == changed[:4]
    assert all(old != new for old, new in zip(before[4:], after[4:], strict=True))


@pytest.mark.skipif(os.name != "nt", reason="Only Windows refuses to open a file another holds.")
def test_a_stale_bulk_confirmation_names_a_file_that_cannot_be_read_now(
    library: tuple[AutomationService, list[dict[str, str]]],
) -> None:
    service, selections = library
    preview = service.preview_bulk_review_apply(selections)
    name = _names(selections)[2]

    with (
        _held_open_by_another_program(Path(selections[2]["path"]), share=0),
        pytest.raises(ValueError, match="Nothing was written") as refused,
    ):
        _execute(service, selections, str(preview["confirmation_id"]))

    assert str(refused.value) == (f"Nothing was written: {name} can't be read now. Preview again.")


def test_a_confirmation_of_another_process_names_no_file_it_cannot_know(
    library: tuple[AutomationService, list[dict[str, str]]],
) -> None:
    service, selections = library
    service.preview_bulk_review_apply(selections)

    with pytest.raises(ValueError, match="Nothing was written") as refused:
        _execute(service, selections, "0" * 64)

    assert str(refused.value).startswith(
        "Nothing was written: the confirmation does not match what this Bulk Apply would write "
        "now. Preview again."
    )


def test_the_files_of_a_refused_confirmation_are_told_apart() -> None:
    """A file that changed, one whose planned change did (an approval, a setting, a file beside
    it), and one that can't be read."""

    assert stale_confirmation_message(["One.mp3"], ["Two.mp3"], ["Three.mp3"]) == (
        "Nothing was written: One.mp3 changed since the preview. What would be written for "
        "Two.mp3 changed since the preview. Three.mp3 can't be read now. Preview again."
    )
    assert stale_confirmation_message(["One.mp3", "Two.mp3"], [], ["Three.mp3"]) == (
        "Nothing was written: One.mp3, Two.mp3 changed since the preview. Three.mp3 can't be "
        "read now. Preview again."
    )


def _apply(service: AutomationService, selection: dict[str, str], confirmation: str) -> Any:
    return service.execute_review_apply(
        Path(selection["path"]), selection["candidate_id"], confirmation_id=confirmation
    )


def test_a_stale_confirmation_of_one_apply_says_it_in_the_same_words(
    library: tuple[AutomationService, list[dict[str, str]]],
) -> None:
    """It read "Apply confirmation does not match the current exact manifest."."""

    service, selections = library
    song = Path(selections[0]["path"])
    service.preview_review_apply(song, selections[0]["candidate_id"])
    before = song.read_bytes()

    with pytest.raises(ValueError, match="Nothing was written") as unknown:
        _apply(service, selections[0], "0" * 64)

    assert str(unknown.value) == (
        "Nothing was written: the confirmation does not match what this Apply would write now. "
        "Preview again. A saved cover it listed may have changed."
    )
    assert song.read_bytes() == before


def test_a_changed_approval_is_not_called_a_changed_file(
    library: tuple[AutomationService, list[dict[str, str]]],
) -> None:
    service, selections = library
    song = Path(selections[0]["path"])
    one = service.preview_review_apply(song, selections[0]["candidate_id"])
    batch = service.preview_bulk_review_apply(selections)
    service.approve(song, selections[0]["candidate_id"], lock_title=True)
    before = song.read_bytes()

    for apply, confirmation in (
        (lambda value: _apply(service, selections[0], value), one["confirmation_id"]),
        (lambda value: _execute(service, selections, value), batch["confirmation_id"]),
    ):
        with pytest.raises(ValueError, match="Nothing was written") as refused:
            apply(str(confirmation))
        assert str(refused.value) == (
            f"Nothing was written: what would be written for {song.name} changed since the "
            "preview. Preview again."
        )
    assert song.read_bytes() == before


# -- a restart where the app can't remove a left-over copy --------------------------------------


def _recovery_texts() -> list[str]:
    return [
        bulk_stopped_message(
            position=2,
            total=3,
            name="A Song.mp3",
            reason="the share went away",
            kept=1,
            state="needs_recovery",
            step="",
        ),
        bulk_failure_message(
            position=2,
            total=3,
            name="A Song.mp3",
            reason="the share went away",
            completed=1,
            compensated=False,
            step="",
        ),
        file_failure_message(ValueError("x"), name="A Song.mp3", recovery_required=True),
        next_step(MetadataMutationError("x", kind=RECOVERY_REQUIRED)),
    ]


def test_the_restart_words_say_what_is_true_on_each_system(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    note = (
        " On this system BeatNeat can't remove a copy that a stopped Apply left, so the Apply "
        "may stay listed after a restart. Activity names the copy."
    )
    monkeypatch.setattr(filesystem_safety, "removes_verified_files", lambda: True)
    assert left_copy_note() == ""
    plain = _recovery_texts()
    assert all("estart BeatNeat" in words for words in plain)
    monkeypatch.setattr(filesystem_safety, "removes_verified_files", lambda: False)
    assert left_copy_note() == note
    for before, words in zip(plain, _recovery_texts(), strict=True):
        assert note in words and words.replace(note, "") == before


@pytest.mark.parametrize("where", ["staged", "moved"])
def test_activity_names_the_copy_a_restart_leaves_and_the_next_one_closes_the_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """As on Linux and macOS: the copy stays, and so does the Apply, until it is removed."""

    service, selections = _library(tmp_path, f"left-copy-{where}", 1)
    with closing(service):
        path = Path(selections[0]["path"])
        original = path.read_bytes()
        monkeypatch.setattr(filesystem_safety, "removes_verified_files", lambda: False)
        for module in (filesystem_safety, file_recovery):
            monkeypatch.setattr(module, "remove_verified_file_by_handle", lambda *_a, **_k: False)
        operation_id, stopped = _stop_while_away(service, selections[0], monkeypatch, where)
        assert isinstance(stopped, MetadataMutationError)

        recover_media_transactions(service.session_factory)  # the restart

        assert _events(service, operation_id)[-1] == "RECOVERY_REQUIRED"
        (left,) = _beside(path)
        copy = path.parent / left
        (item,) = service.recovery_attention()["items"]
        assert (
            f'On this system BeatNeat can\'t remove the copy it left: "{copy}". Remove only '
            "what is named here, never the song itself."
        ) in item["detail"]
        assert "into the recovery folder" not in item["detail"]

        copy.unlink()
        recover_media_transactions(service.session_factory)

        assert _events(service, operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
        assert service.recovery_attention()["items"] == []
        assert path.read_bytes() == original
