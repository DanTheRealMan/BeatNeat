"""0.9.9: Missing albums on the redesigned page.

The check reads the albums you have with the missing ones, so the chips count both; the lines above
the results say which MusicBrainz artist was read and what each release type lacks; an artist can
be chosen and chosen again; the export writes exactly what is listed. A fake service answers;
nothing reaches the network, and only the CSV file the test chooses is written.
"""

from __future__ import annotations

import csv
import io
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.ui.tool_pages import cell, headers, idle, open_page, run_menu_action

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.missing_albums_tool import (
    CHANGE_ARTIST,
    EXPORT_CSV,
    OPEN_PAGE,
    MissingAlbumsTool,
)
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE

_SITE = "https://musicbrainz.org/release-group/"
_FOLK = {"musicbrainz_id": "a" * 36, "name": "Delta Fenwick", "disambiguation": "folk singer"}
_PRODUCER = {"musicbrainz_id": "b" * 36, "name": "Delta Fenwick", "disambiguation": "producer"}


def _album(title: str, kind: str, date: str, **more: Any) -> dict[str, Any]:
    key = title.casefold().replace(" ", "-")
    return {
        "release_group_id": key,
        "title": title,
        "release_type": kind,
        "first_release_date": date or None,
        "musicbrainz_url": _SITE + key,
        "in_library": bool(more.get("matched_by")),
        "matched_by": None,
        "library_albums": [],
        "same_title_albums": [],
        **more,
    }


_ALBUMS = [
    _album("Driftwood Letters", "album", "2008-03-03"),
    _album("Glass Orchard", "album", "2011", matched_by="title", library_albums=["Glass Orchard"]),
    _album("Quiet Engines", "album", "2015", same_title_albums=["Quiet Engines"]),
    _album("Saltmarsh EP", "ep", ""),
    _album("Paper Moons", "ep", "2019", matched_by="release_group", library_albums=["Paper Moons"]),
]
_GROUPS = [
    {"release_type": "album", "missing": 2, "in_library": 1},
    {"release_type": "ep", "missing": 1, "in_library": 1},
]


class _Service:
    """Answers the report, and pauses or offers artists when the test asks for it."""

    def __init__(self, **report: Any) -> None:
        self.report = report
        self.calls: list[dict[str, Any]] = []
        self.hold = False
        self.candidates: list[dict[str, Any]] = []

    def missing_albums_report(self, **arguments: Any) -> dict[str, Any]:
        is_cancelled = arguments.pop("is_cancelled")
        arguments.pop("progress")(3, 14, "")
        self.calls.append(arguments)
        artist = {
            "name": arguments["artist"],
            "musicbrainz_id": arguments.get("artist_id") or _FOLK["musicbrainz_id"],
            "musicbrainz_name": None if arguments.get("artist_id") else arguments["artist"],
            "found_by": "given" if arguments.get("artist_id") else "library",
        }
        if self.candidates and not arguments.get("artist_id"):
            return {"status": "choose_artist", "artist": artist, "candidates": self.candidates}
        result = {
            "status": "complete",
            "artist": artist,
            "albums": _ALBUMS,
            "groups": _GROUPS,
            "filters": {"types": ["album", "ep"], "official_only": True},
            "read": 14,
            "total": 14,
            **self.report,
        }
        if self.hold:
            deadline = time.monotonic() + 20
            while not is_cancelled() and time.monotonic() < deadline:
                time.sleep(0.005)
            result |= {"status": "stopped", "albums": _ALBUMS[:2], "read": 3, "next_offset": 100}
        return result


def _checked(
    qtbot: Any, service: _Service, tool: MissingAlbumsTool | None = None, **filters: Any
) -> ToolRunPage:
    page, _specs = open_page(qtbot, service, tool or MissingAlbumsTool())
    page.set_filter_values({"artist": "Mara Quill", **filters})
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page


def _chips(page: ToolRunPage) -> list[str]:
    assert page._view is not None
    return [button.text() for button in page._view.chips["show"].buttons.values()]


def _listed(page: ToolRunPage) -> list[str]:
    return [cell(page, row, 1) for row in range(page.table.rowCount())]


def test_the_scope_names_the_artist_and_the_page_only_reads(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), MissingAlbumsTool())
    assert on_new_page(page.adapter) and page.current_step() == PAGE_SCOPE
    # No Apply, no Undo and no check boxes: nothing here writes.
    assert page.table.isColumnHidden(0) and not page.apply_button.isVisibleTo(page)
    assert page._view is not None and page._view.touches == ("reads",)
    assert page._view._facts(PAGE_SCOPE)[PAGE_SCOPE] == "Choose an artist"
    page.set_filter_values({"artist": " Mara  Quill "})
    assert page._view._facts(PAGE_SCOPE)[PAGE_SCOPE] == "Mara Quill"
    assert "right-click a track" in page._empty_text()


