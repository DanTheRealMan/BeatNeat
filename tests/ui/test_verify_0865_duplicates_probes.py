"""Verification probes for the fixes to the 0.8.65 Duplicates redesign
(codex/v08x-0865-duplicates-redesign at 94ab2c1dc).

Each test states what a fix must still guarantee and fails on that head. Synthetic data only.
"""

from __future__ import annotations

import dataclasses
from dataclasses import asdict
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication
from tests.ui.lazy_pages import build_page
from tests.ui.test_v08xl_duplicates_refresh import _member, _settle
from tests.ui.test_v0864_duplicates_panes import SavedComparison, _two_copies

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain import duplicate_copies as rules
from beatneat.ui.duplicates_controller import PLANNING_NOTE
from beatneat.ui.duplicates_presenter import group_view
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_WAIT_MS = 15_000
KEPT = "C:/Music/Juniper Vale/Northern Lines/01 - Coldwater.mp3"
SECOND = "C:/Music/Juniper Vale/Northern Lines (second rip)/01 - Coldwater.mp3"
THIRD = "C:/Music/Backups/Old Phone/01 - Coldwater.mp3"


def _ranked_group(facts: list[rules.CopyFacts]) -> dict[str, Any]:
    """A group as the audit (or the removal's preview) writes it, from the real ranking."""

    ranked = rules.rank_copies(facts)
    return {
        **_two_copies(1, "Coldwater"),
        "members": [
            _member(
                entry.facts.path,
                kept=entry.kept,
                title="Coldwater",
                bitrate_kbps=entry.facts.bitrate_kbps,
                tag_status=entry.facts.tag_status,
                decided_by=entry.decided_by,
                deciding_stage=entry.deciding_stage,
                successor_path=entry.successor,
            )
            for entry in ranked
        ],
        "kept_path": ranked[0].facts.path,
        "kept_by": "ranking",
        "kept_because": rules.kept_because(ranked),
        "remove_paths": [entry.facts.path for entry in ranked if not entry.kept],
        "ranking": {
            "rules": [],
            "rounds": [asdict(found) for found in rules.ranking_evidence(ranked)],
        },
    }


def test_the_decides_chip_follows_the_removal_that_is_planned_after_a_copy_is_kept_too() -> None:
    """The chip is placed from the saved comparison's answer for the kept copy even when the
    removal now planned ranks other copies. With three copies (320 kbps reviewed, 320 kbps
    unreviewed, 128 kbps) the comparison says the reviewed tags decided. Clear "Remove this
    copy" on the second copy: the removal is planned for the first and the third only, its own
    ranking says the bit rate decided, and the sentence under "Why this copy is kept" says so.
    The card still marks Tags, against a copy that is now kept as well. A fix must guarantee:
    once a removal is planned, the chip and the sentence come from the same ranking."""

    first = rules.CopyFacts(KEPT, False, 320_000, integrity="ok", tag_status="written")
    second = rules.CopyFacts(SECOND, False, 320_000, integrity="ok", tag_status="none")
    third = rules.CopyFacts(THIRD, False, 128_000, integrity="ok", tag_status="none")
    audited = _ranked_group([first, second, third])
    planned = {**_ranked_group([first, third]), "removable": True, "user_data": []}
    assert audited["members"][0]["decided_by"] == "tags"
    assert planned["members"][0]["decided_by"] == "bitrate"

    view = group_view(
        audited, format_duration=str, preview_group=planned, unchecked=frozenset({SECOND})
    )
    keeper = view.copies[0]
    also_kept = next(copy for copy in view.copies if copy.path == SECOND)
    assert keeper.path == KEPT and also_kept.keep
    (cleared,) = (row for row in view.why.removed if row.icon == "yours")
    assert cleared.path == SECOND
    (low,) = (row for row in view.why.removed if row.icon == "remove")
    assert (low.path, low.reason) == (THIRD, "Lower bit rate than the MP3 you keep.")
    assert keeper.deciding_field != "Tags", (
        f"the planned removal says {low.reason!r}; the card marks "
        f"{keeper.deciding_field!r} ({keeper.deciding_fact!r}) against a copy that is kept too"
    )


def _five_copies() -> dict[str, Any]:
    members = [_member(KEPT, kept=True, title="Coldwater", bitrate_kbps=320)]
    for index in range(1, 5):
        members.append(
            _member(
                f"C:/Music/Backups/Folder {index}/0{index} - Coldwater.mp3",
                kept=False,
                title="Coldwater",
                bitrate_kbps=128 + index,
                successor_path=KEPT,
            )
        )
    return {
        **_two_copies(1, "Coldwater"),
        "members": members,
        "kept_path": KEPT,
        "remove_paths": [member["path"] for member in members[1:]],
    }


def test_the_stack_stays_where_the_person_scrolled_it_when_the_plan_arrives(
    qtbot: Any, tmp_path: Path
) -> None:
    """The fix for the marked card scrolls the stack to the marked card after every redraw. A
    group is redrawn on its own when its removal plan arrives (a quarter of a second after it is
    selected, seconds on a large library). A person who has scrolled down the stack meanwhile,
    without picking a copy in the list, is thrown back to the first card, and the card under the
    pointer changes again. A fix must guarantee: a redraw that keeps the copies' order and the
    marked copy leaves the stack where the person scrolled it."""

    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    build_page(window, Workspace.DUPLICATES)
    service = SavedComparison([_five_copies()])
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks, service_factory=lambda: service, persistent_compare=True
    )
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    workspace = window.duplicates_workspace
    comparison = workspace.comparison
    _settle(
        qtbot,
        lambda: (
            len(comparison.cards) == 5
            and any(name == "preview" for name, _options in service.calls)
            and not controller.busy()
            and comparison.note_label.text() != PLANNING_NOTE
        ),
        _WAIT_MS,
    )
    bar = comparison.cards_scroll.verticalScrollBar()
    for _ in range(5):
        QCoreApplication.processEvents()
        qtbot.wait(20)
    comparison.copy_table.selectRow(4)
    selected = comparison.grid.right.path
    assert comparison.copy_table.currentRow() == 4

    # Use a short viewport to exercise actual scrolling even with the new single table.
    comparison.cards_scroll.setMaximumHeight(160)
    qtbot.waitUntil(lambda: bar.maximum() > 0)
    bar.setValue(bar.maximum())
    scrolled = bar.value()
    previews = sum(1 for name, _options in service.calls if name == "preview")
    controller._plans.clear()
    controller._read_selected_details()  # the plan is read again, as after any selection
    _settle(
        qtbot,
        lambda: (
            sum(1 for name, _options in service.calls if name == "preview") > previews
            and not controller.busy()
        ),
        _WAIT_MS,
    )
    for _ in range(5):
        QCoreApplication.processEvents()
        qtbot.wait(20)
    assert comparison.copy_table.currentRow() == 4 and comparison.grid.right.path == selected
    assert comparison.cards[0].copy.path == KEPT
    assert bar.value() == scrolled, f"scrolled to {scrolled}, now at {bar.value()}"
    window.close()
