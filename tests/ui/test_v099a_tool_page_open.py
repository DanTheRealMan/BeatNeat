"""0.9.9: a check that leaves something open never says that all is well.

``AuditOutcome.unread`` counts the items that got no answer, ``unsolved`` those that are not right
and that the tool can't put right. The page names them in every place that could say "Nothing
found", and the saved check keeps both for the list of tools and the check-up. Everything is
synthetic.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from sqlalchemy import text
from tests.ui.test_v099a_tool_page import _CardTool, _LabelTool, _Service
from tests.ui.tool_pages import apply, idle, open_page
from tests.unit.application.library_analytics_support import seed_rows

from beatneat.application.cover_facts import CoverFactsCoverage
from beatneat.application.tool_states import _cover_facts_state, audit_state, read_tool_states
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.ui import review_messages as labels
from beatneat.ui import tools_workspace as tools_module
from beatneat.ui.tool_left_open import MISSING, SETTING, UNREACHABLE, UNREADABLE
from beatneat.ui.tool_model import AuditOutcome, Change, PreviewOutcome, ToolRow
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.tool_words import badge_words
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.tools_list import group_badge, row_facts
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace


def _view(page: ToolRunPage) -> Any:
    assert page._view is not None
    return page._view


def _marks(page: ToolRunPage) -> list[str]:
    """How each step of the rail is drawn: "done" is the green check."""

    return [str(mark.property("step")) for mark in page.steps.marks]


def _change(key: str) -> ToolRow:
    return ToolRow(key, (key, ""), "", change=Change("Best Of", "Paper Moons"))


def _unread(key: str) -> ToolRow:
    return ToolRow(key, (key, ""), "", selectable=False, left_out="could not be read", unread=True)


def _found(*rows: ToolRow, **facts: Any) -> AuditOutcome:
    found = sum(row.selectable for row in rows)
    return AuditOutcome(
        rows, "Nothing to repair" if not found else f"{found} to repair", "", found, **facts
    )


class _Partly(_CardTool):
    """Synthetic: each check gives the next of ``outcomes``."""

    cancellable = resumable = True
    actions = ()

    def __init__(self, *outcomes: AuditOutcome) -> None:
        self.outcomes = list(outcomes)
        self.offsets: list[int] = []

    def whole_scope(self, query: Any) -> bool:
        return bool(query["scope"] == "all")

    def audit(  # type: ignore[override]
        self,
        service: _Service,
        progress: Any,
        is_cancelled: Callable[[], bool],
        *,
        query: Any,
        offset: int = 0,
    ) -> AuditOutcome:
        self.offsets.append(offset)
        return self.outcomes.pop(0)


def _checked(qtbot: Any, adapter: Any, scope: str = "all") -> ToolRunPage:
    page, _specs = open_page(qtbot, _Service(), adapter)
    page.set_filter_values({"scope": scope})
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page


def _words(page: ToolRunPage) -> str:
    """Everything the page shows, and what a screen reader says of its steps."""

    shell = _view(page).shell
    shown = [
        widget.text()
        for widget in (*shell.findChildren(QLabel), *shell.findChildren(QPushButton))
        if widget.isVisible()
    ]
    return " | ".join([*shown, *(label.accessibleName() for label in page.steps.labels)])


# The page ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("scope", ["all", "folder"])
@pytest.mark.parametrize(
    ("facts", "said", "read"),
    [
        ({"unread": 2, "read": 6}, "2 not checked", "4 read"),  # two could not be read
        ({"unread": 6, "read": 6}, "6 not checked", "0 read"),  # the share was away
        ({"unread": 1200, "total": 6000}, "1,200 not checked", "4,800 read"),
        # Checked, but not right, and nothing here can repair it: all six were read.
        ({"unsolved": 3, "read": 6}, "3 can't be put right here", "6 read"),
        (
            {"unsolved": 3, "unread": 1, "read": 6},
            "3 can't be put right here · 1 not checked",
            "5 read",
        ),
    ],
)
def test_nothing_found_is_not_said_while_something_is_left_open(
    qtbot: Any, scope: str, facts: dict[str, int], said: str, read: str
) -> None:
    page = _checked(qtbot, _Partly(_found(**facts)), scope)
    assert page.steps.fact(PAGE_REVIEW) == said
    assert page.steps.fact(PAGE_CHECK) == read
    assert page.headline_label.text() == said
    assert _view(page).empty_text() == said
    words = _words(page)
    assert "Not finished" not in words
    assert "nothing" not in words.lower().replace("nothing chosen", "")
    # No green check before the results, on screen or spoken.
    assert _marks(page)[PAGE_CHECK] == "partial"
    assert "Step 2, Check: done" not in words
    assert "Step 2, Check: something is left open" in words
    assert _view(page).shell.outcome.isHidden()


def test_a_whole_check_still_says_so(qtbot: Any) -> None:
    page = _checked(qtbot, _Partly(_found(read=6)))
    assert page.steps.fact(PAGE_REVIEW) == "Nothing found"
    assert page.headline_label.text() == "Nothing to repair"
    assert _marks(page)[PAGE_CHECK] == "done"
    assert page.steps.fact(PAGE_CHECK) == "6 read"


def test_a_cancelled_check_has_no_green_step(qtbot: Any) -> None:
    page = _checked(qtbot, _Partly(_found(read=2, total=6, next_offset=2, cancelled=True)))
    page._cancel_now()
    idle(qtbot, page)
    assert page.current_step() == PAGE_REVIEW
    assert _marks(page)[PAGE_CHECK] == "partial"
    assert page.steps.fact(PAGE_REVIEW) == "Not finished"


def test_what_was_found_is_shown_beside_what_is_left_open(qtbot: Any) -> None:
    page = _checked(qtbot, _Partly(_found(_change("a"), _change("b"), unread=1, read=6)))
    assert page.steps.fact(PAGE_REVIEW) == "2 found · 1 not checked"
    assert page.steps.fact(PAGE_CHECK) == "5 read"
    assert page.headline_label.text() == "2 to repair · 1 not checked"
    assert page.selection_label.text() == "2 of 2 chosen"


def test_a_tool_can_say_it_in_its_own_words(qtbot: Any) -> None:
    class _Says(_Partly):
        def found_text(self, found: int) -> str:
            return "No damage found"

        def open_text(self, found: int, checked: int, words: str) -> str:
            return f"No damage in the {checked} files checked. {words}."

    page = _checked(qtbot, _Says(_found(unread_reasons={UNREADABLE: 2}, read=6)))
    said = "No damage in the 4 files checked. 2 could not be read."
    assert page.headline_label.text() == said and _view(page).empty_text() == said
    assert page.steps.fact(PAGE_REVIEW) == "2 not checked"


def test_the_reasons_are_named_and_the_rest_is_not_checked(qtbot: Any) -> None:
    class _Own(_Partly):
        reason_words = MappingProxyType({"held": labels.TOOL_PAGE_UNREAD_CHANGED})

    reasons = {UNREACHABLE: 2, UNREADABLE: 1, MISSING: 1, "held": 3, "no words for this": 4}
    outcome = _found(unread=12, unread_reasons=reasons, read=20)
    page = _checked(qtbot, _Own(outcome))
    assert page.headline_label.text() == (
        "2 could not be reached · 1 could not be read · 1 is no longer there · "
        "3 changed since the last scan · 5 not checked"
    )
    assert page.steps.fact(PAGE_REVIEW) == "12 not checked"
    # The count is never lower than its reasons.
    assert _found(unread_reasons={UNREADABLE: 2}).unread == 2
    assert _found(unsolved_reasons={SETTING: 2}).unsolved == 2


def test_both_numbers_have_their_reasons(qtbot: Any) -> None:
    outcome = _found(_change("a"), unsolved=3, unsolved_reasons={SETTING: 2}, unread=1, read=9)
    page = _checked(qtbot, _Partly(outcome))
    assert page.headline_label.text() == (
        "1 to repair · 2 stopped by a setting · 1 can't be put right here · 1 not checked"
    )
    assert page.steps.fact(PAGE_REVIEW) == ("1 found · 3 can't be put right here · 1 not checked")


def test_the_reasons_add_up_over_pause_and_continue(qtbot: Any) -> None:
    first = _found(unread_reasons={UNREADABLE: 1}, read=3, total=6, next_offset=3, cancelled=True)
    rest = _found(unread_reasons={UNREACHABLE: 2, UNREADABLE: 1}, unsolved=1, read=6, total=6)
    page = _checked(qtbot, _Partly(first, rest))
    page.continue_button.click()
    idle(qtbot, page, lambda: page.check_complete)
    assert page.headline_label.text() == (
        "1 can't be put right here · 2 could not be read · 2 could not be reached"
    )


def test_the_number_adds_up_over_pause_and_continue(qtbot: Any) -> None:
    first = _found(unread=2, read=3, total=6, next_offset=3, cancelled=True)
    page = _checked(qtbot, _Partly(first, _found(unread=1, read=6, total=6)))
    # Paused: not finished, and what was not checked so far is named already.
    assert page.steps.fact(PAGE_REVIEW) == "Not finished"
    assert page.headline_label.text() == "2 not checked"
    page.continue_button.click()
    idle(qtbot, page, lambda: page.check_complete)
    assert page.left_open.unread == 3
    assert page.steps.fact(PAGE_REVIEW) == "3 not checked"
    assert page.steps.fact(PAGE_CHECK) == "3 read"


@pytest.mark.parametrize("whole", ["continue_replaces", "counts_whole"])
def test_a_service_that_counts_everything_each_time_is_not_added_up(qtbot: Any, whole: str) -> None:
    first = _found(unread=2, read=3, total=6, next_offset=3, cancelled=True)
    adapter = _Partly(first, _found(unread=3, read=6, total=6, counts_whole=True))
    if whole == "continue_replaces":
        adapter.outcomes[1] = replace(adapter.outcomes[1], counts_whole=False)
        adapter.continue_replaces = True  # type: ignore[attr-defined]
    page = _checked(qtbot, adapter)
    page.continue_button.click()
    idle(qtbot, page, lambda: page.check_complete)
    assert page.left_open.unread == 3


def test_load_more_never_loses_the_number_and_a_new_check_starts_at_none(qtbot: Any) -> None:
    page = _checked(
        qtbot,
        _Partly(
            _found(_change("a"), unread=2, more_available=True, next_offset=1),
            _found(_change("b")),
            _found(),
        ),
    )
    page.load_more_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 2)
    assert page.left_open.unread == 2
    page.audit_button.click()
    idle(qtbot, page, lambda: not page.rows)
    assert page.left_open.unread == 0 and page.steps.fact(PAGE_REVIEW) == "Nothing found"


# Which ones, and why -----------------------------------------------------------------------------


def test_the_page_lists_what_is_left_open_with_its_reason(qtbot: Any) -> None:
    held = replace(_unread("d"), unread=False, unsolved=True, left_out="held by a setting")
    page = _checked(qtbot, _Partly(_found(_change("a"), _change("b"), _unread("c"), held)))
    assert (page.left_open.unread, page.left_open.unsolved) == (1, 1)
    button = _view(page).shell.summary.open_button
    assert button.isVisible() and button.text() == "Show only what is left open"
    button.click()
    assert [row.key for row in _view(page).listed] == ["c", "d"]
    assert page.table.rowCount() == 2
    assert page.table.item(0, 2).text() == "Left out: could not be read"
    # The ticks of the others wait, and Apply can't change what is not shown.
    assert page.checked_rows() == [] and not page.apply_button.isEnabled()
    assert button.text() == "Show all results"
    button.click()
    assert page.table.rowCount() == 4 and len(page.checked_rows()) == 2


def test_only_unread_items_need_no_button(qtbot: Any) -> None:
    page = _checked(qtbot, _Partly(_found(_unread("a"), _unread("b"))))
    # The marked rows are counted although the tool gave no number.
    assert page.left_open.unread == 2 and page.table.rowCount() == 2
    assert not _view(page).shell.summary.open_button.isVisible()
    assert "nothing to change" not in _words(page)


def test_a_chip_that_hides_them_leaves_the_button(qtbot: Any) -> None:
    class _Chips(_Partly):
        filters = (*_CardTool.filters[:1], *_LabelTool.filters[:1])

    page = _checked(qtbot, _Chips(_found(_unread("a"), unread=5)))
    view = _view(page)
    assert page.table.rowCount() == 0  # the first chip lists only what can be repaired
    view.shell.summary.open_button.click()
    assert page.table.rowCount() == 1 and not view.shell.filters.isVisible()
    assert page._result_cap_note.text().startswith("Lists 1 of 5 results.")
    view.shell.summary.open_button.click()
    assert view.shell.filters.isVisible()


# After a write -----------------------------------------------------------------------------------


class _Writes(_LabelTool):
    """Synthetic: a repair that takes one of its two files."""

    filters = ()

    def audit(self, *args: Any, **kwargs: Any) -> AuditOutcome:
        return _found(_change("a"), _change("b"), _unread("c"), unread=1, read=9)

    def preview(
        self, service: _Service, rows: Sequence[ToolRow], *, query: Any = None
    ) -> PreviewOutcome:
        return super().preview(service, rows, query=query)


def test_after_a_write_the_number_stays(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), _Writes())
    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 3)
    apply(qtbot, page, ["a", "b"])
    assert page.current_step() == PAGE_DONE
    assert page.headline_label.text() == "1 not checked"
    assert page.steps.fact(PAGE_REVIEW) == "1 not checked"
    marks = _marks(page)
    assert marks[PAGE_CHECK] == marks[PAGE_REVIEW] == "partial"
    assert marks[PAGE_SCOPE] == marks[PAGE_APPLY] == "done"
    # The card says what was done, but not in green: a part of the scope is still open.
    assert _view(page).shell.outcome.property("outcome") == "neutral"


def test_what_a_write_left_in_doubt_is_not_checked(qtbot: Any) -> None:
    """Without a re-check nobody knows how a row stands that the write did not finish."""

    page, _specs = open_page(qtbot, service := _Service(), _Writes())
    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 3)
    service.fail = "apply"
    apply(qtbot, page, ["a", "b"])
    assert page.left_open.unread == 3
    assert page.headline_label.text() == "3 not checked"


# The saved check ---------------------------------------------------------------------------------

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def test_the_saved_check_keeps_the_number(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "saved.sqlite3")
    factory = create_session_factory(engine)
    seed_rows(engine, tmp_path, [{"relative": "Song.mp3"}])  # an empty Library is never "OK"
    with engine.begin() as connection:  # the song was there before the checks
        connection.execute(
            text("UPDATE library_checkup_file_clock SET changed_at = :at"),
            {"at": (NOW - timedelta(days=1)).isoformat()},
        )
    partly = ToolAuditRecord(NOW - timedelta(hours=2), 0, "2 not checked", unread=2)
    whole = ToolAuditRecord(NOW - timedelta(hours=2), 0, "Nothing to repair")
    stuck = replace(whole, summary="3 can't be put right here", unsolved=3)
    with factory.begin() as session:
        saved = ToolAuditRepository(session)
        saved.save("artist_names", partly)
        saved.save("credits", whole)
        saved.save("release_ids", stuck)
        with pytest.raises(ValueError, match="negative"):
            saved.save("credits", replace(whole, unread=-1))
    with factory() as session:
        records = ToolAuditRepository(session).load_all()
    assert (records["artist_names"].unread, records["credits"].unread) == (2, 0)
    assert [records[key].clear for key in ("artist_names", "credits", "release_ids")] == [
        False,
        True,
        False,
    ]
    states = read_tool_states(factory, now=NOW)
    assert (states["artist_names"].state, states["artist_names"].text) == ("ready", "2 not checked")
    assert states["credits"].text.startswith("OK")
    assert states["release_ids"].text == "3 can't be put right here"
    # The list of tools shows the same, and lets no group call it fine.
    facts = {key: row_facts(key, states[key], NOW) for key in ("artist_names", "release_ids")}
    assert [fact.badge.text for fact in facts.values() if fact.badge] == [
        "2 not checked",
        "3 can't be put right here",
    ]
    assert all(fact.attention for fact in facts.values())
    badge = group_badge(facts)
    assert badge is not None and badge.style != "applied"


def test_the_badge_counts_findings_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("beatneat.ui.tool_words.viewing_draft", lambda: True)
    both = audit_state(ToolAuditRecord(NOW, 4, "4 to repair · 2 not checked", unread=2), NOW)
    assert both.text == "4 to fix" and "2 not checked" in both.tooltip
    assert badge_words(both)[0] == "4 to fix"
    partly = audit_state(ToolAuditRecord(NOW, 0, "2 not checked", unread=2), NOW)
    assert badge_words(partly)[0] == "2 not checked"
    stuck = audit_state(ToolAuditRecord(NOW, 0, "3 stopped by a setting", unsolved=3), NOW)
    assert badge_words(stuck)[0] == "3 can't be put right here"


@pytest.mark.parametrize("translated", [False, True])
@pytest.mark.parametrize(
    ("counts", "text"),
    [
        ({}, "OK · 2 h ago"),
        ({"tracks_unreadable": 2}, "2 not checked"),
        ({"not_found": 3}, "3 not checked"),
        ({"tracks_unreadable": 2, "not_found": 3}, "5 not checked"),
    ],
)
def test_the_badge_never_calls_covers_fine_that_nobody_could_read(
    monkeypatch: pytest.MonkeyPatch, counts: dict[str, int], text: str, translated: bool
) -> None:
    monkeypatch.setattr("beatneat.ui.tool_words.viewing_draft", lambda: translated)
    read_at = NOW - timedelta(hours=2)
    label, tip = badge_words(_cover_facts_state(CoverFactsCoverage(8, 8, read_at, **counts), NOW))
    assert label == text
    # The time of the last read is said once: beside OK, or else in the tip.
    assert ("2 h ago" in tip) is bool(counts)
    waiting = _cover_facts_state(CoverFactsCoverage(6, 8, read_at, **counts), NOW)
    assert badge_words(waiting)[0] == "2 to read"


def test_the_check_up_does_not_call_it_clear(qtbot: Any) -> None:
    panel = LibraryCheckup(lambda: None, lambda _key: None)
    qtbot.addWidget(panel)
    panel.resize(1140, 680)
    panel.show()
    now = datetime.now(UTC)
    record = ToolAuditRecord(now, 0, "1,200 not checked", unread=1200)
    panel.show_results(
        {
            "artist_names": replace(audit_state(record, now), audit=record),
            "credits": replace(audit_state(None, now), audit=ToolAuditRecord(now, 0, "Fine.")),
            "release_ids": replace(
                audit_state(None, now), audit=ToolAuditRecord(now, 0, "Stuck.", unsolved=1)
            ),
        },
        plex_enabled=True,
    )
    assert len(panel._all_clear) == 1 and not panel._clear_banner.isVisible()
    row = panel._cards["artist_names"]
    assert (row.count.text(), row.what.text()) == ("1,200", "items not checked")
    assert row.accessibleName().startswith("1,200 items not checked. ")
    assert "Review" not in row.button.text()
    assert panel._cards["release_ids"].what.text() == "item that can't be put right there"


def test_the_list_of_tools_shows_it_after_the_check(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    adapter = _Partly(_found(unread=2, read=6))
    monkeypatch.setitem(tools_module.ADAPTERS, adapter.key, adapter)
    workspace = ToolsWorkspace(
        factory,
        lambda: _Service(),
        ToolsCallbacks(lambda _key: None, lambda _topic: None, lambda: None, lambda _key: None),
        plex_enabled=lambda: False,
        defer_reads=lambda: True,
        confirm=lambda _parent, _spec: True,
    )
    qtbot.addWidget(workspace)
    workspace.show()
    try:
        workspace.open_tool(adapter.key)
        page = workspace.run_page
        page.set_filter_values({"scope": "all"})
        page.audit_button.click()
        idle(qtbot, page, lambda: page._audit_summary is not None)
        with factory() as session:
            saved = ToolAuditRepository(session).load_all()[adapter.key]
        assert (saved.found, saved.unread, saved.summary) == (0, 2, "2 not checked")
    finally:
        workspace.shutdown()
