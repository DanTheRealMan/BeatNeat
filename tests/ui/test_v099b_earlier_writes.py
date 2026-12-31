"""0.9.9: Credits and Copied comments (Comment frames until 0.9.8) on the redesigned page.

The check reads the whole scope and can be paused; the chips count every file, listed or not; a
row says what comes back, the pane why; Apply plans, asks once and writes only the ticked files;
Undo restores them. The writes run against the synthetic libraries of the automation tests;
nothing touches a real file.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit
from tests.ui.tool_pages import (
    apply,
    folder_holds,
    headers,
    idle,
    log,
    open_page,
    preview,
    without_all,
)
from tests.unit.automation import test_v0753_credits_repair as credits_library
from tests.unit.automation import test_v0757_comment_frames as comments_library

from beatneat.application.credits_audit import NOT_REPAIRED_REASONS
from beatneat.ui.credit_details import in_folder, refusal_text
from beatneat.ui.tool_catalog import TOOLS_BY_KEY, CommentFramesTool, CreditsTool
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_DONE, PAGE_REVIEW

UNDO_ID = "b" * 32
_WRITTEN = "2026-03-12T18:00:00+00:00"


def _evidence(kind: str = "retained_backup", **more: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "path": "E:/Backups/one.flac",
        "operation_id": "a" * 32,
        "occurred_at": _WRITTEN,
        **more,
    }


def _credit(name: str, status: str, **more: Any) -> dict[str, Any]:
    return {
        "path": f"M:/Music/Ferry Lights/{name}",
        "status": status,
        "repairable": status == "lost",
        "planned": None,
        "evidence": None,
        "comparison": None,
        "not_repaired": [],
        "probable_collapse": False,
        **more,
    }


_FERRY = _credit(
    "07 Ferry Lights.flac",
    "lost",
    evidence=_evidence(),
    planned={
        "changes": [
            {"field": "composer", "before": [], "after": ["Ivo Lenn"]},
            {"field": "publisher", "before": [], "after": ["Harbor Records"]},
        ]
    },
    not_repaired=["joined_frame_not_writable"],
)
_ORCHARD = _credit(
    "01 Glass Orchard.mp3",
    "lost",
    evidence=_evidence("journal_before_state", path=None),
    comparison={"producer_changed_by_an_approved_write": False},
    planned={
        "changes": [
            {
                "field": "involved_people",
                "before": [["producer", "Ana Reed; Tom Vale"]],
                "after": [
                    ["engineer", "Kit Moss"],
                    ["producer", "Ana Reed"],
                    ["producer", "Tom Vale"],
                ],
                "frame": "TIPL",
            },
            {"field": "TSRC", "before": ["X1/X2"], "after": ["X1", "X2"]},
        ]
    },
)
_JOINED = _credit(
    "11 Low Tide Radio.mp3", "ok", evidence=_evidence(), not_repaired=["genre_values_joined"]
)
_UNKNOWN = _credit("12 Harbor.mp3", "unverifiable", probable_collapse=True)
_CHANGED = _credit("13 Brass.mp3", "changed_since_write")
_BROKEN = _credit("14 Night Ferry.mp3", "unreadable")
_RIGHT = _credit("02 Cinder.mp3", "ok", evidence=_evidence())
_CREDITS = [_FERRY, _ORCHARD, _JOINED, _UNKNOWN, _CHANGED, _BROKEN, _RIGHT]


def _comment(name: str, status: str, value: str = "Ripped by EAC", **more: Any) -> dict[str, Any]:
    copied = status == "copied"
    return {
        "path": f"M:/Music/Glass Orchard/{name}",
        "status": status,
        "reason": None,
        "frame": {"key": "COMM:ID3v1 Comment:eng", "value": value},
        "trailer": {"present": True, "comment": value},
        "evidence": _evidence("journal_before_state", path=None) if copied else None,
        "planned": {"value": value, "restore_trailer_comment": None} if copied else None,
        "not_repaired": [],
        "repairable": copied,
        **more,
    }


_COPIED = _comment("01 Cinder.mp3", "copied")
_EMPTIED = _comment(
    "02 Orchard Gate.mp3",
    "copied",
    planned={"value": "Ripped by EAC", "restore_trailer_comment": "Ripped by EAC"},
)
_ONLY = _comment(
    "03 Tide.mp3",
    "copied",
    planned=None,
    repairable=False,
    not_repaired=["trailer_comment_emptied"],
)
_OWN = _comment("06 Brass.mp3", "already_present", "Live, 1998")
_OTHER = _comment("07 Gate.mp3", "unproven", "Side one", reason="different_comment")
_NO_PROOF = _comment("08 Lamp.mp3", "unproven", reason="no_evidence")
_UNCLEAR = _comment("09 Pier.mp3", "unproven", reason="ambiguous_evidence")
_LATER = _comment("10 Quay.mp3", "changed_since_write")
_COMMENTS = [_COPIED, _EMPTIED, _ONLY, _OWN, _OTHER, _NO_PROOF, _UNCLEAR, _LATER]


class _Service:
    """Answers both tools' operations with the given files and records what the page asked."""

    def __init__(
        self,
        items: list[dict[str, Any]],
        *,
        right: int = 0,
        stop_at: int = 0,
        undoable: bool = True,
        refused: tuple[str, ...] = (),
        written: dict[str, Any] | None = None,
    ) -> None:
        self.items, self.right, self.stop_at = items, right, stop_at
        self.undoable, self.refused, self.written = undoable, refused, written
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.threads: set[int] = set()
        self.repaired: set[Path] = set()

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]

    def _saw(self, name: str, kwargs: dict[str, Any]) -> None:
        self.threads.add(threading.get_ident())
        self.calls.append((name, kwargs))

    def _audit(self, **kwargs: Any) -> dict[str, Any]:
        self._saw("audit", kwargs)
        if "paths" in kwargs:
            return self._again(set(kwargs["paths"]))
        offset, stop = int(kwargs["offset"]), len(self.items)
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
        by_reason: dict[str, int] = {}
        kept: dict[str, int] = {}
        for item in items:
            for code in item["not_repaired"]:
                kept[code] = kept.get(code, 0) + 1
            by_status[item["status"]] = by_status.get(item["status"], 0) + 1
            if reason := item.get("reason"):
                by_reason[reason] = by_reason.get(reason, 0) + 1
        if self.right:
            by_status["ok"] = by_status.get("ok", 0) + self.right
        return {
            "items": items,
            "offset": offset,
            "scanned": len(items),
            "written_files_total": len(self.items),
            "summary": {
                "by_status": by_status,
                "by_reason": by_reason,
                "not_repaired": kept,
                "repairable": sum(item["repairable"] for item in items),
                "beyond_repair": sum(
                    item["status"] == "ok" and bool(item["not_repaired"]) for item in items
                ),
            },
            "next_offset": stop if stop < len(self.items) else None,
            "undo": {"available": self.undoable},
            **({"cancelled": True, "scope_id": scope} if stop < len(self.items) else {}),
        }

    def _again(self, paths: set[Path]) -> dict[str, Any]:
        """The named files after a write: right now, and without a copied comment no row."""

        found = [item for item in self.items if Path(item["path"]) in paths]
        items = [
            {**item, "status": "ok", "repairable": False, "not_repaired": []}
            if Path(item["path"]) in self.repaired
            else item
            for item in found
            if "trailer" not in item or Path(item["path"]) not in self.repaired
        ]
        return {"items": items, "undo": {"available": self.undoable}}

    def _preview(self, **kwargs: Any) -> dict[str, Any]:
        self._saw("preview", kwargs)
        by_path = {Path(item["path"]): item for item in self.items}
        paths = [path for path in kwargs["paths"] if str(path) not in self.refused]
        return {
            "confirmation_id": "c" * 64,
            "files": [
                {"path": str(path), "target_path": str(path), "changes": _planned(by_path[path])}
                for path in paths
            ],
            "refused": [
                {
                    "path": path,
                    "reason": "not_writable_staging",
                    "message": "The copy could not be written.",
                }
                for path in self.refused
            ],
            "trailer_comments_restored": sum(
                bool((by_path[path]["planned"] or {}).get("restore_trailer_comment"))
                for path in paths
            ),
            "undo": {"available": self.undoable},
        }

    def _execute(self, **kwargs: Any) -> dict[str, Any]:
        self._saw("execute", kwargs)
        paths = [str(path) for path in kwargs["paths"] if str(path) not in self.refused]
        if self.written is None:
            self.repaired = {Path(path) for path in paths}
        return {
            "status": "completed",
            "files": [{"path": path, "changes": [1]} for path in paths],
            "file_count": len(paths),
            "failed_count": 0,
            "undo": {
                "available": self.undoable,
                "operation_id": UNDO_ID,
                "note": "Database history only keeps no backups.",
            },
            **(self.written or {}),
        }

    def _undo(self, operation_id: str) -> dict[str, Any]:
        self._saw("undo", {"operation_id": operation_id})
        self.repaired = set()
        return {"restored_count": 1, "restored": []}

    audit_credits = audit_comment_frames = _audit
    preview_credits_repair = preview_comment_frames_repair = _preview
    execute_credits_repair = execute_comment_frames_repair = _execute
    undo_credits_repair = undo_comment_frames_repair = _undo


