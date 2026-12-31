"""0.9.10: Sync to Plex lists the tracks of a scope as soon as it is chosen, by name and with their
number, before anything is compared. (The page showed an empty list until a comparison, and the
owner saw "no files to compare".)"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt

from beatneat.db.sync_tracks import ListedTracks
from beatneat.ui import review_messages as msg
from beatneat.ui.plex_sync_form import AT_ONCE, FOLDERS, LIBRARY, TRACKS, PlexSyncForm
from beatneat.ui.plex_sync_rows import ALL, MATCHES, UNREAD, sync_review
from beatneat.ui.plex_sync_table import AFTER, FIELD, IN_FILE, IN_PLEX, TICK, TRACK

WAIT_MS = 20_000
MUSIC, MORE = Path("C:/Synthetic/Music"), Path("C:/Synthetic/Vinyl")


class _Job:
    def can_pause(self) -> bool:
        return True

    can_cancel = can_continue = can_pause


class _Controller:
    """What the page asks its controller, with the tracks that Library has selected."""

    def __init__(self) -> None:
        self.sync_job = _Job()
        self.selected: tuple[Path, ...] = ()
        self.compared: list[str] = []
        self.setup = self.problem = ""
        self.free = True

    def owns_tool_job(self, _form: object) -> bool:
        return False

    def clear_tool_preview(self, _form: object) -> None: ...

    def setup_reason(self) -> str:
        return self.setup

    def connection_problem(self) -> str:
        return self.problem

    def compares_at_once(self) -> bool:
        return self.free

    def selected_track_count(self) -> int:
        return len(self.selected)

    def selected_tracks(self) -> tuple[Path, ...]:
        return self.selected

    def preview_tool_scope(self, form: PlexSyncForm, *_scope: Any, **_more: Any) -> None:
        self.compared.append(form.scope_cards.value())


def _songs(count: int, folder: Path = MUSIC) -> ListedTracks:
    return ListedTracks.of(
        (str(folder / f"{at:06d}.mp3"), f"Song {at}", "Mara Quill", "Paper Moons", None)
        for at in range(count)
    )


class _Library:
    """``read_songs`` over made-up folders; ``gate`` holds a read back."""

    def __init__(self, **counts: int) -> None:
        self.counts = counts
        self.gate = threading.Event()
        self.gate.set()
        self.gaps: list[dict[str, Any]] = []
        self.fails = ""

    def __call__(
        self, folders: tuple[Path, ...], tracks: tuple[Path, ...], tell: Callable[[int], object]
    ) -> tuple[ListedTracks, list[dict[str, Any]]]:
        tell(7)
        self.gate.wait(20)
        if self.fails:
            raise OSError(self.fails)
        if tracks:
            named = ((str(path), path.stem, "Mara Quill", "", None) for path in tracks)
            return ListedTracks.of(named), []
        songs = ListedTracks()
        for folder in folders:
            held = _songs(self.counts.get(folder.name, 0), folder)
            songs.extend(held[at] for at in range(len(held)))
        return songs, self.gaps


def _page(
    qtbot: Any, library: _Library, *, selected: int = 0, folders: tuple[Path, ...] = (MUSIC,)
) -> tuple[PlexSyncForm, _Controller]:
    controller = _Controller()
    controller.selected = tuple(MUSIC / f"chosen {at}.mp3" for at in range(selected))
    page = PlexSyncForm(controller, read_songs=library)  # type: ignore[arg-type]
    qtbot.addWidget(page)
    page.resize(1200, 800)
    page.set_scope(selected, folders, (MUSIC, MORE))
    page.show()
    return page, controller


def _listed(page: PlexSyncForm) -> list[tuple[str, ...]]:
    model = page.table.model()
    return [
        tuple(model.index(row, column).data() for column in (TRACK, IN_FILE, AFTER))
        for row in range(model.rowCount())
    ]


def test_a_card_lists_its_tracks_before_any_comparison(qtbot: Any) -> None:
    """The owner's way: open the page, choose a card, and see the files."""

    page, controller = _page(qtbot, _Library(Music=3, Vinyl=2))
    controller.free = False  # nothing is compared by itself here
    assert _listed(page) == [] and page.scope_cards.value() == ""
    assert page._empty_text() == msg.PLEX_SYNC_LISTED_HERE()

    page.scope_cards.cards[LIBRARY].button.click()
    qtbot.waitUntil(lambda: len(_listed(page)) == 5, timeout=WAIT_MS)

    assert _listed(page)[0] == ("Song 0", "000000.mp3", "Not compared yet")
    assert [page.table.isColumnHidden(column) for column in (TICK, FIELD, IN_PLEX)] == [True] * 3
    header = page.table.model().headerData
    assert [header(column, Qt.Orientation.Horizontal) for column in (IN_FILE, AFTER)] == [
        "File",
        "State",
    ]
    assert page.summary.headline_label.text() == "5 tracks, not compared yet"
    assert page.compare_button.text() == "Compare 5 tracks" and page.compare_button.isEnabled()
    assert controller.compared == []
    # The detail pane says which file it is, and what happens next.
    assert page.why.why is not None
    assert page.why.why.path == str(MUSIC / "000000.mp3")
    assert page.why.why.text == msg.PLEX_SYNC_COMPARE_FIRST()

    page.scope_cards.cards[FOLDERS].button.click()
    qtbot.waitUntil(lambda: len(_listed(page)) == 3, timeout=WAIT_MS)


