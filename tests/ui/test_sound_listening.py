"""Listening before and after: the switch at the same moment, equally loud and saying so, with the
mouse and with the keys. A fake player, or the real one on a fake sound card; nothing is heard."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QVBoxLayout, QWidget
from tests.unit.audio.test_v0747_playback_engine import FakeBackend

from beatneat.application.sound_samples import TypicalSong, Why, samples_root
from beatneat.audio.playback import PlaybackEngine
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.sound_plan import SampleRange, SoundMeasure
from beatneat.domain.sound_sample import SILENT_DB, Heard, KnownSong, SoundSample
from beatneat.ui.main_window import MainWindow
from beatneat.ui.playback_controller import DesktopPlaybackController, SamplePlay
from beatneat.ui.sound_listening import SoundListening, clock, why_words

SPAN = 31.0  # 30 seconds and the silence after them


def make(path: Path, louder_by: float | None = 5.2, **facts: Any) -> SoundSample:
    before = SoundMeasure(((-30_000, 10), (-20_000, 80), (-15_000, 10)), 0.5, 12.0)
    after = SoundMeasure(((-24_800, 10), (-20_000, 80), (-15_000, 10)), 0.88, 7.0)
    levels = tuple(-6.0 - place % 40 for place in range(1500))
    return replace(
        SoundSample(
            path,
            SampleRange(72 * 44_100, 102 * 44_100),
            44_100,
            30.0,
            before,
            after,
            louder_by,
            -24.0,
            levels,
            tuple(level / 2 for level in levels),
            tuple(level - 30 for level in levels),
        ),
        **facts,
    )


class FakePlayer:
    """Plays at once; the test moves the time."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.state: SamplePlay | None = None

    def play_sample(self, path: Path, title: str, start_seconds: float, seconds: float) -> None:
        self.calls.append(("play", title, round(start_seconds, 3), round(seconds, 3)))
        self.state = SamplePlay("playing", start_seconds)

    def move_sample(
        self, path: Path, *, by_seconds: float = 0.0, to_seconds: float | None = None
    ) -> bool:
        if self.state is None or self.state.state not in {"playing", "paused"}:
            return False
        self.calls.append(("move", by_seconds, to_seconds))
        place = self.state.position_seconds + by_seconds if to_seconds is None else to_seconds
        self.state = replace(self.state, position_seconds=place)
        return True

    def pause_sample(self, path: Path, *, pause: bool = True) -> bool:
        if self.state is None:
            return False
        self.calls.append(("pause" if pause else "resume",))
        self.state = replace(self.state, state="paused" if pause else "playing")
        return True

    def sample_state(self, path: Path) -> SamplePlay | None:
        return self.state

    def stop(self) -> None:
        self.calls.append(("stop",))
        self.state = None

    def at(self, seconds: float) -> None:
        self.state = SamplePlay("playing", seconds)


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def widget(qtbot: Any, player: FakePlayer) -> SoundListening:
    made = SoundListening(player)
    qtbot.addWidget(made)
    made.resize(640, 360)
    made.show()
    # The tests tell the time themselves.
    made._timer.setInterval(100_000)
    return made


def show(
    widget: SoundListening, tmp_path: Path, louder_by: float | None = 5.2, **facts: Any
) -> None:
    sample = make(tmp_path / "one.sample.wav", louder_by, **facts)
    widget.show_sample(sample, "Blue Corridor", "Oskar Vale Trio", song_seconds=276)


def test_the_song_goes_on_at_the_same_moment(
    widget: SoundListening, player: FakePlayer, tmp_path: Path
) -> None:
    show(widget, tmp_path)
    assert player.calls == []
    assert widget.place.text() == "Oskar Vale Trio · 1:12 of 4:36"

    widget.play_button.click()
    player.at(12.4)
    widget._follow()
    assert widget.place.text().endswith("1:24 of 4:36")
    # After is the louder one: its quieter twin is the third stretch, the difference the fourth.
    widget.choice.buttons["after"].click()
    widget.choice.buttons["difference"].click()
    widget.choice.buttons["before"].click()
    widget._follow()

    assert player.calls == [
        ("play", "Blue Corridor", 0, 30),
        ("move", 2 * SPAN, None),
        ("move", SPAN, None),
        ("move", -3 * SPAN, None),
    ]
    assert player.state is not None
    assert player.state.position_seconds == pytest.approx(12.4)
    assert widget.picture.moment == pytest.approx(12.4, abs=0.01)