def _planned(item: dict[str, Any]) -> list[dict[str, Any]]:
    planned = item["planned"]
    if "changes" in planned:
        return list(planned["changes"])
    changes = [{"field": "COMM:ID3v1 Comment:eng", "before": [planned["value"]], "after": []}]
    if back := planned["restore_trailer_comment"]:
        changes.append({"field": "ID3v1:comment", "before": [], "after": [back]})
    return changes


def _checked(qtbot: Any, service: Any, tool: Any, **more: Any) -> tuple[ToolRunPage, list[Any]]:
    page, specs = open_page(qtbot, service, tool, **more)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page, specs


def _chips(page: ToolRunPage) -> dict[str, int | None]:
    chips = page._view.chips["show"]
    return without_all({chip.value: chips.count(chip.value) for chip in chips.chips})


def _shown(page: ToolRunPage) -> list[tuple[str, str]]:
    return [
        (page.table.item(row, 1).text(), page.table.item(row, 2).text())
        for row in range(page.table.rowCount())
    ]


def _whys(page: ToolRunPage) -> dict[str, Any]:
    return {Path(row.key).stem: page.adapter.why(row) for row in page.rows}


# Credits -----------------------------------------------------------------------------------------


def test_a_credits_check_reads_the_whole_scope_and_says_what_comes_back(qtbot: Any) -> None:
    service = _Service(_CREDITS, right=2_000)
    page, _specs = open_page(qtbot, service, CreditsTool())
    assert on_new_page(page.adapter)
    assert page.empty_state.state.message().startswith("Check reads the files BeatNeat wrote")
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)

    [asked] = service.called("audit")
    assert asked["whole"] is True and asked["offset"] == 0 and asked["folder"] is None
    assert threading.get_ident() not in service.threads
    summary = page._view.shell.summary
    assert summary.headline_label.text() == (
        "2 files lost credits that can be brought back · 1 can't be put right here · "
        "1 could not be read · 1 has nothing left to compare with"
    )
    assert "Read 6 of the 7 files BeatNeat wrote. Nothing was written." in summary.note_label.text()
    assert _chips(page) == {
        "lost": 2,
        "beyond": 1,
        "unknown": 1,
        "changed": 1,
        "unreadable": 1,
        "right": 2_001,
    }
    assert headers(page)[1:] == ["File", "Brings back"]
    assert _shown(page) == [
        ("07 Ferry Lights.flac", "Composer, label"),
        ("01 Glass Orchard.mp3", "2 producers, engineer, ISRC"),
    ]
    assert page.current_step() == PAGE_REVIEW
    assert [row.selectable for row in page.rows] == [True, True, *[False] * 5]

    page._view.chips["show"].buttons["beyond"].click()
    assert _shown(page) == [("11 Low Tide Radio.mp3", "Can't: see why")]


