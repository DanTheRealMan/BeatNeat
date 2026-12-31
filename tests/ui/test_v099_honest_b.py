"""0.9.9: Release IDs, Credits, Copied comments, Files named as another format and Give back lost
approvals say "all right" only of what they really checked.

One table: each way a file can go unchecked or stay wrong, in the whole Library and in one folder,
on the real services. None of them may show the all-clear, in the heading, the steps, the empty
list, the saved check or beside it. Synthetic files only.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from mutagen.id3 import ID3, TALB
from tests.ui.test_v099a_release_ids import _ALL, _Service
from tests.ui.tool_pages import apply, idle, open_page
from tests.unit.automation import test_v0757_comment_frames as comments_library
from tests.unit.automation import test_v08xc_content_mismatch_rename as rename_library
from tests.unit.automation import test_v0863_rolled_back_approvals as rolled
from tests.unit.automation.test_v0750_release_identity import _picard_seed, _written_library
from tests.unit.automation.test_v0753_credits_repair import _credited_seed, _current_target
from tests.unit.automation.test_v0753_credits_repair import _written as _written_credits
from tests.unit.automation.test_v099b_left_out import held_open, mark

from beatneat.application import recovery_availability
from beatneat.audio.synthetic_media import mp4_aac_bytes
from beatneat.automation import content_mismatch_operations as formats
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.ui.content_mismatch_tool import ContentMismatchTool
from beatneat.ui.earlier_writes_tools import CommentFramesTool, CreditsTool
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.rolled_back_approvals_tool import RolledBackApprovalsTool
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_REVIEW

__all__ = ["_credited_seed", "_picard_seed"]  # autouse fixtures: the seeded files' tags

_REMOVED = "Moved to the recovery folder from duplicate evidence."
_WINDOWS = sys.platform == "win32"


class Way(NamedTuple):
    """A way a file goes unchecked: what the heading then says, and how it comes to that."""

    said: str
    make: Callable[[Any, Path], AbstractContextManager[Any]]


@contextmanager
def _state(service: Any, path: Path, status: str, message: str | None = None) -> Iterator[None]:
    mark(service, status, path, message=message)
    try:
        yield
    finally:
        mark(service, "ok", path)


@contextmanager
def _written(
    service: Any, path: Path, write: Callable[[Path], object], *, scanned: bool = True
) -> Iterator[None]:
    """Another program writes the file, a scan sees it, then everything is as before."""

    before, stat = path.read_bytes(), path.stat()
    write(path)
    if scanned:
        service.scan(selected_files=[path])
        mark(service, "ok", path)
    try:
        yield
    finally:
        path.write_bytes(before)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        if scanned:
            service.scan(selected_files=[path])


def _other_album(path: Path) -> None:
    tags = ID3(path)
    tags.setall("TALB", [TALB(encoding=3, text=["Harbor Lights"])])
    tags.save(path, v2_version=3)


@contextmanager
def _away(path: Path) -> Iterator[None]:
    path.rename(aside := path.with_suffix(".away"))
    try:
        yield
    finally:
        aside.rename(path)


NOT_AT_SCAN = Way(
    "1 was not there at the last scan",
    lambda service, path: _state(service, path, "unavailable", UNREACHABLE_AT_SCAN_REASON),
)
SCAN_FAILED = Way("1 failed at the last scan", lambda service, path: _state(service, path, "error"))
GONE = Way("1 could not be read", lambda _service, path: _away(path))
HELD = Way("1 could not be read", lambda _service, path: held_open(path))
RETAGGED = Way(
    "1 changed since the last scan",
    lambda service, path: _written(service, path, _other_album, scanned=False),
)
UNKNOWN = Way(
    "1 has a format BeatNeat doesn't know",
    lambda service, path: _written(service, path, lambda file: file.write_bytes(b"\x00" * 4096)),
)
_FILE_WAYS = (NOT_AT_SCAN, SCAN_FAILED, GONE, *((HELD,) if _WINDOWS else ()))


def _check(qtbot: Any, page: ToolRunPage, folder: Path | None = None) -> str:
    """Check the scope; everything the page and the saved check then say of the result."""

    saved: list[Any] = []
    page.audited.connect(lambda *args: saved.append(args))
    if folder is not None:
        page.set_filter_values({"folder": str(folder)})
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(saved))
    page.audited.disconnect()
    shell = page._view.shell  # type: ignore[union-attr]
    return " | ".join(
        [
            shell.summary.headline_label.text(),
            shell.summary.note_label.text(),
            *(fact.text() for fact in shell.steps.facts),
            page.empty_state.state.message(),
            page.selection_label.text(),
            shell.outcome.message_label.text(),
            str(saved[-1]),
        ]
    )


def _no_all_clear(page: ToolRunPage, words: str) -> None:
    adapter: Any = page.adapter
    none = getattr(adapter, "none_words", None)
    for clear in (
        "Nothing found",
        "Nothing to repair",
        "No file to rename",
        "No approval needs giving back",
        *((none(),) if none else ()),
    ):
        assert clear not in words, words
    assert page.left_open, words


def _heading(page: ToolRunPage) -> str:
    return str(page.headline_label.text())


def _release_ids(tmp_path: Path, patch: pytest.MonkeyPatch) -> tuple[Any, Any, Path]:
    service, _seeded, files = _written_library(tmp_path, patch)
    # The file that is right, alone in its folder: the others would give the page findings.
    others = [files[name] for name in files if name != "ok"]
    mark(service, "unavailable", *others, message=_REMOVED)
    for path in others:
        path.unlink()
    return service, ReleaseIdsTool(), files["ok"]


def _credits(tmp_path: Path, patch: pytest.MonkeyPatch) -> tuple[Any, Any, Path]:
    service, seeded, _copy = _written_credits(tmp_path, patch, journal=True, copy=False)
    return service, CreditsTool(), _current_target(service, seeded)


def _comments(tmp_path: Path, patch: pytest.MonkeyPatch) -> tuple[Any, Any, Path]:
    service, _seeded, target = comments_library._written(tmp_path, patch)
    return service, CommentFramesTool(), target


def _other_format(tmp_path: Path, patch: pytest.MonkeyPatch) -> tuple[Any, Any, Path]:
    song = tmp_path / "Music" / "Tide Pool" / "04 Coral Static.mp3"
    song.parent.mkdir(parents=True)
    song.write_bytes(mp4_aac_bytes(seconds=2.0, kbps=96, title="Coral Static"))
    service, _playlists, _synced = rename_library._service(tmp_path, patch)
    return service, ContentMismatchTool(), song


@pytest.mark.parametrize(
    ("written", "own"),
    [
        (_release_ids, (RETAGGED,)),
        (_credits, (RETAGGED,)),
        (_comments, (RETAGGED,)),
        (_other_format, (UNKNOWN,)),
    ],
    ids=["release IDs", "credits", "copied comments", "another format"],
)
def test_no_file_goes_unchecked_without_a_word(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    written: Callable[..., tuple[Any, Any, Path]],
    own: Sequence[Way],
) -> None:
    service, tool, target = written(tmp_path, monkeypatch)
    try:
        page, _specs = open_page(qtbot, service, tool)
        for way in (*_FILE_WAYS, *own):
            for folder in (None, target.parent):
                with way.make(service, target):
                    words = _check(qtbot, page, folder)
                _no_all_clear(page, words)
                assert _heading(page) == way.said, (way, folder, words)
                assert page.steps.fact(PAGE_REVIEW) == "1 not checked", words
                # The file is named, with the reason, and can't be ticked.
                assert [row.key for row in page.rows] == [str(target)], words
                assert page.rows[0].unread and page.rows[0].left_out
                assert not page.rows[0].selectable and page.adapter.why(page.rows[0]).text  # type: ignore[union-attr]
                if way is RETAGGED:
                    assert "after the last scan" in page.adapter.why(page.rows[0]).text  # type: ignore[union-attr]
                if way not in own:
                    assert "| 0 read |" in words and " Read 0 " in words, words
                page.set_filter_values({"folder": ""})
        # A folder none of the files is in is not "all right" either, and nor is it "not checked".
        other = tmp_path / "Other"
        words = _check(qtbot, page, other)
        assert _heading(page) == f"{other} isn't there.", words
        # The same file, there again: it was read, and the page says what it found.
        page.set_filter_values({"folder": ""})
        words = _check(qtbot, page)
        assert not page.left_open and "1 read" in words
        assert _heading(page) == tool.found_text(page._audit_total_found), words
    finally:
        service.close()


_TOOLS = pytest.mark.parametrize(
    "written",
    [_release_ids, _credits, _comments, _other_format],
    ids=["release IDs", "credits", "copied comments", "another format"],
)


@_TOOLS
@pytest.mark.parametrize("how", ["deleted", "moved", "folder deleted"])
def test_a_file_that_is_gone_is_only_named(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    written: Callable[..., tuple[Any, Any, Path]],
    how: str,
) -> None:
    """Somebody deleted or moved it, and a scan has looked: nothing is left to do."""

    service, tool, target = written(tmp_path, monkeypatch)
    folder = target.parent
    try:
        if how == "moved":
            target.rename(tmp_path / f"kept{target.suffix}")
        else:
            target.unlink()
            if how == "folder deleted":
                shutil.rmtree(folder)
                # On Linux and macOS an empty library folder can also be a drive that is away.
                (folder.parent / "Notes.txt").write_text("Synthetic", encoding="utf-8")
        page, _specs = open_page(qtbot, service, tool)
        # Until a scan has looked, nobody knows: its drive can be away.
        assert "1 could not be read" in _check(qtbot, page) and page.left_open
        service.scan(roots=[folder.parent])
        for scope in (None, folder):
            words = _check(qtbot, page, scope)
            assert not page.left_open and "not checked" not in words, words
            if scope is None:
                assert page.rows == (), words
                assert _heading(page) in {
                    "BeatNeat wrote no file here",
                    "The Library has no file here",
                }
                assert "1 file is no longer there." in words
            else:  # the folder that the person chose has a line of its own
                assert [(row.key, row.answer) for row in page.rows] == [(str(folder), "absent")]
                assert _heading(page) == (
                    f"{folder} isn't there."
                    if how == "folder deleted"
                    else f"Your library has no song in “{folder}”."
                )
        words = _check(qtbot, page, tmp_path / "Other")
        assert "no longer there" not in words  # the number belongs to its scope too
    finally:
        service.close()


@_TOOLS
def test_a_file_whose_drive_is_away_is_not_gone(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    written: Callable[..., tuple[Any, Any, Path]],
) -> None:
    service, tool, target = written(tmp_path, monkeypatch)
    drive, unplugged = target.parent, target.parent.with_name("Unplugged")
    try:
        service.scan(roots=[drive])
        drive.rename(unplugged)
        service.scan(roots=[drive])
        page, _specs = open_page(qtbot, service, tool)
        words = _check(qtbot, page)
        _no_all_clear(page, words)
        assert _heading(page) == "1 was not there at the last scan", words
        assert "no longer there" not in words
        # The folder that the person chose: it says that this folder, or its file, isn't there.
        words = _check(qtbot, page, drive)
        assert _heading(page) in {f"{drive} isn't there.", "1 was not there at the last scan"}
        assert "no longer there" not in words and "right" not in words
        unplugged.rename(drive)
        service.scan(roots=[drive])
        page.set_filter_values({"folder": ""})
        words = _check(qtbot, page)
        assert not page.left_open and "no longer there" not in words
    finally:
        service.close()


def test_the_all_clear_stands_beside_files_that_are_gone(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = tmp_path / "Music" / "Tide Pool"
    album.mkdir(parents=True)
    songs = [album / f"0{number} Song.m4a" for number in range(1, 5)]
    for song in songs:
        song.write_bytes(mp4_aac_bytes(seconds=2.0, kbps=96, title=song.stem))
    service, _playlists, _synced = rename_library._service(tmp_path, monkeypatch)
    try:
        for song in songs[1:]:
            song.unlink()
        service.scan(roots=[tmp_path / "Music"])
        page, _specs = open_page(qtbot, service, ContentMismatchTool())
        words = _check(qtbot, page)
        assert not page.left_open and "3 files are no longer there." in words
        assert _heading(page) == ContentMismatchTool.none_words(), words
        assert page.steps.fact(PAGE_REVIEW) == "Nothing found"
    finally:
        service.close()


@pytest.mark.parametrize("written", [_release_ids, _credits, _comments])
def test_a_file_somebody_changed_and_a_scan_saw_is_not_open(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    written: Callable[..., tuple[Any, Any, Path]],
) -> None:
    service, tool, target = written(tmp_path, monkeypatch)
    try:
        page, _specs = open_page(qtbot, service, tool)
        with _written(service, target, _other_album):
            words = _check(qtbot, page)
        assert not page.left_open and "changed since the last scan" not in words
        assert [row.unread for row in page.rows] == [False]
        assert page.rows[0].left_out == "Changed since the write"
        assert not page.rows[0].selectable
        assert "after the last scan" not in page.adapter.why(page.rows[0]).text  # type: ignore[union-attr]
    finally:
        service.close()


def test_the_all_clear_is_still_said_when_every_file_was_read(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, tool, target = _release_ids(tmp_path, monkeypatch)
    try:
        page, _specs = open_page(qtbot, service, tool)
        for folder in (None, target.parent):
            _check(qtbot, page, folder)
            assert not page.left_open
            assert _heading(page) == (
                "Every album ID is right"
                if folder is None
                else f"{target.name}: everything is right."
            )
            assert page.steps.fact(PAGE_REVIEW) == (
                "Nothing found" if folder is None else "1 is right"
            )
        # A folder's answer never stands for the Library's: the other file is only outside of it.
        other = tmp_path / "Other"
        other.mkdir()
        _check(qtbot, page, other)
        assert _heading(page) == f"Your library has no song in “{other}”."
    finally:
        service.close()


def test_ids_that_nothing_explains_are_not_right(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch)
    try:
        mark(service, "unavailable", files["set"], files["remove"], message=_REMOVED)
        page, _specs = open_page(qtbot, service, ReleaseIdsTool())
        words = _check(qtbot, page)
        _no_all_clear(page, words)
        assert _heading(page) == (
            "Nothing to change in the 2 files checked. 1 has IDs that nothing explains."
        )
        assert page.steps.fact(PAGE_REVIEW) == "1 can't be put right here"
        # One of the two is away as well: both are named.
        with _away(files["ok"]):
            words = _check(qtbot, page)
        _no_all_clear(page, words)
        assert _heading(page) == (
            "Nothing to change in the 1 file checked. "
            "1 has IDs that nothing explains · 1 could not be read."
        )
    finally:
        service.close()


def test_a_file_the_check_did_not_get_to_is_named(qtbot: Any) -> None:
    """No check ends like this today. If one did, nothing would be called right."""

    class _Short(_Service):
        def audit_release_ids(self, **kwargs: Any) -> dict[str, Any]:
            return {**super().audit_release_ids(**kwargs), "written_files_total": 5}

    fine = [item for item in _ALL if item["status"] == "ok"]
    page, _specs = open_page(qtbot, _Short(fine, right=1), ReleaseIdsTool())
    words = _check(qtbot, page)
    _no_all_clear(page, words)
    assert _heading(page) == "Nothing to change in the 1 file checked. 4 not checked."
    assert "Read 1 of the 5 files" in words and "| 1 read |" in words


@pytest.mark.parametrize("end", ["pause", "cancel"])
@pytest.mark.parametrize("folder", [False, True], ids=["library", "one folder"])
def test_a_check_that_was_stopped_is_not_finished(
    qtbot: Any, tmp_path: Path, end: str, folder: bool
) -> None:
    fine = [item for item in _ALL if item["status"] == "ok"] * 3
    service = _Service(fine, right=3, stop_at=1)
    page, _specs = open_page(qtbot, service, ReleaseIdsTool())
    page.set_filter_values({"folder": str(tmp_path) if folder else ""})
    page.audit_button.click()
    qtbot.waitUntil(lambda: bool(service.calls))
    page.pause_button.click() if end == "pause" else page._cancel_now()
    idle(qtbot, page)
    assert page.steps.fact(PAGE_REVIEW) == "Not finished"
    assert "Every album ID" not in _heading(page) and not page.check_complete


@pytest.mark.skipif(not _WINDOWS, reason="a file nobody else may open is Windows'")
def test_what_a_paused_check_could_not_read_stays_in_its_heading(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Files named as another format: the service counts the whole check each time."""

    monkeypatch.setattr(formats, "_CHUNK", 1)
    album = tmp_path / "Music" / "Tide Pool"
    album.mkdir(parents=True)
    songs = [album / f"0{number} Song.m4a" for number in range(1, 5)]
    for song in songs:
        song.write_bytes(mp4_aac_bytes(seconds=2.0, kbps=96, title=song.stem))
    service, _playlists, _synced = rename_library._service(tmp_path, monkeypatch)
    tool = ContentMismatchTool()
    try:
        page, _specs = open_page(qtbot, service, tool)
        original = formats.ContentMismatchAudit.audit
        stops = [2, 1_000]

        def stopping(audit: Any, *args: Any, **kwargs: Any) -> Any:
            asked, stop = iter(range(1_000)), stops.pop(0)
            return original(audit, *args, **{**kwargs, "is_cancelled": lambda: next(asked) >= stop})

        monkeypatch.setattr(formats.ContentMismatchAudit, "audit", stopping)
        with held_open(songs[0]):
            page.audit_button.click()
            idle(qtbot, page, lambda: page._audit_summary is not None)
            assert _heading(page) == "1 could not be read"
            page.continue_button.click()
            idle(qtbot, page, lambda: page.check_complete)
        assert _heading(page) == "Nothing to change in the 3 files checked. 1 could not be read."
        assert page.left_open.unread == 1 and [row.key for row in page.rows] == [str(songs[0])]
    finally:
        service.close()