def test_it_says_how_much_louder_the_other_one_is(
    widget: SoundListening, player: FakePlayer, tmp_path: Path
) -> None:
    show(widget, tmp_path)
    assert widget.equally_loud
    assert widget.level.text() == (
        "After is 5.2 dB louder than before. Here it is turned down by that much."
    )
    widget.hear(Heard.AFTER)
    widget.equal.click()
    assert widget.level.text() == "After plays 5.2 dB louder than before, as its file is."
    for part in (widget.equal, widget.choice.buttons["after"]):
        assert part.accessibleDescription() == widget.level.text()
    assert player.calls[-1] == ("move", -SPAN, None)

    show(widget, tmp_path, -3.04)
    assert widget.level.text() == "After plays 3.0 dB quieter than before, as its file is."
    # Before has the same file place for both, unless it is the louder one.
    widget.hear(Heard.BEFORE)
    widget.equal.click()
    assert player.calls[-1] == ("move", 2 * SPAN, None)
    assert "Here before is turned down" in widget.level.text()

    show(widget, tmp_path, 0.01)
    assert (widget.level.text(), widget.equal.isVisible()) == (
        "Both are equally loud as they are.",
        False,
    )
    show(widget, tmp_path, None)
    assert "too quiet or too short" in widget.level.text()
    assert widget.equal.isVisible() and not widget.equal.isEnabled()


def test_the_difference_says_what_it_is(widget: SoundListening, tmp_path: Path) -> None:
    show(widget, tmp_path)
    assert not widget.note.isVisible()
    assert widget.facts.text() == (
        "Quiet parts 5.2 dB louder · Highest peak -6.0 dB before, -1.1 dB after"
    )
    widget.hear(Heard.DIFFERENCE)
    assert widget.note.text().startswith("You hear only what changes, with both equally loud.")
    assert "-24.0 dB" in widget.note.text()
    show(widget, tmp_path, 0.0, difference_peak_db=SILENT_DB)
    assert widget.note.text() == "Nothing to hear: before and after are the same in this part."
    show(widget, tmp_path, -6.0, difference_peak_db=-86.0)
    assert widget.note.text() == "Nothing to hear: in this part, only how loud it is changes."
    show(widget, tmp_path, 0.0, difference_peak_db=-86.4)
    assert widget.note.text() == (
        "Hardly anything to hear: what changes in this part has its highest peak at -86.4 dB."
    )


def test_all_of_it_with_the_keys(
    widget: SoundListening, player: FakePlayer, tmp_path: Path, qtbot: Any
) -> None:
    show(widget, tmp_path)
    picture = widget.picture
    picture.setFocus()
    QTest.keyClick(picture, Qt.Key.Key_2)
    assert widget.which is Heard.AFTER and widget.choice.value() == "after"
    assert player.calls == [("play", "Blue Corridor", 2 * SPAN, 30)]
    QTest.keyClick(picture, Qt.Key.Key_Space)
    assert (player.calls[-1], widget.play_button.text()) == (("pause",), "Play")
    QTest.keyClick(picture, Qt.Key.Key_Space)
    assert (player.calls[-1], widget.play_button.text()) == (("resume",), "Pause")
    # From a button too: the digits belong to the whole widget.
    QTest.keyClick(widget.play_button, Qt.Key.Key_3)
    assert widget.which is Heard.DIFFERENCE

    player.at(3 * SPAN + 10)
    widget._follow()
    QTest.keyClick(picture, Qt.Key.Key_Right)
    assert player.calls[-1] == ("move", 0.0, 3 * SPAN + 11)
    assert picture.accessibleDescription() == "1:23"
    QTest.keyClick(picture, Qt.Key.Key_PageUp)
    assert player.calls[-1][2] == 3 * SPAN + 6
    QTest.keyClick(picture, Qt.Key.Key_End)
    assert player.calls[-1][2] == 3 * SPAN + 30
    QTest.keyClick(picture, Qt.Key.Key_Home)
    assert player.calls[-1][2] == 3 * SPAN
    # Nothing is taken from the page: Tab goes on, and keys with Ctrl stay the page's.
    count = len(player.calls)
    QTest.keyClick(picture, Qt.Key.Key_1, Qt.KeyboardModifier.ControlModifier)
    assert len(player.calls) == count
    for part in (picture, widget.play_button, *widget.choice.buttons.values(), widget.equal):
        assert part.focusPolicy() & Qt.FocusPolicy.TabFocus
        assert part.accessibleName() or part.text()  # type: ignore[union-attr]