def test_the_credits_pane_shows_now_and_after_and_says_why_in_sentences(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_CREDITS), CreditsTool())
    whys = _whys(page)

    ferry = whys["07 Ferry Lights"]
    assert [(name, change.now, change.after) for name, change in ferry.changes] == [
        ("Composer", "", "Ivo Lenn"),
        ("Label", "", "Harbor Records"),
    ]
    assert "From the backup kept before the write of " in ferry.text
    assert "Left as it is: values an older write joined with “/”." in ferry.text
    assert dict(ferry.technical) == {
        "Compared with": "E:/Backups/one.flac",
        "Written by": "a" * 32,
    }

    orchard = whys["01 Glass Orchard"]
    assert [(name, change.now, change.after) for name, change in orchard.changes] == [
        ("Engineer", "", "Kit Moss"),
        ("Producer", "Ana Reed; Tom Vale", "Ana Reed · Tom Vale"),
        ("ISRC", "X1/X2", "X1 · X2"),
    ]
    assert "From what BeatNeat noted of the file before the write of " in orchard.text

    assert "Restore joined genres" in whys["11 Low Tide Radio"].text
    assert "can't tell whether a credit is missing" in whys["12 Harbor"].text
    assert "several names in one value" in whys["12 Harbor"].text
    assert "changed after BeatNeat wrote it" in whys["13 Brass"].text
    assert "could not read" in whys["14 Night Ferry"].text
    assert whys["02 Cinder"].text.endswith("are all in the file.")
    for why in whys.values():
        assert "_" not in why.text and "frame" not in why.text.casefold()


