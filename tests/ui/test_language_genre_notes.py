"""Genre explorer messages belong to the view. Supplied notes and drill data stay intact."""

from __future__ import annotations

import html
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from pytestqt.qtbot import QtBot

from beatneat.application.genre_history.models import (
    GenreDataVersion,
    GenreSeries,
    OwnedPlayed,
    PlaysSourceInfo,
)
from beatneat.application.genre_history.played_years import PlayedByYear, range_note
from beatneat.application.genre_history.plays import unread_note
from beatneat.domain.genre_marks import YearSpan
from beatneat.messages import display_date, display_number, load_catalog, using_catalog
from beatneat.ui import review_messages as msg
from beatneat.ui.genres_time_charts import LifecycleChart, StreamChart
from beatneat.ui.genres_time_data import owned_from, plays_note, timeline_from, years_from

_VERSION = GenreDataVersion(
    "sample", (), "split", "when_alone", datetime(2025, 1, 1, tzinfo=UTC), 1, 0
)
_SPAN = YearSpan(2001, 2012, "played")


def test_german_chart_help_uses_the_same_form_of_address() -> None:
    with using_catalog(load_catalog("de")):
        assert msg.GRELATIONS_TREE_ROOT() == "Ihre Bibliothek"
        assert "Ihre Musik" in msg.GCARDS_OWN_TITLE()
        assert "Sie" in msg.GCARDS_READ()
        assert "Sie" in msg.GCARDS_REREAD_HELP()


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_empty_line_chart_uses_the_same_message_as_the_stream(qtbot: QtBot, lang: str) -> None:
    with using_catalog(load_catalog(lang)):
        lines, stream = LifecycleChart(), StreamChart()
        qtbot.addWidget(lines)
        qtbot.addWidget(stream)
        assert lines.empty_text() == stream.empty_text() != "No genres to show for these filters."


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_played_notes_preserve_period_and_unknown_text(lang: str) -> None:
    when = "Plays since 3 April 2024."
    none = "No dated plays match the selected period and filters."
    original = OwnedPlayed(
        "family", None, (), 0, 0, (), "sum", (), _VERSION, note=f"{when} {none}", period_note=when
    )
    years = PlayedByYear(
        "family",
        None,
        (),
        (),
        (),
        {},
        0,
        0,
        0,
        (),
        {},
        {},
        "sum",
        (),
        _VERSION,
        note=f"{when} {none} 1,234 plays in the selected library have no date.",
        period_note=when,
    )
    assert owned_from(original).note == original.note
    assert years_from(years).note == years.note
    with using_catalog(load_catalog(lang)):
        owned = owned_from(original)
        shown = years_from(years)
        assert (
            display_date(date(2024, 4, 3)) in owned.note
            and owned.period_note == shown.period_note == when
        )
        assert "Plays since" not in owned.note and none not in owned.note
        assert shown.note.startswith(owned.note + " ") and "no date" not in shown.note
        assert display_number(1234) in shown.note
        for text in (
            "External reply {n}.",
            none + " Server: {n}..",
            "1,,2 plays in the selected library have no date.",
        ):
            assert years_from(replace(years, note=text)).note == text
    assert years_from(years).note == years.note


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_range_and_unread_notes_keep_exact_years_and_programs(lang: str) -> None:
    source = PlaysSourceInfo("plex", "Plex {n}", 0, 0, unreadable=True)
    note = f"{range_note(_SPAN)} {unread_note([source])}"
    original = OwnedPlayed(
        "family", None, (), 0, 0, (source,), "sum", (), _VERSION, span=_SPAN, note=note
    )
    empty = replace(
        original, sources=(), note=f"{range_note(_SPAN)} No plays have a date in {_SPAN.text()}."
    )
    with using_catalog(load_catalog(lang)):
        failed = owned_from(original)
        assert failed.unreadable and "Plex {n}" in failed.note
        assert "could not be read" not in failed.note
        missing = owned_from(empty)
        assert not missing.unreadable and "No plays" not in missing.note
        for shown in (failed, missing):
            assert (
                "2001" in shown.note and "2012" in shown.note and "Only the plays" not in shown.note
            )
        extra = note + " Extra explanation."
        assert owned_from(replace(original, note=extra)).note == extra


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_play_notes_keep_program_names_and_custom_messages(lang: str) -> None:
    daily = PlaysSourceInfo(
        "kodi", "Kodi {x}", 0, 0, note="No daily copy of Kodi {x}'s plays has been made yet."
    )
    plex = PlaysSourceInfo("plex", "Plex", 0, 0, note="Plex plays have not been read yet.")
    with using_catalog(load_catalog(lang)):
        text = plays_note([plex, daily], "highest")
        assert "Kodi {x}" in text and "No daily copy" not in text
        assert msg.GCARDS_NOT_YET() in text
        custom = "Server {x}: Plex plays have not been read yet."
        assert custom in plays_note([replace(plex, note=custom)], "sum")


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_no_dates_timeline_and_breakdown_keep_the_source_counts(lang: str) -> None:
    series = GenreSeries(
        "family",
        "year",
        "plays",
        "played",
        "split",
        None,
        (),
        (),
        {},
        (),
        (),
        {},
        {},
        {},
        0,
        0,
        0,
        (),
        _VERSION,
        span=_SPAN,
        note=(
            "Only the plays of 2001 to 2012 are counted. No plays have a date to place them "
            "at the year they were played. 1,500 plays have no date and are not drawn: "
            "JRiver and Kodi keep totals only, and Plex has no date for your plays from "
            "before it started keeping history."
        ),
    )
    source = PlaysSourceInfo("kodi", "Music {n}", 2, 1500)
    years = PlayedByYear(
        "family",
        None,
        (),
        (),
        (),
        {},
        1500,
        1500,
        2,
        (source,),
        {},
        {"kodi": 1500},
        "sum",
        (),
        _VERSION,
        note=(
            "1,500 plays have no date (Music {n} 1,500) and are shown under No dates: "
            "JRiver and Kodi keep totals only, and Plex has no date for your plays from "
            "before it started keeping history."
        ),
    )
    assert timeline_from(series).display_note == series.note
    with using_catalog(load_catalog(lang)):
        timeline = timeline_from(series).display_note
        assert "Only the plays" not in timeline and "2001" in timeline and "2012" in timeline
        assert "No plays" not in timeline
        breakdown = years_from(years).note
        assert "Music {n}" in breakdown
        for note in (timeline, breakdown):
            assert "plays have no date" not in note and display_number(1500) in note
        changed = replace(years, note=years.note.replace("1,500", "9,999"))
        assert changed.note in years_from(changed).note