def test_a_click_in_the_picture_goes_there(
    widget: SoundListening, player: FakePlayer, tmp_path: Path, qtbot: Any
) -> None:
    show(widget, tmp_path)
    middle = widget.picture.rect().center()
    qtbot.mouseClick(widget.picture, Qt.MouseButton.LeftButton, pos=middle)
    # Nothing plays yet: it only begins there.
    assert player.calls == []
    assert widget.picture.moment == pytest.approx(15, abs=0.1)
    widget.play_button.click()
    assert player.calls[0][2] == pytest.approx(15, abs=0.1)
    assert player.calls[0][3] == pytest.approx(15, abs=0.1)


def test_the_picture_moves_without_telling_a_screen_reader(
    widget: SoundListening, player: FakePlayer, tmp_path: Path
) -> None:
    show(widget, tmp_path)
    widget.play_button.click()
    value, said = widget.picture.value(), widget.picture.accessibleDescription()
    player.at(9.0)
    widget._follow()
    assert widget.picture.moment == pytest.approx(9, abs=0.01)
    assert (widget.picture.value(), widget.picture.accessibleDescription()) == (value, said)


def test_a_song_is_heard_after_before_and_after(
    widget: SoundListening, player: FakePlayer, tmp_path: Path, qtbot: Any
) -> None:
    show(widget, tmp_path)
    counted: list[bool] = []
    widget.heard.connect(lambda: counted.append(True))

    def listen(which: Heard, start: float) -> None:
        widget.hear(which)
        for tenth in range(12):
            player.at(start + widget.picture.moment + 0.1 * (tenth > 0))
            widget._follow()

    listen(Heard.BEFORE, 0)
    listen(Heard.DIFFERENCE, 3 * SPAN)
    assert counted == []
    listen(Heard.AFTER, 2 * SPAN)
    listen(Heard.AFTER, 2 * SPAN)
    assert counted == [True]


def test_the_end_a_stop_and_an_error(
    widget: SoundListening, player: FakePlayer, tmp_path: Path
) -> None:
    show(widget, tmp_path)
    widget.play_button.click()
    player.at(29.9)
    widget._follow()
    player.state = SamplePlay("finished", 30.0)
    widget._follow()
    assert (widget.play_button.text(), widget.picture.moment) == ("Play", 0)
    widget.hear(Heard.AFTER)
    assert player.calls[-1] == ("play", "Blue Corridor", 2 * SPAN, 30)
    # Another song plays now, from another page.
    player.state = None
    widget._follow()
    assert widget.play_button.text() == "Play"
    widget.play_button.click()
    player.state = SamplePlay("error", 0, "No sound card was found.")
    widget._follow()
    assert widget.note.text() == "No sound card was found."


def test_words_in_place_of_a_sample_and_a_page_that_is_left(
    widget: SoundListening, player: FakePlayer, tmp_path: Path
) -> None:
    assert not widget.play_button.isEnabled() and not widget.choice.isEnabled()
    assert widget.picture.message == "Choose a song to hear it before and after."
    QTest.keyClick(widget.picture, Qt.Key.Key_1)
    widget.show_making("Slow Machines", "Halden & Co.")
    assert "Making 30 seconds" in widget.picture.message
    assert widget.title.text() == "Slow Machines"
    assert player.calls == []

    show(widget, tmp_path)
    widget.play_button.click()
    widget.hide()
    assert player.calls[-1] == ("stop",)


def test_names_are_shown_as_they_are(widget: SoundListening, tmp_path: Path) -> None:
    widget.show_sample(make(tmp_path / "x.wav"), "<b>Bold</b> & Co.", "<i>Nobody</i>")
    for label in (widget.title, widget.place):
        assert label.textFormat() == Qt.TextFormat.PlainText
    assert widget.title.text() == "<b>Bold</b> & Co."


@pytest.mark.parametrize("width", [360, 640, 1100])
def test_it_fits(qtbot: Any, player: FakePlayer, tmp_path: Path, width: int) -> None:
    page = QWidget()
    widget = SoundListening(player)
    QVBoxLayout(page).addWidget(widget)
    qtbot.addWidget(page)
    page.resize(width, 600)
    page.show()
    show(widget, tmp_path)
    widget.hear(Heard.DIFFERENCE)
    qtbot.wait(20)
    assert page.width() == width
    for part in (widget.play_button, widget.choice, widget.level, widget.facts, widget.note):
        assert part.mapTo(page, part.rect().bottomRight()).x() <= width
    assert not page.grab().isNull()


