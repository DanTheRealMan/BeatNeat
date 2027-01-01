"""0.9.10: Repair files says "Nothing to repair here" only when it looked at every file.

The table: every way a file can stay unchecked, for every scope. None of them may show the
all-clear, and the numbers add up to the files the page named before the check. Synthetic files.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.ui.tool_pages import idle, open_page
from tests.unit.automation.cover_facts_support import track
from tests.unit.automation.test_v08xd_audio_repairs import _store_audit

from beatneat.automation.repair_files import RepairFiles
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.ui import repair_files_tool as module
from beatneat.ui import tools_workspace
from beatneat.ui.job_choices import answer_with
from beatneat.ui.repair_files_tool import FLAGGED, KINDS, PLACE, SELECTED, RepairFilesTool
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace

SONGS = ("Song 1", "Song 2", "Song 3", "Song 4")
LAST = SONGS[-1]
WHOLE = "whole library"
SCOPES = (SELECTED, FLAGGED, PLACE, WHOLE)
WRONG_HEADER = [{"code": "duration_header_wrong", "severity": "fail", "message": "Synthetic."}]


def _song(folder: Path, name: str) -> Path:
    return folder / "Music" / "Synthetic Act" / "One" / f"{name}.mp3"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    for name in SONGS:
        track(_song(tmp_path, name), title=name)
    with closing(opened):
        opened.add_root(tmp_path / "Music")
        opened.update_settings({"cover_facts_at_scan": "off"})
        opened.scan(roots=[tmp_path / "Music"])
        yield opened


class Look:
    """The engine's look at one file without its bytes: every file is right, but what the table
    says of it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.says: dict[str, tuple[str, str]] = {}  # status and reason of a song
        self.at: dict[str, Callable[[], None]] = {}
        self.read: list[str] = []
        look = self

        def read(self: Any, path: Path, *_args: Any, **_more: Any) -> dict[str, Any]:
            look.read.append(path.stem)
            look.at.get(path.stem, lambda: None)()
            status, reason = look.says.get(path.stem, ("not_needed", "header_matches_audio"))
            step = {"kind": "duration_header", "status": status, "reason": reason}
            skipped = status == "skipped"
            item = {"path": str(path), "status": status, "reason": reason}
            return {**item, "repairs": [] if skipped else [step]}

        monkeypatch.setattr(RepairFiles, "_file", read)


@pytest.fixture
def look(monkeypatch: pytest.MonkeyPatch) -> Look:
    return Look(monkeypatch)


def _open(qtbot: Any, service: AutomationService, tmp_path: Path, scope: str) -> Any:
    paths = tuple(_song(tmp_path, name) for name in SONGS) if scope == SELECTED else ()
    if scope == FLAGGED:
        for name in SONGS:
            _store_audit(service, _song(tmp_path, name), WRONG_HEADER)
    tool = RepairFilesTool(
        paths, len(paths), service_factory=lambda: service, blocker=lambda _fresh: None
    )
    page, _specs = open_page(qtbot, service, tool)
    folder = str(tmp_path / "Music" / "Synthetic Act") if scope == PLACE else ""
    page.set_filter_values({"scope": PLACE if scope == WHOLE else scope, "folder": folder})
    return page


def _all_right(scope: str, files: int = 4) -> str:
    """The heading when every file is right: files that the person chose are counted."""

    chosen = scope in (SELECTED, PLACE)
    return f"{files} files checked: {files} are right." if chosen else "Nothing to repair here"


def _check(qtbot: Any, page: Any) -> None:
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)


UNREAD = {
    "unreadable": ("refused", "unreadable"),
    "changed": ("refused", "changed_while_read"),
    "not a file": ("refused", "not_a_regular_file"),
    "no decoder": ("refused", "ffmpeg_unavailable"),
    "another format": ("skipped", "no_repair_for_format"),
}
# The one that leaves the library comes last: it is gone then.
LEFT = {
    "no decoder": "1 not checked",
    "another format": "1 that no chosen repair fits",
    "left the library": "1 is no longer there",
}
STOPPED = ("cancelled", "paused")
WAYS = (*UNREAD, "missing", "refused", *STOPPED, "left the library")