@pytest.mark.parametrize(
    ("how", "said", "step"),
    [
        ("away", "2 could not be reached", "2 not checked"),
        ("gone", "2 are no longer there", "2 not checked"),
        ("scan", "2 were not there at the last scan", "2 not checked"),
        ("scan found it gone", "No approval needs giving back", "Nothing found"),
        ("held", "2 could not be read", "2 not checked"),
        ("changed", "2 can't be put right here", "2 can't be put right here"),
        ("removed", "No approval needs giving back", "Nothing found"),
    ],
)
def test_an_approval_whose_file_is_away_still_waits(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    said: str,
    step: str,
) -> None:
    if how == "held" and not _WINDOWS:
        pytest.skip("a file nobody else may open is Windows'")
    service, selections = rolled._library(tmp_path, "away", 3)
    try:
        rolled._failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=2)
        first, second, third = (Path(item["path"]) for item in selections)
        for path in (first, second, third):
            if how in {"away", "gone"}:
                path.rename(path.with_suffix(".away"))
            elif how == "changed":
                path.write_bytes(path.read_bytes() + b"\x00")
            elif how != "held":
                message = {
                    "scan": UNREACHABLE_AT_SCAN_REASON,
                    "scan found it gone": MISSING_FROM_SCAN_REASON,
                }.get(how, _REMOVED)
                mark(service, "unavailable", path, message=message)
        if how == "away":
            monkeypatch.setattr(recovery_availability, "accessible", lambda *_a, **_k: False)
        page, _specs = open_page(qtbot, service, RolledBackApprovalsTool())
        holds = [held_open(path) if how == "held" else nullcontext() for path in (first, second)]
        with holds[0], holds[1]:
            words = _check(qtbot, page)
        assert _heading(page) == said, words
        assert page.steps.fact(PAGE_REVIEW) == step, words
        assert len(page.rows) == 2 and not any(row.selectable for row in page.rows)
        assert all(page.adapter.why(row).text for row in page.rows)  # type: ignore[union-attr]
        if how not in {"removed", "scan found it gone"}:
            _no_all_clear(page, words)
    finally:
        service.close()


