"""0.9.10: a measuring tool says what it did not measure, and what a write did that ended early.

The rule of the honest end: "Nothing found" only for a scope that was measured whole, and after a
write or an Undo that broke off the journal says what became of each file.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path, PureWindowsPath
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton
from tests.ui.measuring_pages import settle, tick
from tests.ui.test_v0910r_measuring_page import _MEASURE, _WRITE, _LengthPage, _name, _Songs

from beatneat.automation.measured_writes import FileWrite
from beatneat.config import UserSettings
from beatneat.ui import measuring_page as pages
from beatneat.ui.measuring_page import MeasurePlan
from beatneat.ui.measuring_parts import MeasureRow
from beatneat.ui.tool_changes import CHANGE_ROLE, CellNote
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW

_GONE_ON = "The background server may have gone on. Look in Activity."
_UNCONFIRMED = "Not known if it was changed. Look in Activity."


class _Journal(_Songs):
    """The songs, with a journal that knows what each write did. ``finds`` counts what a
    measurement reaches."""

    session_factory = None

    def __init__(self, total: int = 6) -> None:
        super().__init__(total=total)
        self.states: dict[str, FileWrite] = {}
        self.started: str | None = None
        self.readable = True
        self.at_once.discard(_WRITE)
        self.finds: dict[str, Any] = {
            "total": total,
            "potential_count": total,
            "measured": total,
            "completed_count": total,
        }
        self.results[_MEASURE] = lambda _arguments: dict(self.finds)

    def write(self, number: int, state: Any = "written", message: str = "") -> None:
        path = _name(number)
        if state == "written":
            self.written.add(path)
        self.states[path] = FileWrite(path, state, f"op-{path}", message)

    def _undo(self, arguments: dict[str, Any]) -> dict[str, Any]:
        answer = super()._undo(arguments)
        path = arguments["operation_id"].removeprefix("op-")
        self.states[path] = FileWrite(path, "undone", arguments["operation_id"])
        return answer


class _Page(_LengthPage):
    songs: _Journal

    def plan(self, *arguments: Any) -> MeasurePlan:
        plan = super().plan(*arguments)
        return MeasurePlan(
            {**plan.arguments, "confirmation_id": "plan"},
            plan.question,
            plan.left_out,
            plan.nothing,
        )


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("_POLL_MS", 10), ("_RETRY_MS", 10), ("_LOOK_SECONDS", 0.0)):
        monkeypatch.setattr(pages, name, value)


@pytest.fixture
def opened(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[_Page, _Journal]]:
    """Open the tool on made-up songs and measure them."""

    def make(
        service: _Journal | None = None, *, kind: type[_Page] = _Page, measure: bool = True
    ) -> tuple[_Page, _Journal]:
        service = service or _Journal()

        def files(
            _sessions: Any, _operation: str, confirmation: str, _paths: Any = None
        ) -> tuple[FileWrite, ...]:
            assert confirmation == "plan"
            if not service.readable:
                raise OSError("the database is busy")
            return tuple(service.states.values())

        monkeypatch.setattr(pages, "written_files", files)
        monkeypatch.setattr(pages, "writing_run", lambda *_asked: service.started)
        monkeypatch.setattr(
            pages,
            "is_undone",
            lambda _sessions, _operation, change: (
                service.states[change.removeprefix("op-")].state == "undone"
            ),
        )
        page = kind(service, confirm=lambda *_args: True)
        qtbot.addWidget(page)
        page.resize(1100, 760)
        page.show()
        page.open_selection([Path(_name(0))], UserSettings(), selection_count=1)
        settle(qtbot, page)
        if measure:
            page.summary.check_button.click()
            settle(qtbot, page, lambda: page.stage == "measuring" and bool(page.run))
            service.finish()
            settle(qtbot, page, lambda: page.has_readings)
        return page, service

    return make


def _card_buttons(page: _Page) -> dict[str, QPushButton]:
    return {
        button.text(): button
        for button in page.outcome.findChildren(QPushButton)
        if button.isVisible() and button.text()
    }


def _reasons(page: _Page) -> dict[str, str]:
    found = {}
    for place, row in enumerate(page.model.rows):
        cell = page.model.index(place, 3).data(CHANGE_ROLE)
        if isinstance(cell, CellNote):
            found[row.key] = cell.why
    return found


def _end(service: _Journal, status: str, error: str = "", *, resume: bool = False) -> None:
    """The last run ends without a list of what it did."""

    service.runs[service.last] |= {
        "status": status,
        "result": None,
        "error": {"message": error} if error else None,
        "controls": {"resume": resume, "cancel": resume},
    }


def _apply(qtbot: Any, page: _Page, service: _Journal) -> None:
    """Tick every song that can change and confirm the write, which then runs."""

    page.bar.all_button.click()
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: bool(service.called(_WRITE)), timeout=5_000)


# A write that ends early ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error", "says"),
    [
        ("failed", "The disk is full.", "The disk is full. Wrote 1 songs."),
        ("failed", "", "Writing stopped before it was finished. Wrote 1 songs."),
        ("interrupted", "", "Writing stopped before it was finished. Wrote 1 songs."),
        ("cancelled", "", "Cancelled. The changes already made stay made. Wrote 1 songs."),
    ],
)
def test_a_write_that_ends_early_shows_what_it_wrote(
    qtbot: Any, opened: Any, status: str, error: str, says: str
) -> None:
    page, service = opened()
    _apply(qtbot, page, service)
    # Song 0 is written, song 2 could not be, and the write never got to song 4.
    service.write(0)
    service.write(2, "failed", "The file is in use.")
    _end(service, status, error)
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.outcome.message_label.text() == says
    assert page.changes == {_name(0): f"op-{_name(0)}"} and page.bar.undo_button.isVisible()
    assert _reasons(page) == {_name(2): "The file is in use."}
    assert [row.key for row in page.chosen] == [_name(4)]  # untouched, so it keeps its tick
    shown: list[bool] = []
    page.activity_requested.connect(lambda: shown.append(True))
    _card_buttons(page)["View in Activity"].click()
    assert shown == [True]

    page.bar.undo_button.click()
    settle(qtbot, page, lambda: not page.changes)
    assert service.written == set() and page.outcome.message_label.text() == "Restored 1 file."


def test_a_write_that_wrote_nothing_says_so_only_when_the_journal_does(
    qtbot: Any, opened: Any
) -> None:
    page, service = opened()
    _apply(qtbot, page, service)
    _end(service, "cancelled")
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.outcome.message_label.text() == "Cancelled. No file was changed."
    assert len(page.chosen) == 3 and "View in Activity" in _card_buttons(page)

    service.calls.clear()
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: bool(service.called(_WRITE)), timeout=5_000)
    service.write(0, "failed", "The file is in use.")
    _end(service, "failed", "The disk is full.")
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.outcome.message_label.text() == "The disk is full. No file was changed."
    assert len(page.chosen) == 2

    service.calls.clear()
    service.readable = False
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: bool(service.called(_WRITE)), timeout=5_000)
    _end(service, "cancelled")
    settle(qtbot, page, lambda: page.stage == "review" and page.outcome.tone == "danger")
    assert page.outcome.message_label.text().endswith(_GONE_ON)
    assert "No file" not in page.outcome.message_label.text()
    # Nobody knows what became of them, so none is ticked for the next Apply.
    assert page.chosen == [] and set(_reasons(page).values()) == {_UNCONFIRMED}


def test_a_change_that_is_not_settled_or_was_undone_is_not_counted_as_made(
    qtbot: Any, opened: Any
) -> None:
    page, service = opened()
    _apply(qtbot, page, service)
    service.states[_name(0)] = FileWrite(_name(0), "unfinished", "")
    service.write(2, "undone")
    _end(service, "failed")
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.changes == {}
    assert page.outcome.message_label.text() == (
        "Writing stopped before it was finished. 1 in doubt: "
        f"{PureWindowsPath(_name(0)).name}. {_UNCONFIRMED}"
    )
    assert page.outcome.tone == "danger" and not page.bar.undo_button.isVisible()
    assert _reasons(page) == {_name(0): _UNCONFIRMED, _name(2): "The change was undone."}
    assert [row.key for row in page.chosen] == [_name(4)]


def test_an_interrupted_write_that_can_go_on_shows_what_it_did_so_far(
    qtbot: Any, opened: Any
) -> None:
    page, service = opened()
    _apply(qtbot, page, service)
    service.write(0)
    _end(service, "interrupted", resume=True)
    settle(qtbot, page, lambda: page.stage == "write_paused")
    assert page.outcome.message_label.text() == (
        "Writing stopped before it was finished. Wrote 1 songs."
    )
    assert page.run_line.continue_button.isVisible() and not page.bar.apply_button.isEnabled()
    assert "View in Activity" in _card_buttons(page)


# An answer that got lost ----------------------------------------------------------------------


def test_a_write_whose_start_was_not_answered_is_followed(qtbot: Any, opened: Any) -> None:
    page, service = opened()
    service.loses.add(_WRITE)
    service.started = "run-2"
    page.bar.all_button.click()
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: page.write_run.get("status") == "running", timeout=5_000)
    assert page.stage == "writing" and not page.outcome.isVisible()
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.outcome.message_label.text() == "Wrote 3 songs." and len(page.changes) == 3
    assert len(service.called(_WRITE)) == 1


def test_a_write_that_nobody_answers_for_is_not_called_unchanged(qtbot: Any, opened: Any) -> None:
    page, service = opened()
    service.loses.add(_WRITE)
    page.bar.all_button.click()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.outcome.tone == "danger")
    assert page.stage == "review" and page.outcome.message_label.text() == _GONE_ON
    assert "View in Activity" in _card_buttons(page)
    assert page.chosen == [] and len(_reasons(page)) == 3


def test_a_write_that_was_refused_says_why_and_keeps_the_ticks(
    qtbot: Any, opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, service = opened()

    def refuse(*_args: Any, **_options: Any) -> Any:
        raise ValueError("The preview expired.")

    monkeypatch.setattr(service, "submit_operation_run", refuse)
    page.bar.all_button.click()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.outcome.tone == "danger")
    assert page.outcome.message_label.text() == "The preview expired." and len(page.chosen) == 3


def test_an_undo_whose_answer_was_lost_is_read_from_the_journal(qtbot: Any, opened: Any) -> None:
    page, service = opened()
    _apply(qtbot, page, service)
    for number in (0, 2, 4):
        service.write(number)
    service.finish()
    settle(qtbot, page, lambda: len(page.changes) == 3)
    service.loses.add("review.undo")
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and not page.changes)
    assert page.outcome.message_label.text() == "Restored 3 files."
    assert page.outcome.tone == "ok" and service.written == set()


def test_an_undo_that_nobody_answers_for_keeps_its_undo(
    qtbot: Any, opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, service = opened()
    _apply(qtbot, page, service)
    for number in (0, 2):
        service.write(number)
    service.write(4, "failed")
    _end(service, "failed")
    settle(qtbot, page, lambda: len(page.changes) == 2)
    # The server goes away: it neither restores nor answers.
    service.answers["review.undo"] = lambda _arguments: None
    service.loses.add("review.undo")
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and page.outcome.tone == "danger")
    assert page.outcome.message_label.text() == _GONE_ON and len(page.changes) == 2

    # The same when a tool undoes them all in one run that breaks off.
    def broken(*_args: Any) -> Any:
        service.states[_name(0)] = FileWrite(_name(0), "undone", "")
        raise OSError("no answer in time")

    monkeypatch.setattr(page, "undo_changes", broken)
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 1)
    assert page.outcome.message_label.text() == f"Restored 1 file. {_GONE_ON}"


# What was not measured ------------------------------------------------------------------------

_WHOLE = {"total": 6, "potential_count": 6, "measured": 6, "completed_count": 6}


@pytest.mark.parametrize("scope", ["paths", "album", "folder", "library"])
@pytest.mark.parametrize(
    ("finds", "fact", "headline", "note", "why"),
    [
        (_WHOLE, "Nothing found", "6 tracks measured", "", "There is nothing to change."),
        (
            _WHOLE | {"measured": 4},
            "2 not checked",
            "4 tracks measured",
            "2 not checked",
            "Nothing to change in the 4 tracks that were measured.",
        ),
        (
            _WHOLE | {"measured": 0},
            "6 not checked",
            "0 tracks measured",
            "6 not checked",
            "No track could be measured.",
        ),
        (
            _WHOLE | {"unreadable_count": 1, "source_changed_count": 1, "unavailable_count": 1},
            "3 not checked",
            "3 tracks measured",
            "1 could not be read · 1 changed since the last scan · 1 could not be reached",
            "Nothing to change in the 3 tracks that were measured.",
        ),
        (
            _WHOLE | {"potential_count": 4, "measured": 4, "completed_count": 4},
            "2 not checked",
            "4 tracks measured",
            "2 are of a kind this tool can't measure",
            "Nothing to change in the 4 tracks that were measured.",
        ),
        # 0.9.10: the last scan could not reach a drive. A file that is gone is only named.
        (
            _WHOLE | {"out_of_reach_count": 3},
            "3 not checked",
            "6 tracks measured",
            "3 could not be reached",
            "Nothing to change in the 6 tracks that were measured.",
        ),
        (
            _WHOLE | {"gone_count": 2},
            "Nothing found",
            "6 tracks measured",
            "2 files are no longer there",
            "There is nothing to change.",
        ),
        # An earlier version did not count them, so nobody knows.
        (
            _WHOLE | {"out_of_reach_count": None},
            "0 found",
            "6 tracks measured",
            "",
            "No change is listed here.",
        ),
        # A tool that does not know its scope never says that nothing was found.
        ({}, "0 found", "6 tracks measured", "", "No change is listed here."),
    ],
    ids=["whole", "unread", "none", "changed", "before", "away", "gone", "uncounted", "unknown"],
)
def test_nothing_found_needs_every_track_of_the_scope(
    qtbot: Any,
    opened: Any,
    finds: dict[str, int],
    fact: str,
    headline: str,
    note: str,
    why: str,
    scope: str,
) -> None:
    service = _Journal()
    service.written = {_name(number) for number in (0, 2, 4)}  # nothing is left to change
    service.finds = finds
    page, _service = opened(service, measure=False)
    page.tracks.choose(scope)
    page.tracks.album.setText("Paper Moons")
    page.tracks.folder.setText("D:/Music")
    settle(qtbot, page)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: page.stage == "measuring" and bool(page.run))
    service.finish()
    settle(qtbot, page, lambda: page.has_readings)
    assert page.steps.fact(PAGE_REVIEW) == fact
    assert page.summary.headline_label.text() == headline
    assert note in page.summary.note_label.text()
    assert page.bar.why_label.text() == why
    # Both steps get their green check only when all is well.
    well = fact == "Nothing found"
    assert page.steps.partial == (frozenset() if well else {PAGE_CHECK, PAGE_REVIEW})
    if finds:
        read = headline.split()[0]
        assert page.steps.fact(PAGE_CHECK) == f"{read} read"


# The list and Apply ---------------------------------------------------------------------------


@pytest.mark.parametrize("read", [6, 4])
def test_a_write_ends_green_only_when_nothing_is_left_open(
    qtbot: Any, opened: Any, read: int
) -> None:
    service = _Journal()
    service.finds = _WHOLE | {"measured": read}
    page, _service = opened(service)
    assert page.steps.fact(PAGE_REVIEW) == ("3 found" if read == 6 else "3 found · 2 not checked")
    _apply(qtbot, page, service)
    service.finish()
    settle(qtbot, page, lambda: len(page.changes) == 3)
    assert page.outcome.tone == ("ok" if read == 6 else "neutral")
    assert bool(page.steps.partial) == (read != 6)


def test_apply_is_off_while_the_list_is_read_again(qtbot: Any, opened: Any) -> None:
    gate = Event()
    gate.set()

    class _Slow(_Page):
        page_rows = 2

        def read_rows(self, *asked: Any) -> Any:
            assert gate.wait(10)
            return super().read_rows(*asked)

    page, _service = opened(_Journal(12), kind=_Slow)
    settle(qtbot, page, lambda: len(page.ready_rows) == 6)
    page.bar.all_button.click()
    assert page.bar.apply_button.isEnabled()
    page.rounded.click()
    # From the click on: the list shows what the other choice said.
    assert not page.bar.apply_button.isEnabled()
    assert page.bar.why_label.text() == "Listing the readings…"
    page.apply()
    assert page.stage == "review"
    gate.clear()
    qtbot.waitUntil(lambda: page._reader.busy, timeout=5_000)
    assert not page.bar.apply_button.isEnabled()
    gate.set()
    settle(qtbot, page, lambda: len(page.ready_rows) == 6)
    assert page.bar.apply_button.isEnabled()


def test_apply_is_off_while_other_tracks_are_chosen(qtbot: Any, opened: Any) -> None:
    page, service = opened()
    page.bar.all_button.click()
    page.change_button.click()
    page.tracks.choose("library")
    settle(qtbot, page)
    assert not page.bar.apply_button.isEnabled()
    assert page.bar.why_label.text() == (
        "You chose other tracks. Measure them, or go back to the tracks in the list."
    )
    page.apply()
    assert page.stage == "review" and service.called(_WRITE) == []
    page.tracks.choose("paths")
    settle(qtbot, page)
    assert page.bar.apply_button.isEnabled() and len(page.chosen) == 3

    # Readings of an earlier measurement are not about what the settings say.
    _earlier(service, {"album": "Paper Moons"}, "completed")
    page.open_latest()
    settle(qtbot, page, lambda: page.scope_text() == "Album Paper Moons" and page.has_readings)
    page.change_button.click()
    page.bar.all_button.click()
    assert page.bar.apply_button.isEnabled()
    page.tracks.choose("folder")
    assert not page.bar.apply_button.isEnabled()
    page.tracks.choose("album")
    page.tracks.album.setText("Paper Moons")
    assert page.bar.apply_button.isEnabled()


def test_readings_that_could_not_be_listed_are_listed_on_request(
    qtbot: Any, opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, service = opened()
    page.bar.all_button.click()
    rows = service.rows
    monkeypatch.setattr(service, "rows", lambda *_asked: 1 / 0)
    page.rounded.click()
    settle(qtbot, page, lambda: page.outcome.tone == "danger")
    assert not page.bar.apply_button.isEnabled()
    monkeypatch.setattr(service, "rows", rows)
    _card_buttons(page)["Try again"].click()
    settle(qtbot, page, lambda: len(page.ready_rows) == 3)
    assert page.bar.apply_button.isEnabled() and len(page.chosen) == 3


def test_a_tick_stays_with_the_change_it_was_given_for(qtbot: Any, opened: Any) -> None:
    class _Bound(_Page):
        def proposal(self, row: MeasureRow) -> object:
            return row.text(1)

    page, _service = opened(_Journal(200), kind=_Bound)
    tick(page, "00000 Song.mp3", "00122 Song.mp3")
    page.rounded.click()  # song 0 stays at 0, song 122 becomes 2
    settle(qtbot, page)
    assert [row.key for row in page.chosen] == [_name(0)]
    page.rounded.click()
    settle(qtbot, page)
    assert [row.key for row in page.chosen] == [_name(0)]  # it does not come back by itself


def test_apply_waits_for_a_count_and_the_count_goes_on(qtbot: Any, opened: Any) -> None:
    page, service = opened()
    gate = Event()
    counted: list[int] = []
    fine = page.count

    def slow(asked: Any, request: Any) -> Any:
        counted.append(1)
        assert gate.wait(10)
        return fine(asked, request)

    page.count = slow
    page.change_button.click()
    page.bar.all_button.click()
    page.settings_changed()
    qtbot.waitUntil(lambda: page._runner.phase == "count", timeout=5_000)
    page.bar.apply_button.click()
    gate.set()
    qtbot.waitUntil(lambda: bool(service.called(_WRITE)), timeout=5_000)
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review" and page._counted is not None)
    assert len(counted) == 2


# Leaving --------------------------------------------------------------------------------------


@pytest.mark.parametrize("plan_fails", [False, True])
def test_leaving_the_page_gives_the_plan_up(qtbot: Any, opened: Any, plan_fails: bool) -> None:
    page, service = opened()
    asked: list[Any] = []
    page._confirm = lambda _page, spec: asked.append(spec) or True
    page.hold.clear()
    page.bar.all_button.click()
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: page.stage == "planning", timeout=5_000)
    if plan_fails:
        page.changed = None  # the plan breaks
    page.hide()
    page.hold.set()
    settle(qtbot, page, lambda: page.stage == "review")
    page.show()
    assert asked == [] and service.called(_WRITE) == [] and len(page.chosen) == 3
    assert page.outcome.message_label.text() == (
        "Nothing was changed, because you left this tool while the change was planned."
    )
    page.changed = {}
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: bool(service.called(_WRITE)), timeout=5_000)
    assert len(asked) == 1


# Earlier readings -----------------------------------------------------------------------------


def _earlier(service: _Journal, scope: Any, status: str, ended: str = "") -> str:
    service.operation_runs.background = True
    run = service.submit_operation_run(_MEASURE, {"scope": scope}, transport="desktop")
    service.finish(status=status, finished_at=ended or None)
    return str(run["run_id"])


def test_the_last_good_readings_open_with_their_date(qtbot: Any, opened: Any) -> None:
    page, service = opened(measure=False)
    _earlier(service, {"album": "Paper Moons"}, "completed", "2026-01-01T12:00:00+00:00")
    _earlier(service, {"album": "Tin Birds"}, "cancelled")
    _earlier(service, {"album": "Tin Birds"}, "failed")
    page.latest_button.click()
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.scope_text() == "Album Paper Moons"
    assert "Measured 2026-01-01" in page.summary.note_label.text()
    assert not page.outcome.isVisible()


def test_a_newer_paused_measurement_is_offered_beside_the_last_good_one(
    qtbot: Any, opened: Any
) -> None:
    page, service = opened(measure=False)
    _earlier(service, {"album": "Paper Moons"}, "completed")
    newer = _earlier(service, {"album": "Tin Birds"}, "paused")
    service.runs[newer]["controls"] = {"resume": True, "cancel": True}
    page.latest_button.click()
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.outcome.message_label.text() == "A newer measurement is not finished."
    _card_buttons(page)["Open it"].click()
    settle(qtbot, page, lambda: page.stage == "paused")
    assert page.scope_text() == "Album Tin Birds" and page.run_line.continue_button.isVisible()


# A small window -------------------------------------------------------------------------------


@pytest.mark.parametrize("stage", ["measuring", "paused"])
def test_progress_and_its_buttons_stay_in_sight_in_a_small_window(
    qtbot: Any, opened: Any, stage: str
) -> None:
    page, service = opened(measure=False)
    wide = page.WIDE_LETTERS * page.fontMetrics().averageCharWidth()
    page.resize(wide - 40, 480)
    qtbot.waitUntil(lambda: not page._settle_bench.isActive(), timeout=5_000)
    assert page.settings_card.isVisible() and not page._beside
    page.summary.check_button.click()
    settle(qtbot, page, lambda: page.stage == "measuring" and bool(page.run))
    if stage == "paused":
        page.run_line.pause_button.click()
        settle(qtbot, page, lambda: page.stage == "paused")
        assert page.change_button.isVisible()  # the settings are one click away
    assert not page.settings_card.isVisible()
    buttons: Sequence[QPushButton] = (
        page.run_line.continue_button if stage == "paused" else page.run_line.pause_button,
        page.run_line.cancel_button,
    )
    for button in buttons:
        assert button.isVisible() and not button.visibleRegion().isEmpty()
    page.resize(wide + 40, 760)
    qtbot.waitUntil(lambda: page.settings_card.isVisible(), timeout=5_000)
    service.finish()


def test_a_write_whose_server_is_gone_ends_with_what_the_journal_knows(
    qtbot: Any, opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, service = opened()
    _apply(qtbot, page, service)
    settle(qtbot, page)
    service.write(0)
    silent = "The background server doesn't answer"

    def from_database(**run: Any) -> None:
        # What ``ServerRuns.get_operation_run`` gives while the server is away.
        told = {**service.runs[service.last], "from_database": True, **run}
        monkeypatch.setattr(service, "get_operation_run", lambda _run_id: told)

    # Its process still lives: the page shows how far it is, and that the server is silent.
    from_database(progress={"done": 1, "total": 3, "percent": 33})
    qtbot.waitUntil(lambda: page.run_line.note_label.text().startswith(silent), timeout=5_000)
    assert page.stage == "writing" and page.run_line.progress_bar.value() == 33
    from_database(status="interrupted", controls={"resume": False})
    settle(qtbot, page, lambda: page.stage == "review")
    assert list(page.changes) == [_name(0)] and page.outcome.tone == "danger"


# Keyboard -------------------------------------------------------------------------------------


def test_everything_is_reached_by_keyboard_in_the_order_of_the_page(
    qtbot: Any, opened: Any
) -> None:
    page, service = opened()
    page.show()  # as when the person comes back to the tool
    page.table.setFocus()

    def tab() -> str:
        qtbot.keyClick(page.window().focusWidget(), Qt.Key.Key_Tab)
        return str(page.window().focusWidget().objectName())

    walk = [tab() for _step in range(12)]
    order = ("AllButton", "BackButton", "measureChangeButton", "toolPageChip", "measureTable")
    places = [next(at for at, name in enumerate(walk) if name.endswith(end)) for end in order]
    assert places == sorted(places)

    page.table.setFocus()
    page.table.selectRow(0)
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert [row.key for row in page.chosen] == [_name(0)]
    page.bar.apply_button.setFocus()
    qtbot.keyClick(page.bar.apply_button, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: bool(service.called(_WRITE)), timeout=5_000)
    service.write(0)
    service.finish()
    settle(qtbot, page, lambda: bool(page.changes))
    # The button that had the focus is off now; the focus stays on the page.
    assert page.isAncestorOf(page.window().focusWidget())
    page.bar.undo_button.setFocus()
    qtbot.keyClick(page.bar.undo_button, Qt.Key.Key_Space)
    settle(qtbot, page, lambda: not page.changes)