def test_the_selected_tracks_are_listed_when_the_page_opens(qtbot: Any) -> None:
    page, controller = _page(qtbot, _Library(), selected=2)
    qtbot.waitUntil(lambda: len(_listed(page)) == 2, timeout=WAIT_MS)
    assert page.scope_cards.value() == TRACKS
    assert _listed(page)[1] == ("chosen 1", "chosen 1.mp3", "Not compared yet")

    # Library's selection changes while the page is away: the new one is listed.
    page.hide()
    controller.selected = (MUSIC / "other.mp3", MUSIC / "third.mp3")
    page.show()
    qtbot.waitUntil(lambda: [row[0] for row in _listed(page)] == ["other", "third"])
    assert controller.compared == [], "nobody chose a card, so nothing is compared by itself"


def test_a_small_scope_that_was_chosen_is_compared_by_itself(qtbot: Any) -> None:
    page, controller = _page(qtbot, _Library(Music=AT_ONCE, Vinyl=1))
    page.scope_cards.cards[FOLDERS].button.click()
    qtbot.waitUntil(lambda: controller.compared == [FOLDERS], timeout=WAIT_MS)
    assert len(_listed(page)) == AT_ONCE, "the list came first"

    # One more, and the person decides.
    page.scope_cards.cards[LIBRARY].button.click()
    qtbot.waitUntil(lambda: len(_listed(page)) == AT_ONCE + 1, timeout=WAIT_MS)
    qtbot.wait(1_200)
    assert controller.compared == [FOLDERS]
    page.compare_button.click()
    assert controller.compared == [FOLDERS, LIBRARY]


def test_compare_waits_for_the_list_and_the_list_says_how_far_it_is(qtbot: Any) -> None:
    library = _Library(Music=3)
    library.gate.clear()
    page, controller = _page(qtbot, library)
    page.compare_scope(FOLDERS)
    qtbot.waitUntil(lambda: "7 tracks so far" in page._empty_text(), timeout=WAIT_MS)
    assert controller.compared == []
    library.gate.set()
    qtbot.waitUntil(lambda: controller.compared == [FOLDERS], timeout=WAIT_MS)
    assert len(_listed(page)) == 3


def test_a_list_that_can_not_be_read_says_why_and_offers_to_try_again(qtbot: Any) -> None:
    library = _Library(Music=3)
    library.fails = "The library is locked."
    page, _controller = _page(qtbot, library)
    page.scope_cards.cards[FOLDERS].button.click()
    qtbot.waitUntil(page.outcome.isVisible, timeout=WAIT_MS)
    assert "The library is locked." in page.outcome.message_label.text()
    library.fails = ""
    [again] = page.outcome.buttons
    again.click()
    qtbot.waitUntil(lambda: len(_listed(page)) == 3, timeout=WAIT_MS)
    assert not page.outcome.isVisible()


def test_nothing_selected_can_be_chosen_and_leads_to_library(qtbot: Any) -> None:
    page, controller = _page(qtbot, _Library(Music=3))
    asked: list[bool] = []
    page.library_requested.connect(lambda: asked.append(True))
    page.scope_cards.cards[TRACKS].button.click()

    assert page.outcome.message_label.text() == msg.PLEX_SYNC_NONE_SELECTED()
    assert not page.compare_button.isEnabled()
    [library] = page.outcome.buttons
    assert library.text() == "Choose tracks in Library"
    library.click()
    assert asked == [True]

    page.hide()
    controller.selected = (MUSIC / "other.mp3",)
    page.show()
    qtbot.waitUntil(lambda: [row[0] for row in _listed(page)] == ["other"], timeout=WAIT_MS)
    assert not page.outcome.isVisible() and page.compare_button.isEnabled()


def test_folders_without_a_track_lead_to_library_too(qtbot: Any) -> None:
    page, _controller = _page(qtbot, _Library())
    page.scope_cards.cards[FOLDERS].button.click()
    qtbot.waitUntil(page.outcome.isVisible, timeout=WAIT_MS)
    assert page.outcome.message_label.text() == msg.PLEX_SYNC_NO_TRACKS()
    [library] = page.outcome.buttons
    with qtbot.waitSignal(page.library_requested, timeout=WAIT_MS):
        library.click()