def test_the_chips_count_the_albums_you_lack_and_the_ones_you_have(qtbot: Any) -> None:
    service = _Service()
    page = _checked(qtbot, service)

    assert service.calls == [{"artist": "Mara Quill", "include_owned": True}]
    assert page.current_step() == PAGE_REVIEW
    assert headers(page) == ["", "Title", "Release type", "First released", "In your library"]
    assert page.headline_label.text() == "3 missing of 5"
    assert _chips(page) == ["Missing  3", "In your library  2", "Missing and owned  5"]
    assert _listed(page) == ["Driftwood Letters", "Quiet Engines", "Saltmarsh EP"]
    assert [cell(page, 2, column) for column in (2, 3, 4)] == ["EPs", "Undated", "Missing"]
    # Which artist was read, how much of the discography, and what each type lacks.
    note = page.note_label.text()
    assert "14 of 14 release groups read from MusicBrainz" in note
    assert "MusicBrainz artist: Mara Quill (from your matched files)" in note
    assert "Albums: 2 missing of 3 · EPs: 1 missing of 2" in note

    page.set_filter_values({"show": "owned"})
    assert _listed(page) == ["Glass Orchard", "Paper Moons"]
    assert [cell(page, row, 4) for row in range(2)] == ["Yes, by title", "Yes, matched files"]
    page.set_filter_values({"show": "both"})
    assert len(_listed(page)) == 5
    # The chips only filter what was read: no second check.
    assert len(service.calls) == 1


def test_the_pane_says_why_an_album_is_missing_or_how_you_have_it(qtbot: Any) -> None:
    page = _checked(qtbot, _Service(), show="both")
    adapter = page.adapter
    said = {row.cells[0]: adapter.why(row) for row in page.rows}  # type: ignore[union-attr]

    assert "no file of yours belongs to it" in said["Driftwood Letters"].text
    assert "counts as another release group" in said["Quiet Engines"].text
    assert "has the same title" in said["Glass Orchard"].text
    assert "belong to this release group" in said["Paper Moons"].text
    assert said["Driftwood Letters"].facts == (
        ("Release type", "Albums"),
        ("First released", "2008-03-03"),
    )
    # The address is folded away, not shown as the reason.
    assert said["Saltmarsh EP"].technical == (("MusicBrainz page", _SITE + "saltmarsh-ep"),)


def test_the_choices_keep_their_values_in_another_language(qtbot: Any) -> None:
    from beatneat.messages import load_catalog, using_catalog

    with using_catalog(load_catalog("pseudo")):
        service = _Service()
        page = _checked(qtbot, service, types="ep", releases="official", show="owned")
        assert service.calls[0]["types"] == ["ep"] and service.calls[0]["official_only"] is True
        # The names are data, the words around them are not.
        assert _listed(page) == ["Glass Orchard", "Paper Moons"]
        assert cell(page, 0, 4) != "Yes, by title" and "Mara Quill" in page.note_label.text()


def test_an_artist_with_everything_says_so_and_a_missing_artist_is_asked_for(qtbot: Any) -> None:
    page = _checked(qtbot, _Service(albums=[_ALBUMS[1]], groups=[_GROUPS[0]]))
    assert page.headline_label.text() == (
        "Nothing missing for Mara Quill in what you chose: Albums, EPs · Official only"
    )
    # 0.9.10: no empty list beside that. It starts with the albums you have, checked off.
    assert _chips(page)[:2] == ["Missing  0", "In your library  1"]
    assert _listed(page) == [_ALBUMS[1]["title"]]
    assert page.filter_value("show") == "owned" and page.rows[0].answer == "right"

    page, _specs = open_page(qtbot, service := _Service(), MissingAlbumsTool())
    assert not page.audit_button.isEnabled()
    assert "Type an artist" in page.note_label.text()
    page.set_filter_values({"artist": "Mara Quill"})
    assert page.audit_button.isEnabled() and service.calls == []


def test_the_next_artist_starts_with_what_is_missing_again(qtbot: Any) -> None:
    service = _Service(albums=[_ALBUMS[1]], groups=[_GROUPS[0]])
    page = _checked(qtbot, service)
    assert page.filter_value("show") == "owned"
    service.report = {}
    page.set_filter_values({"artist": "Juniper Vale"})
    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 5)
    assert page.filter_value("show") == "missing" and len(_listed(page)) == 3