def test_credits_apply_plans_exactly_the_ticked_files_and_asks_once(qtbot: Any) -> None:
    service = _Service(_CREDITS)
    page, specs = _checked(qtbot, service, CreditsTool())
    assert page.apply_button.text() == "Repair 2 files…"
    page.set_checked([_ORCHARD["path"]])
    assert page.apply_button.text() == "Repair 1 file…"
    apply(qtbot, page)

    [spec] = specs
    assert spec.title == "Repair 1 file"
    assert spec.summary.startswith("In 1 file, only the lost credits listed below")
    assert [(row.field, row.before, row.after) for row in spec.rows] == [
        ("Engineer", None, "Kit Moss"),
        ("Producer", "Ana Reed; Tom Vale", "Ana Reed · Tom Vale"),
        ("ISRC", "X1/X2", "X1 · X2"),
    ]
    assert service.called("preview")[0]["paths"] == [Path(_ORCHARD["path"])]
    [written] = service.called("execute")
    assert written["paths"] == [Path(_ORCHARD["path"])]
    assert written["confirmation_id"] == "c" * 64
    outcome = page._view.shell.outcome
    assert outcome.message_label.text() == "Brought back the credits of 1 file."
    assert page.current_step() == PAGE_DONE
    # Only that file is read again; it moves to the files that are right.
    whole, again = service.called("audit")
    assert "paths" not in whole and again["paths"] == [Path(_ORCHARD["path"])]
    assert "folder" not in again and "offset" not in again
    assert (_chips(page)["lost"], _chips(page)["right"]) == (1, 2)
    assert [row.key for row in page.checked_rows()] == []

    page.undo_button.click()
    idle(qtbot, page, lambda: bool(service.called("undo")))
    assert service.called("undo") == [{"operation_id": UNDO_ID}]
    assert [call.get("paths") for call in service.called("audit")] == [None, *2 * [again["paths"]]]
    assert (_chips(page)["lost"], _chips(page)["right"]) == (2, 1)


def test_a_refused_file_is_named_and_a_declined_question_keeps_the_ticks(qtbot: Any) -> None:
    refused = str(Path(_FERRY["path"]))
    service = _Service(_CREDITS, refused=(refused,))
    page, specs = _checked(qtbot, service, CreditsTool(), confirm=lambda _spec: False)
    apply(qtbot, page)
    [spec] = specs
    assert spec.title == "Repair 1 file"
    assert spec.problems == ("07 Ferry Lights.flac left out: The copy could not be written.",)
    assert not service.called("execute")
    assert {row.key for row in page.checked_rows()} == {_FERRY["path"], _ORCHARD["path"]}


def test_without_backups_the_result_offers_no_undo(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_CREDITS, undoable=False), CreditsTool())
    apply(qtbot, page, [_FERRY["path"]])
    assert not page.undo_button.isVisibleTo(page) or not page.undo_button.isEnabled()
    assert "Undo is not available. Database history only keeps no backups." in log(page)


