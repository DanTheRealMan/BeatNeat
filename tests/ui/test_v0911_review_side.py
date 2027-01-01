"""Review's list on the left (0.9.11): one box for each group, what has nothing is left out,
nothing moves."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QCheckBox, QWidget
from tests.ui.test_v0858_review_workbench import _library, _window

from beatneat.application.review_facets import ReviewDynamic, ReviewFacets, totals_for
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.saved_view_repository import SavedViewRepository
from beatneat.db.ui_state_repository import REVIEW_RAIL_KEY, ReviewRailStateRepository
from beatneat.domain.saved_views import ReviewViewLayout, SavedViewInput
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_facets import GROUPS
from beatneat.ui.review_queue_controller import _review_dynamic
from beatneat.ui.review_rail import (
    RAIL_ALONE_WIDTH,
    RAIL_BOX_WIDTH,
    RAIL_WIDTH,
    ReviewFiltersRail,
)
from beatneat.ui.review_workspace import ReviewWorkspace
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

# What a large library has: some entries with nothing, some with six digits.
_TOTALS = {
    "queue:strong": 148213,
    "queue:look": 9406,
    "queue:albums": 1187,
    "issue:outdated": 312,
    "issue:copy": 2064,
    "issue:low": 8031,
    "change:album": 61440,
    "change:title": 20317,
    "change:path": 148213,
    "change:genre": 93518,
    "change:album_artist": 5120,
    "evidence:fingerprint": 139822,
    "evidence:discogs": 18,
}


def _place(qtbot: Any, height: int = 900, *, theme: str = "midnight", size: str = "medium") -> Any:
    rail = ReviewFiltersRail()
    qtbot.addWidget(rail)
    rail.setStyleSheet(stylesheet_for_theme(theme, size))
    rail.resize(rail.width(), height)
    rail.show()
    QApplication.processEvents()
    return rail


@pytest.fixture(autouse=True)
def _fonts() -> Iterator[None]:
    register_bundled_fonts()
    yield


def _places(rail: Any) -> dict[str, QRect]:
    QApplication.processEvents()
    content = rail.widget()
    widgets: dict[str, QWidget] = {
        **rail.entries,
        **rail.headings,
        "tick": rail.all_filters,
        "save": rail.save_button,
    }
    return {
        key: QRect(widget.mapTo(content, QPoint()), widget.size())
        for key, widget in widgets.items()
        if widget.isVisible()
    }


def test_every_group_is_one_box_under_its_heading(qtbot: Any) -> None:
    rail = _place(qtbot)
    rail.set_counts(_TOTALS, _TOTALS)
    places = _places(rail)
    content = rail.widget()
    below = 0
    for group in GROUPS:
        heading = rail.headings[group.key]
        box = heading.members
        assert places[group.key].top() >= below
        top = box.mapTo(content, QPoint()).y()
        assert top >= places[group.key].bottom()
        assert box.width() == RAIL_BOX_WIDTH and box.accessibleName() == heading.title
        shown = [rail.entries[f.key] for f in group.facets if f.key in places]
        assert shown and all(entry.parentWidget() is box for entry in shown)
        assert {entry.width() for entry in shown} == {RAIL_BOX_WIDTH - 2}  # all but the border
        # The capitals are the style's: a screen reader and the tests read the words.
        assert heading.label.text() == heading.title != heading.title.upper()
        below = top + box.height()
    # As in the approved picture: Save these filters after Evidence, then the other lists.
    assert below <= places["save"].top() < places["other"].top()


def test_the_four_groups_and_save_fit_in_700_pixels(qtbot: Any) -> None:
    rail = _place(qtbot)
    main = {key for group in GROUPS for key in group.always} | {"change:album_artist"}
    rail.set_counts({"issue:low": 3}, dict.fromkeys(main, 3))
    places = _places(rail)
    assert len(places) == 3 + 4 + 8 + 3 + len(rail.headings) + 2
    assert places["tick"].bottom() < places["save"].top() and places["save"].bottom() < 700
    assert all(places[key].height() >= 24 for key in places)  # a pointer still hits them


def test_nothing_moves_when_a_filter_changes_the_counts(qtbot: Any) -> None:
    rail = _place(qtbot, 500)
    rail.set_counts(_TOTALS, _TOTALS)
    before = _places(rail)
    names = {key: entry.name.geometry() for key, entry in rail.entries.items()}
    # Choosing entries: the check mark has its room, the names keep their place and lines.
    rail.set_active({"change:path", "issue:outdated"})
    rail.set_counts({"change:path": 7, "issue:outdated": 7}, _TOTALS)
    assert _places(rail) == before
    assert {key: entry.name.geometry() for key, entry in rail.entries.items()} == names
    rail.set_active(())
    rail.set_counts({}, _TOTALS)
    assert _places(rail) == before


def test_the_scroll_bar_takes_no_width_from_the_boxes(qtbot: Any) -> None:
    rail = _place(qtbot, 1200)
    rail.set_counts(_TOTALS, _TOTALS)
    QApplication.processEvents()
    assert not rail.verticalScrollBar().isVisible()
    wide = {key: place.width() for key, place in _places(rail).items()}
    rail.resize(rail.width(), 400)
    QApplication.processEvents()
    assert rail.verticalScrollBar().isVisible()
    assert {key: place.width() for key, place in _places(rail).items()} == wide


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_an_entry_with_nothing_steps_back_and_a_chosen_one_has_a_mark(
    qtbot: Any, theme: str
) -> None:
    rail = _place(qtbot, theme=theme)
    cover, low = rail.entries["change:cover"], rail.entries["issue:low"]
    rail.set_counts({"issue:low": 3}, {"issue:low": 3, "change:cover": 2})
    colours = THEME_TOKENS[theme]

    def ink(label: QWidget) -> QColor:
        return label.palette().color(label.foregroundRole())

    assert ink(cover.name) == ink(cover.count) == QColor(colours["muted"])
    assert ink(low.name) == ink(low.count) == QColor(colours["text"])
    assert cover.isVisible() and cover.isEnabled()  # it stays in its place and can be chosen
    assert cover.accessibleName() == "Cover: 0"
    assert not cover.mark.shape
    rail.set_active({"change:cover"})
    assert cover.mark.shape == "chosen" and ink(cover.name) == QColor(colours["text"])
    assert ink(cover.mark) == QColor(colours["accent"])
    picture = cover.grab().toImage()
    line = QColor(colours["accent"])
    assert picture.pixelColor(picture.width() // 2, 0) == line  # and an outline
    rail.set_active(())
    assert not cover.mark.shape and ink(cover.name) == QColor(colours["muted"])


def test_the_list_is_full_before_the_counts_are_known(qtbot: Any) -> None:
    rail = _place(qtbot)
    assert not any(entry.count.text() for entry in rail.entries.values())
    assert rail.entries["change:cover"].isVisible()
    assert not rail.entries["evidence:wikidata"].isVisible()
    assert rail.list_buttons["damaged"].isVisible()
    # No number is known yet, so the tick names none.
    assert rail.all_filters.isVisible() and rail.all_filters.text() == "Show all filters"
    # An entry or a group that is no more does no harm.
    rail.restore_layout(
        {"change", "gone"}, {"evidence:wikidata": 3, "issue:letters": 1, "gone:": 2}
    )
    before = _places(rail)
    assert "evidence:wikidata" in before and "issue:letters" not in before
    assert "change:cover" not in before and "issue:low" not in before
    assert rail.all_filters.text() == "Show all filters (34 more)"
    # Nothing has it now: it leaves with the first count.
    rail.set_counts({"issue:low": 1}, {"issue:low": 1})
    assert _entries(rail) == {"issue:low"}
    assert rail.layout_state() == ({"change"}, {"issue:low": 1}, False)


def _entries(rail: Any) -> set[str]:
    QApplication.processEvents()
    rows = {**rail.entries, "damaged": rail.list_buttons["damaged"]}
    return {key for key, row in rows.items() if row.isVisible()}


def test_only_what_the_list_has_is_shown_and_an_empty_group_leaves(qtbot: Any) -> None:
    rail = _place(qtbot)
    rail.set_list_count("damaged", 0)
    whole = {"queue:look": 3, "change:cover": 2, "change:title": 1}
    # Low confidence is chosen: the other entries count beside it, some have nothing then.
    rail.set_counts({"queue:look": 1}, whole)
    assert _entries(rail) == set(whole)
    assert rail.entries["change:cover"].count.text() == "0"  # gray, not left out
    shown = {key for key, heading in rail.headings.items() if heading.isVisible()}
    assert shown == {"queue", "change", "other"}
    assert not rail.headings["issue"].members.isVisible()
    # The lists without a number stay.
    assert all(rail.list_buttons[key].isVisible() for key in ("decisions", "inbox"))
    assert rail.restore_button.isVisible()
    # The first group starts at the top, and no gap is left where a group is missing.
    places = _places(rail)
    assert places["queue"].top() == 0
    box = rail.headings["queue"].members
    assert places["change"].top() - box.geometry().bottom() - 1 == 6
    rail.set_counts({}, {"issue:low": 1}, "applied")
    assert _places(rail)["issue"].top() == 0 and _entries(rail) == {"issue:low"}


def test_an_entry_leaves_only_with_another_list_or_when_review_opens_again(qtbot: Any) -> None:
    rail = _place(qtbot)
    first = {"queue:look": 3, "change:cover": 2, "change:title": 1}
    rail.set_counts(first, first, "decide")
    before = _places(rail)
    # The last cover is decided: its entry stays, gray, and nothing moves.
    left = {"queue:look": 2, "change:title": 1}
    rail.set_counts(left, left, "decide")
    assert _places(rail) == before
    assert rail.entries["change:cover"].accessibleName() == "Cover: 0"
    # A new one comes in its fixed place.
    more = {**left, "change:artist": 1}
    rail.set_counts(more, more, "decide")
    places = _places(rail)
    assert places["change:title"].top() < places["change:artist"].top()
    assert places["change:artist"].top() < places["change:cover"].top()
    rail.open_again()
    assert _entries(rail) == {*more, "damaged"}  # Damaged files is not counted yet
    # Another list starts anew at once.
    rail.set_counts(left, left, "decide")
    rail.set_counts(first, {"change:title": 1}, "approved")
    assert _entries(rail) == {"change:title", "damaged"}
    # Damaged files too stays until then.
    rail.set_list_count("damaged", 2)
    rail.set_list_count("damaged", 0)
    assert "damaged" in _entries(rail)
    rail.open_again()
    assert _entries(rail) == {"change:title"}


def test_a_chosen_entry_and_the_ones_of_a_saved_filter_always_stay(qtbot: Any) -> None:
    rail = _place(qtbot)
    rail.set_list_count("damaged", 0)
    rail.set_counts({}, {"change:title": 1})
    rail.set_active({"issue:held"})  # from a saved filter: it was left out
    assert _entries(rail) == {"change:title", "issue:held"}
    rail.open_again()
    rail.set_counts({}, {"change:title": 1}, "applied")
    assert _entries(rail) == {"change:title", "issue:held"}
    rail.keep_saved(("evidence:lyrics", "gone:key"))
    rail.set_active(())
    rail.open_again()
    assert _entries(rail) == {"change:title", "evidence:lyrics"}


def test_a_list_without_any_filter_says_so_in_one_line(qtbot: Any) -> None:
    rail = _place(qtbot)
    rail.set_list_count("damaged", 0)
    rail.set_counts({}, {})
    assert not _entries(rail)
    assert rail.nothing_label.isVisible()
    assert rail.nothing_label.text() == "No filters for this list."
    assert [key for key, h in rail.headings.items() if h.isVisible()] == ["other"]
    rail.focus_first()
    assert rail.headings["other"].hasFocus() or rail.focusWidget() is rail.headings["other"]
    rail.set_counts({}, {"change:title": 1})
    assert not rail.nothing_label.isVisible()


def test_the_tick_shows_all_filters(qtbot: Any) -> None:
    rail = _place(qtbot, 400)
    rail.set_list_count("damaged", 0)
    whole = {"queue:look": 3, "change:cover": 2, "change:title": 1}
    rail.set_counts(whole, whole)
    tick = rail.all_filters
    assert isinstance(tick, QCheckBox) and not tick.isChecked()
    # All but the three and Garbled letters, which its setting offers.
    assert tick.text() == tick.accessibleName() or not tick.accessibleName()
    assert tick.text() == "Show all filters (32 more)"
    assert tick.accessibleDescription() == tick.toolTip() != ""
    assert _places(rail)["tick"].height() >= 24
    kept = []
    rail.layout_kept.connect(kept.append)
    tick.setFocus()
    qtbot.keyClick(tick, Qt.Key.Key_Space)
    QApplication.processEvents()
    assert _entries(rail) == rail.entries.keys() - {"issue:letters"} | {"damaged"}
    assert tick.text() == "Show all filters"  # none is left out now
    assert rail.entries["evidence:lyrics"].accessibleName() == "Lyrics: 0"
    # The list grew above it: the tick is still in view.
    assert rail.viewport().rect().contains(tick.mapTo(rail.viewport(), tick.rect().center()))
    assert kept == [False]
    tick.click()
    assert _entries(rail) == set(whole) and kept == [False, False]
    # Nothing is left out: no tick, but while it is ticked.
    everything = dict.fromkeys(rail.entries, 1)
    rail.set_list_count("damaged", 1)
    tick.click()
    rail.set_counts(everything, everything)
    assert tick.isVisible()
    tick.click()
    assert not tick.isVisible()


def test_garbled_letters_comes_when_it_has_something(qtbot: Any) -> None:
    rail = _place(qtbot)
    entry = rail.entries["issue:letters"]
    whole = {"change:title": 1}
    rail.set_letter_count(True, None, failed=False)
    rail.set_counts(whole, whole)
    assert not entry.isVisible()  # still read
    rail.set_letter_count(True, 0, failed=False)
    rail.set_counts(whole, whole)
    assert not entry.isVisible()
    rail.set_letter_count(True, 1, failed=False)
    rail.set_counts({**whole, "issue:letters": 1}, {**whole, "issue:letters": 1})
    assert entry.isVisible() and entry.count.text() == "1"
    # Read again after a change: it stays in its place meanwhile.
    rail.set_letter_count(True, None, failed=False)
    rail.set_counts(whole, whole)
    assert entry.isVisible() and entry.count.text() == "…" and not entry.isEnabled()
    rail.open_again()
    assert entry.isVisible()
    rail.set_letter_count(False, None, failed=False)
    rail.set_counts(whole, whole)
    assert not entry.isVisible()
    # It could not be read: the entry says so.
    other = _place(qtbot)
    other.set_letter_count(True, None, failed=True)
    other.set_counts(whole, whole)
    assert other.entries["issue:letters"].isVisible()
    assert "could not" in other.entries["issue:letters"].toolTip().casefold()


def test_the_whole_list_is_the_one_of_the_chosen_state() -> None:
    facets = ReviewFacets(
        4,
        {"change:title": 0b0011, "change:cover": 0b1100, "writes": 0, "attention": 0}
        | {"issue:damaged": 0, "issue:copy": 0},
        bytes([90, 90, 90, 90]),
        {"decide": 0b0011, "applied": 0b1100},
    )
    dynamic = ReviewDynamic(search=0b0001, skipped=0b0010)
    assert totals_for(facets, dynamic)["change:cover"] == 2
    waiting = totals_for(facets, dynamic, "decide")  # neither the search nor another filter
    assert (waiting["change:title"], waiting["change:cover"]) == (1, 0)
    applied = totals_for(facets, dynamic, "applied")
    assert (applied["change:title"], applied["change:cover"]) == (0, 2)


@pytest.mark.parametrize("language", ["en", "de"])
def test_the_list_opens_as_it_was_left_and_the_counts_move_nothing(
    qtbot: Any, language: str
) -> None:
    with using_catalog(load_catalog(language)):
        left, opened = _place(qtbot), _place(qtbot)
        left.set_counts(_TOTALS, _TOTALS)
        left.headings["change"].click()
        opened.restore_layout(*left.layout_state())
        before = _places(opened)
        assert before == _places(left)
        opened.set_counts(_TOTALS, _TOTALS)
        assert _places(opened) == before


@pytest.mark.parametrize(("language", "size"), [("de", "large"), ("fr", "medium"), ("es", "large")])
def test_long_names_wrap_and_are_never_cut(qtbot: Any, language: str, size: str) -> None:
    with using_catalog(load_catalog(language)):
        rail = _place(qtbot, size=size)
    everything = dict.fromkeys(rail.entries, 148213)
    rail.set_counts(everything, everything)
    rail.set_active({"change:path"})
    QApplication.processEvents()
    buttons = [*rail.entries.values(), *rail.list_buttons.values(), rail.save_button]
    for entry in (*buttons, rail.restore_button):
        if entry.isVisible():
            assert entry.name.height() >= entry.name.heightForWidth(entry.name.width())
            metrics = entry.name.fontMetrics()
            longest = max(metrics.horizontalAdvance(word) for word in entry.label_text.split())
            assert entry.name.width() >= longest, entry.label_text
            assert entry.rect().contains(entry.name.geometry())
            assert entry.count.isHidden() or entry.count.width() >= entry.count.sizeHint().width()
    # Only Large text asks for more width, and little.
    assert rail.width() == RAIL_WIDTH or (size == "large" and rail.width() < RAIL_WIDTH + 30)


def test_the_filters_button_opens_a_wider_list_on_the_left(qtbot: Any) -> None:
    page = ReviewWorkspace()
    qtbot.addWidget(page)
    page.resize(1100, 700)
    page.show()
    QApplication.processEvents()
    rail = page.filters_rail
    left = rail.x()
    assert rail.width() == RAIL_WIDTH
    page.resize(690, 700)
    QApplication.processEvents()
    assert not rail.isVisible()
    page.filters_button.click()
    QApplication.processEvents()
    assert (rail.x(), rail.width()) == (left, RAIL_ALONE_WIDTH)
    box = rail.headings["queue"].members
    assert box.width() == RAIL_ALONE_WIDTH - (RAIL_WIDTH - RAIL_BOX_WIDTH)
    assert rail.height() > 500 and rail.entries["queue:look"].height() < 30
    page.resize(1100, 700)
    QApplication.processEvents()
    assert (rail.x(), rail.width()) == (left, RAIL_WIDTH)


def test_tab_goes_down_the_list(qtbot: Any) -> None:
    rail = _place(qtbot)
    rail.set_counts(_TOTALS, _TOTALS)
    rail.activateWindow()
    rail.headings["queue"].setFocus()
    seen = []
    widget: Any = QApplication.focusWidget()
    while widget is not None and widget not in seen:
        seen.append(widget)
        qtbot.keyClick(widget, Qt.Key.Key_Tab)
        widget = QApplication.focusWidget()
    tops = [stop.mapTo(rail.widget(), QPoint()).y() for stop in seen if stop is not rail]
    assert tops == sorted(tops)
    assert rail.save_button in seen and seen[-1] in (rail.restore_button, rail)


def test_folded_groups_are_remembered(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    first = _window(qtbot, factory)
    rail = first.review_workspace.filters_rail
    assert all(heading.isChecked() for heading in rail.headings.values())
    for key in ("evidence", "other"):
        qtbot.keyClick(rail.headings[key], Qt.Key.Key_Space)
    first.close()
    second = _window(qtbot, factory)
    rail = second.review_workspace.filters_rail
    folded = {key for key, heading in rail.headings.items() if not heading.isChecked()}
    assert folded == {"evidence", "other"}
    assert not rail.headings["evidence"].members.isVisible()
    rail.headings["evidence"].click()
    with factory() as session:
        assert ReviewRailStateRepository(session).load() == rail.layout_state()
    assert rail.layout_state()[0] == {"other"}


def test_review_leaves_out_what_the_list_has_not_and_remembers_the_tick(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, _paths = _library(tmp_path)
    first = _window(qtbot, factory)
    first.navigation.setCurrentRow(Workspace.REVIEW)
    queue, rail = first.review_queue_controller, first.review_workspace.filters_rail

    def expected(state: str) -> set[str]:
        index = queue.review_queue_index()
        spec = queue._review_filter_spec()
        found = totals_for(index.facets(), _review_dynamic(index, spec, None), state)
        return {key for key, number in found.items() if number}

    assert _entries(rail) == expected("decide")
    assert 0 < len(_entries(rail)) < len(rail.entries)
    # A search that finds nothing leaves the list as it is: all gray.
    before = _entries(rail)
    first.review_page.review_search_box.setText("no such song at all")
    queue._apply_review_filter()
    assert _entries(rail) == before
    first.review_page.review_search_box.clear()
    for state in ("applied", "kept", "all", "decide"):
        queue.set_review_state_filter(state)
        assert _entries(rail) == expected(state), state
        assert rail.nothing_label.isVisible() is not bool(expected(state))
    # A filter the person saved: its entries stay from then on, also after a restart.
    layout = ReviewViewLayout.model_validate({"facets": ("evidence:lyrics",)})
    with factory.begin() as session:
        view = SavedViewInput(name="Sung", layout=layout)
        SavedViewRepository(session).save(view, view_id=None, expected_revision=None)
    first.review_page._keep_saved_filters()
    assert _entries(rail) == before | {"evidence:lyrics"}
    rail.all_filters.click()
    first.close()
    second = _window(qtbot, factory)
    rail = second.review_workspace.filters_rail
    assert rail.all_filters.isChecked()
    rail.all_filters.click()
    second.navigation.setCurrentRow(Workspace.REVIEW)
    assert _entries(rail) == before | {"evidence:lyrics"}


def test_opening_review_again_leaves_out_what_fell_to_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    rail = window.review_workspace.filters_rail
    before = _entries(rail)
    monkeypatch.setattr(window.review_queue_controller, "_show_rail_counts", lambda: None)
    rail.set_counts({}, {"change:title": 1}, "decide")
    assert _entries(rail) == before
    # Folding the list away and back is not opening Review again.
    window.review_workspace.queue_panel.hide()
    window.review_workspace._show_rail()
    window.review_workspace.queue_panel.show()
    window.review_workspace._show_rail()
    assert _entries(rail) == before
    window.navigation.setCurrentRow(Workspace.HOME)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert _entries(rail) < before and "change:title" in _entries(rail)


@pytest.mark.parametrize(
    "value", ["", "[]", "{", '{"folded":3}', '{"folded":[1],"shown":{"a":"b","c":-1},"all":1}']
)
def test_a_damaged_memory_opens_every_group(tmp_path: Path, value: str) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        assert ReviewRailStateRepository(session).load() == (frozenset(), {}, False)
        now = datetime.now(UTC)
        session.add(AppSettingModel(key=REVIEW_RAIL_KEY, value=value, updated_at=now))
    with factory() as session:
        assert ReviewRailStateRepository(session).load() == (frozenset(), {}, False)