def test_a_name_that_musicbrainz_does_not_know_is_listed_with_help(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "beatneat.ui.missing_albums_tool.names_of", lambda _service, _name: (False, ("Mara Quill",))
    )
    service = _Service()
    real = service.missing_albums_report

    def report(**arguments: Any) -> dict[str, Any]:
        answer = real(**arguments)
        if arguments["artist"] == "Mara Quil":
            return {"status": "choose_artist", "artist": answer["artist"], "candidates": []}
        return answer

    monkeypatch.setattr(service, "missing_albums_report", report)
    page = _checked(qtbot, service, artist="Mara Quil")
    assert page.headline_label.text() == "MusicBrainz knows no artist named Mara Quil"
    [row] = page.rows
    assert row.cells == ("Mara Quil", "Artist", "", "Not in MusicBrainz")
    assert _listed(page) == ["Mara Quil"]
    why = page.adapter.why(row)
    assert "Your library has: Mara Quill" in why.text
    [step] = why.steps
    assert step.text == "Check Mara Quill"
    assert page._view is not None
    page._view.go_on(step)
    idle(qtbot, page, lambda: len(page.rows) == 5)
    assert service.calls[-1]["artist"] == "Mara Quill"


def test_files_out_of_reach_leave_the_question_open(qtbot: Any) -> None:
    """0.9.10: an album whose drive was away is listed as missing, so the page says how many of
    the artist's files the check could not see. A file that is gone is only a quiet line."""

    away = {"out_of_reach_count": 2, "gone_count": 1}
    page = _checked(qtbot, _Service(library=away))
    assert "2 files could not be reached at the last scan" in page.headline_label.text()
    assert "3 " in page.headline_label.text() and len(_listed(page)) == 3
    assert "1 file is no longer there." in page.note_label.text()

    page = _checked(qtbot, _Service(albums=[_ALBUMS[1]], groups=[_GROUPS[0]], library=away))
    headline = page.headline_label.text()
    assert "in what you chose" not in headline
    assert "2 files could not be reached at the last scan" in headline

    quiet = {"out_of_reach_count": 0, "gone_count": 1}
    page = _checked(qtbot, _Service(albums=[_ALBUMS[1]], groups=[_GROUPS[0]], library=quiet))
    assert page.headline_label.text().endswith("in what you chose: Albums, EPs · Official only")
    assert "1 file is no longer there." in page.note_label.text()


def test_an_artist_is_chosen_and_can_be_chosen_again(qtbot: Any) -> None:
    service = _Service()
    service.candidates = [_FOLK, _PRODUCER]
    opened: list[str] = []
    tool = MissingAlbumsTool(open_page=lambda address: opened.append(address) or True)
    page = _checked(qtbot, service, tool)

    assert page.headline_label.text() == "Which Mara Quill?"
    assert _listed(page) == ["Delta Fenwick · folk singer", "Delta Fenwick · producer"]
    assert _chips(page) == ["Missing", "In your library", "Missing and owned"]  # no counts yet
    page.table.selectRow(1)
    # Their pages tell two artists of one name apart; nothing runs for it.
    run_menu_action(qtbot, page, OPEN_PAGE)
    assert opened == ["https://musicbrainz.org/artist/" + _PRODUCER["musicbrainz_id"]]
    assert not page.busy

    # The box may say something else by then: the choice is for the artist that was checked.
    from PySide6.QtWidgets import QPushButton

    def use() -> list[QPushButton]:
        buttons = page.findChildren(QPushButton)
        return [b for b in buttons if b.text() == "Use this artist" and b.isVisible()]

    # The first artist is chosen from the start. The second one gets a button of its own.
    qtbot.waitUntil(lambda: bool(use()))
    use()[0].click()
    idle(qtbot, page, lambda: len(page.rows) == 5)
    assert service.calls[-1]["artist_id"] == _PRODUCER["musicbrainz_id"]
    assert "Delta Fenwick · producer (your choice)" in page.note_label.text()
    assert "Delta Fenwick · producer" in page.message_label.text()

    run_menu_action(qtbot, page, CHANGE_ARTIST)
    idle(qtbot, page, lambda: page.headline_label.text() == "Which Mara Quill?")
    assert "artist_id" not in service.calls[-1]


def test_there_is_no_choice_to_change_when_beatneat_found_the_artist(qtbot: Any) -> None:
    service = _Service()
    page = _checked(qtbot, service)
    run_menu_action(qtbot, page, CHANGE_ARTIST)
    idle(qtbot, page, lambda: "There is no choice to change" in page.message_label.text())
    assert len(service.calls) == 1


