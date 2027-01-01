"""0.9.9: after a write no tool leaves a tick on what the person has not looked at.

A row that was refused, that failed or that Plex didn't confirm comes back without its tick, and
the page says the tool's own reason. Only a row that a stopped write never got to keeps its tick.
The header names the Undo that is true now: a merge has none, and a file tool has none with
Database history only. Synthetic files, artists and playlists only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.ui import test_v0863_rolled_back_approvals_tool as approvals
from tests.ui import test_v099b_earlier_writes as written
from tests.ui import test_v099b_other_format as other_format
from tests.ui import test_v099e_plex_artists as artists
from tests.ui.test_v099a_tool_page_recheck import _Again, _again, _Service
from tests.ui.tool_pages import apply, idle, open_page, row_of

from beatneat.automation.isolated_writes import STOPPED_REASON
from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_adapters_tags import STOPPED
from beatneat.ui.tool_catalog import CommentFramesTool, CreditsTool
from beatneat.ui.tool_model import ApplyOutcome
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_server_service import undo_with_backups

_TITLES = ("01 Cinder", "02 Orchard Gate", "03 Tide", "04 Brass")
_FILES = [written._credit(f"{title}.flac", "lost", planned={"changes": []}) for title in _TITLES]
_PATHS = [item["path"] for item in _FILES]


def _ticks(page: ToolRunPage) -> list[str]:
    return [row.key for row in page.checked_rows()]


def _undo(page: ToolRunPage) -> str:
    return next(
        chip.text()
        for chip in page._view.shell.header.touches.chips
        if chip.property("touch") not in {"files", "plex", "records", "server"}
    )


def _credits(qtbot: Any, *, refused: tuple[str, ...] = (), **answer: Any) -> ToolRunPage:
    """The credits of four files are written back, with this answer."""

    service = written._Service(_FILES, refused=refused, written=answer or None)
    page, _specs = written._checked(qtbot, service, CreditsTool())
    assert _ticks(page) == _PATHS
    apply(qtbot, page)
    return page


def test_a_file_that_was_refused_or_failed_says_why_and_loses_its_tick(qtbot: Any) -> None:
    one, two, three, four = _PATHS
    page = _credits(
        qtbot,
        refused=(two,),
        status="partial",
        files=[{"path": one, "changes": [1]}],
        file_count=1,
        failed_count=1,
        failed_files=[{"path": three, "reason": "x", "message": "It is in use."}],
        not_written=[{"path": four, "reason": "x", "message": "The share went away."}],
    )
    assert _ticks(page) == [] and not page.apply_button.isEnabled()
    assert [page.why_unticked(path) for path in (two, three, four)] == [
        "The copy could not be written.",
        "It is in use.",
        "The share went away.",
    ]
    item = page.table.item(row_of(page, three), 0)
    assert item is not None and item.toolTip() == "It is in use."
    assert item.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "It is in use."


def test_a_file_a_stopped_write_never_got_to_keeps_its_tick(qtbot: Any) -> None:
    assert STOPPED == STOPPED_REASON
    one, two, three, four = _PATHS
    page = _credits(
        qtbot,
        status="stopped",
        files=[{"path": one, "changes": [1]}],
        file_count=1,
        failed_count=1,
        failed_files=[{"path": two, "reason": "x", "message": "It is in use."}],
        not_written=[{"path": path, "reason": STOPPED_REASON} for path in (three, four)],
    )
    assert _ticks(page) == [three, four]
    assert page.why_unticked(two) == "It is in use." and not page.why_unticked(three)


def test_a_refused_rename_comes_back_with_the_plan_s_reason(qtbot: Any) -> None:
    class Service(other_format._Service):
        def preview_content_mismatch_rename(self, paths: list[Path]) -> dict[str, Any]:
            plan = super().preview_content_mismatch_rename(paths)
            plan["items"][-1] |= {"status": "refused", "message": "Its name is taken now."}
            return plan

        def execute_content_mismatch_rename(self, paths: list[Path], **more: Any) -> dict[str, Any]:
            return super().execute_content_mismatch_rename(paths[:1], **more)

    first, second = other_format._AAC, other_format._WEBM
    page, _specs = other_format._checked(qtbot, Service([first, second]))
    apply(qtbot, page, [first["path"], second["path"]])
    assert [row.key for row in page.rows] == [second["path"]] and _ticks(page) == []
    assert page.why_unticked(second["path"]) == "Its name is taken now."


def test_an_approval_that_was_not_given_back_says_why(qtbot: Any) -> None:
    class Service(approvals._Service):
        def execute_rolled_back_approvals(self, **arguments: Any) -> dict[str, Any]:
            super().execute_rolled_back_approvals(**arguments)
            self.given = set()
            left = approvals._item(1978, "a.mp3", "newer_decision", "Cinder has a newer decision.")
            return {"status": "left_out", "restored": [], "left_out": [left], "undo": None}

    page, _specs = open_page(qtbot, Service(), approvals.RolledBackApprovalsTool())
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    [key] = _ticks(page)
    apply(qtbot, page)
    assert _ticks(page) == [] and page.why_unticked(key) == "Cinder has a newer decision."


def test_plex_rows_say_the_same_at_the_tick_as_in_the_list(qtbot: Any) -> None:
    others = artists.merge("tinharbor", "Tin Harbor", "50", "51")
    more = [
        artists.item("50", "Tin Harbor", "duplicate_items", tracks=7, merge=others),
        artists.item("51", "tin harbor", "duplicate_items", tracks=1, merge=others),
    ]
    service = artists.Service([artists.TWIN_A, artists.TWIN_B, *more])
    page, _specs = artists.checked(qtbot, service)
    artists.show(page, "merge")
    service.items = [
        {**artists.TWIN_A, "track_count": 39},
        {**artists.TWIN_B, "track_count": 3},
        *more,
    ]
    apply(qtbot, page, ["merge:k:ferrylights", "merge:k:tinharbor"])
    [left] = page.rows
    assert left.cells[1] == artists.CHANGED == page.why_unticked(left.key) and not _ticks(page)


@pytest.mark.parametrize("removed", [0, 1], ids=["before the first", "after one"])
def test_a_stopped_single_choice_keeps_its_tick_only_when_nothing_was_removed(
    qtbot: Any, removed: int
) -> None:
    first, second = "track 0000", "track 0001"
    reason = "The list changed before you stopped."

    class SingleChoice(_Again):
        single_choice = True

        def proposal(self, row: Any) -> object:
            return row.key, row.change

        def apply(self, service: _Service, preview: Any, progress: Any) -> ApplyOutcome:
            return ApplyOutcome(
                "Stopped.",
                "op-1" if removed else None,
                removed,
                written=(),
                cancelled=True,
                left_out={first: reason} if removed else {},
                not_reached=() if removed else (first,),
            )

    page = _again(qtbot, _Service(2), SingleChoice())
    apply(qtbot, page, [first])
    assert _ticks(page) == ([] if removed else [first])
    assert page.why_unticked(first) == (reason if removed else "")
    if removed:
        assert not page.apply_button.isEnabled()
        page._fill_table()
        assert not _ticks(page)
        page.set_filter_values({"find": "0000"})
        assert not _ticks(page)
        page.set_filter_values({"find": ""})
        assert not _ticks(page)
        assert page.select_key(first)
        assert _ticks(page) == [first]
        page.table.selectRow(row_of(page, second))
        assert _ticks(page) == [second]
        page.table.selectRow(row_of(page, first))
        assert _ticks(page) == [first]


# The Undo that is true now ------------------------------------------------------------------------


def test_a_merge_of_artist_items_says_that_it_has_no_undo(qtbot: Any) -> None:
    page, _specs = artists.checked(qtbot, artists.Service())
    said = {}
    for chip in page._view.chips["show"].chips:
        artists.show(page, chip.value)
        said[chip.value] = _undo(page)
    assert said["merge"] == "No Undo"
    assert "Can be undone" in said.values()


def test_a_merge_of_albums_never_offers_an_undo() -> None:
    assert "no_undo" in AlbumDuplicatesTool.touches


@pytest.mark.parametrize("tool", [ReleaseIdsTool, CreditsTool, CommentFramesTool])
def test_a_file_tool_offers_undo_with_either_backup_setting(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tool: Any
) -> None:
    assert tool.read_undo is undo_with_backups
    full = [False]
    monkeypatch.setattr(
        "beatneat.application.backup_policy.full_backups_are_on", lambda _sessions: full[0]
    )
    service = written._Service([])
    service.session_factory = object()  # type: ignore[attr-defined]
    page, _specs = open_page(qtbot, service, tool())
    assert tool.read_undo(service) == "undo"
    qtbot.waitUntil(lambda: _undo(page) == "Undo keeps backups")
    full[0] = True
    page.hide()
    page.show()
    assert tool.read_undo(service) == "undo"
    qtbot.waitUntil(lambda: _undo(page) == "Undo keeps backups")
