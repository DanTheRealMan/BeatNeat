"""0.8.64: Owned and played's Plex controls and By year played.

Read plays from Plex now, Read all plays again (0.8.64, review T1011d), the line saying when
Plex's plays were read ("Plex plays read 3 h ago"), the choice of whose plays count (Everyone
or one account; generic names) and the By year played switch, on the synthetic source with a
fake control (no Plex, no network). Review T1016f: a plays cache that can't be read just now is
not called never read.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from PySide6.QtCore import Qt

from beatneat.application.genre_history.models import OwnedReleaseYear
from beatneat.db.plex_plays import PlexPlaysUnreadable
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.ui.genres_extras import (
    EVERYONE_TEXT,
    IDLE_POLL_MS,
    OwnedPlayedFigure,
    OwnedPlayedView,
    PlayedByYearFigure,
)
from beatneat.ui.genres_release_strip import ReleaseTotals, release_pick
from beatneat.ui.genres_time_section import GenresTimeSection
from beatneat.ui.genres_time_source import SyntheticGenresSource


class FakeControl:
    """A control whose read finishes after the next status (as a background read does)."""

    def __init__(self) -> None:
        self.reads = 0
        self.again = 0
        self.statuses = 0
        self.last_attempt: dict[str, Any] | None = None
        self.again_progress = False
        self.reading = False
        self.read_at: str | None = "2026-12-04T09:00:00+00:00"
        self.configured = True

    def status(self) -> Mapping[str, Any]:
        self.statuses += 1
        document: dict[str, Any] = {
            "configured": self.configured,
            "reading": self.reading,
            "reading_elsewhere": False,
            "progress": ({"tracks": 2_000, "again": self.again_progress} if self.reading else {}),
            "read_at": self.read_at,
            "read_ago": "3 h ago",
            "accounts": [
                {"name": "Listener A", "yours": True},
                {"name": "Listener B", "yours": False},
            ],
            "default_account": "",
            "last_attempt": self.last_attempt,
        }
        if self.reading:
            # The read publishes before the next status.
            self.reading = False
            self.read_at = "2026-12-04T12:00:00+00:00"
        return document

    def read_now(self) -> Mapping[str, Any]:
        self.reads += 1
        self.reading = True
        return {"status": "started", "message": "Reading plays from Plex.", "plays": self.status()}

    def read_all_again(self) -> Mapping[str, Any]:
        self.again += 1
        self.reading = self.again_progress = True
        return {
            "status": "started",
            "message": "Reading all plays from Plex again.",
            "plays": self.status(),
        }


class Source(SyntheticGenresSource):
    def __init__(self, control: FakeControl | None) -> None:
        super().__init__(scale=20_000)
        self.plays_control = control


def _section(qtbot: Any, control: FakeControl | None) -> GenresTimeSection:
    section = GenresTimeSection(Source(control), background=lambda: False)
    qtbot.addWidget(section)
    section.resize(1300, 900)
    section.show()
    qtbot.waitExposed(section)
    section.shown()
    section.show_view("played")
    return section


def _last(section: GenresTimeSection) -> str:
    """The last plays figure the section asked for."""

    calls = [call for call in section.source.calls if call.startswith(("owned", "years"))]
    return calls[-1] if calls else ""


def _view(section: GenresTimeSection) -> OwnedPlayedView:
    card = section.card("played")
    assert card is not None and isinstance(card.content, OwnedPlayedView)
    return card.content


def test_the_freshness_line_and_the_accounts(qtbot: Any) -> None:
    control = FakeControl()
    section = _section(qtbot, control)
    view = _view(section)
    assert view.controls.isVisibleTo(section)
    assert view.freshness.text() == "Plex plays read 3 h ago."
    assert view.read_button.text() == "Read plays from Plex now"
    assert view.read_button.isEnabled() and view.read_button.minimumHeight() >= 24
    assert view.account_box.accessibleName() == "Whose plays"
    assert [view.account_box.itemText(i) for i in range(view.account_box.count())] == [
        EVERYONE_TEXT,
        "Listener A",
        "Listener B",
    ]
    # Before a choice the figure counts the setting's account.
    assert view.account() is None and _last(section) == "owned"
    view.account_box.setCurrentIndex(2)
    assert view.account() == "Listener B"
    assert _last(section) == "owned:Listener B"
    assert view.chart.has_figure()
    view.account_box.setCurrentIndex(0)
    assert view.account() == "" and _last(section) == "owned:"


def test_read_plays_from_plex_now_reads_and_shows_the_new_figure(qtbot: Any) -> None:
    control = FakeControl()
    section = _section(qtbot, control)
    view = _view(section)
    before = len(section.source.calls)
    qtbot.mouseClick(view.read_button, Qt.MouseButton.LeftButton)
    assert control.reads == 1
    assert view._poll.isActive()
    assert "Reading plays from Plex" in view.freshness.text()
    assert not view.read_button.isEnabled()
    view.refresh_status()  # the poll: the read was published meanwhile
    # Shown and idle: a slower check goes on (a read the schedule publishes shows too).
    assert view._poll.isActive() and view._poll.interval() == IDLE_POLL_MS
    assert view.freshness.text() == "Plex plays read 3 h ago."
    assert view.read_button.isEnabled()
    # A new read reads the figure again.
    assert len(section.source.calls) > before and _last(section) == "owned"


def test_read_all_plays_again_reads_and_says_when_it_kept_the_plays(qtbot: Any) -> None:
    control = FakeControl()
    view = _view(_section(qtbot, control))
    assert view.again_button.text() == "Read all plays again"
    assert view.again_button.accessibleName() == "Read all plays again"
    assert "stays counted until you do this" in view.again_button.toolTip()
    assert view.again_button.isEnabled() and view.again_button.minimumHeight() >= 24
    control.reading = True  # the status the click shows comes while the read runs
    control.again_progress = True
    control.read_at = "2026-12-04T09:00:00+00:00"
    qtbot.mouseClick(view.again_button, Qt.MouseButton.LeftButton)
    assert control.again == 1 and control.reads == 0
    assert view._poll.isActive()
    assert not view.again_button.isEnabled() and not view.read_button.isEnabled()
    # Two lists that did not agree: the plays already read stay, and the line says so.
    control.last_attempt = {
        "status": "kept",
        "message": "Read all plays again kept the plays already read: synthetic reason.",
    }
    view.refresh_status()
    assert view.again_button.isEnabled() and view.read_button.isEnabled()
    assert view.freshness.text() == (
        "Plex plays read 3 h ago. Read all plays again kept the plays already read: "
        "synthetic reason."
    )


def test_reading_all_plays_again_says_so_while_it_runs(qtbot: Any) -> None:
    control = FakeControl()
    view = _view(_section(qtbot, control))
    control.reading = control.again_progress = True
    view._apply({**control.status(), "reading": True})
    assert view.freshness.text() == (
        "Reading all plays from Plex again… 2,000 tracks so far. "
        "Available when the current Plex plays read finishes."
    )


def test_without_plex_the_line_says_so_and_without_a_control_it_is_hidden(qtbot: Any) -> None:
    control = FakeControl()
    control.configured = False
    view = _view(_section(qtbot, control))
    assert view.freshness.text() == "Plex is not set up, so no Plex plays are read."
    assert not view.read_button.isEnabled()
    hidden = _view(_section(qtbot, None))
    assert not hidden.controls.isVisibleTo(hidden) and hidden.chart.has_figure()


def test_by_year_played(qtbot: Any) -> None:
    section = _section(qtbot, FakeControl())
    view = _view(section)
    section.set_basis("played")
    assert _last(section) == "years"
    figure = view.chart.figure
    assert isinstance(figure, PlayedByYearFigure)
    assert figure.years[0] > figure.years[-1]  # newest first
    targets = view.chart.targets()
    assert targets and all(target.pick is not None for target in targets)
    # The first line is what you own; the years follow; No dates last.
    assert {target.row for target in targets} == set(range(len(figure.years) + 2))
    index = next(i for i, t in enumerate(targets) if t.row == 1)
    assert f"of the plays in {figure.years[0]}" in view.chart.tooltip_html(index)
    assert "of the tracks you own" in view.chart.tooltip_html(0)
    last = next(i for i, t in enumerate(targets) if t.row == len(figure.years) + 1)
    assert "without a date" in view.chart.tooltip_html(last)
    model = view.chart.table_model()
    assert model.headings[:2] == ("Year", "Plays")
    assert [row[0][0] for row in model.rows][:2] == ["You own", str(figure.years[0])]
    assert model.rows[-1][0][0] == "No dates"
    assert "No dates" in view.chart.describe()
    card = section.card("played")
    assert card is not None and "No dates" in card.figure_note.text()
    section._picked(targets[index].pick, False)
    assert section.selection.keys() == {targets[index].pick.key}
    # Back to all time; an account choice reads the year figure for that account.
    view.account_box.setCurrentIndex(1)
    assert _last(section) == "years:Listener A"
    section.set_basis("original")
    assert _last(section) == "owned:Listener A"
    assert view.chart.grab().toImage().isNull() is False
    assert section.source.owned_played(AnalyticsFilters(), "families").rows


def test_the_table_offers_the_marks_of_the_chart(qtbot: Any) -> None:
    section = _section(qtbot, FakeControl())
    section.set_basis("played")
    chart = _view(section).chart
    model = chart.table_model()
    shown = [(target.row, target.pick.label) for target in chart.targets() if target.pick]
    assert shown and model.picks
    for row, label in shown:
        assert any(pick is not None and pick.label == label for pick in model.picks[row])


def test_an_open_view_shows_a_read_published_elsewhere(qtbot: Any) -> None:
    control = FakeControl()
    section = _section(qtbot, control)
    view = _view(section)
    before = len(section.source.calls)
    assert view._poll.isActive()
    view._poll.setInterval(15)
    control.read_at = "2026-12-04T13:00:00+00:00"  # the schedule or the other process read
    qtbot.waitUntil(lambda: len(section.source.calls) > before, timeout=2000)
    view.hide()
    assert not view._poll.isActive()


class UnreadablePlays(Source):
    """A source whose Plex plays cache can't be read just now (review T1016f)."""

    def __init__(self, control: FakeControl | None) -> None:
        super().__init__(control)
        self.unreadable = True

    def played_in_problem(self, account: str | None = None) -> str:
        if self.unreadable:
            raise PlexPlaysUnreadable("synthetic plays cache unreadable")
        return "Plex plays have not been read yet."


