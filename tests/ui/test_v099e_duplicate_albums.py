"""0.9.9: Duplicate albums on the redesigned page.

The check compares every album that Plex lists more than once, a page at a time, and can be
paused; the chosen chip decides between a merge and the Various Artists splits; the question
says that neither has an Undo. One test merges against the synthetic Plex library of the
automation tests; the others drive a fake service.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from copy import copy
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QCheckBox, QLineEdit, QStyle, QStyleOptionViewItem
from tests.ui.tool_pages import apply, cell, headers, idle, log, open_page, run_menu_action
from tests.unit.automation.test_v0744_plex_album_duplicates import _library, write_track

from beatneat.application.plex_integration import PlexClient
from beatneat.automation import plex_album_duplicate_operations as operations
from beatneat.automation.plex_album_duplicate_operations import (
    PlexAlbumDuplicateOperations,
    invalidate_album_catalog_cache,
)
from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool, album_preview
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_model import ToolRow
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_DONE


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_album_catalog_cache()
    monkeypatch.setattr(PlexAlbumDuplicateOperations, "verify_delays_seconds", (0.0,))


def group(
    index: int, *, keep: Sequence[str] = (), cause: str = "title_spelling_differs"
) -> dict[str, Any]:
    title = f"Harbor {index:03d}"
    copies = [
        {
            "rating_key": f"{index}{copy}",
            "role": "" if keep else ("duplicate" if copy else "primary"),
            "title": title,
            "year": None if copy else 1998,
            "track_count": 9 - copy * 6,
            "formats": {"flac": 3},
            "agent_matched": not copy,
            "folders": [f"M:\\Music\\{title}\\{'B' if copy else 'A'}"],
        }
        for copy in (0, 1)
    ]
    return {
        "group_id": f"7:{index}",
        "artist": {"title": "Ferry Lights"},
        "title": title,
        "container_count": 2,
        "track_count": 12,
        "cause": cause,
        "causes": [cause],
        "status": "keep_separate" if keep else "consolidate",
        "keep_separate_reasons": list(keep),
        "folders_disjoint": True,
        "containers": copies,
        "tag_disagreements": {
            "fields": {
                "album": {
                    "values": [
                        {"value": title, "count": 9},
                        {"value": f"{title} (CD)", "count": 3},
                    ],
                    "missing": 0,
                }
            }
        },
    }


def unit(folder: str, album: str) -> dict[str, Any]:
    return {
        "unit": f"{folder}|{album}",
        "folder": folder,
        "album": album,
        "track_count": 12,
        "plex_album_count": 11,
        "plex_artists": ["Copper Kite", "Marlow Finch", "Night Ferry", "Paper Moons", "Tin", "Zed"],
        "paths": [f"{folder}\\{album} {number:02d}.mp3" for number in range(12)],
    }


SPLITS = [
    unit("M:\\Music\\Hits", "Summer Hits"),
    unit("M:\\Music\\hits", "Winter Hits"),
    unit("M:\\Music\\More", "More Hits"),
]


def planned(item: dict[str, Any]) -> dict[str, Any]:
    """The entry of a plan for one album, as Plex lists it now."""

    stays, *joins = item["containers"]
    return {
        "group_id": item["group_id"],
        "artist": item["artist"],
        "title": item["title"],
        "primary": stays,
        "duplicates": joins,
        "album_level_user_data_not_carried_over": [{"rating_key": "11"}],
    }


class Service:
    """Answers the operations as the service does and records what the page asked for."""

    def __init__(self, groups: list[dict[str, Any]], *, attention: bool = False) -> None:
        self.groups, self.attention = groups, attention
        self.splits = list(SPLITS)
        self.undecided: list[dict[str, Any]] = []  # splits whose tags nobody decided yet
        self.uncompared: dict[str, int] = {}  # tracks the look for splits could not compare
        self.nobody: list[str] = []  # typed names that Plex does not have
        self.near: list[str] = []  # names in Plex that look like them
        self.no_artist = 0  # albums without an artist
        self.outcome = "verified"  # of every merge
        self.still_split: set[str] = set()  # the files the check of a folder finds unfiled
        self.lost: set[str] = set()  # the files Plex doesn't list at all then
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.wait_at: int | None = None
        self.waiting = threading.Event()

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]

    def audit_plex_album_duplicates(
        self,
        *,
        artists: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
        details: bool = True,
        refresh: bool = False,
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "audit" if details else "list",
                {"artists": artists, "offset": offset, "refresh": refresh},
            )
        )
        if progress is not None and offset == 0:
            progress(3, 10, "reading the album catalog")
        if self.wait_at == offset:
            self.waiting.set()
            time.sleep(0.2)
        items = self.groups[offset : offset + limit]
        following = offset + len(items)
        return {
            "items": items,
            "albums_total": 5_432,
            "total": len(self.groups),
            "next_offset": following if following < len(self.groups) else None,
            "artists_not_found": [name for name in artists or () if name in self.nobody],
            "albums_without_artist": self.no_artist,
        }

    def audit_plex_various_artists_splits(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("splits", options))
        options["progress"](0, None, "tracks")
        return {
            "cancelled": False,
            "items": self.splits,
            "truncated": False,
            "counts": {
                "split_tracks": sum(entry["track_count"] for entry in self.splits),
                **self.uncompared,
            },
            "needs_research": {
                "unit_count": len(self.undecided),
                "items": self.undecided[: options["album_limit"]],
            },
            **({"attention": "A sentence."} if self.attention else {}),
        }

    def preview_plex_album_consolidation(
        self, group_ids: Sequence[str], **_hooks: Any
    ) -> dict[str, Any]:
        if len(set(group_ids)) != len(group_ids):
            raise ValueError("Choose one or more distinct group ids.")
        self.calls.append(("preview", {"group_ids": list(group_ids)}))
        listed = {item["group_id"]: item for item in self.groups}
        plan = [planned(listed[key]) for key in group_ids if key in listed]
        return {
            "confirmation_id": "c" * 64 if plan else None,
            "groups": plan,
            "duplicate_count": sum(len(entry["duplicates"]) for entry in plan),
            "track_count": 12,
            "refused": [
                {"group_id": key, "reason": "not_a_duplicate_group", "message": "A sentence."}
                for key in group_ids
                if key not in listed
            ],
            "undo": {"available": False, "note": "There is no automatic Undo."},
        }

    def execute_plex_album_consolidation(
        self, group_ids: Sequence[str], *, confirmation_id: str, progress: Any = None
    ) -> dict[str, Any]:
        plan = self.preview_plex_album_consolidation(group_ids)["groups"]
        self.calls.append(
            ("merge", {"group_ids": list(group_ids), "confirmation_id": confirmation_id})
        )
        return {
            "status": "completed",
            "groups": [
                {
                    "group_id": entry["group_id"],
                    "primary_rating_key": entry["primary"]["rating_key"],
                    "outcome": self.outcome,
                }
                for entry in plan
            ],
        }

    def preview_plex_various_artists_splits_repair(
        self, *, folders: Sequence[str], refresh: bool, is_cancelled: Any, progress: Any
    ) -> dict[str, Any]:
        self.calls.append(("split_preview", {"folders": list(folders), "refresh": refresh}))
        wanted = {folder.casefold() for folder in folders}
        chosen = [item for item in self.splits if item["folder"].casefold() in wanted]
        return {
            "paths": [path for item in chosen for path in item["paths"]],
            "confirmation_id": "s" * 64 if chosen else None,
            "folders": chosen,
            "folder_count": len(chosen),
            "batch_count": 1,
            "pause_seconds": 30,
            "note": "",
        }

    def _configured_plex(self) -> tuple[Any, Any, Any]:
        return None, None, None

    def _plex_album_duplicates(self) -> Service:
        return self

    def artists_named(self, names: Sequence[str], **_more: Any) -> list[dict[str, Any]]:
        gone = {"albums": 0, "near": self.near, "paths": [], "elsewhere": 0}
        return [
            {"name": name, **(gone if name in self.nobody else {"title": name, "albums": 12})}
            for name in names
        ]

    def artist_groups(self, _client: Any, _mapper: Any, _settings: Any, artists: Any, **more: Any):
        self.calls.append(("artist_groups", {"artists": list(artists), **more}))
        return {"items": [item for item in self.groups if item["group_id"] in more["group_ids"]]}

    def plex_check(self, paths: Sequence[Path], **_options: Any) -> dict[str, Any]:
        self.calls.append(("check", {"paths": [str(path) for path in paths]}))
        return {"items": [self._listed(str(path)) for path in paths]}

    def _listed(self, path: str) -> dict[str, Any]:
        split, lost = path in self.still_split, path in self.lost
        artist = "Copper Kite" if split else "Various Artists"
        return {
            "path": path,
            "status": "va_split" if split else "not_in_plex" if lost else "synchronized",
            "tags": {"album": "Summer Hits"},
            "plex": {} if lost else {"album_artist": artist, "album_rating_key": "7"},
        }

    def execute_plex_various_artists_splits_repair(
        self, paths: Sequence[Path], *, confirmation_id: str, progress: Any = None
    ) -> dict[str, Any]:
        self.calls.append(
            ("file", {"paths": [str(path) for path in paths], "confirmation_id": confirmation_id})
        )
        return {
            "status": "completed",
            "run_id": "d" * 32,
            "counts": {"repaired": len(paths), "unverified": 0, "failed": 0},
        }


def checked(qtbot: Any, service: Any, *, splits: bool = False, **more: Any) -> Any:
    page, specs = open_page(qtbot, service, AlbumDuplicatesTool(), **more)
    if splits:
        box = page.findChild(QCheckBox, "toolRunOption_splits")
        assert box is not None
        box.setChecked(True)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page, specs


def listed(page: ToolRunPage) -> list[str]:
    return [cell(page, row, 1) for row in range(page.table.rowCount())]


def show(page: ToolRunPage, value: str) -> None:
    page._view.chips["show"].buttons[value].click()


def test_the_check_reads_every_page_and_counts_the_chips(qtbot: Any) -> None:
    groups = [group(index) for index in range(240)]
    groups += [group(900, keep=["different_agent_releases"])]
    service = Service(groups)
    page, _specs = checked(qtbot, service)
    assert on_new_page(page.adapter)
    assert [call["offset"] for call in service.called("audit")] == [0, 100, 200]
    assert [call["refresh"] for call in service.called("audit")] == [True, False, False]
    assert not service.called("splits")
    chips = page._view.chips["show"]
    assert (chips.count("merge"), chips.count("separate"), chips.count("splits")) == (240, 1, None)
    assert "240 albums to put right" in page._view.shell.summary.headline_label.text()
    assert "5,432 Plex albums read" in page._view.shell.summary.note_label.text()
    assert headers(page)[1:] == ["Album", "Artist", "In Plex", "Why it shows twice", "Proposal"]
    assert cell(page, 0, 3) == "2 times"
    assert cell(page, 0, 4) == "The title is spelled differently"
    assert cell(page, 0, 5) == "Merge into Harbor 000 · 1998 · 9 tracks"
    show(page, "separate")
    assert listed(page) == ["Harbor 900"]
    assert cell(page, 0, 4) == "Two different releases in Plex"
    assert cell(page, 0, 5) == "Keep separate"
    assert not page.apply_button.isEnabled()


def test_the_detail_shows_the_copies_and_the_tags_that_differ(qtbot: Any) -> None:
    page, _specs = checked(qtbot, Service([group(1), group(2, cause="disc_suffix_differs")]))
    adapter = page.adapter
    assert adapter is not None
    first, discs = page.rows
    why = adapter.why(first)
    assert why.facts[0] == (
        "Stays",
        "1998 · 9 tracks · FLAC · matched online\nM:\\Music\\Harbor 001\\A",
    )
    assert why.facts[1][0] == "Joins it" and "no year · 3 tracks" in why.facts[1][1]
    assert why.facts[2] == (
        "Album title differs",
        "Harbor 001 on 9 files, Harbor 001 (CD) on 3 files",
    )
    assert "different folders" in why.note and "Correct these tags too" in why.note
    # Each disc in its own folder is right as it is.
    assert "different folders" not in adapter.why(discs).note
    assert why.technical[0][0] == "Everything BeatNeat read" and "Album 10" in why.technical[0][1]


def test_open_each_album_and_compare_songs_side_by_side(qtbot: Any) -> None:
    album = group(1)
    for i, entry in enumerate(album["containers"]):
        entry["songs"] = [{"number": i + 1, "title": ("Rain", "Sun")[i], "duration_ms": 62000}]
    page, _ = checked(qtbot, Service([album, group(2)]))
    page.table.selectRow(0)
    inspector = page._view.why
    inspector.more_button.click()
    table = inspector.comparison
    assert table.isVisible() and table.accessibleName()
    assert table.columnCount() == 2
    assert table.item(0, 0).text() == "1 · Rain · 1:02"
    assert table.item(0, 1).text() == "2 · Sun · 1:02"
    assert "Ferry Lights" in inspector.title.text()
    page.table.selectRow(1)
    assert not table.isVisible() and table.rowCount() == 0


def test_comparison_keeps_lengths_when_the_inspector_narrows(qtbot: Any) -> None:
    album = group(1)
    for i, entry in enumerate(album["containers"]):
        entry["songs"] = [{"number": i + 1, "title": "A Walk Along the Water", "duration_ms": 8000}]
    page, _ = checked(qtbot, Service([group(2), album]))
    table = page._view.why.comparison
    table.setFixedWidth(600)
    page.table.selectRow(1)
    assert table.isVisible()
    for width, height, available in ((1483, 891, 316), (1080, 680, 300)):
        page.resize(width, height)
        table.setFixedWidth(available)
        qtbot.waitUntil(lambda: table.columnWidth(0) <= table.width() // 2)
        for column in range(2):
            assert table.item(0, column).text().endswith("0:08")
            assert table.rowHeight(0) >= table.sizeHintForRow(0)
            assert table.rowHeight(0) >= 2 * table.fontMetrics().lineSpacing()


def test_both_copies_have_room_to_paint_wrapped_lengths_from_row_one(qtbot: Any) -> None:
    album = group(2)
    for entry in album["containers"]:
        entry["songs"] = [
            {"number": 1, "title": "Paper Lanterns", "duration_ms": 187000},
            {"number": 2, "title": "A Walk Along the Water", "duration_ms": 8000},
        ]
    page, _ = open_page(qtbot, Service([group(1), album]), AlbumDuplicatesTool())
    page.setStyleSheet(stylesheet_for_theme("midnight", "medium"))
    page.resize(1483, 891)
    table = page._view.why.comparison
    table.setFixedWidth(316)
    qtbot.mouseClick(page.audit_button, Qt.MouseButton.LeftButton)
    idle(qtbot, page, lambda: page._audit_summary is not None)
    cell = page.table.visualRect(page.table.model().index(1, 1))
    qtbot.mouseClick(page.table.viewport(), Qt.MouseButton.LeftButton, pos=cell.center())
    qtbot.waitUntil(lambda: table.isVisible() and table.columnWidth(0) <= 158)
    assert table.rowCount() == table.columnCount() == 2
    style = table.style()
    metrics = table.fontMetrics()
    for row in range(2):
        for column in range(2):
            option = QStyleOptionViewItem()
            option.initFrom(table)
            option.widget = table
            option.rect = table.visualRect(table.model().index(row, column))
            option.features |= QStyleOptionViewItem.ViewItemFeature.WrapText
            box = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, table)
            margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, option, table) + 1
            room = QRect(0, 0, box.width() - 2 * margin, 10_000)
            text = table.item(row, column).text()
            needed = metrics.boundingRect(room, int(Qt.TextFlag.TextWordWrap), text).height()
            assert needed > metrics.height()
            assert box.height() >= needed, (row, column, text, box, needed)


def test_apply_merges_only_the_ticked_albums_in_plex(qtbot: Any, tmp_path: Path) -> None:
    service, plex, _root = _library(tmp_path)
    page, specs = checked(qtbot, service)
    keys = {row.cells[0]: row.key for row in page.rows if row.selectable}
    assert len(keys) >= 2
    apply(qtbot, page, [keys["Revolver"]])
    [spec] = specs
    assert spec.eyebrow == "Changes Plex" and spec.no_undo and spec.required_acknowledgement
    assert "no automatic Undo" in spec.reversibility
    assert spec.rows[0].before == "3 albums"
    assert plex.merges == [("201", ["202", "203"])]
    assert page.current_step() == PAGE_DONE
    assert "Merged 1 album. Plex shows it once." in page.message_label.text()
    assert "merged and verified" in log(page)
    assert not page.undo_button.isVisible()
    run_menu_action(qtbot, page, "journal")
    idle(qtbot, page, lambda: "1 earlier merge." in page.message_label.text())
    assert "Merged and checked" in log(page)


def test_a_declined_question_changes_nothing_and_keeps_the_ticks(qtbot: Any) -> None:
    service = Service([group(1), group(2)])
    page, specs = checked(qtbot, service, confirm=lambda _spec: False)
    page.set_checked(["7:1", "7:2"])
    assert page.apply_button.text() == "Merge 2 albums…"
    apply(qtbot, page, ["7:2"])
    assert service.called("preview") == [{"group_ids": ["7:2"]}] and not service.called("merge")
    assert [row.key for row in page.checked_rows()] == ["7:2"]
    [spec] = specs
    assert any("ratings of the joined albums" in problem for problem in spec.problems)


def test_a_paused_check_goes_on_where_it_stopped(qtbot: Any) -> None:
    service = Service([group(index) for index in range(150)])
    service.wait_at = 0
    page, _specs = open_page(qtbot, service, AlbumDuplicatesTool())
    page.audit_button.click()
    assert service.waiting.wait(20)
    page.pause_button.click()
    idle(qtbot, page, lambda: page.audit_run.state == "paused")
    assert len(page.rows) == 100  # what was compared stays
    page.continue_button.click()
    idle(qtbot, page, lambda: page.audit_run.state == "finished")
    assert [call["offset"] for call in service.called("audit")] == [0, 100]
    assert [row.key for row in page.rows] == [f"7:{index}" for index in range(150)]
    assert page._view.chips["show"].count("merge") == 150


def test_a_stop_before_the_splits_goes_on_with_the_splits_only() -> None:
    service = Service([group(1), group(2)])
    adapter = AlbumDuplicatesTool()
    asked: list[bool] = []

    def stop_in_the_splits() -> bool:
        asked.append(True)
        return bool(service.called("audit")) and len(asked) > 2

    query = {"artists": "", "splits": True}
    first = adapter.audit(service, lambda *_args: None, stop_in_the_splits, query=query)
    assert first.cancelled and first.next_offset == 2 and len(first.rows) == 2
    second = adapter.audit(
        service, lambda *_args: None, lambda: False, offset=first.next_offset or 0, query=query
    )
    assert not second.cancelled
    # The answer is the whole list: the page puts it in place of what it had.
    kinds = [row.payload["kind"] for row in second.rows]
    assert kinds == ["merge", "merge", "splits", "splits"]
    assert len(service.called("audit")) == 2 and len(service.called("list")) == 1


def test_named_artists_are_read_alone_and_without_the_splits(qtbot: Any) -> None:
    service = Service([group(1)])
    page, _specs = open_page(qtbot, service, AlbumDuplicatesTool())
    names = page.findChild(QLineEdit, "toolRunFilter_artists")
    assert names is not None
    names.setText("Lights, The; Copper Kite; ")
    box = page.findChild(QCheckBox, "toolRunOption_splits")
    assert box is not None
    box.setChecked(True)
    page.audit_button.click()
    # The album, and a line for each name whose albums are there once (0.9.10).
    idle(qtbot, page, lambda: len(page.rows) == 3)
    assert service.called("audit")[0]["artists"] == ["Lights, The", "Copper Kite"]
    assert not service.called("splits")


def test_splits_are_filed_by_folder_after_their_own_question(qtbot: Any) -> None:
    service = Service([group(1)])
    page, specs = checked(qtbot, service, splits=True)
    assert page._view.chips["show"].count("splits") == 2
    assert "36 tracks under other artists" in page._view.shell.summary.note_label.text()
    show(page, "splits")
    # A repair takes a whole folder, so two albums in one folder are one row.
    assert listed(page) == ["Summer Hits, Winter Hits", "More Hits"]
    assert cell(page, 0, 3) == "22 times"
    assert cell(page, 0, 5) == "File under Various Artists"
    adapter = page.adapter
    assert adapter is not None
    why = adapter.why(next(row for row in page.rows if row.payload["kind"] == "splits"))
    assert why.path == "M:\\Music\\Hits"
    assert ("Albums", "Summer Hits · 12 tracks\nWinter Hits · 12 tracks") in why.facts
    assert why.facts[1][1].endswith("Tin and others")
    page.set_checked([row.key for row in page.rows])
    assert page.apply_button.text() == "File 2 albums…"
    apply(qtbot, page, ["split:m:\\music\\hits"])
    assert service.called("split_preview") == [{"folders": ["M:\\Music\\Hits"], "refresh": False}]
    assert service.called("file")[0]["confirmation_id"] == "s" * 64
    assert not service.called("merge")
    [spec] = specs
    assert spec.title == "File 24 tracks under Various Artists" and spec.no_undo
    assert "Filed 24 tracks under Various Artists." in page.message_label.text()
    assert "Activity journal for run " + "d" * 32 in log(page)


def test_splits_that_a_setting_allows_are_listed_but_left_alone(qtbot: Any) -> None:
    page, _specs = checked(qtbot, Service([], attention=True), splits=True)
    show(page, "splits")
    assert len(listed(page)) == 2 and not page.apply_button.isEnabled()
    assert all("Plex check: Various Artists albums" in row.left_out for row in page.rows)


def test_what_a_plan_leaves_out_is_said_in_plain_words() -> None:
    outcome = album_preview(
        {
            "groups": [],
            "refused": [
                {
                    "group_id": "7:1",
                    "reason": "keep_separate",
                    "keep_separate_reasons": ["year_conflict_unproven"],
                    "message": "A sentence.",
                }
            ],
        }
    )
    assert outcome.spec is None
    assert outcome.message == "1 album left out. Different years, no proof it is one album."


def test_the_page_sends_the_whole_choice_after_one_question(qtbot: Any) -> None:
    service = Service([group(index) for index in range(260)])
    page, specs = checked(qtbot, service)
    keys = [row.key for row in page.rows]
    page.set_checked(keys)
    assert page.apply_button.text() == "Merge 260 albums…"
    assert "One Apply takes 256 at most" not in page._view.shell.bar.why_label.text()
    page.apply_button.click()
    idle(qtbot, page, lambda: bool(service.called("merge")))
    assert service.called("merge")[0]["group_ids"] == keys
    assert len(specs) == 1 and len(specs[0].rows) == len(keys)


def test_the_keyboard_alone_checks_ticks_and_applies(qtbot: Any) -> None:
    service = Service([group(1), group(2)])
    page, _specs = open_page(qtbot, service, AlbumDuplicatesTool())
    page.audit_button.setFocus()
    qtbot.keyClick(page.audit_button, Qt.Key.Key_Space)
    idle(qtbot, page, lambda: page._audit_summary is not None)
    page.table.setFocus()
    page.table.setCurrentCell(0, 0)
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert [row.key for row in page.checked_rows()] == ["7:1"]
    page.apply_button.setFocus()
    qtbot.keyClick(page.apply_button, Qt.Key.Key_Space)
    idle(qtbot, page, lambda: bool(service.called("merge")))
    assert service.called("merge")[0]["group_ids"] == ["7:1"]


# The review of 0.9.9: what can't be undone is never merged unseen ---------------------------------


def mixed(tmp_path: Path, *, second: bool) -> tuple[Any, Any]:
    """Revolver with a copy beside its main one, and with ``second`` one beside another copy too."""

    service, plex, music = _library(tmp_path)
    release = "72d15666-99a7-321e-b1f3-a3f8c09dff9f"
    folders = {"204": ("91", "Main Library/Beatles/Revolver/04 Extra.mp3")}
    if second:
        folders["205"] = ("92", "Collection/Beatles, The/Revolver/Extra Two.mp3")
    for album, (track, path) in folders.items():
        plex.album(album, "100", "The Beatles", "Revolver", year=1966)
        write_track(
            music / path,
            album="Revolver",
            album_artist="The Beatles",
            title=f"Extra {album}",
            release_group=release,
        )
        plex.track(track, album, f"/music/{path}")
    return service, plex


def revolver(page: ToolRunPage) -> ToolRow:
    return next(row for row in page.rows if row.cells[0] == "Revolver")


def test_nothing_without_undo_starts_ticked(qtbot: Any) -> None:
    page, _specs = checked(qtbot, Service([group(1), group(2)]), splits=True)
    assert not page.checked_rows() and not page.apply_button.isEnabled()
    show(page, "splits")
    assert not page.checked_rows() and not page.apply_button.isEnabled()
    show(page, "merge")
    page._view.shell.bar.all_button.click()
    assert [row.key for row in page.checked_rows()] == ["7:1", "7:2"]


def test_an_album_that_changed_in_plex_since_the_check_is_not_merged(
    qtbot: Any, tmp_path: Path
) -> None:
    service, plex, music = _library(tmp_path)
    page, specs = checked(qtbot, service)
    # Another copy of the album appears in Plex after the check.
    plex.album("209", "100", "The Beatles", "Revolver", year=1966)
    write_track(
        music / "New/Revolver/99 Surprise.mp3",
        album="Revolver",
        album_artist="The Beatles",
        title="Surprise",
        release_group="72d15666-99a7-321e-b1f3-a3f8c09dff9f",
    )
    plex.track("90", "209", "/music/New/Revolver/99 Surprise.mp3")
    apply(qtbot, page, [revolver(page).key])
    assert not specs and not plex.merges
    assert (
        "1 album left out: Plex lists other copies or tracks than the check showed. Check again."
        in page.message_label.text()
    )


def test_a_copy_that_gained_a_track_is_left_out_and_the_others_are_merged(qtbot: Any) -> None:
    service = Service([group(1), group(2), group(3)])
    page, specs = checked(qtbot, service)
    changed = group(2)
    changed["containers"][1]["track_count"] += 1
    service.groups = [group(1), changed, group(3)]
    apply(qtbot, page, ["7:1", "7:2", "7:3"])
    [spec] = specs
    assert spec.title == "Merge 2 albums in Plex" and len(spec.rows) == 2
    assert spec.problems[0].startswith("1 album left out: Plex lists other copies or tracks")
    assert service.called("merge")[0]["group_ids"] == ["7:1", "7:3"]


def test_copies_in_several_folders_say_what_stays(qtbot: Any, tmp_path: Path) -> None:
    service, plex = mixed(tmp_path, second=False)
    page, specs = checked(qtbot, service)
    row = revolver(page)
    assert row.cells[2] == "4 times" and row.cells[4] == "Merge within each folder, 3 copies stay"
    assert page.adapter is not None
    why = page.adapter.why(row)
    assert [name for name, _text in why.facts[:4]] == [
        "Stays",
        "Joins it",
        "Stays, other folder",
        "Stays, other folder",
    ]
    assert "After that, Plex still lists the album 3 times." in why.note
    apply(qtbot, page, [row.key])
    [spec] = specs
    assert any("1 album has copies in other folders too." in problem for problem in spec.problems)
    assert plex.merges == [("201", ["204"])]
    said = page.message_label.text()
    assert "Merged 1 album within its folder. Its copies in other folders stay." in said
    assert "Plex shows it once" not in said


def test_two_folders_with_several_copies_are_one_album_and_two_merges(
    qtbot: Any, tmp_path: Path
) -> None:
    service, plex = mixed(tmp_path, second=True)
    page, specs = checked(qtbot, service)
    row = revolver(page)
    assert row.cells[4] == "Merge within each folder, 3 copies stay"
    assert page.adapter is not None
    roles = [name for name, _text in page.adapter.why(row).facts[:5]]
    assert roles == ["Stays", "Joins it", "Stays", "Joins it", "Stays, other folder"]
    apply(qtbot, page, [row.key])
    [spec] = specs
    assert spec.title == "Merge 1 album in Plex" and len(spec.rows) == 2
    assert sorted(plex.merges) == [("201", ["204"]), ("202", ["205"])]
    assert "Merged 1 album within its folder." in page.message_label.text()


def test_an_album_is_done_only_when_each_of_its_folders_is() -> None:
    outcome = AlbumDuplicatesTool._merged(
        {
            "groups": [
                {"group_id": "7:1", "outcome": "verified"},
                {"group_id": "7:1", "outcome": "unverified"},
                {"group_id": "7:2", "outcome": "verified"},
                {"group_id": "7:3", "outcome": "verified"},
                {"group_id": "7:3", "outcome": "verified"},
                {"group_id": "7:4", "outcome": "failed"},
                {"group_id": "7:4", "outcome": "verified"},
            ]
        },
        {"7:1", "7:3", "7:4"},
    )
    assert outcome.count == 2
    assert outcome.message == (
        "Merged 1 album. Plex shows it once. Merged 1 album within its folder. Its copies in "
        "other folders stay. 1 change is made, but Plex does not show it yet. Check again later."
    )
    assert outcome.problems == ("1 change was not finished. Check again to see how it is now.",)


def test_a_change_that_only_failed_says_so(qtbot: Any) -> None:
    service = Service([group(1)])
    service.outcome = "failed"
    page, _specs = checked(qtbot, service)
    apply(qtbot, page, ["7:1"])
    assert page.message_label.text().startswith("Plex confirmed no change. 1 change was not")


def test_every_merge_is_named_before_the_first_one(qtbot: Any) -> None:
    service = Service([group(index) for index in range(256)])
    page, specs = checked(qtbot, service)
    apply(qtbot, page, [row.key for row in page.rows])
    [spec] = specs
    assert len(spec.rows) == 256 and not any("lists the first" in text for text in spec.problems)
    said = log(page)
    assert "Harbor 255" in said and "2551 into 2550" not in said


def test_every_folder_of_compilations_is_named(qtbot: Any) -> None:
    service = Service([])
    service.splits = [
        unit(f"M:\\Music\\Hits {index:03d}", f"Hits {index:03d}") for index in range(256)
    ]
    page, specs = checked(qtbot, service, splits=True)
    show(page, "splits")
    apply(qtbot, page, [row.key for row in page.rows])
    [spec] = specs
    assert len(spec.rows) == 256
    assert "M:\\Music\\Hits 255: 12 tracks" in log(page)


def test_a_folder_that_changed_or_is_gone_is_named_as_left_out(qtbot: Any) -> None:
    service = Service([])
    page, specs = checked(qtbot, service, splits=True)
    show(page, "splits")
    service.splits = SPLITS[:2]
    apply(qtbot, page, [row.key for row in page.rows])
    [spec] = specs
    assert spec.problems == (
        "1 folder left out: Plex lists other tracks there than the check showed. Check again.",
    )
    # The plan comes from the kept list, so Plex is read once before a folder is left out.
    assert [call["refresh"] for call in service.called("split_preview")] == [False, True, True]
    assert {PureWindowsPath(path).name[:4] for path in service.called("file")[0]["paths"]} <= {
        "Summ",
        "Wint",
    }


@pytest.mark.parametrize("moved", ["gone", "new"])
def test_a_continue_starts_over_when_the_list_of_albums_changed(moved: str) -> None:
    every = [group(index) for index in range(150)]
    service = Service(every)
    adapter = AlbumDuplicatesTool()
    query = {"artists": ""}

    compared: list[int] = []

    def progress(done: int, total: int, _text: str) -> None:
        if total == len(every):
            compared.append(done)

    first = adapter.audit(service, progress, lambda: 100 in compared, query=query)
    assert first.cancelled and first.next_offset == 100
    service.groups = (
        every[20:] if moved == "gone" else [group(index) for index in range(900, 910)] + every
    )
    second = adapter.audit(
        service, lambda *_args: None, lambda: False, offset=first.next_offset or 0, query=query
    )
    assert [row.key for row in second.rows] == [item["group_id"] for item in service.groups]
    assert adapter.continue_replaces


def test_the_window_forgets_its_albums_after_a_merge_the_server_wrote(
    qtbot: Any, tmp_path: Path
) -> None:
    service, plex, _music = _library(tmp_path)
    page, _specs = checked(qtbot, service)
    real = service.execute_plex_album_consolidation

    def elsewhere(*args: Any, **options: Any) -> Any:
        kept = copy(operations._CATALOG_CACHE), copy(operations._LISTING_CACHE)
        result = real(*args, **options)
        operations._CATALOG_CACHE.update(kept[0])
        operations._LISTING_CACHE.update(kept[1])
        return result

    service.execute_plex_album_consolidation = elsewhere
    key = next(row.key for row in page.rows if row.cells[0] == "Essential Dance 2000")
    apply(qtbot, page, [key])
    assert plex.merges
    assert key not in {row.key for row in page.rows}


def test_a_merge_reads_neither_the_library_nor_the_split_compilations_again(qtbot: Any) -> None:
    service = Service([group(1), group(2), group(3)])
    page, _specs = checked(qtbot, service, splits=True)
    before = [len(service.called(name)) for name in ("audit", "splits")]
    service.outcome = "unverified"
    apply(qtbot, page, ["7:1"])
    [again] = service.called("artist_groups")
    assert again == {"artists": ["7"], "group_ids": ["7:1"]}
    assert [len(service.called(name)) for name in ("audit", "splits")] == before
    assert not service.called("check")
    assert [row.key for row in page.rows][:3] == ["7:1", "7:2", "7:3"]
    chips = page._view.chips["show"]
    assert (chips.count("merge"), chips.count("splits")) == (3, 2)
    # The rest is ready at once, with the ticks a person gives it.
    page.set_checked(["7:2", "7:3"])
    assert page.apply_button.isEnabled()
    show(page, "splits")
    apply(qtbot, page, ["split:m:\\music\\hits"])
    assert len(service.called("splits")) == before[1]
    assert len(service.called("check")[0]["paths"]) == 24


def test_only_the_written_albums_are_read_again(tmp_path: Path) -> None:
    service, _plex, _music = _library(tmp_path)
    adapter = AlbumDuplicatesTool()
    rows = adapter.audit(service, lambda *_args: None, lambda: False, query={"artists": ""}).rows
    row = next(row for row in rows if row.cells[0] == "Revolver")
    again = adapter.recheck(service, [row.key], lambda *_args: None, lambda: False)
    assert [(found.key, found.cells) for found in again] == [(row.key, row.cells)]
    plan = adapter.preview(service, [row])
    adapter.apply(service, plan, lambda *_args: None)
    assert adapter.recheck(service, [row.key], lambda *_args: None, lambda: False) == []
    assert not operations._CATALOG_CACHE  # the album lists of its artist, not the library's


def test_a_partly_filed_folder_stays_with_what_is_left() -> None:
    service = Service([])
    adapter = AlbumDuplicatesTool()
    query = {"artists": "", "splits": True}
    rows = adapter.audit(service, lambda *_args: None, lambda: False, query=query).rows
    row = next(row for row in rows if row.payload["folder"] == "M:\\Music\\Hits")
    plan = adapter.preview(service, [row])
    adapter.apply(service, plan, lambda *_args: None)
    service.still_split = {SPLITS[0]["paths"][3]}
    [left] = adapter.recheck(service, [row.key], lambda *_args: None, lambda: False)
    assert left.key == row.key and left.selectable
    assert adapter.why(left).facts[0] == ("Albums", "Summer Hits · 1 track")
    assert len(service.called("splits")) == 1
    service.still_split = set()
    assert adapter.recheck(service, [row.key], lambda *_args: None, lambda: False) == []


# The second review of 0.9.9: a tick never passes to something nobody looked at --------------------

CHANGED = "Changed in Plex since the check: look again"
UNCONFIRMED = "Plex did not confirm the last change: look again"


def row_of(page: ToolRunPage, key: str) -> ToolRow:
    return next(row for row in page.rows if row.key == key)


def dance(page: ToolRunPage) -> ToolRow:
    return next(row for row in page.rows if row.cells[0] == "Essential Dance 2000")


def test_an_album_left_out_as_changed_comes_back_without_its_tick(qtbot: Any) -> None:
    service = Service([group(1), group(2), group(3)])
    page, _specs = checked(qtbot, service)
    bigger = group(2)
    bigger["containers"][1]["track_count"] += 40
    service.groups = [group(1), bigger, group(3)]
    apply(qtbot, page, ["7:1", "7:2"])
    assert service.called("merge")[0]["group_ids"] == ["7:1"]
    left = row_of(page, "7:2")
    assert left.cells[3] == CHANGED and left.selectable
    assert "7:2" not in {row.key for row in page.checked_rows()}
    # The next change of the same album is not ticked either, though its cells are as before.
    again = group(2)
    again["containers"][1]["track_count"] += 80
    service.groups = [bigger, group(3)]
    page.set_checked(["7:2", "7:3"])
    service.groups = [again, group(3)]
    apply(qtbot, page)
    assert service.called("merge")[1]["group_ids"] == ["7:3"]
    assert row_of(page, "7:2").cells[3] == f"{CHANGED} · attempt 2"
    assert "7:2" not in {row.key for row in page.checked_rows()}
    # What the person sees now and ticks is merged.
    apply(qtbot, page, ["7:2"])
    assert service.called("merge")[2]["group_ids"] == ["7:2"]
    # A new check starts over.
    page.audit_button.click()
    idle(qtbot, page)
    assert row_of(page, "7:2").cells[3] == "The title is spelled differently"


@pytest.mark.parametrize("mode", ["ignored", "refuse"])
def test_a_merge_plex_does_not_confirm_comes_back_without_its_tick(
    qtbot: Any, tmp_path: Path, mode: str
) -> None:
    service, plex, _music = _library(tmp_path)
    page, _specs = checked(qtbot, service)
    plex.merge_mode = mode
    key = dance(page).key
    apply(qtbot, page, [key])
    assert dance(page).cells[3] == UNCONFIRMED and dance(page).selectable
    assert not page.checked_rows() and not page.apply_button.isEnabled()


def test_a_copy_that_moved_to_another_folder_is_left_out(qtbot: Any, tmp_path: Path) -> None:
    service, plex, music = _library(tmp_path)
    page, specs = checked(qtbot, service)
    moved = "Elsewhere/DJ Skribble - Wanna Be.mp3"
    write_track(
        music / moved,
        album="Essential Dance 2000",
        album_artist="DJ Skribble",
        title="Wanna Be",
    )
    plex.tracks["11"]["file"] = f"/music/{moved}"
    apply(qtbot, page, [dance(page).key])
    assert not specs and not plex.merges
    assert "1 album left out: Plex lists other copies" in page.message_label.text()


def test_an_album_that_changes_during_the_merges_is_left_out_by_name(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _music = _library(tmp_path)
    page, _specs = checked(qtbot, service)
    keys = [revolver(page).key, dance(page).key]
    real = PlexClient.merge_metadata_items

    def merge(self: PlexClient, primary: str, duplicates: Sequence[str]) -> Any:
        plex.track("97", "302", "/music/Club Style/Somebody Else - Unseen.mp3")
        return real(self, primary, duplicates)

    monkeypatch.setattr(PlexClient, "merge_metadata_items", merge)
    apply(qtbot, page, keys)
    assert plex.merges == [("201", ["202", "203"])]
    said = page.message_label.text()
    assert "Merged 1 album. Plex shows it once." in said
    assert (
        "Not merged, because Plex changed in the meantime: DJ Skribble — Essential Dance 2000."
        in said
    )
    assert "left out, because Plex changed since the confirmation" in log(page)
    assert dance(page).cells[3] == CHANGED and not page.checked_rows()


def test_the_copies_of_other_folders_wait_for_a_choice_after_a_merge_within_one(
    qtbot: Any, tmp_path: Path
) -> None:
    service, plex = mixed(tmp_path, second=False)
    page, specs = checked(qtbot, service)
    apply(qtbot, page, [revolver(page).key])
    assert plex.merges == [("201", ["204"])]
    row = revolver(page)
    assert row.needs_choice and row.selectable and not page.checked_rows()
    index = next(n for n in range(page.table.rowCount()) if cell(page, n, 1) == "Revolver")
    assert "The other copies are in different folders. Merging them can list tracks twice." in cell(
        page, index, 5
    )
    page._view.shell.bar.all_button.click()
    assert [ticked.cells[0] for ticked in page.checked_rows()] == ["Essential Dance 2000"]
    # A person who wants it all the same is asked with its name.
    apply(qtbot, page, [row.key])
    assert plex.merges[1] == ("201", ["202", "203"])
    [change] = specs[-1].rows
    assert change.field == "Merged across folders"
    assert any(
        problem.startswith("Merged across folders: The Beatles — Revolver. If the copies hold")
        for problem in specs[-1].problems
    )


def test_a_folder_the_plan_left_out_stays_in_the_list(qtbot: Any) -> None:
    service = Service([])
    page, _specs = checked(qtbot, service, splits=True)
    show(page, "splits")
    service.splits = SPLITS[:2]
    apply(qtbot, page, [row.key for row in page.rows])
    # The two filed albums were one folder; Plex says nothing about the other one any more.
    [left] = page.rows
    assert left.payload["folder"] == "M:\\Music\\More" and not left.selectable
    assert left.left_out == "Changed in Plex since the check: check again"
    assert "Filed 24 tracks" in page.message_label.text()


def test_a_folder_with_other_tracks_comes_back_without_its_tick(qtbot: Any) -> None:
    service = Service([])
    page, _specs = checked(qtbot, service, splits=True)
    show(page, "splits")
    more = {
        **SPLITS[2],
        "track_count": 13,
        "paths": [*SPLITS[2]["paths"], "M:\\Music\\More\\x.mp3"],
    }
    service.splits = [*SPLITS[:2], more]
    service.still_split = set(more["paths"])
    apply(qtbot, page, [row.key for row in page.rows])
    [left] = page.rows
    assert left.cells[3] == CHANGED and left.selectable and not page.checked_rows()
    assert page.adapter is not None
    assert page.adapter.why(left).facts[0] == ("Albums", "Summer Hits · 13 tracks")


def test_a_folder_stays_until_plex_lists_its_files_under_various_artists(qtbot: Any) -> None:
    service = Service([])
    page, _specs = checked(qtbot, service, splits=True)
    show(page, "splits")
    # Plex lists neither album of the folder for a moment: nothing says that they are filed.
    service.lost = {path for item in SPLITS[:2] for path in item["paths"]}
    apply(qtbot, page, ["split:m:\\music\\hits"])
    left = row_of(page, "split:m:\\music\\hits")
    assert left.cells[0] == "Summer Hits, Winter Hits" and left.cells[3] == UNCONFIRMED
    assert left.selectable and not page.checked_rows()


def test_named_check_answers_each_name_and_explains_splits(qtbot: Any) -> None:
    page, _ = open_page(qtbot, Service([group(1)]), AlbumDuplicatesTool())
    page.findChild(QLineEdit, "toolRunFilter_artists").setText("Ferry Lights; Copper Kite")
    assert not page.findChild(QCheckBox, "toolRunOption_splits").isEnabled()
    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 2)
    assert [row.cells[1] for row in page.rows] == ["Ferry Lights", "Copper Kite"]


def test_history_and_question_are_about_albums() -> None:
    from unittest.mock import Mock

    service = Mock()
    service.plex_album_merge_journal.return_value = {
        "items": [
            {
                "artist": "Rain",
                "title": "Garden",
                "updated_at": "2026-03-02T04:00:00+00:00",
                "state": "VERIFIED",
                "primary_rating_key": "7315",
            }
        ]
    }
    outcome = AlbumDuplicatesTool().run_action(service, "journal", (), {})
    assert "Garden" in str(outcome.lines) and "7315" not in str(outcome.lines)
    assert "VERIFIED" not in str(outcome.lines)