def test_a_folder_narrows_the_check_and_a_stopped_one_goes_on(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder_holds(monkeypatch, more=True)
    service = _Service(_CREDITS, stop_at=3)
    page, _specs = open_page(qtbot, service, CreditsTool())
    page.set_filter_values({"folder": str(tmp_path)})
    field = page.findChild(QLineEdit, "toolRunFilter_folder")
    qtbot.keyClick(field, Qt.Key.Key_Return)  # Enter checks
    qtbot.waitUntil(lambda: bool(service.calls))
    page.pause_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 3)
    assert service.called("audit")[0]["folder"] == tmp_path
    assert page._view.shell.steps.facts[0].text() == str(tmp_path)
    assert _chips(page)["lost"] == 2 and _chips(page)["right"] == 0

    page._view.shell.run_line.continue_button.click()
    idle(qtbot, page, lambda: len(page.rows) == len(_CREDITS))
    assert service.called("audit")[1]["offset"] == 3
    assert _chips(page) == {
        "lost": 2,
        "beyond": 1,
        "unknown": 1,
        "changed": 1,
        "unreadable": 1,
        "right": 1,
    }
    assert "in this folder" in page._view.shell.summary.note_label.text()


def test_credits_come_back_and_undo_on_a_written_library(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _credited_seed: None
) -> None:
    service, seeded, _original = credits_library._written(
        tmp_path, monkeypatch, journal=True, copy=False
    )
    try:
        target = credits_library._current_target(service, seeded)
        written = target.read_bytes()
        page, specs = _checked(qtbot, service, CreditsTool())
        assert _chips(page)["lost"] == 1
        [row] = page.rows
        assert Path(row.key) == target
        assert row.cells[1] == "2 producers, engineer, mix, label, ISRC, ARTISTS"
        apply(qtbot, page)
        assert specs[0].title == "Repair 1 file"
        assert credits_library._people(target) == credits_library.ROLES
        assert ID3(target, translate=False)["TPUB"].text == ["Warner Bros.", "Triple X"]
        assert (_chips(page)["lost"], _chips(page)["right"]) == (0, 1)

        page.undo_button.click()
        idle(qtbot, page, lambda: target.read_bytes() == written)
        assert "Undo restored 1 file" in page._view.shell.outcome.message_label.text()
        assert (_chips(page)["lost"], _chips(page)["right"]) == (1, 0)
    finally:
        service.close()


# Copied comments ---------------------------------------------------------------------------------


def test_copied_comments_sorts_what_goes_and_what_stays(qtbot: Any) -> None:
    entry = TOOLS_BY_KEY["comment_frames"]
    assert entry.name == CommentFramesTool.name == "Copied comments"
    assert "Comment frames" in entry.search_aliases  # the old name still finds it

    service = _Service(_COMMENTS)
    page, _specs = _checked(qtbot, service, CommentFramesTool())
    assert service.called("audit")[0]["whole"] is True
    # The copy that stays while its setting is off, and what the check can't tell, are named.
    # The one somebody changed since is not: a scan has seen it, and it is left alone.
    left_open = "1 stopped by a setting · 2 have nothing left to compare with"
    heading = page._view.shell.summary.headline_label
    assert heading.text() == f"2 files have a copied comment · {left_open}"
    assert _chips(page) == {"copied": 2, "unproven": 2, "kept": 3, "changed": 1, "unreadable": 0}
    assert headers(page)[1:] == ["File", "Extra comment"]
    assert _shown(page) == [
        ("01 Cinder.mp3", "“Ripped by EAC”"),
        ("02 Orchard Gate.mp3", "“Ripped by EAC”"),
    ]
    page._view.chips["show"].buttons["kept"].click()
    assert [name for name, _value in _shown(page)] == ["03 Tide.mp3", "06 Brass.mp3", "07 Gate.mp3"]
    assert not page.apply_button.isEnabled() or page.apply_button.text() == "Repair 2 files…"


def test_the_comment_pane_says_what_goes_and_why_the_others_stay(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_COMMENTS), CommentFramesTool())
    whys = _whys(page)
    copied = whys["01 Cinder"]
    [(name, change)] = copied.changes
    assert (name, change.now, change.after) == (
        "Comment",
        "“Ripped by EAC” (twice)",
        "“Ripped by EAC”",
    )
    assert "The old one stays; the copy goes." in copied.text

    emptied = whys["02 Orchard Gate"]
    assert [(name, change.now, change.after) for name, change in emptied.changes] == [
        ("Extra comment", "“Ripped by EAC”", None),
        ("Old-style comment (ID3v1)", "", "“Ripped by EAC”"),
    ]
    assert "puts it back" in emptied.text
    assert "the only one left" in whys["03 Tide"].text
    assert "Restore the comment with a copied frame" in whys["03 Tide"].text
    assert "was in the file before BeatNeat wrote it" in whys["06 Brass"].text
    assert "not the same" in whys["07 Gate"].text
    assert "kept nothing of this file" in whys["08 Lamp"].text
    assert "can't tell a copy from a comment of your own" in whys["09 Pier"].text
    assert "changed after BeatNeat wrote it" in whys["10 Quay"].text