def test_the_cards_name_their_folders_and_the_last_choice_stays(qtbot: Any) -> None:
    page, _controller = _page(qtbot, _Library(Music=3, Vinyl=2))
    cards = page.scope_cards.cards
    assert cards[FOLDERS].choice.title == "Folders chosen in Library"
    assert cards[LIBRARY].choice.title == "All scanned folders"
    assert cards[FOLDERS].choice.note == "Music" and cards[LIBRARY].choice.note == "Music, Vinyl"
    cards[LIBRARY].button.click()
    qtbot.waitUntil(lambda: len(_listed(page)) == 5, timeout=WAIT_MS)
    assert page.coverage.text() == f"5 tracks · {MUSIC}, {MORE}"

    # Opened again in the same session, now without folders chosen in Library: one card has them
    # all. The choice and its list stay.
    page.set_scope(0, (MUSIC, MORE), (MUSIC, MORE))
    assert list(page.scope_cards.cards) == [TRACKS, FOLDERS]
    assert page.scope_cards.cards[FOLDERS].choice.title == "All scanned folders"
    assert page.scope_cards.value() == FOLDERS
    qtbot.waitUntil(lambda: len(_listed(page)) == 5, timeout=WAIT_MS)
    page.set_scope(0, (MUSIC,), (MUSIC, MORE))
    assert page.scope_cards.value() == LIBRARY

    many = tuple(Path(f"C:/Synthetic/{name}") for name in ("Ash", "Birch", "Cedar", "Dogwood"))
    page.set_scope(0, many, many)
    assert page.scope_cards.cards[FOLDERS].choice.note == "Ash, Birch, Cedar and 1 more"


def _item(path: str, differences: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "source_path": path,
        "status": "different" if differences else "synchronized",
        "differences": differences or {},
        "expected": {"title": Path(path).stem, "artist": "Mara Quill", "album": "Paper Moons"},
    }


def test_after_a_comparison_every_track_has_an_answer(qtbot: Any) -> None:
    library = _Library(Music=4)
    library.gaps = [
        {"check": "tags", "reason": "not_reached", "paths": [str(MUSIC / "away.mp3")], "count": 1}
    ]
    page, controller = _page(qtbot, library)
    controller.free = False
    page.scope_cards.cards[FOLDERS].button.click()
    qtbot.waitUntil(lambda: len(_listed(page)) == 5, timeout=WAIT_MS)
    assert _listed(page)[0][1] == "away.mp3", "what the last scan could not reach is named too"

    paths = [str(MUSIC / f"{at:06d}.mp3") for at in range(4)]
    items = [_item(path) for path in paths]
    items[2] = _item(paths[2], {"title": ("Song 2", "Sonk 2")})
    page.show_comparison(
        sync_review(
            {
                "confirmation_id": "one",
                "preview": {"sources": paths, "comparisons": items, "refresh_metadata": True},
                "not_compared": library.gaps,
            }
        )
    )
    counts = {key: page.chips.count(key) for key in page.chips.buttons}
    assert counts == {ALL: 1, MATCHES: 3, UNREAD: 1, "new": 0, "title": 1}
    assert page.chips.value() == ALL and not page.table.isColumnHidden(TICK)

    page.chips.buttons[MATCHES].click()
    assert _listed(page) == [(f"Song {at}", f"{at:06d}.mp3", "Matches") for at in (0, 1, 3)]
    assert page.why.why is not None and page.why.why.text == msg.PLEX_SYNC_WHY_MATCHES()
    page.chips.buttons[UNREAD].click()
    assert [row[1] for row in _listed(page)] == ["away.mp3"]


def test_the_page_says_how_long_a_comparison_takes_once_it_has_measured_one(qtbot: Any) -> None:
    page, controller = _page(qtbot, _Library(Music=4, Vinyl=99_996))
    controller.free = False
    page.scope_cards.cards[FOLDERS].button.click()
    qtbot.waitUntil(lambda: len(_listed(page)) == 4, timeout=WAIT_MS)
    note = page.summary.note_label
    assert note.text() == msg.PLEX_SYNC_START(), "nothing was measured yet: no guess"

    page.begin("preview")
    page._began -= 0.4  # at least 0.1 s for each track
    paths = [str(MUSIC / f"{at:06d}.mp3") for at in range(4)]
    page.show_comparison(
        sync_review({"preview": {"sources": paths, "comparisons": [_item(one) for one in paths]}})
    )
    page.scope_cards.cards[LIBRARY].button.click()
    qtbot.waitUntil(lambda: len(_listed(page)) == 100_000, timeout=WAIT_MS)
    minutes = int(note.text().split("It takes about ")[1].split()[0].replace(",", ""))
    assert 167 <= minutes < 1_000


def test_when_all_matches_the_list_shows_the_matching_tracks(qtbot: Any) -> None:
    page, controller = _page(qtbot, _Library(Music=2))
    controller.free = False
    page.scope_cards.cards[FOLDERS].button.click()
    qtbot.waitUntil(lambda: len(_listed(page)) == 2, timeout=WAIT_MS)
    paths = [str(MUSIC / f"{at:06d}.mp3") for at in range(2)]
    page.show_comparison(
        sync_review({"preview": {"sources": paths, "comparisons": [_item(one) for one in paths]}})
    )
    assert page.chips.value() == MATCHES
    assert [row[2] for row in _listed(page)] == ["Matches"] * 2