# Undo --------------------------------------------------------------------------------------------


class _PartlyUndone(_Service):
    """A repair of two parts: the older one is not put back."""

    def __init__(self, answer: Mapping[str, Any]) -> None:
        super().__init__(_ALL)
        self.answer = answer

    def undo_release_id_repair(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "kind": "run",
            "status": "partial",
            "chunks_undone": ["2"],
            "chunks_not_undone": ["1"],
            "restored_count": 1,
            "restored": ["M:/Music/Paper Moons/03 Lantern Song.mp3"],
            **self.answer,
        }


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        ({"refusal": "05 Shoreline.mp3 changed since."}, "05 Shoreline.mp3 changed since."),
        ({"left_out": [{"message": "The backup is gone."}]}, "The backup is gone."),
        ({}, "Undo stopped before them."),
    ],
)
def test_an_undo_that_stopped_says_so_and_stays_offered(
    qtbot: Any, answer: Mapping[str, Any], why: str
) -> None:
    page, _specs = open_page(qtbot, _PartlyUndone(answer), ReleaseIdsTool())
    _check(qtbot, page)
    apply(qtbot, page)
    page.undo_button.click()
    idle(qtbot, page, lambda: "Undo restored" in _said(page))
    assert _said(page) == f"Undo restored 1 file. The other files stay repaired: {why}"
    assert page.undo_button.isEnabled() and page.undo_button.isVisible()


def _said(page: ToolRunPage) -> str:
    return str(page._view.shell.outcome.message_label.text())  # type: ignore[union-attr]