def test_an_unreadable_plays_cache_is_not_called_never_read(qtbot: Any) -> None:
    control = FakeControl()
    control.read_at = None  # the status can't name a read either
    section = GenresTimeSection(UnreadablePlays(control), background=lambda: False)
    qtbot.addWidget(section)
    section.resize(1300, 900)
    section.show()
    qtbot.waitExposed(section)
    section.shown()
    section.show_view("played")
    view = _view(section)
    assert "couldn't be read" in view.freshness.text()
    assert "not been read yet" not in view.freshness.text()
    # Readable again (and still never read): the line says so at the next status.
    section.source.unreadable = False
    view.refresh_status()
    assert view.freshness.text() == "Plex plays have not been read yet."


def test_release_year_table_selects_the_same_family_as_the_map(qtbot: Any) -> None:
    source = SyntheticGenresSource(scale=20_000)
    figure = source.owned_played(AnalyticsFilters(), "families")
    assert isinstance(figure, OwnedPlayedFigure)
    row = replace(figure.rows[0], played_tracks=1)
    release = OwnedReleaseYear(1990, row.key, 1.0, 1.0, 1.0, 2, 1, (7,))
    view = OwnedPlayedView()
    qtbot.addWidget(view)
    view.resize(980, 620)
    view.show()
    totals = ReleaseTotals(2, 1, 1.0, (), (7,))
    pick = release_pick(row, "1990-1990", totals, played=False)
    view.set_figure(
        replace(
            figure,
            rows=(row, *figure.rows[1:]),
            release_years=(release,),
            release_picks={(1990, row.key): pick},
        )
    )
    view.set_release_mode("owned")
    view.chart.set_table_kind("years")
    map_pick = view.strip.targets()[0].pick
    table_pick = view.chart.table_model().picks[0][1]
    assert map_pick is not None and table_pick == map_pick
    assert map_pick.detail.startswith("1 played at least once")


def test_plays_note_is_readable_above_the_chart_at_1080(qtbot: Any) -> None:
    section = _section(qtbot, None)
    section.resize(1080, 680)
    card = section.card("played")
    assert card is not None
    card.set_figure_note("12 plays in the selected library have no date.")
    qtbot.waitUntil(card.figure_note.isVisible)
    assert card.figure_note.geometry().bottom() < card.body.geometry().top()
