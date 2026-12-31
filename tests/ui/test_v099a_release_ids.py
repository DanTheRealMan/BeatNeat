"""0.9.9: Release IDs on the redesigned page, the example the other tools follow.

The check reads the whole scope and can be paused; the chips count every file, listed or not; the
detail says in plain words why a file is listed; Apply plans, asks once and writes only the
ticked files; Undo restores them. The write runs against the synthetic library of the
automation tests; nothing touches a real file.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QLineEdit
from tests.ui.tool_pages import apply, folder_holds, idle, open_page, without_all
from tests.unit.automation.test_v0750_release_identity import (
    RELEASE,
    _picard_seed,
    _written_library,
)

from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_DONE, PAGE_REVIEW

__all__ = ["_picard_seed"]  # the autouse fixture that tags every seeded release file like Picard

_OLD = "cc0dbeca-5555-4666-8777-888888888888"
_WRITE = {
    "operation_id": "a" * 32,
    "occurred_at": "2026-03-12T18:00:00+00:00",
    "written_album": "Paper Moons",
}


def _item(name: str, status: str, **more: Any) -> dict[str, Any]:
    return {
        "path": f"M:/Music/Paper Moons/{name}.mp3",
        "album": "Paper Moons",
        "status": status,
        "write": _WRITE,
        "planned": None,
        **more,
    }


_KEPT = _item(
    "03 Lantern Song",
    "set_release",
    evidence={"release_title": "Best Of", "source": "musicbrainz"},
    current={"album_id": [_OLD], "album_type": ["compilation"], "artist_ids": ["b" * 36]},
    conflict_group=_OLD,
    planned={
        "changes": [
            {"field": "album_id", "from": [_OLD], "to": [RELEASE], "action": "set"},
            {"field": "album_type", "from": ["compilation"], "to": [], "action": "remove"},
        ]
    },
)
_STALE = _item(
    "05 Shoreline",
    "remove_stale",
    current={"album_id": [_OLD]},
    planned={"changes": [{"field": "album_id", "from": [_OLD], "to": [], "action": "remove"}]},
)
_UNKNOWN = _item("07 Ferry Lights", "unverified", current={"album_id": [_OLD]})
_CHANGED = _item("08 Harbor", "changed_since_scan")
_MOVED_ON = _item("10 Slow Tide", "changed_since_write")
_BROKEN = _item("09 Night Ferry", "unreadable")
_FINE = _item("01 Cinder", "ok", current={"album_id": [RELEASE]})
_ALL = [_KEPT, _STALE, _UNKNOWN, _CHANGED, _BROKEN, _FINE]


# What a check of them all leaves open: the heading names it.
_LEFT_OPEN = "1 has IDs that nothing explains · 1 could not be read · 1 changed since the last scan"


class _Service:
    """Answers the operations with the given files and records what the page asked for."""

    def __init__(self, items: list[dict[str, Any]], *, right: int = 1, stop_at: int = 0) -> None:
        self.items, self.right, self.stop_at = items, right, stop_at
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]

    def audit_release_ids(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("audit", kwargs))
        if paths := kwargs.get("paths"):
            # The files of the last write, read again: they are right now.
            again = [
                {**item, "status": "ok", "planned": None}
                for item in self.items
                if Path(item["path"]) in paths
            ]
            return {"items": again, "summary": {"by_status": {"ok": len(again)}}}
        offset = int(kwargs["offset"])
        stop = len(self.items)
        scope = str(kwargs["folder"])
        if kwargs["known_scope"] not in (None, scope):
            offset = 0  # a place in another folder's list
        if self.stop_at and not offset:
            stop = self.stop_at
            deadline = time.monotonic() + 20
            while not kwargs["is_cancelled"]() and time.monotonic() < deadline:
                time.sleep(0.005)
        items = self.items[offset:stop]
        by_status: dict[str, int] = {}
        for item in items:
            by_status[item["status"]] = by_status.get(item["status"], 0) + 1
        if "ok" in by_status:
            by_status["ok"] = self.right
        return {
            "items": items,
            "offset": offset,
            "scanned": len(items),
            "written_files_total": len(self.items),
            "summary": {"by_status": by_status},
            "next_offset": stop if stop < len(self.items) else None,
            **({"cancelled": True, "scope_id": scope} if stop < len(self.items) else {}),
        }

    def preview_release_id_repair(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("preview", kwargs))
        planned = {Path(item["path"]): (item["planned"] or {}) for item in self.items}
        return {
            "confirmation_id": "c" * 64,
            "files": [
                {"path": str(path), "changes": planned[path].get("changes", [])}
                for path in kwargs["paths"]
            ],
            "refused": [],
        }

    def execute_release_id_repair(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("execute", kwargs))
        return {
            "status": "completed",
            "file_count": len(kwargs["paths"]),
            "files": [{"path": str(path), "changes": [1]} for path in kwargs["paths"]],
            "plex_album_groups": {"mergeable_group_ids": ["one", "two", "three"]},
            "undo": {"available": True, "operation_id": "u" * 32},
        }


def _checked(qtbot: Any, service: Any, **more: Any) -> tuple[ToolRunPage, list[Any]]:
    page, specs = open_page(qtbot, service, ReleaseIdsTool(), **more)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page, specs


def _chips(page: ToolRunPage) -> dict[str, int | None]:
    chips = page._view.chips["show"]
    return without_all({chip.value: chips.count(chip.value) for chip in chips.chips})


def _shown(page: ToolRunPage) -> list[str]:
    return [page.table.item(row, 1).text() for row in range(page.table.rowCount())]


def test_a_check_reads_the_whole_scope_and_sorts_the_files_into_chips(qtbot: Any) -> None:
    service = _Service(_ALL, right=200)
    page, _specs = open_page(qtbot, service, ReleaseIdsTool())
    assert on_new_page(page.adapter)
    assert page.empty_state.state.message().startswith("Check reads the files BeatNeat wrote")
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)

    asked = service.called("audit")[0]
    assert asked["whole"] is True and asked["offset"] == 0 and asked["folder"] is None
    summary = page._view.shell.summary
    assert summary.headline_label.text() == f"2 files can be repaired · {_LEFT_OPEN}"
    assert "Read 5 of the 6 files BeatNeat wrote. Nothing was written." in summary.note_label.text()
    assert _chips(page) == {
        "repair": 2,
        "nothing": 1,
        "changed": 1,
        "unreadable": 1,
        "right": 200,
    }
    assert _shown(page) == ["03 Lantern Song.mp3", "05 Shoreline.mp3"]
    assert page.current_step() == PAGE_REVIEW

    # A chip that counts more files than the check lists says so.
    page._view.chips["show"].buttons["right"].click()
    assert _shown(page) == ["01 Cinder.mp3"]
    assert "Lists 1 of 200 results" in page._result_cap_note.text()
    assert page._result_cap_note.isVisibleTo(page)
    page._view.chips["show"].buttons["repair"].click()
    assert not page._result_cap_note.isVisibleTo(page)


def test_a_file_of_another_album_since_is_open_only_until_a_scan_read_it(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service([_MOVED_ON, _FINE]))
    summary = page._view.shell.summary
    assert summary.headline_label.text() == "Every album ID is right"
    assert _chips(page)["changed"] == 1
    page._view.chips["show"].buttons["changed"].click()
    assert _shown(page) == ["10 Slow Tide.mp3"]
    assert not page.adapter.adjust_rows((page.adapter._row(_MOVED_ON),), None)[0].unread

    page, _specs = _checked(qtbot, _Service([_CHANGED, _FINE]))
    said = page._view.shell.summary.headline_label.text()
    assert said == "Nothing to change in the 1 file checked. 1 changed since the last scan."
    row = page.adapter._row(_CHANGED)
    assert row.unread and not row.selectable
    assert "Scan its folder, then check again." in page.adapter.why(row).text


def test_the_change_column_and_the_detail_say_it_in_plain_words(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ALL))
    assert page.table.item(0, 3).text() == "Album IDs → Paper Moons"
    assert page.table.item(1, 3).text() == "Removes old album IDs"

    adapter = page.adapter
    whys = {Path(row.key).stem: adapter.why(row) for row in page.rows}
    kept = whys["03 Lantern Song"]
    assert kept.text.startswith("BeatNeat wrote this file for Paper Moons on ")
    assert "kept the album IDs of Best Of" in kept.text
    assert "Files of other albums carry the same album ID" in kept.text
    changes = {name: (change.now, change.after) for name, change in kept.changes}
    assert changes == {
        "Album IDs": ("Best Of", "Paper Moons"),
        "Album type": ("compilation", None),
    }
    assert "Duplicate albums" in kept.note
    # The IDs themselves stay folded, with the write that chose the album.
    technical = dict(kept.technical)
    assert _OLD in technical["MusicBrainz release"] and RELEASE in technical["MusicBrainz release"]
    assert technical["Written by"] == "a" * 32

    stale = whys["05 Shoreline"]
    assert dict(stale.changes)["Album IDs"].after is None
    assert "another album" in stale.text
    assert "turn on" in whys["07 Ferry Lights"].text
    assert "after the last scan" in whys["08 Harbor"].text
    moved_on = adapter.why(adapter._row(_MOVED_ON)).text
    assert "changed after BeatNeat wrote it" in moved_on
    assert "could not read" in whys["09 Night Ferry"].text
    assert whys["01 Cinder"].text == "The album IDs fit what BeatNeat wrote."
    for why in whys.values():
        assert "set_release" not in why.text and "status" not in why.text


def test_ids_nothing_explains_are_offered_only_when_asked_for(qtbot: Any) -> None:
    service = _Service(_ALL)
    page, _specs = _checked(qtbot, service)
    unknown = _UNKNOWN["path"]
    row = next(row for row in page.rows if row.key == unknown)
    assert not row.selectable and row.left_out == "Nothing explains them"

    page.findChild(QCheckBox, "toolRunOption_include_unverified").setChecked(True)
    row = next(row for row in page.rows if row.key == unknown)
    assert row.selectable and row.needs_choice and not row.left_out
    assert unknown not in {row.key for row in page.checked_rows()}

    page._view.chips["show"].buttons["nothing"].click()
    apply(qtbot, page, [unknown])
    assert service.called("preview")[0]["include_unverified"] is True
    assert service.called("execute")[0]["include_unverified"] is True
    assert service.called("execute")[0]["paths"] == [Path(unknown)]


def test_an_absent_folder_cannot_get_a_clean_result(tmp_path: Path) -> None:
    from beatneat.ui.earlier_writes_tools import CommentFramesTool, CreditsTool

    for tool in (ReleaseIdsTool(), CreditsTool(), CommentFramesTool()):
        service = _Service([])
        outcome = tool.audit(
            service, lambda *_: None, lambda: False, query={"folder": str(tmp_path / "missing")}
        )
        (row,) = outcome.rows
        assert row.answer == "absent" and not row.selectable
        assert not row.payload and "can't open this folder" in outcome.read_note
        assert not service.calls


def test_empty_folder_reports_zero_files_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder_holds(monkeypatch)
    outcome = ReleaseIdsTool().audit(
        _Service([]), lambda *_: None, lambda: False, query={"folder": str(tmp_path)}
    )
    assert "0" in outcome.read_note and "folder" in outcome.read_note


def test_a_folder_narrows_the_check(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder_holds(monkeypatch, more=True)
    service = _Service(_ALL)
    page, _specs = open_page(qtbot, service, ReleaseIdsTool())
    page.set_filter_values({"folder": str(tmp_path)})
    field = page.findChild(QLineEdit, "toolRunFilter_folder")
    field.returnPressed.emit()  # Enter checks
    idle(qtbot, page, lambda: len(page.rows) == len(_ALL))
    assert service.called("audit")[0]["folder"] == tmp_path
    assert "in this folder" in page._view.shell.summary.note_label.text()
    assert page._view.shell.steps.facts[0].text() == str(tmp_path)


def test_a_stopped_check_goes_on_at_the_next_file_and_adds_its_counts(qtbot: Any) -> None:
    service = _Service(_ALL, stop_at=2)
    page, _specs = open_page(qtbot, service, ReleaseIdsTool())
    page.audit_button.click()
    qtbot.waitUntil(lambda: bool(service.calls))
    page.pause_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 2)
    assert _chips(page)["repair"] == 2 and _chips(page)["right"] == 0
    assert page._view.shell.steps.facts[1].text() == "Paused"

    page._view.shell.run_line.continue_button.click()
    idle(qtbot, page, lambda: len(page.rows) == len(_ALL))
    assert service.called("audit")[1]["offset"] == 2
    assert _chips(page) == {"repair": 2, "nothing": 1, "changed": 1, "unreadable": 1, "right": 1}
    heading = page._view.shell.summary.headline_label
    assert heading.text() == f"2 files can be repaired · {_LEFT_OPEN}"


def test_apply_repairs_the_ticked_files_and_leads_to_duplicate_albums(qtbot: Any) -> None:
    service = _Service(_ALL)
    page, specs = _checked(qtbot, service)
    assert page.apply_button.text() == "Repair 2 files…"
    page.set_checked([_KEPT["path"]])
    assert page.apply_button.text() == "Repair 1 file…"
    opened: list[str] = []
    page.open_requested.connect(opened.append)
    apply(qtbot, page)

    assert len(specs) == 1 and specs[0].title == "Repair 1 file"
    assert specs[0].summary.startswith("In 1 file, only the album IDs and their details change")
    (song,) = specs[0].rows
    assert (song.before, song.after) == ("Best Of", "Paper Moons")
    assert _OLD in specs[0].extra_details and RELEASE in specs[0].extra_details
    assert "Album type" in specs[0].extra_details
    assert not specs[0].show_details
    assert service.called("execute")[0]["paths"] == [Path(_KEPT["path"])]
    assert service.called("execute")[0]["confirmation_id"] == "c" * 64
    outcome = page._view.shell.outcome
    assert outcome.message_label.text() == (
        "Repaired 1 file. Plex: 3 duplicate albums can now be merged."
    )
    assert page.current_step() == PAGE_DONE
    # Only the written file is read again; it moves from one chip to the other.
    whole, again = service.called("audit")
    assert whole["folder"] is None and "paths" not in whole
    assert again["paths"] == [Path(_KEPT["path"])] and "folder" not in again
    assert _chips(page) == {"repair": 1, "nothing": 1, "changed": 1, "unreadable": 1, "right": 2}
    heading = page._view.shell.summary.headline_label
    assert heading.text() == f"1 file can be repaired · {_LEFT_OPEN}"
    assert page.log.toPlainText().count("did not finish") == 0
    outcome.buttons[0].click()
    assert opened == ["album_duplicates"]


def test_a_declined_confirmation_writes_nothing_and_keeps_the_ticks(qtbot: Any) -> None:
    service = _Service(_ALL)
    page, specs = _checked(qtbot, service, confirm=lambda _spec: False)
    page.set_checked([_KEPT["path"]])
    apply(qtbot, page)
    assert len(specs) == 1 and not service.called("execute")
    assert [row.key for row in page.checked_rows()] == [_KEPT["path"]]


def test_a_repair_and_its_undo_on_a_written_library(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "page")
    original = files["set"].read_bytes()
    asked: list[Any] = []
    read = service.audit_release_ids

    def audit_release_ids(**kwargs: Any) -> Any:
        asked.append(kwargs.get("paths"))
        return read(**kwargs)

    monkeypatch.setattr(service, "audit_release_ids", audit_release_ids)
    try:
        page, specs = _checked(qtbot, service)
        assert _chips(page)["repair"] == 2 and _chips(page)["nothing"] == 1
        assert _chips(page)["right"] == 1
        chosen = next(row for row in page.rows if Path(row.key) == files["set"])
        assert page.select_key(chosen.key)
        assert RELEASE in dict(page.adapter.why(chosen).technical)["MusicBrainz release"]

        apply(qtbot, page)
        assert specs[0].title == "Repair 2 files"
        assert page._view.shell.outcome.message_label.text().startswith("Repaired 2 files.")
        identifiers = read_musicbrainz_identifiers(files["set"])
        assert identifiers is not None and identifiers.album_id == (RELEASE,)
        after = _chips(page)
        assert after["repair"] == 0 and after["nothing"] == 1 and after["right"] == 3
        assert len(asked) == 2 and asked[0] is None and len(asked[1]) == 2
        # They are listed as right now: nothing says that they lost their tick.
        assert not any(page.why_unticked(row.key) for row in page.rows)
        assert "without its tick" not in page.note_label.text()

        page.undo_button.click()
        idle(qtbot, page, lambda: files["set"].read_bytes() == original)
        assert "Undo restored 2 files" in page._view.shell.outcome.message_label.text()
        assert _chips(page)["repair"] == 2 and _chips(page)["right"] == 1
        assert asked[2] == asked[1] and len(page.checked_rows()) == 2
        # The rows are exactly those of a new check.
        known = {row.key: (row.cells, row.selectable, row.left_out) for row in page.rows}
        page.audit_button.click()
        idle(qtbot, page, lambda: len(asked) == 4)
        assert {row.key: (row.cells, row.selectable, row.left_out) for row in page.rows} == known
    finally:
        service.close()


def _stop_after(count: int) -> Callable[[], bool]:
    asked = iter(range(10_000))
    return lambda: next(asked) >= count


def test_stop_while_counting_history_leaves_the_connection_usable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import text

    from beatneat.application.write_history_progress import watching_history

    service, _, _files = _written_library(tmp_path, monkeypatch, "history")
    try:
        checks: list[int] = []

        def report(n: int) -> None:
            checks.append(n)
            if n == 0:
                raise InterruptedError

        from beatneat.application.release_id_audit import load_write_index

        with pytest.raises(InterruptedError), watching_history(report):
            load_write_index(service.session_factory, processes=1)
        assert checks == [0]
        with service.session_factory() as session:
            assert session.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        service.close()


def test_earlier_writes_can_stop_before_comparing_any_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.earlier_writes_tools import CommentFramesTool, CreditsTool

    service, _, _files = _written_library(tmp_path, monkeypatch, "stopping")
    reports: list[str] = []

    def progress(done: int, total: int, step: str) -> None:
        reports.append(step)

    try:
        for tool in (ReleaseIdsTool(), CreditsTool(), CommentFramesTool()):
            reports.clear()
            outcome = tool.audit(service, progress, lambda: bool(reports))
            assert reports and "earlier" in reports[0].lower()
            assert outcome.cancelled and not outcome.rows
    finally:
        service.close()


def test_the_whole_check_loads_the_journal_once_and_pauses_between_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import release_id_operations

    service, _seeded, files = _written_library(tmp_path, monkeypatch, "whole")
    loads: list[int] = []
    load = release_id_operations.load_write_index
    monkeypatch.setattr(
        release_id_operations,
        "load_write_index",
        lambda *args, **kwargs: loads.append(1) or load(*args, **kwargs),
    )
    monkeypatch.setattr(release_id_operations, "CHECK_CHUNK", 1)
    everything = ["ok", "set_release", "remove_stale", "unverified"]
    try:
        whole = service.audit_release_ids(
            statuses=everything, limit=1, whole=True, is_cancelled=lambda: False
        )
        assert loads == [1] and whole["scanned"] == len(files) and whole["next_offset"] is None
        assert {Path(item["path"]) for item in whole["items"]} == set(files.values())
        assert whole["summary_scope"] == "scope" and "cancelled" not in whole

        # A page keeps its limit, also for the interfaces that name no scope.
        page = service.audit_release_ids(statuses=everything, limit=1)
        assert page["scanned"] == 1 and page["next_offset"] == 1

        # Stopped between two files: what was read, and where to go on.
        part = service.audit_release_ids(
            statuses=everything, whole=True, is_cancelled=_stop_after(2)
        )
        assert part["cancelled"] is True and 0 < part["scanned"] < len(files)
        assert part["next_offset"] == part["scanned"]
        rest = service.audit_release_ids(
            statuses=everything, whole=True, offset=part["next_offset"], is_cancelled=lambda: False
        )
        assert part["scanned"] + rest["scanned"] == len(files)
        read = [item["path"] for item in (*part["items"], *rest["items"])]
        assert len(set(read)) == len(read) == len(files)
    finally:
        service.close()
