"""The picture of a playlist's order and what stands behind it (0.9.11)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from tests.fake_playlists import FakePlaylists, FakePlaylistServer

from beatneat.application.playlist_contract import BLOCKS, blocked
from beatneat.ui.playlist_arrange_model import (
    ALL,
    BESIDE,
    COLUMN_AFTER,
    COLUMN_ARTIST,
    COLUMN_KEEP,
    COLUMN_NOW,
    COLUMN_SONG,
    KEPT,
    LEAVE,
    ReadPlaylist,
    SongsModel,
    Switches,
    TickTable,
    change_words,
    notice_words,
    shown,
)
from beatneat.ui.playlist_picture import (
    PictureLegend,
    PlaylistPictureView,
    bars,
    picture_words,
    songs_per_bar,
)


@pytest.fixture(scope="module")
def app() -> Iterator[QApplication]:
    found = QApplication.instance()
    yield found if isinstance(found, QApplication) else QApplication([])


def read(entries: str, **more: Any) -> ReadPlaylist:
    program = FakePlaylists("plex")
    ref = program.add("Long drive", entries)
    server = FakePlaylistServer(program)
    return ReadPlaylist(
        server.invoke("library.playlists.read", {"playlist": str(ref), "limit": 10_000}), **more
    )


def test_the_order_on_screen_is_the_order_the_server_works_out() -> None:
    program = FakePlaylists("plex")
    ref = program.add("Long drive", "aabbccaAbdefgaabbcc")
    server = FakePlaylistServer(program)
    document = server.invoke("library.playlists.read", {"playlist": str(ref), "limit": 10_000})
    playlist = ReadPlaylist(document).with_pin(document["entries"][4]["entry"], on=True)
    for switches in (
        Switches(repeats=True),
        Switches(shuffle=True, seed=12),
        Switches(repeats=True, shuffle=True, spread=True, strength=100, seed=2**32 - 1),
    ):
        item = shown(playlist, switches)
        preview = server.invoke(
            "library.playlists.arrange.preview",
            {
                "playlists": [
                    {
                        "playlist": str(ref),
                        "digest": playlist.digest,
                        "pinned": sorted(playlist.pinned),
                    }
                ],
                "include_order": True,
                **switches.arguments(),
            },
        )["playlists"][0]
        assert item.order == preview["order"]
        assert item.moved == preview["moved"]
        assert item.after.between == preview["after"]["between"]


def test_the_rows_say_where_each_song_goes_and_which_leave() -> None:
    playlist = read("abaAc")
    item = shown(playlist, Switches(repeats=True))
    assert (item.repeats, item.leaves, item.moved) == (1, 1, 1)
    assert change_words([item]) == "1 repeat leaves, 1 song moves"
    app_model = shown(playlist, Switches())
    assert app_model.repeats == 1 and app_model.leaves == 0
    assert change_words([app_model]) == "Nothing changes"


def test_shortened_playlists_name_each_impossible_lock_before_change() -> None:
    playlist = read("aAbc")
    item = shown(playlist.with_pin(playlist.entries[3]["entry"], on=True), Switches(repeats=True))
    warning = item.moved_pins
    assert len(warning) == 1
    assert all(word in warning[0] for word in ("Song 4", "4", "3", "shorter"))
    assert not shown(playlist, Switches(repeats=True)).moved_pins


def test_spread_explains_guests_even_with_different_leads() -> None:
    from beatneat.ui.playlist_switches import reach_words

    playlist = read("abc")
    for entry in playlist.entries[:2]:
        entry["also"] = ["Guest"]
    for pinned in (frozenset(), frozenset(e["entry"] for e in playlist.entries[:2])):
        item = shown(ReadPlaylist(playlist.document, pinned), Switches(spread=True))
        assert "guest" in reach_words([item], "artist").lower()


def test_song_name_includes_the_excerpt_range() -> None:
    from beatneat.ui.playlist_arrange_model import song_name

    assert song_name({"title": "Encore", "start_time": "60", "stop_time": "120"}) == (
        "Encore · 60 to 120 seconds"
    )


def test_the_songs_table(app: QApplication) -> None:
    view = TickTable("Songs", COLUMN_KEEP)
    model = SongsModel(view)
    view.setModel(model)
    kept: list[tuple[str, bool]] = []
    model.kept.connect(lambda entry, on: kept.append((entry, on)))
    playlist = read("abaAc")
    model.show_songs(shown(playlist, Switches(repeats=True)), "artist", ALL)

    def text(row: int, column: int) -> object:
        return model.index(row, column).data()

    assert [text(row, COLUMN_AFTER) for row in range(5)] == ["1", "2", "3", "4", "leaves"]
    assert [text(row, COLUMN_NOW) for row in range(5)] == ["1", "2", "3", "5", "4"]
    assert (text(0, COLUMN_SONG), text(0, COLUMN_ARTIST)) == ("Song 1", "Artist A")
    assert model.counts == {ALL: 5, LEAVE: 1, KEPT: 0, BESIDE: 0}
    model.show_kind(LEAVE)
    assert model.rowCount() == 1 and text(0, COLUMN_NOW) == "4"

    model.show_kind(ALL)
    view.setCurrentIndex(model.index(1, COLUMN_SONG))
    view.tick(1)  # Space, whichever cell has the focus
    assert kept == [(playlist.entries[1]["entry"], True)]
    model.show_songs(shown(playlist.with_pin(kept[0][0], on=True), Switches()), "artist", KEPT)
    assert model.rowCount() == 1
    checked = model.index(0, COLUMN_KEEP).data(Qt.ItemDataRole.CheckStateRole)
    assert checked == Qt.CheckState.Checked
    # While a step runs the ticks rest.
    model.locked = True
    view.tick(0)
    assert len(kept) == 1
    view.deleteLater()


def test_the_picture_has_a_sentence_for_screen_readers(app: QApplication) -> None:
    item = shown(read("aabb"), Switches(spread=True, strength=100))
    words = picture_words(item.picture, after=True)
    assert words == (
        "Now: 4 songs, 2 beside one of their own. After: 4 songs, 0 beside one of their own."
    )
    view = PlaylistPictureView()
    view.set_picture(item.picture, after=True)
    assert view.accessibleName() and view.accessibleDescription() == words
    both = view.sizeHint().height()
    view.set_picture(item.picture, after=False)
    assert view.sizeHint().height() < both
    assert "After" not in view.accessibleDescription()
    view.deleteLater()


def test_the_legend_names_only_what_the_picture_shows(app: QApplication) -> None:
    legend = PictureLegend()
    playlist = read("aabaAcd")
    pinned = playlist.with_pin(playlist.entries[0]["entry"], on=True)
    legend.set_picture(shown(playlist, Switches()).picture, after=False, beside="Same artist")
    assert [sign for sign, _text in legend.entries] == [0, 1, 2, 3, "beside"]
    assert legend.entries[0][1] == "Artist A"
    item = shown(pinned, Switches(repeats=True, spread=True))
    legend.set_picture(item.picture, after=True, beside="Same artist")
    assert {"leaves", "kept"} <= {sign for sign, _text in legend.entries}
    legend.deleteLater()


def test_a_long_playlist_has_bars_of_several_songs(app: QApplication) -> None:
    assert songs_per_bar(60, 600) == 1
    assert songs_per_bar(10_000, 800) == 50
    marks = shown(read("aabbccdd" * 25), Switches()).picture.now
    grouped = bars(marks, 8)
    assert len(grouped) == 25
    assert all(sum(bar.shares) == 8 and bar.beside for bar in grouped)
    view = PlaylistPictureView()
    view.resize(400, 80)
    view.set_picture(shown(read("ab" * 200), Switches()).picture, after=False)
    assert view.per_bar > 1
    found = view.place_at(399, 12)
    assert found is None or found[2] <= 399
    after, first, last = view.place_at(100, 12) or (True, 0, 0)
    assert not after and last - first == view.per_bar - 1
    view.grab()
    view.deleteLater()


@pytest.mark.parametrize("code", sorted(BLOCKS))
def test_every_reason_has_its_words_in_the_catalog(code: str) -> None:
    """The page speaks the reader's language, and in English it says what the server says."""

    fields = {field: "Long drive" for field in re.findall(r"{(\w+)}", BLOCKS[code][0])}
    notice = blocked(code, **fields).document()
    assert notice_words(notice) == (notice["reason"], notice["help"])


def test_words_the_server_did_not_take_from_its_list_stay() -> None:
    own = {"code": "not_yet", "reason": "Kodi is asleep.", "help": "Wake it.", "copy": False}
    assert notice_words(own) == ("Kodi is asleep.", "Wake it.")
    assert notice_words({**own, "code": "something_new"}) == ("Kodi is asleep.", "Wake it.")