def test_copied_comments_go_from_the_ticked_files_only(qtbot: Any) -> None:
    service = _Service(_COMMENTS)
    page, specs = _checked(qtbot, service, CommentFramesTool())
    apply(qtbot, page)
    [spec] = specs
    assert spec.title == "Repair 2 files"
    assert spec.summary.startswith("In 2 files, only the copied comment goes.")
    assert "1 file first gets its old-style comment back" in spec.summary
    assert [(row.field, row.before, row.after) for row in spec.rows] == [
        ("Extra comment", "Ripped by EAC", None),
        ("Extra comment", "Ripped by EAC", None),
        ("Old-style comment (ID3v1)", None, "Ripped by EAC"),
    ]
    assert service.called("execute")[0]["paths"] == [
        Path(_COPIED["path"]),
        Path(_EMPTIED["path"]),
    ]
    message = page._view.shell.outcome.message_label.text()
    assert message == "Removed the copied comment from 2 files."
    # A file without the comment is no result any more: its row goes and the count drops.
    written = [Path(_COPIED["path"]), Path(_EMPTIED["path"])]
    assert [call.get("paths") for call in service.called("audit")] == [None, written]
    assert _chips(page) == {"copied": 0, "unproven": 2, "kept": 3, "changed": 1, "unreadable": 0}
    assert page._view.shell.summary.headline_label.text() == (
        "Nothing to change in the 6 files checked. 1 stopped by a setting · "
        "2 have nothing left to compare with."
    )
    page.undo_button.click()
    idle(qtbot, page, lambda: bool(service.called("undo")))
    assert _chips(page)["copied"] == 2
    assert {row.key for row in page.rows} == {item["path"] for item in _COMMENTS}
    assert "removal of copied comments" in specs[1].summary


def test_a_copied_comment_goes_and_comes_back_on_a_written_library(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, target = comments_library._written(tmp_path, monkeypatch)
    try:
        written = target.read_bytes()
        page, _specs = _checked(qtbot, service, CommentFramesTool())
        assert _chips(page)["copied"] == 1
        preview(qtbot, page, [page.rows[0].key])
        apply(qtbot, page)
        assert comments_library._frame(target) is None
        assert comments_library._trailer(target) == comments_library.COMMENT
        assert _chips(page)["copied"] == 0 and not page.rows
        page.undo_button.click()
        idle(qtbot, page, lambda: target.read_bytes() == written)
        assert _chips(page)["copied"] == 1 and len(page.rows) == 1
    finally:
        service.close()


# Shared words ------------------------------------------------------------------------------------


def test_every_loss_the_check_can_name_has_its_own_sentence() -> None:
    tool = CreditsTool()
    said = {
        code: tool._reason(_credit("one.mp3", "ok", not_repaired=[code]))
        for code in NOT_REPAIRED_REASONS
    }
    other = tool._reason(_credit("one.mp3", "ok", not_repaired=["something_new"]))
    assert "a value BeatNeat can't write back exactly" in other
    assert other not in said.values()
    assert not [text for text in said.values() if "_" in text or "Left as it is" not in text]


def test_the_words_of_a_refusal_and_a_folder() -> None:
    assert refusal_text({"reason": "not_writable_staging", "predicted": True}) == (
        "not writable staging (predicted)"
    )
    assert refusal_text({"reason": "outside_library_root"}) == "outside library root"
    assert refusal_text({"reason": "same_failure_class", "field": "composer"}) == (
        "same failure class (composer)"
    )
    assert in_folder("C:/Music/A/x.mp3", "c:\\music\\a\\")
    assert not in_folder("C:/Music/AB/x.mp3", "C:/Music/A")
    assert in_folder("C:/Music/AB/x.mp3", "")


@pytest.fixture
def _credited_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.application import uat_seed

    original = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original(path)
        credits_library._credits(path)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
