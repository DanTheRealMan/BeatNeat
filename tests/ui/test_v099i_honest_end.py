"""0.9.9: Artist names and Genres say that all is fine only when everything was checked.

One table for each page: every way in which a file or an artist goes unchecked, times each scope.
None of them may show the all-clear in the heading or in the steps, and each is counted and named
in the line below it. Synthetic answers only."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox
from tests.ui import test_v099i_genres as genres
from tests.ui.test_v099i_artist_names import (
    _MARA,
    _TWO,
    _artist,
    _panel,
    _Service,
)
from tests.ui.tool_pages import apply, idle, open_page
from tests.unit.automation.test_v099_files_gone import _Library, library  # noqa: F401

from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON
from beatneat.ui.artist_names_tool import ArtistNamesTool
from beatneat.ui.genres_page import FIX_ORDER, FIX_RULES, GenresPage
from beatneat.ui.tool_run import ToolRunPage, audit_key
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW

ONE_SPELLING = "Every artist has one spelling"
NOTHING = "Nothing found"
CLEAN = "Every genre already follows the rules; nothing to repair."
IN_ORDER = "Every track already has its genres in the best order; nothing to change."


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_artist_name_model_cache()


# Artist names -----------------------------------------------------------------------------------

READ = {"library_rows": 100, "plex": {"status": "read"}}
SCOPES = {"all": {}, "name": {"query": "Mara"}, "kind": {"artist_class": "auto"}}
# The files agree, and the name in another alphabet has to stay.
_KEPT = _artist({"Ada Fern": 4}, classes=(), alphabet={"message": "No name in your languages."})
# What is left open, the rows, the line under the heading, the step Review, and the files read.
UNCHECKED: dict[str, tuple[dict[str, Any], list[dict[str, Any]], str, str, int]] = {
    "unread": (
        {"files_unread": 2},
        [],
        "2 files could not be read at the last scan",
        "2 not checked",
        100,
    ),
    "away": (
        {"out_of_reach_count": 4},
        [],
        "4 were not there at the last scan",
        "4 not checked",
        100,
    ),
    "intake": (
        {"manual_lane_rows_excluded": 1},
        [],
        "1 file in your intake folders left out",
        "1 not checked",
        100,
    ),
    "several": (
        {"files_with_several_artists": 3},
        [],
        "3 files with several artists in one tag left out",
        "3 not checked",
        97,
    ),
    "plex": (
        {"plex": {"status": "error", "message": "timed out"}},
        [],
        "Plex could not be read",
        "1 not checked",
        100,
    ),
    "stays": ({}, [_KEPT], "1 artist stays as it is", "1 can't be put right here", 100),
}


def _review(page: ToolRunPage | GenresPage) -> str:
    steps = page.steps if isinstance(page, GenresPage) else page._view.shell.steps  # type: ignore[union-attr]
    return str(steps.facts[PAGE_REVIEW].text())


def _checked_steps(page: ToolRunPage | GenresPage) -> frozenset[int]:
    """The steps that are behind the page and still get no green check."""

    steps = page.steps if isinstance(page, GenresPage) else page._view.shell.steps  # type: ignore[union-attr]
    return frozenset(steps.partial)


def _artists(
    qtbot: Any, service: _Service, scope: dict[str, Any]
) -> tuple[ToolRunPage, list[tuple[str, int, str]]]:
    page, _specs = open_page(qtbot, service, ArtistNamesTool())
    saved: list[tuple[str, int, str]] = []
    page.audited.connect(lambda key, found, text: saved.append((key, found, text)))
    page.set_filter_values(scope)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page, saved


@pytest.mark.parametrize("scope", SCOPES)
@pytest.mark.parametrize("way", UNCHECKED)
def test_no_artist_check_with_something_left_out_says_that_all_is_fine(
    qtbot: Any, way: str, scope: str
) -> None:
    more, items, named, review, read = UNCHECKED[way]
    page, saved = _artists(qtbot, _Service(items, sources={**READ, **more}), SCOPES[scope])
    heading = page.headline_label.text()
    # A check of named artists that Plex didn't answer has no other news: the heading says it.
    silent = way == "plex" and scope != "all"
    # The name can be in a file that was left out, so the library is never said not to have it.
    absent = scope == "name" and way not in {"plex", "stays"}
    assert heading == (
        f"No spelling to change in the {read} files checked"
        if scope == "all"
        else named
        if silent
        else "No artist called “Mara” in the files checked."
        if absent
        else "No spelling to change among the artists you looked for"
    )
    if absent:
        (row,) = page.rows
        assert row.cells[2] == "Not in the files checked"
        assert page.adapter.why(row).text == heading  # type: ignore[union-attr]
    if scope == "name" and way != "stays":
        review += " · 1 not found"
    assert _review(page) == review and _checked_steps(page) == {PAGE_CHECK, PAGE_REVIEW}
    assert page._view is not None
    looked = "1 name looked up" if scope == "name" else f"{read} read"
    assert page._view.shell.steps.facts[PAGE_CHECK].text() == looked
    assert (named in page.note_label.text()) is not silent
    ((key, found, text),) = saved
    # The two numbers go with it, so the Tools page never says "OK" for it.
    assert (found, text) == (0, heading) and page.left_open
    # The Tools page shows the last check of the whole library, never one of a part.
    assert key == "artist_names" and page.checked_whole is (scope == "all")


def test_an_alias_that_the_check_box_leaves_out_is_still_found(qtbot: Any) -> None:
    alias = _artist({"Ada Fern": 4, "Ada Ferne": 1}, classes=("review",))
    page, _specs = open_page(qtbot, _Service([alias], sources=READ), ArtistNamesTool())
    page.findChild(QCheckBox, "toolRunOption_include_review").setChecked(False)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert page.headline_label.text() == "1 artist is spelled more than one way"
    assert _review(page) == "1 found"
    (row,) = page.rows
    assert not (row.selectable or row.unsolved) and row.left_out == "Alias or typo"


@pytest.mark.parametrize(
    ("scope", "heading"),
    [
        ("all", ONE_SPELLING),
        ("name", "Your library has no artist called “Mara”."),
        ("kind", "No spelling to change among the artists you looked for"),
    ],
)
def test_an_artist_check_that_left_nothing_out_answers_for_its_scope(
    qtbot: Any, scope: str, heading: str
) -> None:
    page, _saved = _artists(qtbot, _Service([], sources=READ), SCOPES[scope])
    assert page.headline_label.text() == heading
    assert _review(page) == ("1 not found" if scope == "name" else NOTHING)
    assert not page.left_open and not _checked_steps(page)
    # The Tools page takes only a check of the whole library.
    assert page.checked_whole is (scope == "all")


def test_different_artists_that_are_kept_apart_are_right_as_they_are(qtbot: Any) -> None:
    page, _saved = _artists(qtbot, _Service([_TWO], sources=READ), {})
    assert page.headline_label.text() == "No spelling to change in the 100 files checked"
    assert "1 artist stays as it is" in page.note_label.text()
    assert _review(page) == NOTHING and not page.left_open


def test_a_library_without_files_is_not_a_checked_one(qtbot: Any) -> None:
    page, _saved = _artists(qtbot, _Service([], sources={**READ, "library_rows": 0}), {})
    assert page.headline_label.text() == "No file was checked"
    assert not page.checked_whole


def test_an_artist_file_that_is_no_longer_there_is_only_a_quiet_line(qtbot: Any) -> None:
    """0.9.10: a person deleted or moved it, so nobody has to do anything about it."""

    page, _saved = _artists(qtbot, _Service([], sources={**READ, "gone_count": 2}), {})
    assert page.headline_label.text() == ONE_SPELLING
    assert _review(page) == NOTHING and not _checked_steps(page)
    assert "2 files are no longer there." in page.note_label.text()


def test_the_artist_page_counts_the_files_out_of_reach_before_the_check(
    qtbot: Any,
    library: _Library,  # noqa: F811
) -> None:
    library.write(library.song(library.here), status="unavailable", error_message=None)
    gone = library.song(library.there)
    library.write(gone, status="unavailable", error_message=MISSING_FROM_SCAN_REASON)
    page, _specs = open_page(qtbot, library.service, ArtistNamesTool())
    said = "1 was not there at the last scan. 1 file is no longer there."
    qtbot.waitUntil(lambda: page._view is not None and page._view.coverage.text() == said)
    assert page._audit_summary is None


def test_the_page_opens_with_the_saved_check_that_the_list_shows() -> None:
    """A tool that compared nothing yet asks for the same saved check as the one it saves."""

    assert audit_key(ArtistNamesTool()) == ArtistNamesTool.key


def test_found_artists_and_unread_files_are_both_named(qtbot: Any) -> None:
    page, _saved = _artists(
        qtbot, _Service([_MARA, _KEPT], sources={**READ, "files_unread": 2}), {}
    )
    assert page.headline_label.text() == "1 artist is spelled more than one way"
    assert _review(page) == "1 found · 1 can't be put right here · 2 not checked"


def test_the_heading_counts_the_files_that_were_compared(qtbot: Any) -> None:
    sources = {**READ, "files_with_several_artists": 3, "files_unread": 2}
    page, _saved = _artists(qtbot, _Service([], sources=sources), {})
    assert page.headline_label.text() == "No spelling to change in the 97 files checked"
    assert "Read 97 files and Plex" in page.note_label.text()


def test_a_write_that_finished_all_does_not_turn_a_part_into_all(qtbot: Any) -> None:
    """The last listed artist is done, but two files were never read."""

    item = _artist({"Ada Fern": 4, "ADA FERN": 1})
    for unread, heading in ((2, "No spelling to change in the 100 files checked"), (0, "")):
        service = _Service([item], sources={**READ, "files_unread": unread})
        service.answers["execute"] = {"file_count": 1}
        page, _saved = _artists(qtbot, service, {})
        apply(qtbot, page, [item["identity_id"]])
        assert not page.rows
        assert page.headline_label.text() == (heading or ONE_SPELLING)


def test_a_broken_off_artist_check_says_nothing_about_the_artists(qtbot: Any) -> None:
    def fail(**_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("the library is locked")

    service = _Service([])
    service.audit_artist_names = fail  # type: ignore[method-assign]
    page, _specs = open_page(qtbot, service, ArtistNamesTool())
    page.audit_button.click()
    idle(qtbot, page, lambda: "the library is locked" in page.message_label.text())
    assert page.headline_label.text() != ONE_SPELLING and _review(page) != NOTHING


# What a write left -------------------------------------------------------------------------------


def test_an_artist_that_comes_back_says_why_beside_the_list(qtbot: Any) -> None:
    poisoned, merging = _artist({"Ada Fern": 4, "ADA FERN": 1}), _MARA
    service = _Service([poisoned, merging])
    preview = service.preview_artist_name_unify

    def planned(**kwargs: Any) -> dict[str, Any]:
        answer = preview(**kwargs)
        service.answers["execute"] = {
            "files": answer["files"][1:],
            "failed_files": [{"path": answer["files"][0]["path"], "message": "in use"}],
            "plex_artist_merges": [
                {
                    "identity_id": _MARA["identity_id"],
                    "canonical": "Mara Quill",
                    "outcome": "changed",
                }
            ],
        }
        return answer

    service.preview_artist_name_unify = planned  # type: ignore[method-assign]
    page, _saved = _artists(qtbot, service, {})
    keys = [item["identity_id"] for item in service.items]
    apply(qtbot, page, keys)
    assert not page.checked_rows()
    page.select_key(keys[0])
    assert "1 file could not be written. Activity shows why." in _panel(page).inspector.note.text()
    page.select_key(keys[1])
    note = _panel(page).inspector.note.text()
    assert "The write took 1 of 12 files." in note and "“Mara Quill”" in note


def test_a_ticked_artist_that_changed_comes_back_with_that_reason(qtbot: Any) -> None:
    kept, changed = _artist({"Ada Fern": 1, "ADA FERN": 1}), _artist({"Bix": 1, "BIX": 1})
    service = _Service([kept, changed])
    preview = service.preview_artist_name_unify

    def planned(**kwargs: Any) -> dict[str, Any]:
        answer = preview(**kwargs)
        for item in answer["files"]:
            for change in item["changes"]:
                if change["identity_id"] == changed["identity_id"]:
                    change["to"] = "Another Name"
        return answer

    service.preview_artist_name_unify = planned  # type: ignore[method-assign]
    page, _saved = _artists(qtbot, service, {})
    apply(qtbot, page, [kept["identity_id"], changed["identity_id"]])
    assert [row.key for row in page.rows] == [changed["identity_id"]]
    page.select_key(changed["identity_id"])
    assert "changed since the check, so the write left it out" in (
        _panel(page).inspector.note.text()
    )


def test_a_tick_stays_only_on_what_it_confirmed() -> None:
    tool = ArtistNamesTool()
    before = tool._row(_MARA, True, True)
    # Who chose the spelling is no part of it: a plan saves the picked ones.
    saved = tool._row({**_MARA, "canonical_source": "user_override"}, True, True)
    assert tool.proposal(before) == tool.proposal(saved)
    for other in (
        {**_MARA, "plex_artists": _MARA["plex_artists"][:1]},
        {**_MARA, "spellings": _MARA["spellings"][:2]},
        {**_MARA, "variants": []},
    ):
        assert tool.proposal(before) != tool.proposal(tool._row(other, True, True))


def test_a_merge_in_plex_has_no_undo_and_the_header_says_so(qtbot: Any) -> None:
    page, _saved = _artists(qtbot, _Service([_MARA, _artist({"Bix": 1, "BIX": 1})]), {})
    assert page._view is not None
    header = page._view.shell.header
    assert header.touches.touches == ("files", "undo")  # nothing in Plex until it is chosen
    page.findChild(QCheckBox, "toolRunOption_plex").setChecked(True)
    assert header.touches.touches == ("files", "plex", "some_undo")


# Genres -----------------------------------------------------------------------------------------


def _unread(count: int) -> str:
    return f"{count} not checked"


LEFT = genres.row(7, "junk", "Glimble", [], "none")
HELD = genres.row(
    8, "hierarchy", "Rock", ["Rock", "Pop"], "musicbrainz_hierarchy", held="one_genre"
)
# What is left open, the line under the heading, and the step Review.
RULES: dict[str, tuple[dict[str, Any], str, str]] = {
    "unread": ({"files_unread": 2}, "2 tracks could not be read at the last scan.", _unread(2)),
    "away": ({"out_of_reach_count": 3}, "3 were not there at the last scan.", _unread(3)),
    "first genre": (
        {"read_required": 4},
        "Only the first genre of 4 tracks was checked.",
        _unread(4),
    ),
    "missing": (
        {"missing_left_out": 5},
        "5 tracks without a genre are left out by your genre settings.",
        "5 can't be put right here",
    ),
    "silent": (
        {"mirror_lookup_failures": 3},
        "MusicBrainz did not answer 3 questions.",
        _unread(1),
    ),
    "left alone": ({}, "1 track stays as it is.", "1 can't be put right here"),
    "cancelled": (
        {"not_reached": 6},
        "this is only a part. 6 tracks were not looked at.",
        "Not finished",
    ),
    "nothing there": ({"examined": 0}, "", "0 found"),
}
ORDER: dict[str, tuple[dict[str, Any], str, str]] = {
    "unread": ({"files_unread": 2}, "2 tracks could not be read at the last scan.", _unread(2)),
    "away": ({"out_of_reach_count": 1}, "1 was not there at the last scan.", _unread(1)),
    "first genre": ({"read_required": 4}, "4 need Read every genre.", _unread(4)),
    "unwritable": (
        {"unwritable": 1},
        "1 track holds a genre that can't be written",
        "1 can't be put right here",
    ),
    "left alone": ({}, "1 track stays as it is.", "1 can't be put right here"),
    "cancelled": (
        {"examined": 40},
        "this is only a part. 60 tracks were not looked at.",
        "Not finished",
    ),
    "nothing there": ({"examined": 0, "total": 0}, "Checked 0 of 0 tracks.", "0 found"),
}


def _genres(qtbot: Any, order: bool, way: str, stats: dict[str, Any]) -> GenresPage:
    service = genres.Service([(HELD if order else LEFT)] if way == "left alone" else [])
    service.more = {
        "stats": {"examined": 100, "total": 100, **stats},
        **({"kind": "hierarchy"} if order else {}),
        **({"status": "stopped"} if way == "cancelled" else {}),
    }
    page = genres.make(qtbot, service)
    if order:
        page.fix_choice.setCurrentIndex(page.fix_choice.findData(FIX_ORDER))
    page.check_button.click()
    genres.idle(qtbot, page)
    return page


@pytest.mark.parametrize(
    ("order", "way"), [*((False, way) for way in RULES), *((True, way) for way in ORDER)]
)
def test_no_genre_check_with_something_left_out_says_that_all_is_fine(
    qtbot: Any, order: bool, way: str
) -> None:
    stats, named, review = (ORDER if order else RULES)[way]
    page = _genres(qtbot, order, way, stats)
    assert page.summary.headline_label.text() not in {CLEAN, IN_ORDER}
    assert _review(page) == review and _checked_steps(page) == {PAGE_CHECK, PAGE_REVIEW}
    assert named in page.summary.note_label.text()


@pytest.mark.parametrize("order", [False, True])
def test_a_genre_check_of_everything_says_that_all_is_fine(qtbot: Any, order: bool) -> None:
    page = _genres(qtbot, order, "", {})
    assert page.summary.headline_label.text() == (IN_ORDER if order else CLEAN)
    assert _review(page) == NOTHING and not _checked_steps(page)
    # The answer is about what was looked for, not about the other choice: it goes with it, and
    # only a new check brings one back.
    for _there_and_back in range(2):
        page.fix_choice.setCurrentIndex(1 - page.fix_choice.currentIndex())
        assert page.summary.headline_label.text() == "Not checked yet" and _review(page) == ""
        assert "Checked" not in page.summary.note_label.text()


@pytest.mark.parametrize("order", [False, True])
def test_a_track_that_is_no_longer_there_is_only_a_quiet_line(qtbot: Any, order: bool) -> None:
    page = _genres(qtbot, order, "", {"gone_count": 1})
    assert page.summary.headline_label.text() == (IN_ORDER if order else CLEAN)
    assert _review(page) == NOTHING and not _checked_steps(page)
    assert "1 file is no longer there." in page.summary.note_label.text()


def test_the_genres_page_counts_the_tracks_out_of_reach_before_the_check(qtbot: Any) -> None:
    service = genres.Service()
    service.left_out = {"out_of_reach_count": 4, "gone_count": 1}
    page = genres.make(qtbot, service)
    page.count_unread()
    said = "4 were not there at the last scan. 1 file is no longer there."
    qtbot.waitUntil(lambda: said in page.summary.note_label.text())
    assert page.summary.note_label.text().startswith("Check compares the genres of every track")


def test_a_repair_waits_while_the_choice_above_it_is_another_one(qtbot: Any) -> None:
    page = genres.checked(qtbot, genres.Service())
    assert page.repair_button.isEnabled()
    page.fix_choice.setCurrentIndex(page.fix_choice.findData(FIX_ORDER))
    assert not page.repair_button.isEnabled()
    page.fix_choice.setCurrentIndex(page.fix_choice.findData(FIX_RULES))
    assert not page.repair_button.isEnabled()  # the other choice took the list away
    page.check_button.click()
    genres.idle(qtbot, page)
    assert page.repair_button.isEnabled()


@pytest.mark.parametrize(("rows", "tone"), [(genres.ROWS[:5], "ok"), (genres.ROWS, "neutral")])
def test_the_card_after_a_repair_is_green_only_when_nothing_is_left_open(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]], tone: str
) -> None:
    monkeypatch.setattr("beatneat.ui.genres_page.confirm_write", lambda *_a, **_k: True)
    service = genres.Service(rows)
    service.more = {"stats": {"examined": 100}}
    page = genres.checked(qtbot, service)
    genres.repair(qtbot, page, service)
    assert page.outcome.tone == tone


# A repair that broke off ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "still_open", "told", "note"),
    [
        (
            3,
            (0, 0),
            "3 tracks were changed before that. Activity lists them.",
            "Files changed since",
        ),
        (0, (0, 0), "No track was changed.", "Nothing was written."),
        (
            None,
            (0, 0),
            "Some tracks may be changed already. Look in Activity.",
            "Files may have changed",
        ),
        # A file that could not be put back, alone and with written ones.
        (
            0,
            (1, 0),
            "1 file may have changed and could not be put back. Look in Activity.",
            "Files changed since",
        ),
        (
            2,
            (1, 0),
            "Look in Activity. 2 tracks were changed before that. Activity lists them.",
            "Files changed since",
        ),
        # A file that is still on its way: nobody knows yet.
        (
            0,
            (0, 1),
            "Some tracks may be changed already. Look in Activity.",
            "Files may have changed",
        ),
    ],
)
def test_after_a_repair_that_broke_off_the_page_asks_the_journal(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    written: int | None,
    still_open: tuple[int, int],
    told: str,
    note: str,
) -> None:
    asked: list[datetime] = []

    def journal(_session: object, since: datetime) -> int:
        asked.append(since)
        if written is None:
            raise RuntimeError("the database is gone")
        return written

    class Broken(genres.Service):
        def execute_genre_repair(self, **_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("the disk is full.")

        def session_factory(self) -> Any:
            from contextlib import nullcontext

            return nullcontext(SimpleNamespace())

    monkeypatch.setattr("beatneat.ui.genres_page.confirm_write", lambda *_a, **_k: True)
    monkeypatch.setattr("beatneat.db.genre_repair_repository.genre_repair_writes_since", journal)
    monkeypatch.setattr(
        "beatneat.db.genre_repair_repository.genre_repair_open_writes_since",
        lambda _session, _since: still_open,
    )
    began = datetime.now(UTC)
    page = genres.checked(qtbot, Broken())
    page.repair_button.click()
    qtbot.waitUntil(lambda: bool(asked) and not page._journal.busy, timeout=10_000)
    qtbot.waitUntil(lambda: told in page.outcome.message_label.text(), timeout=10_000)
    assert "The repair stopped: the disk is full." in page.outcome.message_label.text()
    assert note in page.summary.note_label.text()
    assert began <= asked[0] <= datetime.now(UTC)
    # Whatever it wrote, nothing is chosen for the next repair.
    assert not page.cards.ticked()
