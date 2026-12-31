"""0.9.9: Plex artist items, Duplicate albums and Plex playlist repeats say "all right" only when
every item of the scope was checked and nothing stays wrong.

One table for each page: every way an item can go unchecked, or can't be put right here, times
the scopes of that page. None of them may show the all-clear: not the heading, the green step,
the line under Review, the empty list or the saved record.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QLineEdit
from tests.ui import test_v099e_duplicate_albums as albums
from tests.ui import test_v099e_playlist_repeats as repeats
from tests.ui import test_v099e_plex_artists as artists
from tests.ui.tool_pages import apply, cell, idle, open_page

from beatneat.messages import Catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool
from beatneat.ui.plex_artists_tool import PlexArtistsTool
from beatneat.ui.plex_playlist_repeats_tool import PlexPlaylistRepeatsTool
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW

_ALL_RIGHT = {
    message.text
    for message in (
        words.PLEX_REPEATS_NONE,
        words.PLEX_ARTISTS_NONE,
        words.ALBUM_DUPLICATES_NONE,
        words.ALBUM_DUPLICATES_NO_DUPLICATE,
        words.TOOL_RUN_NOTHING_FOUND,
        words.TOOL_PAGE_NONE_LEFT,
    )
}


class Check:
    """A page after its check, and the record it saved."""

    def __init__(
        self,
        qtbot: Any,
        service: Any,
        tool: Any,
        *,
        names: str = "",
        splits: bool = False,
        wait: bool = True,
    ) -> None:
        self.qtbot = qtbot
        self.page, _specs = open_page(qtbot, service, tool)
        self.saved: list[tuple[Any, ...]] = []
        self.page.audited.connect(lambda *facts: self.saved.append(facts))
        if names:
            field = self.page.findChild(QLineEdit, "toolRunFilter_artists")
            assert field is not None
            field.setText(names)
        if splits:
            box = self.page.findChild(QCheckBox, "toolRunOption_splits")
            assert box is not None
            box.setChecked(True)
        self.page.audit_button.click()
        if wait:
            idle(qtbot, self.page, lambda: self.page._audit_summary is not None)

    @property
    def shell(self) -> Any:
        assert self.page._view is not None
        return self.page._view.shell

    @property
    def heading(self) -> str:
        return str(self.shell.summary.headline_label.text())

    @property
    def note(self) -> str:
        return str(self.shell.summary.note_label.text())

    def everything_said(self) -> str:
        return " | ".join(
            (
                self.heading,
                self.note,
                self.page.steps.fact(PAGE_REVIEW),
                self.page._view.empty_text(),
                str(self.saved[-1:]),
            )
        )

    def green(self) -> bool:
        return str(self.page.steps.marks[PAGE_CHECK].property("step")) == "done"

    def leaves_open(self, unread: int, unsolved: int) -> None:
        said = self.everything_said()
        left = self.page.left_open
        assert (left.unread, left.unsolved) == (unread, unsolved), said
        assert not [text for text in _ALL_RIGHT if text in said], said
        assert "No duplicate" not in said and "agrees" not in said, said
        assert not self.green(), said


def _again(check: Check, keys: list[str]) -> None:
    apply(check.qtbot, check.page, keys)


# Plex playlist repeats ---------------------------------------------------------------------------


def _playlists(unread: set[str], orders: tuple[str, ...]) -> repeats.Service:
    service = repeats.Service()
    service.orders = {key: service.orders[key] for key in orders}
    service.unread = unread
    return service


@pytest.mark.parametrize(
    ("unread", "orders", "heading", "note"),
    [
        ({"30"}, ("30",), "1 could not be read", "0 playlists read"),
        ({"20", "30"}, ("20", "30"), "2 could not be read", "0 playlists read"),
        ({"10"}, ("10", "30"), "1 could not be read", "1 playlist read"),
        (
            {"30"},
            ("10", "20", "30"),
            "2 playlists have repeats · 1 could not be read",
            "2 playlists read",
        ),
    ],
)
def test_a_playlist_that_plex_does_not_return_is_named(
    qtbot: Any, unread: set[str], orders: tuple[str, ...], heading: str, note: str
) -> None:
    check = Check(qtbot, _playlists(unread, orders), PlexPlaylistRepeatsTool())
    check.leaves_open(len(unread), 0)
    assert (check.heading, check.note.split(" · ")[-1]) == (heading, note)
    # It is neither "With repeats" nor "No repeats", and one click lists it with its reason.
    chips = check.page._view.chips["show"]
    assert chips.count("repeats") + chips.count("none") == len(orders) - len(unread)
    check.shell.summary.open_button.click()
    assert check.page.table.rowCount() == len(unread)
    assert cell(check.page, 0, 4) == "Left out: Could not be read"


def test_every_playlist_read_is_all_right(qtbot: Any) -> None:
    check = Check(qtbot, _playlists(set(), ("30",)), PlexPlaylistRepeatsTool())
    assert check.heading == "No playlist has repeats" and check.green()
    assert check.note.endswith("1 playlist read")


def test_without_a_playlist_nothing_is_claimed(qtbot: Any) -> None:
    check = Check(qtbot, _playlists(set(), ()), PlexPlaylistRepeatsTool())
    assert check.heading == "Plex has no playlist to check"
    assert "No playlist has repeats" not in check.everything_said()


def test_a_playlist_that_plex_does_not_return_after_the_change_is_named(qtbot: Any) -> None:
    service = _playlists(set(), ("20", "30"))
    check = Check(qtbot, service, PlexPlaylistRepeatsTool())
    real = service.execute_plex_playlist_repeats

    def lost(*args: Any, **kwargs: Any) -> Any:
        service.unread = {"20"}
        return real(*args, **kwargs)

    service.execute_plex_playlist_repeats = lost  # type: ignore[method-assign]
    _again(check, ["20"])
    check.leaves_open(1, 0)
    assert "1 " in check.heading


# Plex artist items -------------------------------------------------------------------------------


def _unknown(item: dict[str, Any], count: int, **reasons: int) -> dict[str, Any]:
    return {**item, "unknown_track_count": count, "unknown_reasons": reasons}


FINE = artists.FINE[0]
NEW = _unknown(
    artists.item("50", "Artist New", "unknown_tracks", blockers=["no_inventory_tracks"]),
    10,
    not_in_inventory=10,
)
PARTLY = _unknown(artists.item("51", "Artist Partly", "ok"), 2, not_in_inventory=2)
UNTAGGED = _unknown(artists.item("52", "Artist Untagged", "ok"), 1, untagged=1)
HELD = artists.item("53", "Artist Held", "title_differs", blockers=["title_locked"])
MOVED = artists.item("54", "Artist Moved", "mixed", blockers=["unknown_tracks_present"])
EMPTY = artists.item("55", "Artist Empty", "empty", tracks=0, blockers=["no_inventory_tracks"])
COMPARED = "1 artist has tracks that could not be compared"
NOT_HERE = "1 can't be put right here"


@pytest.mark.parametrize("names", ["", "a"])
@pytest.mark.parametrize(
    ("items", "unread", "unsolved", "heading"),
    [
        ([NEW], 1, 0, COMPARED),
        ([PARTLY], 1, 0, COMPARED),
        ([UNTAGGED], 1, 0, COMPARED),
        ([MOVED], 1, 0, COMPARED),
        ([HELD], 0, 1, NOT_HERE),
        ([EMPTY], 0, 1, NOT_HERE),
        ([artists.VARIOUS], 0, 1, NOT_HERE),
        ([artists.APART_A, artists.APART_B], 0, 1, NOT_HERE),
        ([artists.VARIOUS, NEW, PARTLY], 2, 1, None),
        ([artists.STYLED, HELD], 0, 1, f"1 artist to repair or merge · {NOT_HERE}"),
    ],
)
def test_an_artist_that_is_left_open_takes_the_all_clear_away(
    qtbot: Any,
    names: str,
    items: list[dict[str, Any]],
    unread: int,
    unsolved: int,
    heading: str | None,
) -> None:
    check = Check(qtbot, artists.Service([*items, FINE]), PlexArtistsTool(), names=names)
    check.leaves_open(unread, unsolved)
    if not names:
        assert heading is None or check.heading == heading
    elif unread:  # who named them reads how each came out
        assert f"{unread} could not be fully compared" in check.heading
    if names and unsolved:
        assert NOT_HERE in check.heading
    assert not names or ("artists checked: " in check.heading and "1 is right" in check.heading)
    chips = check.page._view.chips["show"]
    # Only what agrees in full counts as such; the others are listed with their reason.
    assert chips.count("agree") == 1
    check.page._view.chips["show"].buttons["agree"].click()
    assert check.page.table.rowCount() == 1
    check.shell.summary.open_button.click()
    assert check.page.table.rowCount() == unread + unsolved
    said = [cell(check.page, row, 3) for row in range(unread + unsolved)]
    assert all(text.startswith("Left out: ") and len(text) > 20 for text in said), said


def test_the_detail_says_why_an_artist_could_not_be_compared(qtbot: Any) -> None:
    tool = PlexArtistsTool()
    new, untagged = tool._row(PARTLY), tool._row(UNTAGGED)
    assert new.cells[1] == untagged.cells[1] == "Some tracks could not be compared"
    assert tool.why(new).text.startswith("BeatNeat does not know all of its tracks.")
    assert "agree" not in tool.why(untagged).text and "no clear artist tag" in untagged.cells[2]
    # Nothing is unknown about an artist without tracks.
    assert tool._row(EMPTY).cells[1:3] == ("Has no tracks", "It cannot be repaired here.")


@pytest.mark.parametrize(
    ("names", "heading"),
    [
        ("Nobody Here", "Plex has no artist called “Nobody Here”."),
        ("Nobody Here; No One", "2 artists checked: 2 are not in Plex."),
        ("Artist 000; Nobody Here", "2 artists checked: 1 is right, 1 is not in Plex."),
        ("Paper Moon; Nobody Here", "2 artists checked: 1 to repair, 1 is not in Plex."),
    ],
)
def test_a_name_that_no_artist_has_is_named(qtbot: Any, names: str, heading: str) -> None:
    service = artists.Service([artists.STYLED, *artists.FINE])
    check = Check(qtbot, service, PlexArtistsTool(), names=names)
    # The question is answered, so the check left nothing open (0.9.10).
    left = check.page.left_open
    assert (left.unread, left.unsolved) == (0, 0) and check.green()
    assert check.heading == heading
    listed = [cell(check.page, row, 1) for row in range(check.page.table.rowCount())]
    assert "Nobody Here" in listed and "agrees" not in check.heading


@pytest.mark.parametrize(
    ("names", "heading"),
    [
        ("", "Every artist agrees with its tracks"),
        ("Artist", "3 artists checked: 3 are right."),
    ],
)
def test_artists_that_all_agree_are_all_right(qtbot: Any, names: str, heading: str) -> None:
    check = Check(qtbot, artists.Service(artists.FINE), PlexArtistsTool(), names=names)
    assert check.heading == heading and check.green()
    assert "3 artists read" in check.note


def test_a_library_without_artists_is_not_all_right(qtbot: Any) -> None:
    check = Check(qtbot, artists.Service([]), PlexArtistsTool())
    assert check.heading == "Plex has no artist to check"
    assert "agrees" not in check.everything_said() and "such a name" not in check.note


def test_artists_beyond_the_listed_ones_are_counted(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.ui.plex_artists_tool._AGREE_LISTED", 2)
    monkeypatch.setattr("beatneat.ui.plex_artists_tool._PAGE", 2)
    partly = [{**PARTLY, "rating_key": str(500 + index)} for index in range(5)]
    check = Check(qtbot, artists.Service([*partly, *artists.FINE]), PlexArtistsTool())
    check.leaves_open(5, 0)
    chips = check.page._view.chips["show"]
    assert (chips.count("left"), chips.count("agree"), len(check.page.rows)) == (5, 3, 2)
    # A name can have more of them than a check lists, too.
    check = Check(
        qtbot, artists.Service([*partly, *artists.FINE]), PlexArtistsTool(), names="Artist"
    )
    check.leaves_open(5, 0)
    assert "8 artists read" in check.note


def test_after_a_repair_the_artists_left_open_stay_named(qtbot: Any) -> None:
    service = artists.Service([artists.STYLED, artists.VARIOUS, PARTLY, FINE])
    check = Check(qtbot, service, PlexArtistsTool())
    _again(check, ["10"])
    check.leaves_open(1, 1)
    assert check.heading == f"{NOT_HERE} · {COMPARED}"


def test_a_repaired_artist_with_tracks_nobody_knows_stays_listed(qtbot: Any) -> None:
    service = artists.Service([artists.STYLED, FINE])
    check = Check(qtbot, service, PlexArtistsTool())
    service.items = [_unknown(artists.STYLED, 1, not_in_inventory=1), FINE]
    _again(check, ["10"])
    check.leaves_open(1, 0)


# Duplicate albums --------------------------------------------------------------------------------

DIFFERENT = albums.group(900, keep=["different_agent_releases"])
UNREADABLE = albums.group(901, keep=["various_artists_unproven", "container_unreadable"])
MANY = albums.group(902, keep=["too_many_containers"])


@pytest.mark.parametrize(("names", "splits"), [("", False), ("", True), ("Ferry Lights", False)])
@pytest.mark.parametrize(
    ("groups", "unread", "unsolved", "heading"),
    [
        ([UNREADABLE], 1, 0, "1 could not be read"),
        ([DIFFERENT, UNREADABLE], 1, 0, "1 could not be read"),
        ([MANY], 0, 1, NOT_HERE),
        ([MANY, UNREADABLE], 1, 1, f"{NOT_HERE} · 1 could not be read"),
        ([albums.group(1), UNREADABLE], 1, 0, "1 album to put right · 1 could not be read"),
    ],
)
def test_an_album_that_is_left_open_takes_the_all_clear_away(
    qtbot: Any,
    names: str,
    splits: bool,
    groups: list[dict[str, Any]],
    unread: int,
    unsolved: int,
    heading: str,
) -> None:
    service = albums.Service(groups)
    service.splits = []
    check = Check(qtbot, service, AlbumDuplicatesTool(), names=names, splits=splits)
    check.leaves_open(unread, unsolved)
    assert check.heading == heading
    assert ("Various Artists splits not looked for" in check.note) is not splits
    left = [row for row in check.page.rows if row.unread or row.unsolved]
    assert {row.left_out for row in left} <= {
        "Plex did not return all of its tracks",
        "Too many copies to merge at once",
    }
    assert all(AlbumDuplicatesTool._why_group(row).text == f"{row.left_out}." for row in left)
    # Copies that could not be compared have no known reason to be there twice.
    assert not any(row.cells[3] for row in left if row.unread)


def _attention(service: albums.Service) -> None:
    service.attention = True


def _nobody_decided(service: albums.Service) -> None:
    service.undecided, service.splits = service.splits, []


def _strangers(service: albums.Service) -> None:
    service.splits = []
    service.uncompared = {"unmapped": 2, "not_in_inventory": 3, "compilation_flags_unread": 1}


def _without_artist(service: albums.Service) -> None:
    service.splits, service.no_artist = [], 2


@pytest.mark.parametrize(
    ("change", "unread", "unsolved", "heading"),
    [
        (_attention, 0, 2, "2 stopped by a setting"),
        (_nobody_decided, 0, 2, "2 can't be put right here"),
        (_strangers, 6, 0, "6 tracks could not be compared"),
        (_without_artist, 2, 0, "2 albums have no artist in Plex"),
    ],
)
def test_a_split_that_is_left_open_takes_the_all_clear_away(
    qtbot: Any,
    change: Callable[[albums.Service], None],
    unread: int,
    unsolved: int,
    heading: str,
) -> None:
    service = albums.Service([DIFFERENT])
    change(service)
    check = Check(qtbot, service, AlbumDuplicatesTool(), splits=True)
    check.leaves_open(unread, unsolved)
    assert check.heading == heading and "not looked for" not in check.note
    rows = [row for row in check.page.rows if row.unsolved]
    assert len(rows) == unsolved and all(row.left_out and not row.selectable for row in rows)
    assert "5,432 Plex albums read" in check.note or unread == 2


def test_the_undecided_folders_are_not_listed_twice_and_all_counted(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.ui.album_duplicates_tool.SPLIT_PAGE", 2)
    service = albums.Service([])
    # One folder holds a decided album beside the undecided one.
    service.undecided = [
        albums.unit("M:\\Music\\MORE", "Old Hits"),
        *(albums.unit(f"M:\\Music\\Raw {index}", "Raw") for index in range(4)),
    ]
    check = Check(qtbot, service, AlbumDuplicatesTool(), splits=True)
    check.leaves_open(0, 1 + 3)
    assert check.page._view.chips["show"].count("splits") == 2 + 1 + 3


@pytest.mark.parametrize(
    ("names", "heading"),
    [
        ("Nobody Here", "Plex has no artist called “Nobody Here”."),
        (
            "Ferry Lights; Nobody Here",
            "2 artists checked: 1 album stays separate, 1 is not in Plex.",
        ),
    ],
)
@pytest.mark.parametrize("splits", [False, True])
def test_a_name_without_an_album_is_named(
    qtbot: Any, names: str, heading: str, splits: bool
) -> None:
    service = albums.Service([DIFFERENT] if ";" in names else [])
    service.nobody, service.no_artist = ["Nobody Here"], 7
    check = Check(qtbot, service, AlbumDuplicatesTool(), names=names, splits=splits)
    # The answer is known (0.9.10), so it leaves nothing open.
    assert (check.page.left_open.unread, check.page.left_open.unsolved) == (0, 0)
    assert check.heading == heading
    assert not [text for text in _ALL_RIGHT if text in check.everything_said()]
    # The option covers the whole library only, so a check for names never looked for splits.
    assert "Various Artists splits not looked for" in check.note


def test_albums_that_are_all_right(qtbot: Any) -> None:
    service = albums.Service([DIFFERENT])
    service.splits = []
    check = Check(qtbot, service, AlbumDuplicatesTool())
    assert check.heading == "No duplicate album" and check.green()
    assert check.note.endswith("5,432 Plex albums read · Various Artists splits not looked for")
    check = Check(qtbot, service, AlbumDuplicatesTool(), splits=True)
    assert check.heading == "No album to put right" and check.green()
    assert "not looked for" not in check.note


def test_a_paused_album_check_keeps_what_is_left_open(qtbot: Any) -> None:
    groups = [UNREADABLE, *(albums.group(index, keep=["edition_conflict"]) for index in range(150))]
    service = albums.Service(groups)
    service.wait_at = 0
    check = Check(qtbot, service, AlbumDuplicatesTool(), wait=False)
    page: ToolRunPage = check.page
    qtbot.waitUntil(service.waiting.is_set, timeout=30_000)
    page.pause_button.click()
    idle(qtbot, page, lambda: page.audit_run.state == "paused")
    assert "No duplicate" not in check.everything_said() and not check.green()
    service.wait_at = None
    page.continue_button.click()
    idle(qtbot, page, lambda: page.audit_run.state == "finished")
    check.leaves_open(1, 0)
    assert check.heading == "1 could not be read"


def test_after_a_merge_the_albums_left_open_stay_named(qtbot: Any) -> None:
    service = albums.Service([albums.group(1), UNREADABLE, MANY])
    service.splits = []
    check = Check(qtbot, service, AlbumDuplicatesTool())
    real = service.execute_plex_album_consolidation

    def merged(*args: Any, **kwargs: Any) -> Any:
        result = real(*args, **kwargs)
        service.groups = service.groups[1:]
        return result

    service.execute_plex_album_consolidation = merged  # type: ignore[method-assign]
    _again(check, ["7:1"])
    check.leaves_open(1, 1)
    assert check.heading == f"{NOT_HERE} · 1 could not be read"


def test_a_folder_plex_no_longer_explains_is_not_checked(qtbot: Any) -> None:
    tool = AlbumDuplicatesTool()
    row = tool._split_row([albums.unit("M:\\Music\\Hits", "Summer Hits")])
    tool._folder_rows = {row.key: row}
    again = tool._folder_again(None, row.key, lambda *_facts: None, lambda: False)
    assert again is not None and again.unread and not again.selectable


# Every page --------------------------------------------------------------------------------------


@pytest.mark.parametrize("page", ["repeats", "artists", "albums"])
def test_a_cancelled_check_claims_nothing(qtbot: Any, page: str) -> None:
    hold = threading.Event()
    if page == "repeats":
        service: Any = _playlists(set(), ("30",))
        service.orders["40"] = ("Tide Mix", ["g", "h"])
        service.hold = hold
        check = Check(qtbot, service, PlexPlaylistRepeatsTool(), wait=False)
        qtbot.waitUntil(lambda: bool(service.called("preview")), timeout=30_000)
    elif page == "artists":
        service = artists.Service(artists.FINE, wait=True)
        check = Check(qtbot, service, PlexArtistsTool(), wait=False)
        qtbot.waitUntil(lambda: bool(service.called("audit")), timeout=30_000)
    else:
        service = albums.Service([{**DIFFERENT, "group_id": f"7:{n}"} for n in range(150)])
        service.wait_at = 0
        check = Check(qtbot, service, AlbumDuplicatesTool(), wait=False)
        qtbot.waitUntil(service.waiting.is_set, timeout=30_000)
    check.page._cancel_now()
    hold.set()
    idle(qtbot, check.page)
    said = check.everything_said().replace("Nothing found so far", "")
    assert not [text for text in _ALL_RIGHT if text in said], said
    assert not check.green() and not check.saved, said


def test_the_numbers_follow_the_language() -> None:
    with using_catalog(Catalog("de")):
        artist = PlexArtistsTool._row({**FINE, "track_count": 1_234})
        members = [{**artists.TWIN_A, "track_count": 1_000}, {**artists.TWIN_B, "track_count": 234}]
        twins = PlexArtistsTool._merge_row(artists.TWIN_A["merge"], members)
        assert artist.cells[3] == twins.cells[3] == "1.234"
        service = _playlists({"30"}, ("30",))
        item = {"rating_key": "30", "title": "Slow Sunday", "leaf_count": 1_234}
        unread = PlexPlaylistRepeatsTool._read(service, item, restorable=False)
        service.orders["20"] = ("Night Drive", ["d"] * 1_235)
        item = {"rating_key": "20", "title": "Night Drive", "leaf_count": 1_235}
        read = PlexPlaylistRepeatsTool._read(service, item, restorable=False)
        assert unread.cells[1] == "1.234" and read.cells[1:3] == ("1.235", "1.234")
        album = albums.group(1)
        album["containers"][0]["track_count"] = 1_234
        assert "1.234" in AlbumDuplicatesTool._group_row(album).cells[4]