def test_a_page_that_does_not_open_gives_its_address(qtbot: Any) -> None:
    page = _checked(qtbot, _Service(), MissingAlbumsTool(open_page=lambda _address: False))
    page.table.selectRow(0)
    run_menu_action(qtbot, page, OPEN_PAGE)
    idle(qtbot, page, lambda: _SITE + "driftwood-letters" in page.message_label.text())


def test_the_export_writes_what_is_listed(qtbot: Any, tmp_path: Path) -> None:
    target = tmp_path / "missing.csv"
    page = _checked(qtbot, _Service(), MissingAlbumsTool(choose_path=lambda _artist: target))

    def exported() -> list[tuple[str, str]]:
        run_menu_action(qtbot, page, EXPORT_CSV)
        idle(qtbot, page, target.exists)
        rows = list(csv.DictReader(io.StringIO(target.read_bytes().decode("utf-8-sig"))))
        target.unlink()
        return [(row["title"], row["in_library"]) for row in rows]

    assert exported() == [
        ("Driftwood Letters", "no"),
        ("Quiet Engines", "no"),
        ("Saltmarsh EP", "no"),
    ]
    assert "Exported 3 release groups" in page.message_label.text()
    page.set_filter_values({"show": "both"})
    assert len(exported()) == 5


@pytest.mark.parametrize("reason", ["", "MusicBrainz did not answer; Continue tries again."])
def test_a_paused_check_goes_on_and_is_not_exported(qtbot: Any, reason: str) -> None:
    service = _Service(stop_reason=reason)
    service.hold = not reason
    if reason:
        service.report |= {"status": "stopped", "albums": _ALBUMS[:2], "read": 3}
        service.report |= {"next_offset": 100}
    asked: list[str] = []
    choose: Callable[[str], Path | None] = lambda artist: asked.append(artist)  # noqa: E731
    page, _specs = open_page(qtbot, service, MissingAlbumsTool(choose_path=choose))
    page.set_filter_values({"artist": "Mara Quill", "types": "albums"})
    page.audit_button.click()
    if not reason:
        qtbot.waitUntil(lambda: bool(service.calls), timeout=10_000)
        page.pause_button.click()
    idle(qtbot, page, lambda: page.audit_run.can_continue)
    assert page.current_step() == PAGE_CHECK
    assert page.headline_label.text() == "1 found so far"
    assert "Paused after 3 of 14" in page.note_label.text() and reason in page.note_label.text()

    run_menu_action(qtbot, page, EXPORT_CSV)
    idle(qtbot, page, lambda: "Not exported" in page.message_label.text())
    assert asked == []

    # Other filters: the list is out of date and can't go on until they are back.
    service.hold, service.report = False, {}
    calls = len(service.calls)
    page.set_filter_values({"types": "single"})
    assert page.out_of_date() and not page.continue_button.isEnabled()
    page.set_filter_values({"types": "albums"})
    assert not page.out_of_date() and page.continue_button.isEnabled()
    page.continue_button.click()
    idle(qtbot, page, lambda: page.headline_label.text() == "3 missing of 5")
    assert len(service.calls) == calls + 1
    assert service.calls[-1] == {"artist": "Mara Quill", "include_owned": True, "types": ["album"]}
    # The whole report again: its numbers replace those of the stopped part.
    assert page._view is not None
    assert page._view.chips["show"].buttons["owned"].accessibleName() == "In your library, 2"


def test_the_title_has_the_room_and_the_other_columns_what_they_need(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    page, _specs = open_page(qtbot, _Service(), MissingAlbumsTool(), session_factory=factory)
    page.set_filter_values({"artist": "Mara Quill"})
    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 5)
    _box, title, *others = [page.table.columnWidth(at) for at in range(5)]
    assert title > 1.8 * max(others)


def test_the_tool_works_with_the_keyboard_alone(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, MissingAlbumsTool())
    assert page._view is not None
    artist = page._view.scope_row.widgets["artist"]
    artist.setFocus()
    qtbot.keyClicks(artist, "Mara Quill")
    qtbot.keyClick(artist, Qt.Key.Key_Return)
    idle(qtbot, page, lambda: len(page.rows) == 5)
    chip = page._view.chips["show"].buttons["owned"]
    assert chip.accessibleName() == "In your library, 2"
    chip.setFocus()
    qtbot.keyClick(chip, Qt.Key.Key_Space)
    assert _listed(page) == ["Glass Orchard", "Paper Moons"]
    page.table.setFocus()
    qtbot.keyClick(page.table, Qt.Key.Key_Down)
    assert page._view.why.why is not None