@pytest.mark.parametrize("scope", SCOPES)
def test_repair_files_never_says_all_is_well_of_a_file_it_did_not_check(
    qtbot: Any,
    tmp_path: Path,
    service: AutomationService,
    look: Look,
    scope: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One library for the whole table: opening one takes most of the time of a case."""

    for way in WAYS:
        look.says, look.at, look.read = {}, {}, []
        page = _open(qtbot, service, tmp_path, scope)
        unread, checked = 1, 3
        headline = (
            f"Nothing to repair in the 3 files checked · {LEFT.get(way, '1 could not be read')}"
        )
        # 0.9.10: files that the person chose get a line each, and one sentence of them all.
        chosen = scope in (SELECTED, PLACE)
        if chosen:
            headline = "4 files checked: 1 not checked, 3 are right."
        if way in UNREAD:
            look.says[LAST] = UNREAD[way]
        elif way == "missing":
            look.at[LAST] = _missing
        elif way == "left the library":
            look.at[LAST] = lambda: _left(service)
        elif way == "refused":
            look.says[LAST] = ("refused", "damaged_audio_frames")
            unread, checked, headline = 0, 4, "1 can't be put right here"
            if chosen:
                headline = f"4 files checked: {headline}, 3 are right."
        if way in STOPPED:
            # One file at a time: it stops after the first.
            monkeypatch.setattr(module, "_LANES", 1)
            go = threading.Event()
            look.at = dict.fromkeys(SONGS, lambda go=go: go.wait(20) and None)
            page.audit_button.click()
            qtbot.waitUntil(lambda look=look: bool(look.read), timeout=20_000)
            with answer_with(cancel=True):
                (page.cancel_button if way == "cancelled" else page.pause_button).click()
            go.set()
            idle(qtbot, page)
        else:
            _check(qtbot, page)
        said = page.headline_label.text()
        assert "Nothing to repair here" not in said and "Nothing found" not in said, way
        assert page.steps.fact(PAGE_REVIEW) != "Nothing found", way
        outcome = page._view.shell.outcome
        assert outcome.isHidden() or outcome.property("outcome") != "ok", way
        if way in STOPPED:
            assert page.steps.fact(PAGE_REVIEW) in {"Not finished", ""}, way
            assert page._audit_read < len(SONGS), way
            if way == "paused":
                look.at = {}
                page.continue_button.click()
                idle(qtbot, page)
                # Now every file was read, and the numbers cover the whole check. A check in two
                # parts lists what needs something, also for files that the person chose.
                assert page.headline_label.text() == "Nothing to repair here"
                assert "Checked 4 files. Nothing was written." in page.note_label.text()
            continue
        assert said == headline, way
        note = page.note_label.text()
        assert f"Checked {checked} files. Nothing was written." in note, way
        assert (page.left_open.unread, page.left_open.unsolved) == (unread, 1 - unread), way
        assert page.steps.fact(PAGE_CHECK) == f"{checked} read", way
        left = "1 not checked" if unread else "1 can't be put right here"
        assert page.steps.fact(PAGE_REVIEW) == left + (" · 3 are right" if chosen else ""), way
        assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}, way  # never the green step
        counts = page._audit_counts
        assert (counts["fine"], counts["unread"], counts["refused"]) == (3, unread, 1 - unread), way
        row = next(row for row in page.rows if row.key.endswith(f"{LAST}.mp3"))
        assert (row.unread, row.unsolved) == (bool(unread), not unread), way
        assert not row.selectable and row.left_out and page.adapter.why(row).text, way


def _missing() -> None:
    raise FileNotFoundError(2, "No such file")


def _left(service: AutomationService) -> None:
    with service.session_factory() as session:
        session.execute(text("DELETE FROM inventory_records WHERE filename = 'Song 4.mp3'"))
        session.commit()
    raise ValueError("The song is not in the Library.")


@pytest.mark.parametrize("scope", SCOPES)
def test_a_check_of_every_file_may_say_that_nothing_needs_a_repair(
    qtbot: Any, tmp_path: Path, service: AutomationService, look: Look, scope: str
) -> None:
    with service.session_factory() as session:
        # Too damaged for the scan: this file belongs to every scope.
        session.execute(
            text("UPDATE inventory_records SET status = 'error' WHERE filename = 'Song 4.mp3'")
        )
        session.commit()
    page = _open(qtbot, service, tmp_path, scope)
    _check(qtbot, page)
    assert sorted(look.read) == sorted(SONGS)
    assert page.headline_label.text() == _all_right(scope)
    assert "Checked 4 files. Nothing was written." in page.note_label.text()


def test_a_scope_whose_files_are_all_gone_says_that_no_file_was_checked(
    qtbot: Any, tmp_path: Path, service: AutomationService, look: Look
) -> None:
    look.says = dict.fromkeys(SONGS, ("refused", "unreadable"))
    page = _open(qtbot, service, tmp_path, PLACE)
    _check(qtbot, page)
    assert page.headline_label.text() == "No file was checked · 4 could not be read"
    assert "Checked 4 files" not in page.note_label.text()


def test_files_of_another_kind_are_named_before_and_after_the_check(
    qtbot: Any, tmp_path: Path, service: AutomationService, look: Look
) -> None:
    with service.session_factory() as session:
        session.execute(
            text("UPDATE inventory_records SET filename = 'Song 4.wav' WHERE filename LIKE '% 4%'")
        )
        session.commit()
    page = _open(qtbot, service, tmp_path, PLACE)
    left = "1 other file was left out: no chosen repair fits it."
    assert page.adapter.coverage(
        service, {"scope": PLACE, "folder": "", "duration_header": True}
    ) == (f"3 files to check · {left}")
    _check(qtbot, page)
    assert page.headline_label.text() == (
        "4 files checked: 3 are right, 1 that no chosen repair fits."
    )
    assert page.steps.fact(PAGE_CHECK) == "3 read"
    assert page.steps.fact(PAGE_REVIEW) == "1 not checked · 3 are right"


@pytest.mark.parametrize("scope", (FLAGGED, PLACE, WHOLE))
def test_a_file_out_of_reach_stands_against_the_all_clear_and_a_deleted_one_does_not(
    qtbot: Any, tmp_path: Path, service: AutomationService, look: Look, scope: str
) -> None:
    """The last scan did not find it. Its drive was away: nothing is known of it. Or a person
    deleted it: there is nothing to check."""

    def missing(why: str) -> None:
        with service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE inventory_records SET status = 'unavailable', error_message = :why"
                    " WHERE filename = :name"
                ),
                {"name": f"{LAST}.mp3", "why": why},
            )

    page = _open(qtbot, service, tmp_path, scope)
    missing(UNREACHABLE_AT_SCAN_REASON)
    query = {
        "scope": FLAGGED if scope == FLAGGED else PLACE,
        "folder": str(tmp_path / "Music" / "Synthetic Act") if scope == PLACE else "",
        **dict.fromkeys(KINDS, True),
    }
    assert page.adapter.coverage(service, query) == "3 files to check · 1 could not be reached."
    _check(qtbot, page)
    assert page.headline_label.text() == (
        "3 files checked: 3 are right · 1 could not be reached"
        if scope == PLACE
        else "Nothing to repair in the 3 files checked · 1 could not be reached"
    )
    assert page.steps.fact(PAGE_CHECK) == "3 read"
    right = " · 3 are right" if scope == PLACE else ""
    assert page.steps.fact(PAGE_REVIEW) == f"1 not checked{right}"
    assert page.steps.partial
    missing(MISSING_FROM_SCAN_REASON)
    assert page.adapter.coverage(service, query) == "3 files to check"
    _check(qtbot, page)
    assert page.headline_label.text() == _all_right(scope, 3)
    assert not page.steps.partial


def test_a_check_that_goes_on_counts_the_whole_scope(
    service: AutomationService, look: Look, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "_LANES", 1)
    look.says["Song 1"] = ("refused", "unreadable")
    paths = tuple(_song(tmp_path, name) for name in SONGS)
    tool = RepairFilesTool(paths, 4, service_factory=lambda: service, blocker=lambda _fresh: None)
    query = {"scope": SELECTED, "duration_header": True}
    first = tool.audit(service, lambda *_: None, lambda: len(look.read) == 2, query=query)
    assert first.cancelled and first.next_offset == 2
    assert (first.read, first.total, first.unread) == (2, 4, 1)
    assert tool.found_text(0) == "Nothing to repair in the 1 file checked"
    rest = tool.audit(service, lambda *_: None, lambda: False, offset=2, query=query)
    assert not rest.cancelled
    # Each part has its own unread files; the page adds them up. The note covers the whole check.
    assert (rest.read, rest.total, rest.unread) == (4, 4, 0)
    assert rest.read_note == "Checked 3 files. Nothing was written."


def test_only_a_check_of_the_whole_library_is_kept_as_the_tools_result(
    qtbot: Any,
    tmp_path: Path,
    service: AutomationService,
    look: Look,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The list of tools speaks for the Library, so a folder, or one repair of the four, which the
    old names open, leaves the last whole check alone."""

    song = _song(tmp_path, LAST)
    tool = RepairFilesTool((song,), 1, service_factory=lambda: service, blocker=lambda _fresh: None)
    monkeypatch.setitem(tools_workspace.ADAPTERS, tool.key, tool)
    workspace = ToolsWorkspace(
        service.session_factory,
        lambda: service,
        ToolsCallbacks(lambda _key: None, lambda _topic: None, lambda: None, lambda _key: None),
        plex_enabled=lambda: True,
        defer_reads=lambda: True,
        confirm=lambda _parent, _spec: True,
    )
    qtbot.addWidget(workspace)
    workspace.show()

    def saved() -> ToolAuditRecord | None:
        with service.session_factory() as session:
            return ToolAuditRepository(session).load_all().get(tool.key)

    parts: tuple[dict[str, Any], ...] = (
        {"scope": SELECTED},
        {"scope": FLAGGED},
        {"folder": str(song.parent)},
        {"flac_rebuild": False},
    )
    try:
        workspace.open_tool(tool.key)
        page = workspace.run_page

        def check(**part: Any) -> None:
            chosen = {"scope": PLACE, "folder": "", **dict.fromkeys(KINDS, True), **part}
            page.set_filter_values({name: chosen[name] for name in ("scope", "folder")})
            for kind in KINDS:
                box = page.option_checkbox(kind)
                assert box is not None
                box.setChecked(chosen[kind])
            page.audit()
            idle(qtbot, page)

        for part in parts:
            check(**part)
            assert not page.checked_whole and saved() is None, part
        check()
        whole = saved()
        assert page.checked_whole and whole is not None
        for part in parts:
            check(**part)
            assert saved() == whole, part
    finally:
        workspace.shutdown()
