"""0.9.9: Plex artist items on the redesigned page.

The check reads every item once and says in plain words what is wrong and what a repair would
do; the chosen chip decides between a repair (with Undo) and a merge (without); Apply plans,
asks once and changes only what is ticked. Driven against a fake automation service.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from copy import copy
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit
from tests.ui.tool_pages import apply, cell, headers, idle, log, open_page
from tests.unit.automation import test_v0762_plex_artist_repair as v0762
from tests.unit.automation.test_v0762_plex_artist_repair import ALAN
from tests.unit.automation.test_v0763_plex_artist_merge import MergingPlex, _alan_library

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.automation import AutomationService
from beatneat.automation import plex_artist_repair_operations as repairs
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_merge_operations import PlexArtistMergeOperations
from beatneat.automation.plex_artist_repair_operations import (
    PlexArtistRepairOperations,
    invalidate_plex_artist_cache,
)
from beatneat.domain.near_names import NearNames
from beatneat.ui.plex_artists_tool import PlexArtistsTool, merge_preview, repair_preview
from beatneat.ui.tool_model import ToolRow
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_DONE, PAGE_REVIEW

BATCH = "b" * 32


def item(
    key: str,
    title: str,
    item_class: str,
    *steps: dict[str, Any],
    tracks: int = 10,
    blockers: Sequence[str] = (),
    tags: Sequence[tuple[str, int]] = (),
    merge: dict[str, Any] | None = None,
    matched: bool = True,
) -> dict[str, Any]:
    return {
        "rating_key": key,
        "title": title,
        "guid": f"plex://artist/{key}" if matched else f"local://{key}",
        "agent_matched": matched,
        "class": item_class,
        "relation": None,
        "track_count": tracks,
        "unknown_track_count": 0,
        "identities": [
            {
                "key": name.casefold(),
                "canonical": name,
                "relation": "none",
                "track_count": count,
                "tag_spellings": [{"value": name, "tracks": count}],
            }
            for name, count in tags
        ],
        "other_items": [],
        "plan": {
            "repairable": bool(steps),
            "remedy": steps[0]["kind"] if steps else "none",
            "steps": list(steps),
            "blockers": [{"code": code, "message": "A sentence."} for code in blockers],
            "notes": [],
            "skipped_tracks": [],
        },
        "repairable": bool(steps),
        "merge": merge,
        "mergeable": bool(merge and merge["mergeable"]),
    }


def retitle(title: str, *, sort: str | None = None) -> dict[str, Any]:
    return {"kind": "retitle", "title": title, "title_sort": sort, "lock": True}


def refile(*tracks: tuple[str, str]) -> dict[str, Any]:
    return {
        "kind": "refile",
        "track_count": len(tracks),
        "tracks": [
            {"path": f"M:/Music/{name}.mp3", "album_artist": artist, "album": "Tide"}
            for name, artist in tracks
        ],
    }


def merge(identity: str, name: str, primary: str, *joining: str, **more: Any) -> dict[str, Any]:
    return {
        "identity_id": f"k:{identity}",
        "canonical": name,
        "member_rating_keys": [primary, *joining],
        "mergeable": True,
        "primary_rating_key": primary,
        "duplicate_rating_keys": list(joining),
        "refused": [],
        "blockers": [],
        "retitle": None,
        "notes": [],
        **more,
    }


_TWINS = merge("ferrylights", "Ferry Lights", "30", "31")
_APART = merge(
    "lowharbor",
    "Low Harbor",
    "40",
    mergeable=False,
    member_rating_keys=["40", "41"],
    refused=[{"rating_key": "41", "title": "Low Harbor", "code": "tags_still_differ"}],
    blockers=[{"code": "nothing_to_merge", "message": "A sentence."}],
)
STYLED = item(
    "10",
    "PAPER MOON5",
    "title_differs",
    retitle("Paper Moons"),
    tracks=54,
    tags=[("Paper Moons", 54)],
)
SORTED = item("11", "The Glass Pines", "ok", retitle("The Glass Pines", sort="Glass Pines, The"))
OTHER = item(
    "12",
    "Copper Kite",
    "unrelated",
    {"kind": "unmatch"},
    retitle("Night Ferry"),
    tags=[("Night Ferry", 10)],
)
MIXED = item(
    "13",
    "Marlow Finch",
    "mixed",
    refile(("Stray", "The Strays")),
    tags=[("Marlow Finch", 9), ("The Strays", 1)],
)
VARIOUS = item(
    "14", "Various Artists", "unrelated", blockers=["various_artists_container"], matched=False
)
TWIN_A = item("30", "Ferry Lights", "duplicate_items", tracks=40, merge=_TWINS)
TWIN_B = item("31", "ferry lights", "duplicate_items", tracks=2, merge=_TWINS, matched=False)
APART_A = item("40", "Low Harbor", "duplicate_items", tracks=4, merge=_APART)
APART_B = item("41", "Low Harbor", "duplicate_items", tracks=1, merge=_APART)
FINE = [item(str(100 + index), f"Artist {index:03d}", "ok") for index in range(3)]
EVERYTHING = [STYLED, SORTED, OTHER, MIXED, VARIOUS, TWIN_A, TWIN_B, APART_A, APART_B, *FINE]


class Service:
    """Answers the operations as the service does and records what the page asked for."""

    def __init__(self, items: list[dict[str, Any]] | None = None, *, wait: bool = False) -> None:
        self.items = EVERYTHING if items is None else items
        self.wait = wait
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.threads: set[int] = set()
        self.refused: list[dict[str, Any]] = []
        self.outcome = "verified"
        self.moved: list[str] = []
        # The files of an artist that Plex doesn't list, and tracks on other artists' albums.
        self.library: dict[str, list[str]] = {}
        self.elsewhere: dict[str, int] = {}
        self.right: set[str] = set()  # what a repair put right, or a merge took away
        self.undone = [
            {"rating_key": "10", "outcome": "undone"},
            {"rating_key": "13", "outcome": "refused"},
        ]

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]

    def _record(self, name: str, **arguments: Any) -> None:
        self.threads.add(threading.get_ident())
        self.calls.append((name, arguments))

    def audit_plex_artists(
        self,
        *,
        classes: Sequence[str] | None = None,
        query: str | None = None,
        rating_keys: Sequence[str] | None = None,
        repairable_only: bool = False,
        limit: int = 100,
        offset: int = 0,
        refresh: bool = False,
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> dict[str, Any]:
        self._record("audit", classes=classes, query=query, refresh=refresh, offset=offset)
        if progress is not None:
            progress(7, None, "track_membership_page")
            deadline = time.monotonic() + 20
            while self.wait and time.monotonic() < deadline:
                progress(7, None, "track_membership_page")  # raises once the page asks to stop
                time.sleep(0.005)
        found = [
            entry
            for entry in self.items
            if (rating_keys is None or entry["rating_key"] in rating_keys)
            and (rating_keys is not None or classes is None or entry["class"] in classes)
            and (not repairable_only or entry["repairable"])
            and (query is None or query.casefold() in entry["title"].casefold())
        ]
        listed = found[offset : offset + limit]
        following = offset + len(listed)
        return {
            "items": listed,
            "count": len(listed),
            "total": len(found),
            "partly_known_count": sum(bool(entry["unknown_track_count"]) for entry in found),
            "next_offset": following if following < len(found) else None,
            "summary": {"items": len(self.items)},
        }

    def preview_plex_artist_repair(self, rating_keys: Sequence[str]) -> dict[str, Any]:
        self._record("repair_preview", rating_keys=list(rating_keys))
        gone = {entry["rating_key"] for entry in self.refused}
        items = [
            entry
            for entry in self.items
            if entry["rating_key"] in rating_keys and entry["rating_key"] not in gone
        ]
        steps = [step["kind"] for entry in items for step in entry["plan"]["steps"]]
        return {
            "confirmation_id": "c" * 64 if items else None,
            "items": items,
            "item_count": len(items),
            "step_counts": {kind: steps.count(kind) for kind in dict.fromkeys(steps)},
            "refile_track_count": steps.count("refile"),
            "refused": self.refused,
            "undo": {"available": True, "note": "Undo puts titles back."},
        }

    def execute_plex_artist_repair(
        self, rating_keys: Sequence[str], *, confirmation_id: str, progress: Any = None
    ) -> dict[str, Any]:
        self._record("repair", rating_keys=list(rating_keys), confirmation_id=confirmation_id)
        if self.outcome == "verified":
            self.right |= set(rating_keys)
        return {
            "status": "completed",
            "items": [
                {"rating_key": key, "title_before": "Before", "outcome": self.outcome}
                for key in rating_keys
            ],
            "verified_count": len(rating_keys) if self.outcome == "verified" else 0,
            "unverified_count": len(rating_keys) if self.outcome == "unverified" else 0,
            "failed_count": len(rating_keys) if self.outcome == "failed" else 0,
            "refiled_paths": self.moved,
            "undo": {"available": True, "batch_id": BATCH, "note": ""},
        }

    def undo_plex_artist_repair(self, operation_id: str) -> dict[str, Any]:
        self._record("undo", operation_id=operation_id)
        self.right -= {entry["rating_key"] for entry in self.undone if entry["outcome"] == "undone"}
        return {
            "items": self.undone,
            "item_count": len(self.undone),
            "undone_count": sum(entry["outcome"] == "undone" for entry in self.undone),
        }

    def preview_plex_artist_merge(self, rating_keys: Sequence[str]) -> dict[str, Any]:
        self._record("merge_preview", rating_keys=list(rating_keys))
        listed = {entry["rating_key"]: entry for entry in self.items}
        groups = []
        for key in rating_keys:
            plan = listed[key]["merge"]
            stays = listed[plan["primary_rating_key"]]
            joining = [listed[other] for other in plan["duplicate_rating_keys"]]
            groups.append(
                {
                    "identity_id": plan["identity_id"],
                    "canonical": plan["canonical"],
                    "primary": stays,
                    "duplicates": joining,
                    "retitle": None,
                    "track_count": sum(entry["track_count"] for entry in (stays, *joining)),
                    "requested_rating_keys": [key],
                }
            )
        return {
            "confirmation_id": "m" * 64,
            "groups": groups,
            "duplicate_count": sum(len(group["duplicates"]) for group in groups),
            "retitle_count": 0,
            "track_count": sum(group["track_count"] for group in groups),
            "refused": [],
            "undo": {"available": False, "note": "A Plex artist merge is not undone by the tool."},
        }

    def execute_plex_artist_merge(
        self, rating_keys: Sequence[str], *, confirmation_id: str, progress: Any = None
    ) -> dict[str, Any]:
        self._record("merge", rating_keys=list(rating_keys), confirmation_id=confirmation_id)
        plans = [entry["merge"] for entry in self.items if entry["rating_key"] in rating_keys]
        self.right |= {key for plan in plans for key in plan["member_rating_keys"]}
        return {
            "status": "completed",
            "groups": [
                {"identity_id": plan["identity_id"], "outcome": "verified"} for plan in plans
            ],
            "merged_count": 1,
            "verified_count": 1,
            "unverified_count": 0,
            "failed_count": 0,
        }

    def _plex_artists(self) -> Service:
        return self

    def names_not_found(self, names: Sequence[str], *, is_cancelled: Any) -> list[dict[str, Any]]:
        self._record("not_found", names=list(names))
        near = NearNames(entry["title"] for entry in self.items)
        return [
            {
                "name": name,
                "near": near.of(name),
                "paths": self.library.get(name, []),
                "elsewhere": self.elsewhere.get(name, 0),
            }
            for name in names
        ]

    def items_now(self, rating_keys: Sequence[str], *, is_cancelled: Any) -> list[dict[str, Any]]:
        self._record("again", rating_keys=list(rating_keys))
        fine = {"class": "ok", "repairable": False, "merge": None}
        return [
            {**entry, **fine} if entry["rating_key"] in self.right else entry
            for entry in self.items
            if entry["rating_key"] in rating_keys
        ]


def checked(qtbot: Any, service: Any, **more: Any) -> tuple[ToolRunPage, list[Any]]:
    page, specs = open_page(qtbot, service, PlexArtistsTool(), **more)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page, specs


def listed(page: ToolRunPage) -> list[str]:
    return [cell(page, row, 1) for row in range(page.table.rowCount())]


def show(page: ToolRunPage, value: str) -> None:
    page._view.chips["show"].buttons[value].click()


def again(qtbot: Any, page: ToolRunPage, *keys: str) -> None:
    """A second Apply: the page stays at Done until it is clicked."""

    page.set_checked(list(keys))
    assert page.apply_button.isEnabled()
    page.apply_button.click()
    idle(qtbot, page)


def test_the_check_reads_the_whole_library_and_counts_every_chip(qtbot: Any) -> None:
    service = Service()
    page, _specs = checked(qtbot, service)
    assert on_new_page(page.adapter) and page.current_step() == PAGE_REVIEW
    assert threading.get_ident() not in service.threads
    # Plex is read once; the other listings come from what BeatNeat keeps of it.
    assert [call["refresh"] for call in service.called("audit")] == [True, False, False]
    chips = page._view.chips["show"]
    counts = {value: chips.count(value) for value in chips.buttons}
    assert counts == {
        "named": 10,  # its chip is not shown, because nobody named anything
        "repairs": 4,
        "merge": 1,
        "title": 2,
        "other": 1,
        "several": 1,
        "left": 2,
        "agree": 3,
    }
    assert "5 artists to repair or merge" in page._view.shell.summary.headline_label.text()
    assert "12 artists read" in page._view.shell.summary.note_label.text()
    assert headers(page)[1:] == ["Plex artist", "What is wrong", "Now → after", "Tracks"]
    assert listed(page) == ["PAPER MOON5", "Copper Kite", "Marlow Finch", "The Glass Pines"]
    show(page, "agree")
    assert listed(page) == ["Artist 000", "Artist 001", "Artist 002"]
    assert not any(row.selectable for row in page.rows if row.key in {"100", "101", "102"})


def test_read_includes_an_artist_whose_tracks_could_not_all_be_checked(qtbot: Any) -> None:
    partial = {**FINE[0], "unknown_track_count": 1}
    page, _ = checked(qtbot, Service([STYLED, partial]))
    assert "2 artists read" in page._view.shell.summary.note_label.text()
    assert page.left_open.unread == 1
    assert page._view._facts(PAGE_REVIEW)[PAGE_CHECK] == "2 read"


def test_a_row_says_what_changes_and_the_detail_says_why(qtbot: Any) -> None:
    page, _specs = checked(qtbot, Service())
    rows = {row.key: row for row in page.rows}
    assert rows["10"].change is not None and rows["10"].change.after == "Paper Moons"
    assert rows["12"].cells[2] == "Remove the online match. Then: Copper Kite → Night Ferry"
    assert rows["13"].cells[2] == "Move 1 track to The Strays"
    assert rows["11"].cells[1:3] == ("Sorts under another name", "Sort as Glass Pines, The")
    assert rows["14"].cells[2].startswith("Various Artists is never renamed.")
    adapter = page.adapter
    assert adapter is not None
    why = adapter.why(rows["10"])
    assert why.text == "Its 54 tracks name this artist Paper Moons."
    assert why.changes[0][0] == "Title" and why.changes[0][1].after == "Paper Moons"
    assert ("Its tracks say", "Paper Moons (54 tracks)") in why.facts
    assert "locked" in why.note
    # The full account of the old page is still there, folded.
    [(name, account)] = why.technical
    assert name == "Everything BeatNeat read" and "locked" in account
    other = adapter.why(rows["12"])
    assert other.text == "Its 10 tracks belong to Night Ferry, another act."
    assert [name for name, _change in other.changes] == ["Title", "Online match"]
    mixed = adapter.why(rows["13"])
    assert ("Track to move", "Stray.mp3 to The Strays") in mixed.facts
    # No code of the audit reaches the page.
    shown = " ".join(cell for row in page.rows for cell in row.cells)
    assert "_" not in shown


def test_the_question_has_a_line_for_each_step_of_a_repair() -> None:
    plan = Service().preview_plex_artist_repair(["11", "12"])
    spec = repair_preview(plan, ["11", "12"]).spec
    assert spec is not None
    assert [(row.track, row.field, row.before, row.after) for row in spec.rows] == [
        ("The Glass Pines", "Title", "The Glass Pines", "The Glass Pines"),
        ("The Glass Pines", "Title lock", "Unlocked", "Locked"),
        ("The Glass Pines", "Sorts as", None, "Glass Pines, The"),
        ("The Glass Pines", "Sort title lock", "Unlocked", "Locked"),
        ("Copper Kite", "Online match", "Matched online", None),
        ("Copper Kite", "Title", "Copper Kite", "Night Ferry"),
        ("Copper Kite", "Title lock", "Unlocked", "Locked"),
    ]
    # A step the page does not know still names its item.
    unknown = {**plan, "items": [item("50", "Tin Harbor", "title_differs", {"kind": "new"})]}
    spec = repair_preview(unknown, ["50"]).spec
    assert spec is not None
    assert [(row.track, row.field) for row in spec.rows] == [("Tin Harbor", "Repair")]


def test_apply_repairs_only_the_ticked_items_and_undo_takes_them_back(qtbot: Any) -> None:
    service = Service()
    page, specs = checked(qtbot, service)
    assert page.apply_button.text() == "Repair 3 artists…"
    assert "13" not in {row.key for row in page.checked_rows()}
    assert page.adapter.undo_kind(next(row for row in page.rows if row.key == "13")) == "no_undo"
    apply(qtbot, page, ["10", "13"])
    assert service.called("repair_preview") == [{"rating_keys": ["10", "13"]}]
    assert service.called("repair") == [{"rating_keys": ["10", "13"], "confirmation_id": "c" * 64}]
    [spec] = specs
    assert spec.title == "Repair 2 Plex artists" and spec.eyebrow == "Changes Plex"
    assert (spec.rows[0].before, spec.rows[0].after) == ("PAPER MOON5", "Paper Moons")
    assert spec.rows[2].after == "Move 1 track to The Strays"
    assert "media files" in spec.unchanged and not spec.no_undo
    assert page.current_step() == PAGE_DONE
    assert "Repaired 2 artists." in page.message_label.text()
    assert "Before (10): verified" in log(page)
    assert page.undo_button.isVisible() and page.undo_button.text() == "Undo repairs…"
    page.undo_button.click()
    idle(qtbot, page, lambda: bool(service.called("undo")))
    assert service.called("undo") == [{"operation_id": BATCH}]
    assert "1 artist is back as it was." in page.message_label.text()
    assert "1 item changed in Plex since the repair" in page.message_label.text()
    assert specs[1].kind == "change"


def test_only_what_was_written_is_read_again_and_the_rest_stays_ready(qtbot: Any) -> None:
    service = Service()
    service.undone = [{"rating_key": "10", "outcome": "undone"}]
    page, _specs = checked(qtbot, service)
    before = [row.key for row in page.rows]
    listings = len(service.called("audit"))
    apply(qtbot, page, ["10"])
    assert service.called("again") == [{"rating_keys": ["10"]}]
    assert "10" not in {row.key for row in page.rows}
    assert page.adapter is not None and page._view.chips["show"].count("repairs") == 3
    page.set_checked(["12", "13"])
    assert page.apply_button.text() == "Repair 2 artists…" and page.apply_button.isEnabled()
    page.undo_button.click()
    idle(qtbot, page, lambda: bool(service.called("undo")))
    assert service.called("again")[1:] == [{"rating_keys": ["10"]}]
    assert [row.key for row in page.rows] == before
    assert len(service.called("audit")) == listings  # the library was read once


def test_a_merge_that_edits_the_kept_name_lists_every_field() -> None:
    preview = Service().preview_plex_artist_merge(["30"])
    preview["groups"][0]["retitle"] = retitle("The Ferry", sort="Ferry, The")
    spec = merge_preview(preview, ["30"]).spec
    assert spec is not None
    assert [row.field for row in spec.rows[1:]] == [
        "Title",
        "Title lock",
        "Sorts as",
        "Sort title lock",
    ]


def test_a_declined_question_changes_nothing_and_keeps_the_ticks(qtbot: Any) -> None:
    service = Service()
    page, specs = checked(qtbot, service, confirm=lambda _spec: False)
    apply(qtbot, page, ["10"])
    assert len(specs) == 1 and not service.called("repair")
    assert [row.key for row in page.checked_rows()] == ["10"]


def test_an_artist_listed_twice_is_one_row_that_merges(qtbot: Any) -> None:
    service = Service()
    page, specs = checked(qtbot, service)
    show(page, "merge")
    assert listed(page) == ["Ferry Lights"]
    assert cell(page, 0, 2) == "2 items for one artist"
    assert cell(page, 0, 3) == "1 item joins Ferry Lights" and cell(page, 0, 4) == "42"
    twins, apart = (row for row in page.rows if row.key.startswith("merge:"))
    assert twins.selectable and not apart.selectable
    assert apart.left_out.startswith("Some of its tracks have another spelling")
    adapter = page.adapter
    assert adapter is not None
    why = adapter.why(twins)
    assert why.facts == (
        ("Keeps the tracks", "Ferry Lights · 40 tracks · Matched online"),
        ("Joins it", "ferry lights · 2 tracks · No online match"),
    )
    assert "no Undo" in why.note
    page.set_checked([twins.key])
    assert page.apply_button.text() == "Merge 1 artist…"
    apply(qtbot, page)
    assert service.called("merge_preview") == [{"rating_keys": ["30"]}]
    assert service.called("merge") == [{"rating_keys": ["30"], "confirmation_id": "m" * 64}]
    assert not service.called("repair")
    [spec] = specs
    # Names in the question, keys in the tips.
    assert spec.rows[0].before == "ferry lights (2 tracks)" and spec.rows[0].after == "Ferry Lights"
    assert spec.rows[0].tooltip == "31 → 30"
    assert spec.no_undo and spec.required_acknowledgement
    assert "Merged 1 artist." in page.message_label.text()
    assert not page.undo_button.isVisible()
    assert "no_undo" in page._view.touches


def test_blocked_artist_opens_artist_names_with_that_name(qtbot: Any) -> None:
    page, _ = checked(qtbot, Service())
    show(page, "left")
    assert "Low Harbor" in listed(page)
    page.table.selectRow(listed(page).index("Low Harbor"))
    [button] = page._view.why.buttons
    assert button.text() == "Open Artist names"
    with qtbot.waitSignal(page.open_filtered_requested) as opened:
        button.click()
    assert opened.args == ["artist_names", {"query": "Low Harbor"}]


def test_a_merge_leaves_the_undo_of_the_repairs_before_it(qtbot: Any) -> None:
    service = Service()
    page, specs = checked(qtbot, service)
    apply(qtbot, page, ["10"])
    show(page, "merge")
    again(qtbot, page, "merge:k:ferrylights")
    assert "Undo repairs still takes back the repairs before this merge." in (
        page.message_label.text()
    )
    assert page.undo_button.isVisible() and page.undo_button.text() == "Undo repairs…"
    page.undo_button.click()
    idle(qtbot, page, lambda: bool(service.called("undo")))
    assert service.called("undo") == [{"operation_id": BATCH}]
    assert "1 " in specs[-1].title  # the one repaired item, not the merged artist
    # The repaired item is listed again, though the merge was the last change.
    rows = {row.key for row in page.rows}
    assert "10" in rows and "merge:k:ferrylights" not in rows
    service.right.clear()
    # Used once: a later merge offers no Undo any more.
    page.audit_button.click()
    idle(qtbot, page)
    show(page, "merge")
    again(qtbot, page, "merge:k:ferrylights")
    assert not page.undo_button.isVisible()


def test_a_named_repaired_artist_agrees_without_a_lost_tick(qtbot: Any) -> None:
    service = Service()
    page, _ = open_page(qtbot, service, PlexArtistsTool())
    page.set_filter_values({"artists": "paper"})
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    apply(qtbot, page, ["10"])
    assert page.rows[0].answer == "right"
    assert not page.why_unticked("10")
    assert "without its tick" not in page._view.shell.summary.note_label.text()


def test_a_name_reads_only_that_artist_with_all_its_items(qtbot: Any) -> None:
    service = Service()
    page, _specs = open_page(qtbot, service, PlexArtistsTool())
    names = page.findChild(QLineEdit, "toolRunFilter_artists")
    assert names is not None
    names.setText("paper; Ferry Lights")
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert [call["query"] for call in service.called("audit")][:3] == ["paper"] * 3
    assert [row.key for row in page.rows] == ["10", "merge:k:ferrylights"]
    assert page._view.chips["show"].count("merge") == 1
    names.setText("nobody")
    page.audit_button.click()
    idle(qtbot, page, lambda: [row.key for row in page.rows] == ["name:nobody"])
    assert "no artist called “nobody”" in page._view.shell.summary.headline_label.text()


def test_a_merge_member_the_name_does_not_match_is_read_too() -> None:
    twin = {**TWIN_B, "title": "F. Lights"}
    service = Service([TWIN_A, twin])
    outcome = PlexArtistsTool().audit(
        service, lambda *_args: None, lambda: False, query={"artists": "ferry"}
    )
    [row] = outcome.rows
    assert row.cells[1] == "2 items for one artist"
    assert [member["rating_key"] for member in row.payload["members"]] == ["30", "31"]


def test_a_stopped_check_keeps_nothing_and_a_new_one_reads_it_all(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.ui.tool_run.ask_cancel", lambda *_a, **_k: True)
    service = Service(wait=True)
    page, _specs = open_page(qtbot, service, PlexArtistsTool())
    page.audit_button.click()
    qtbot.waitUntil(lambda: bool(service.called("audit")), timeout=10_000)
    page.cancel_button.click()
    idle(qtbot, page)
    assert not page.rows
    service.wait = False
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(page.rows))
    assert page._view.chips["show"].count("repairs") == 4


def test_what_a_plan_leaves_out_is_said_in_plain_words() -> None:
    refused = [
        {
            "rating_key": "13",
            "title": "Marlow Finch",
            "reason": "not_repairable",
            "blockers": [{"code": "unknown_tracks_present"}],
        }
    ]
    preview = {
        "confirmation_id": "c" * 64,
        "items": [STYLED],
        "step_counts": {"retitle": 1},
        "refused": refused,
    }
    outcome = repair_preview(preview, ["10", "13"])
    assert outcome.spec is not None
    assert outcome.spec.problems == (
        "1 item left out. BeatNeat does not know all of its tracks. Scan your library, then "
        "check again.",
    )
    nothing = repair_preview({"items": [], "refused": refused}, ["13"])
    assert nothing.spec is None and "does not know all of its tracks" in nothing.message
    apart = merge_preview(
        {
            "groups": [],
            "refused": [
                {
                    "reason": "not_mergeable",
                    "blockers": [{"code": "nothing_to_merge"}],
                    "refused_items": [{"rating_key": "41", "code": "titles_name_other_artists"}],
                }
            ],
        },
        ["40"],
    )
    assert apart.spec is None and "the items stay apart" in apart.message


def test_a_change_plex_does_not_show_yet_or_did_not_finish_is_not_called_done(
    qtbot: Any,
) -> None:
    service = Service()
    service.outcome = "unverified"
    page, _specs = checked(qtbot, service)
    apply(qtbot, page, ["10"])
    assert "1 change is made, but Plex does not show it yet." in page.message_label.text()
    assert "Repaired" not in page.message_label.text()
    service.outcome = "failed"
    again(qtbot, page, "10")
    assert "1 item was not finished." in page.message_label.text()


def test_moved_tracks_lead_to_sync_to_plex(qtbot: Any) -> None:
    service = Service()
    service.moved = ["M:/Music/Stray.mp3"]
    page, _specs = checked(qtbot, service)
    opened: list[str] = []
    page.open_requested.connect(opened.append)
    apply(qtbot, page, ["13"])
    assert "1 moved track needs a sync" in page.message_label.text()
    page._view.shell.outcome.buttons[0].click()
    assert opened == ["plex_sync"]


def test_the_keyboard_alone_checks_ticks_and_applies(qtbot: Any) -> None:
    service = Service()
    page, _specs = open_page(qtbot, service, PlexArtistsTool())
    page.audit_button.setFocus()
    qtbot.keyClick(page.audit_button, Qt.Key.Key_Space)
    idle(qtbot, page, lambda: page._audit_summary is not None)
    page.table.setFocus()
    page.table.setCurrentCell(0, 0)
    qtbot.keyClick(page.table, Qt.Key.Key_Space)  # takes the first tick away
    assert "10" not in [row.key for row in page.checked_rows()]
    page.apply_button.setFocus()
    qtbot.keyClick(page.apply_button, Qt.Key.Key_Space)
    idle(qtbot, page, lambda: bool(service.called("repair")))
    # Moving tracks has no Undo and the keyboard never chose it.
    assert service.called("repair")[0]["rating_keys"] == ["12", "11"]


# The review of 0.9.9: what can't be undone is never merged unseen ---------------------------------


@pytest.fixture
def alan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[AutomationService, MergingPlex, Path]:
    """One artist listed twice, in a fake Plex behind the real service."""

    monkeypatch.setattr(v0762, "FakePlex", MergingPlex)
    for kind in (PlexArtistRepairOperations, PlexArtistMergeOperations):
        monkeypatch.setattr(kind, "verify_delays_seconds", (0.0, 0.0))
        monkeypatch.setattr(kind, "unmatch_delays_seconds", (0.0, 0.0))
    monkeypatch.setattr(PlexArtistMergeOperations, "merge_verify_delays_seconds", (0.0, 0.0))
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    return _alan_library(tmp_path)


def merge_row(page: ToolRunPage) -> ToolRow:
    return next(row for row in page.rows if row.key.startswith("merge:"))


def test_repairs_start_ticked_and_merges_do_not(qtbot: Any) -> None:
    page, _specs = checked(qtbot, Service())
    assert page.apply_button.isEnabled()
    show(page, "merge")
    assert not page.checked_rows() and not page.apply_button.isEnabled()


def test_an_artist_that_changed_in_plex_since_the_check_is_not_merged(
    qtbot: Any, alan: tuple[AutomationService, MergingPlex, Path]
) -> None:
    service, plex, _library = alan
    page, specs = checked(qtbot, service)
    show(page, "merge")
    # The item that would join gains a track.
    plex.track("34", "1002", "/music/Alan/Alan O'Day - Skinny Girls.mp3")
    apply(qtbot, page, [merge_row(page).key])
    assert not specs and not plex.writes()
    assert (
        "1 artist left out: Plex lists other items or tracks than the check showed. Check again."
        in page.message_label.text()
    )


def test_an_unchanged_artist_is_merged_and_leaves_the_list_though_the_server_wrote_it(
    qtbot: Any, alan: tuple[AutomationService, MergingPlex, Path]
) -> None:
    service, plex, _library = alan
    page, specs = checked(qtbot, service)
    show(page, "merge")
    real = service.execute_plex_artist_merge

    def elsewhere(*args: Any, **options: Any) -> Any:
        kept = copy(repairs._CATALOG_CACHE), copy(repairs._SNAPSHOT_CACHE)
        result = real(*args, **options)
        repairs._CATALOG_CACHE.update(kept[0])
        repairs._SNAPSHOT_CACHE.update(kept[1])
        return result

    service.execute_plex_artist_merge = elsewhere  # type: ignore[method-assign]
    key = merge_row(page).key
    apply(qtbot, page, [key])
    assert len(specs) == 1 and plex.writes()
    assert "Merged 1 artist." in page.message_label.text()
    assert key not in {row.key for row in page.rows}


def test_only_the_artists_that_differ_are_left_out(qtbot: Any) -> None:
    others = merge("tinharbor", "Tin Harbor", "50", "51")
    more = [
        item("50", "Tin Harbor", "duplicate_items", tracks=7, merge=others),
        item("51", "tin harbor", "duplicate_items", tracks=1, merge=others),
    ]
    service = Service([TWIN_A, TWIN_B, *more])
    page, specs = checked(qtbot, service)
    show(page, "merge")
    service.items = [TWIN_A, {**TWIN_B, "track_count": 3}, *more]
    apply(qtbot, page, ["merge:k:ferrylights", "merge:k:tinharbor"])
    [spec] = specs
    assert [row.after for row in spec.rows] == ["Tin Harbor"]
    assert spec.problems[0].startswith("1 artist left out: Plex lists other items or tracks")
    assert service.called("merge")[0]["rating_keys"] == ["50"]


def test_every_artist_merge_is_named_before_the_first_one(qtbot: Any) -> None:
    items = []
    for index in range(256):
        name = f"Night Ferry {index:03d}"
        both = merge(f"nightferry{index}", name, f"{index}0", f"{index}1")
        items.append(item(f"{index}0", name, "duplicate_items", merge=both))
        items.append(item(f"{index}1", name.lower(), "duplicate_items", tracks=1, merge=both))
    page, specs = checked(qtbot, Service(items))
    show(page, "merge")
    apply(qtbot, page, [row.key for row in page.rows])
    [spec] = specs
    assert len(spec.rows) == 256 and not spec.problems
    assert "Night Ferry 255: night ferry 255 (2551) into Night Ferry 255 (2550)" in log(page)


def undo(qtbot: Any, page: ToolRunPage, service: Service) -> str:
    before = len(service.called("undo"))
    page.undo_button.click()
    idle(qtbot, page, lambda: len(service.called("undo")) > before)
    return str(page.message_label.text())


def test_an_undo_that_plex_did_not_answer_says_so_and_can_be_repeated(qtbot: Any) -> None:
    service = Service()
    page, specs = checked(qtbot, service)
    apply(qtbot, page, ["10", "12", "13"])
    service.undone = [
        {"rating_key": "10", "outcome": "undone"},
        {
            "rating_key": "12",
            "outcome": "failed",
            "message": "Plex unreadable: no answer.",
            "can_retry": True,
        },
        {"rating_key": "13", "outcome": "refused"},
    ]
    said = undo(qtbot, page, service)
    assert "1 artist is back as it was." in said
    assert "1 item changed in Plex since the repair" in said
    assert "1 item is not back yet: Plex did not answer or refused." in said
    assert page.undo_button.isVisible() and page.undo_button.isEnabled()
    service.undone = [
        {"rating_key": "10", "outcome": "skipped"},  # it is back already
        {"rating_key": "12", "outcome": "undone"},
    ]
    said = undo(qtbot, page, service)
    assert specs[-1].title == "Undo the repair of 1 artist"
    assert said.startswith("1 artist is back as it was.") and "not back yet" not in said
    assert not page.undo_button.isVisible()


def test_undo_names_the_plex_fields_it_left_alone_and_offers_no_retry(qtbot: Any) -> None:
    service = Service()
    page, _specs = checked(qtbot, service)
    apply(qtbot, page, ["10", "12"])
    service.undone = [
        {"rating_key": "10", "outcome": "refused", "title": "Pier", "changed_fields": ["guid"]},
        {
            "rating_key": "12",
            "outcome": "unverified",
            "title": "River",
            "changed_fields": ["title_sort_locked"],
        },
    ]
    said = undo(qtbot, page, service)
    assert "Pier (Online match)" in said and "River (Sort title lock)" in said
    assert "no repair left" not in said and not page.undo_button.isVisible()


def test_an_item_plex_no_longer_lists_is_not_offered_again(qtbot: Any) -> None:
    service = Service()
    page, _specs = checked(qtbot, service)
    apply(qtbot, page, ["10"])
    service.undone = [
        {"rating_key": "10", "outcome": "failed", "message": "Plex no longer lists the item."}
    ]
    assert "1 item has no repair left to undo, or Plex does not list it" in undo(
        qtbot, page, service
    )
    assert not page.undo_button.isVisible()


def test_a_change_that_only_failed_starts_with_a_word(qtbot: Any) -> None:
    service = Service()
    service.outcome = "failed"
    page, _specs = checked(qtbot, service)
    apply(qtbot, page, ["10"])
    assert page.message_label.text().startswith("Plex confirmed no change. 1 item was not finished")


def test_only_the_written_items_are_read_again(
    alan: tuple[AutomationService, MergingPlex, Path],
) -> None:
    service, plex, _library = alan
    adapter = PlexArtistsTool()
    rows = adapter.audit(service, lambda *_args: None, lambda: False, query={}).rows
    row = next(row for row in rows if row.key.startswith("merge:"))
    [same] = adapter.recheck(service, [row.key], lambda *_args: None, lambda: False)
    assert (same.key, same.cells) == (row.key, row.cells)
    adapter.apply(service, adapter.preview(service, [row]), lambda *_args: None)
    plex.requests.clear()
    assert adapter.recheck(service, [row.key], lambda *_args: None, lambda: False) == []
    assert not any(query.get("type") == ["10"] for _method, _path, query in plex.requests)


# The second review of 0.9.9: a tick never passes to something nobody looked at --------------------

CHANGED = "Changed in Plex since the check: look again"
UNCONFIRMED = "Plex did not confirm the last change: look again"


def test_an_artist_left_out_as_changed_comes_back_without_its_tick(qtbot: Any) -> None:
    others = merge("tinharbor", "Tin Harbor", "50", "51")
    more = [
        item("50", "Tin Harbor", "duplicate_items", tracks=7, merge=others),
        item("51", "tin harbor", "duplicate_items", tracks=1, merge=others),
    ]
    service = Service([TWIN_A, TWIN_B, *more])
    page, _specs = checked(qtbot, service)
    show(page, "merge")
    # As many tracks as before, but they are in the other item now: the cells stay the same.
    service.items = [{**TWIN_A, "track_count": 39}, {**TWIN_B, "track_count": 3}, *more]
    apply(qtbot, page, ["merge:k:ferrylights", "merge:k:tinharbor"])
    assert service.called("merge")[0]["rating_keys"] == ["50"]
    [left] = page.rows
    assert left.key == "merge:k:ferrylights" and left.cells[1] == CHANGED
    assert not page.checked_rows() and not page.apply_button.isEnabled()


def test_a_merge_plex_does_not_confirm_comes_back_without_its_tick(
    qtbot: Any, alan: tuple[AutomationService, MergingPlex, Path]
) -> None:
    service, plex, _library = alan
    page, _specs = checked(qtbot, service)
    show(page, "merge")
    plex.ignore_merge = True
    apply(qtbot, page, [merge_row(page).key])
    assert merge_row(page).cells[1] == UNCONFIRMED and not page.checked_rows()


def test_a_third_item_of_the_artist_is_never_left_behind_unseen(
    qtbot: Any, alan: tuple[AutomationService, MergingPlex, Path]
) -> None:
    service, plex, _library = alan
    page, specs = checked(qtbot, service)
    show(page, "merge")
    plex.artist("555", ALAN, "local://555")
    plex.album("1099", "555", "Appetizers")
    plex.track("35", "1099", "/music/Alan/Alan O'Day - Gimme Love.mp3")
    apply(qtbot, page, [merge_row(page).key])
    assert not specs and not plex.writes()
    assert (
        "Plex added another item for this artist since the check. Check again."
        in page.message_label.text()
    )


def test_an_artist_that_changes_during_the_merges_is_left_out_by_name(qtbot: Any) -> None:
    service = Service([TWIN_A, TWIN_B])
    real = service.execute_plex_artist_merge

    def execute(*args: Any, **options: Any) -> dict[str, Any]:
        result = real(*args, **options)
        service.right = set()
        [group] = result["groups"]
        group |= {"outcome": "changed", "canonical": "Ferry Lights"}
        return {**result, "status": "attention", "verified_count": 0, "merged_count": 0}

    service.execute_plex_artist_merge = execute  # type: ignore[method-assign]
    page, _specs = checked(qtbot, service)
    show(page, "merge")
    apply(qtbot, page, ["merge:k:ferrylights"])
    assert page.message_label.text() == (
        "Plex confirmed no change. Not merged, because Plex changed in the meantime: Ferry Lights."
    )
    assert merge_row(page).cells[1] == CHANGED and not page.checked_rows()


@pytest.mark.parametrize("repairable", [True, False])
def test_a_merge_whose_title_plex_refused_says_so_and_stays(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repairable: bool
) -> None:
    monkeypatch.setattr(v0762, "FakePlex", MergingPlex)
    for kind in (PlexArtistRepairOperations, PlexArtistMergeOperations):
        monkeypatch.setattr(kind, "verify_delays_seconds", (0.0,))
    monkeypatch.setattr(PlexArtistMergeOperations, "merge_verify_delays_seconds", (0.0,))
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    service, plex, _library = _alan_library(tmp_path, agent=False, local_title="Alan O'Day")
    plex.artists["249728"] |= {"title": ALAN.upper(), "titleSort": ALAN.upper()}
    page, _specs = checked(qtbot, service)
    show(page, "merge")

    def refused(*_args: Any, **_options: Any) -> Any:
        if not repairable:
            # Somebody else sets it: nothing is left to repair.
            plex.artists["249728"] |= {"title": ALAN, "titleSort": ALAN}
        raise PlexIntegrationError("Plex rejected the request with HTTP 500.")

    monkeypatch.setattr(PlexArtistMergeOperations, "_retitle", refused)
    apply(qtbot, page, [merge_row(page).key])
    assert len(plex.writes()) == 1
    assert page.message_label.text() == (
        "Merged 1 artist, but Plex refused the title. It stays in the list."
    )
    [left] = [row for row in page.rows if row.cells[0].casefold().startswith("alan")]
    if repairable:
        assert left.key == "249728" and left.selectable
        assert left.cells[1] == "Merged, but Plex refused the title"
    else:
        assert not left.selectable
        assert left.left_out == "Merged, but Plex refused the title"
    assert left.key not in {row.key for row in page.checked_rows()}
