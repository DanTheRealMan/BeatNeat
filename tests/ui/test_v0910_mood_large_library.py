"""0.9.10: the Mood tool with a whole Library picked: what a click costs, and that the numbers, the
ticks and what a step takes are what they were when every track was looked at.

The tests count work (tracks looked at, rows made), never seconds."""

from __future__ import annotations

import random
from typing import Any

import pytest
from tests.ui.measuring_pages import settle
from tests.ui.mood_library import MoodRuns, many_songs, mood_page, read, song

from beatneat.ui import measuring_page as pages
from beatneat.ui import mood_page as mood_pages
from beatneat.ui.measuring_page import MeasureRows, MeasuringPage
from beatneat.ui.measuring_parts import MeasureRow
from beatneat.ui.mood_page import MoodPage
from beatneat.ui.mood_pane import MoodPane
from beatneat.ui.mood_songs import FIELDS, MoodPick, MoodSongs, PickedPart, song_of

_MOODS = ("", "Upbeat", "Tense", "Calm", "Melancholy")


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pages, "_POLL_MS", 10)
    monkeypatch.setattr(pages, "_RETRY_MS", 10)


def _songs(count: int) -> MoodSongs:
    """Every kind of track: sure, unsure, confirmed as measured or otherwise, tagged, unread."""

    draw = random.Random(3)
    items = many_songs(count)
    for item in items:
        if draw.random() < 0.3:
            item["confirmed_energy"] = draw.choice(("Low", "High"))
        if draw.random() < 0.3:
            item["confirmed_valence"] = draw.choice(("Negative", "Positive"))
    items += [
        song(f"Short {at}", outcome=draw.choice(("read_failed", "too_short_or_unknown")))
        for at in range(count // 20)
    ]
    draw.shuffle(items)
    return MoodSongs(song_of(item | {"group": MoodRuns.group(item)}) for item in items)


def _picks(songs: MoodSongs) -> list[frozenset[int]]:
    draw = random.Random(5)
    every = range(len(songs))
    return [
        frozenset(),
        frozenset(every),
        frozenset(draw.sample(every, 40)),
        frozenset(draw.sample(every, len(songs) // 2)),
        songs.in_box((0.1, 0.4), (0.9, 1.0)),
        *songs.corners.values(),
    ]


def _on_map(qtbot: Any, service: MoodRuns) -> MoodPage:
    page = mood_page(service)
    qtbot.addWidget(page)
    page.show()
    page.show_view("map")
    page.open_saved()
    read(qtbot, page)
    return page


def test_a_pick_has_the_numbers_of_a_look_at_every_track(qtbot: Any) -> None:
    pane = MoodPane()
    qtbot.addWidget(pane)
    songs = _songs(1_500)
    # The same after some tracks were confirmed: their kind and their place are other ones.
    some = {
        song.path: song.confirmed("f" * 32, energy, feel)
        for song, energy, feel in zip(
            [song for song in songs.songs if song.read][::7],
            ("Low", "High", "Unknown", None) * 100,
            (None, "Positive", "Negative", "Unknown", "Positive") * 100,
            strict=False,
        )
    }
    assert len(some) > 200
    for held in (songs, songs.replace(some)):
        assert held.fields(FIELDS) == held.fields(FIELDS, range(len(held)))
        for chosen in _picks(held):
            every = [held.songs[at] for at in sorted(chosen)]
            pick = MoodPick(held, chosen)
            assert (len(pick), pick.first(6)) == (len(every), every[:6])
            fields: dict[int, int] = {}
            for at in chosen:
                if (place := held.places[at]) is not None:
                    field = int(place[1] * FIELDS) * FIELDS + int(place[0] * FIELDS)
                    fields[field] = fields.get(field, 0) + 1
            assert held.fields(FIELDS, chosen) == fields
            found = [song.mood for song in every if song.fills and song.mood]
            assert held.moods(chosen) == {m: found.count(m) for m in _MOODS if m in found}
            pane.show_pick(pick, "")
            for mood in _MOODS:
                pane.confirm_as.setCurrentIndex(pane.confirm_as.findData(mood))
                waits = [
                    (song, bands)
                    for song in every
                    if song.read and any(bands := pane._bands_for(song, mood))
                ]
                assert len(pane.waiting()) == len(waits)
                assert list(pane.waiting()) == waits
                assert pane.confirm_pick_button.isEnabled() == bool(waits)
                unsure = 0 if mood else sum(song.unsure for song in every)
                assert pane.unsure_note.isHidden() == (not unsure)
                assert not unsure or f"{unsure:,}" in pane.unsure_note.text()


def test_a_click_looks_at_one_track_of_each_kind(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked: list[int] = []
    made: list[str] = []
    bands_for, fill_row = MoodPane._bands_for, mood_pages._fill_row
    monkeypatch.setattr(
        MoodPane,
        "_bands_for",
        staticmethod(lambda song, mood: looked.append(1) or bands_for(song, mood)),
    )
    monkeypatch.setattr(
        mood_pages, "_fill_row", lambda song: made.append(song.path) or fill_row(song)
    )
    monkeypatch.setattr(MoodPage, "most_written", 50)
    service = MoodRuns(many_songs(6_000))
    page = _on_map(qtbot, service)
    view, songs = page.map_view, page.map_view.songs
    kinds = len(songs.examples)
    assert view.map.shaded and kinds < 150

    for pick in (
        lambda: view.pick_corner("Upbeat"),
        lambda: view.table.tracks.toggle(range(len(songs))),
        lambda: page.pane.confirm_as.setCurrentIndex(2),
    ):
        looked.clear()
        pick()
        view.map.grab()
        assert len(looked) <= 2 * kinds
    assert made == []  # rows are for the plan, and nobody pressed Apply

    # Apply makes the rows it takes: the first ones of what is shown as picked.
    fills = [song.path for song in songs.songs if song.fills]
    assert page.bar.selection_label.text().startswith(f"{len(fills):,} ")
    assert "50" in page.bar.apply_button.text()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(service.written))
    assert made == fills[:50] == list(service.written.values())


def test_a_step_keeps_to_the_pick_it_was_pressed_for(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker makes the tracks to confirm after the click. What the person picks or chooses in
    the meantime, and a list that is read again, change nothing for it."""

    service = MoodRuns(many_songs(400))
    page = _on_map(qtbot, service)
    view, pane = page.map_view, page.pane
    view.pick_corner("Calm")
    rows, waits = page.ready_rows, pane.waiting()
    calm = {song.path for song in view.picked_songs()}
    fill = [song.path for song in view.picked_songs() if song.fills and song.mood == "Calm"]
    confirm = {song.path for song in view.picked_songs() if song.to_confirm}
    assert isinstance(rows, PickedPart) and fill and confirm

    pane.confirm_as.setCurrentIndex(1)
    view.pick_corner("Tense")
    assert page.ready_rows != rows and page._apply_targets() != (page.run["run_id"], rows)
    view.set_songs(view.songs.replace({}))
    assert [row.key for row in rows] == fill and len(rows) == len(fill)
    assert {song.path for song, _bands in waits} == confirm <= calm
    assert all(bands == pane._bands_for(song, "") for song, bands in waits)

    # The same through the button: the number it named is what is saved.
    view.pick_corner("Calm")
    assert page._apply_targets() == (page.run["run_id"], rows, False)
    n = len(pane.waiting())
    assert f"{n:,}" in pane.confirm_pick_button.text()
    pane.confirm_pick_button.click()
    pane._picked = MoodPick(view.songs, view.songs.corners["Tense"])  # as a late click would
    settle(qtbot, page, lambda: page.stage == "review")
    # A song of which only one of the two is sure is confirmed for that one.
    fields = ("confirmed_energy", "confirmed_valence")
    saved = {item["path"] for item in service.songs if any(item[key] for key in fields)}
    assert saved == confirm and len(saved) == n


def test_nothing_can_be_applied_while_the_readings_are_read_again(qtbot: Any) -> None:
    service = MoodRuns(many_songs(300))
    page = _on_map(qtbot, service)
    page.map_view.pick_corner("Calm")
    assert page.bar.apply_button.isEnabled() and len(page.chosen) > 0
    page._map_read = False
    page._update()
    assert page.chosen == () and page._tick_counts() == (0, 0)
    assert not page.bar.apply_button.isEnabled()


class _Ticks(set[str]):
    """The ticks, and how often somebody asked for one."""

    asked = 0

    def __contains__(self, key: object) -> bool:
        self.asked += 1
        return super().__contains__(key)


def test_the_list_counts_only_the_rows_that_came(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = mood_page(MoodRuns(()))
    qtbot.addWidget(page)
    page.run = {"run_id": "saved", "status": "completed", "arguments": {"scope": {"library": True}}}
    monkeypatch.setattr(MeasuringPage, "_read", lambda *_args, **_more: None)
    group = page.ready_group
    page._groups[group] = pages._Group(10**6)
    page.group_chips.set_value(group)
    ticks = page.model.ticked = _Ticks()
    size, turns = 100, 40
    draw = random.Random(9)
    names = [f"Song {at:05}" for at in range(size * turns)]
    for turn in range(turns):
        # Each page brings a row that is listed already, and one that cannot be written.
        rows = [
            MeasureRow(name, group, (), writes=at % 10 != 3)
            for at, name in enumerate(names[max(0, turn * size - 1) : (turn + 1) * size])
        ]
        before = ticks.asked
        found = MeasureRows(rows, size * turns, {group: size * turns})
        page._rows_read("rows", (None, (page._generation, group, found)))
        # The rows of this page, a few times each: never the thousands before them.
        assert ticks.asked - before <= 4 * size
        assert page._tick_counts() == (
            sum(row.writes for row in page.ready_rows),
            len(page.chosen),
        )
        if turn % 7 == 5:  # the person changes some ticks meanwhile
            page.model.set_ticking(True)
            for _ in range(5):
                page.model.toggle(draw.randrange(len(page.model.rows)))
            page.model.drop_ticks(draw.sample(names, 3))
            page._update()
            assert page._tick_counts()[1] == len(page.chosen)
            assert f"{len(page.chosen):,}" in page.bar.selection_label.text()
            ticks = page.model.ticked
    assert len(page.model.rows) == size * turns

    page._tick_all()
    assert page.chosen == [row for row in page.ready_rows if row.writes]
    page._tick_all()
    assert page.chosen == [] and page._tick_counts()[1] == 0