def test_only_the_first_of_a_kind_is_the_loudest() -> None:
    song = KnownSong(Path("/music/a.mp3"))
    assert why_words(TypicalSong(song, Why.LOUDEST)) == "Loudest"
    assert why_words(TypicalSong(song, Why.LOUDEST, 2)) == "One of the loudest"
    for why in Why:
        assert why_words(TypicalSong(song, why)) and why_words(TypicalSong(song, why, 3))
    assert clock(75.9) == "1:15"


# -- with the real player on a fake sound card ------------------------------------------------


@pytest.fixture
def backend() -> FakeBackend:
    made = FakeBackend()
    made.duration = 124.0
    return made


@pytest.fixture
def controller(
    qtbot: Any, backend: FakeBackend, tmp_path: Path
) -> Iterator[DesktopPlaybackController]:
    engine = PlaybackEngine(temp_root=tmp_path / "temp", backend_factory=lambda: backend)
    operations: Any = SimpleNamespace(engine=lambda: engine, stop=engine.stop)
    made = DesktopPlaybackController(
        lambda: operations, fallback=lambda _path: pytest.fail("a sample needs no other player")
    )
    yield made
    engine.close()


def test_the_real_player_switches_and_the_status_bar_names_the_song(
    qtbot: Any, backend: FakeBackend, controller: DesktopPlaybackController, tmp_path: Path
) -> None:
    said: list[tuple[str, bool]] = []
    controller.status_changed.connect(lambda text, active: said.append((text, active)))
    widget = SoundListening(controller)
    qtbot.addWidget(widget)
    widget.show()
    show(widget, tmp_path)

    def until(condition: Callable[[], bool]) -> None:
        qtbot.waitUntil(condition, timeout=10_000)

    # Three keys at once: the last one is what plays, from the start.
    for key in (Qt.Key.Key_1, Qt.Key.Key_3, Qt.Key.Key_2):
        QTest.keyClick(widget.picture, key)
    until(lambda: backend.state == "playing")
    until(lambda: backend.position == 2 * SPAN)
    assert widget.play_button.text() == "Pause"
    backend.set_position(2 * SPAN + 7.5)
    until(lambda: widget.picture.moment > 7)
    QTest.keyClick(widget.picture, Qt.Key.Key_1)
    until(lambda: backend.position == 7.5)
    assert backend.kinds().count("load") <= 3
    assert backend.media == widget.sample.path if widget.sample else False

    widget.play_button.click()
    until(lambda: backend.state == "paused")
    assert said[-1] == ("Paused Blue Corridor", True)
    widget.play_button.click()
    until(lambda: backend.state == "playing")
    backend.set_position(30.0)
    until(lambda: widget.play_button.text() == "Play")
    until(lambda: said[-1] == ("Listening to Blue Corridor ended", False))
    assert not any("sample.wav" in text for text, _active in said)

    # Again, although the same file has just ended.
    widget.play_button.click()
    until(lambda: backend.state == "playing")
    qtbot.wait(120)
    assert widget.play_button.text() == "Pause"
    widget.stop()
    until(lambda: backend.state == "idle")
    assert controller.sample_state(tmp_path / "one.sample.wav") is None


def test_a_sample_that_cannot_play_says_so(
    qtbot: Any, backend: FakeBackend, controller: DesktopPlaybackController, tmp_path: Path
) -> None:
    backend.error = "The file can't be opened."
    widget = SoundListening(controller)
    qtbot.addWidget(widget)
    widget.show()
    show(widget, tmp_path)
    widget.play_button.click()
    qtbot.waitUntil(lambda: widget.note.text() == "The file can't be opened.", timeout=10_000)
    assert widget.play_button.text() == "Play"


def test_the_window_removes_what_a_crash_left(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    left = samples_root(tmp_path / "cache") / f"0123abcd-{os.getpid()}.p1"
    left.mkdir(parents=True)
    (left / "one.sample.wav").write_bytes(b"sample")
    wait = QTimer.singleShot
    # Not after 6.5 seconds, but at once.
    monkeypatch.setattr(
        QTimer,
        "singleShot",
        staticmethod(lambda after, *rest: wait(0 if after == 6_500 else after, *rest)),
    )
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "library.sqlite3")),
        cache_dir=tmp_path / "cache",
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: not left.exists(), timeout=10_000)