def test_long_legend_names_fit_without_losing_the_full_text(qtbot: QtBot) -> None:
    from PySide6.QtGui import QColor, QFontMetricsF

    from beatneat.ui.genres_time_section import GenreLegend

    legend = GenreLegend()
    qtbot.addWidget(legend)
    font = legend.font()
    font.setPointSize(17)
    legend.setFont(font)
    legend.resize(250, 200)
    name = "Jazz & Blues " * 10 + "Live"
    entries = [(name, QColor("green"), True), ("Blues", QColor("blue"), False)]
    legend.set_entries(entries)
    assert legend.entries() == entries and name in legend.accessibleName()
    assert name in html.unescape(legend.toolTip())
    assert legend._rows(250)[0][0][-1] <= 250
    assert QFontMetricsF(font).horizontalAdvance(name) > 250
    assert not legend.grab().isNull()
    legend.set_entries(entries[1:])
    assert name not in legend.toolTip()


def test_known_plex_audience_and_errors_do_not_translate_account_names() -> None:
    from beatneat.application.plex_plays import whose_note

    all_accounts = PlaysSourceInfo("plex", "Plex", 2, 5, note=whose_note(""))
    name = "Everyone {n}."
    personal = replace(all_accounts, note=whose_note(name))
    with using_catalog(load_catalog("de")):
        assert "Plex Home" in plays_note([all_accounts], "sum")
        assert "Plex plays for" not in plays_note([all_accounts], "sum")
        # Ambiguous account messages without a separate account ID stay as supplied.
        assert name in plays_note([personal], "sum")
