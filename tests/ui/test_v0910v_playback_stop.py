"""0.9.10: a sound never begins after Stop, and a page only stops what it started. (A fake backend;
no audio is played.)"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from tests.ui.test_v0747_desktop_playback import FakeOperations, _window
from tests.unit.audio.test_v0747_playback_engine import FakeBackend, _engine, _media

from beatneat.audio.playback import PlaybackEngine, PlaybackError, PlaybackRequest
from beatneat.config import UserSettings
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.playback_controller import DesktopPlaybackController


@dataclass
class _Operations:
    """The real engine behind checks (path, Library, network) that take as long as a test wants."""

    player: PlaybackEngine
    gates: dict[str, Event] = field(default_factory=dict)
    failure: str = ""

    def engine(self) -> PlaybackEngine:
        return self.player

    def play(
        self,
        *,
        path: str,
        player: str,
        start_seconds: float | None = None,
        preview_seconds: float | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        assert player == "builtin"
        self.gates[Path(path).name].wait(20)
        if self.failure:
            raise PlaybackError(self.failure)
        return self.player.play(
            PlaybackRequest(
                path=Path(path),
                start_seconds=start_seconds,
                preview_seconds=preview_seconds,
                cancelled=cancelled,
            )
        )

    def stop(self) -> dict[str, Any]:
        return self.player.stop()


type _Desk = tuple[DesktopPlaybackController, _Operations, FakeBackend, list[tuple[str, bool]]]


@pytest.fixture
def desk(qtbot: Any, tmp_path: Path) -> Iterator[_Desk]:
    backend = FakeBackend()
    operations = _Operations(_engine(tmp_path, backend))
    controller = DesktopPlaybackController(
        lambda: operations,  # type: ignore[arg-type, return-value]
        fallback=lambda _path: (False, ""),
    )
    said: list[tuple[str, bool]] = []
    controller.status_changed.connect(lambda message, active: said.append((message, active)))
    yield controller, operations, backend, said
    controller._timer.stop()
    operations.player.close()


def _still(controller: DesktopPlaybackController) -> bool:
    return controller._pending == 0 and not controller._timer.isActive()


def test_stop_while_a_file_is_still_checked_leaves_it_silent(
    desk: _Desk, qtbot: Any, tmp_path: Path
) -> None:
    controller, operations, backend, said = desk
    go_on = operations.gates["a.mp3"] = Event()
    controller.play_part(_media(tmp_path, "a.mp3"), 3.0, 4.0)
    assert said[-1] == ("Loading a.mp3…", True)
    controller.stop()
    assert said[-1][1] is False
    go_on.set()
    qtbot.waitUntil(lambda: _still(controller), timeout=10_000)
    assert "play" not in backend.kinds() and "load" not in backend.kinds()
    assert not any(active for _message, active in said[1:])


def test_a_problem_found_after_stop_is_not_reported(
    desk: _Desk, qtbot: Any, tmp_path: Path
) -> None:
    controller, operations, _backend, said = desk
    go_on = operations.gates["a.mp3"] = Event()
    operations.failure = "The file is damaged."
    controller.play(_media(tmp_path, "a.mp3"))
    controller.stop()
    go_on.set()
    qtbot.waitUntil(lambda: _still(controller), timeout=10_000)
    assert all("damaged" not in message for message, _active in said)


def test_the_newest_start_wins_when_an_older_check_ends_later(
    desk: _Desk, qtbot: Any, tmp_path: Path
) -> None:
    controller, operations, backend, _said = desk
    slow, quick = Event(), Event()
    operations.gates.update({"slow.mp3": slow, "quick.mp3": quick})
    controller.play(_media(tmp_path, "slow.mp3"))
    controller.play(_media(tmp_path, "quick.mp3"))
    quick.set()
    qtbot.waitUntil(lambda: backend.media is not None and backend.media.name == "quick.mp3")
    slow.set()
    qtbot.waitUntil(lambda: controller._pending == 0)
    assert backend.media is not None and backend.media.name == "quick.mp3"
    assert operations.player.status()["state"] == "playing"


def test_leaving_trim_stops_only_what_trim_started(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    operations = FakeOperations()
    window, songs = _window(qtbot, monkeypatch, tmp_path, operations)
    window.lazy_pages.ensure(Workspace.TOOLS)
    window.tools_workspace.show_audio_trim((), UserSettings(), selection_count=0)
    page = window.tools_workspace._audio_trim_page
    assert page is not None
    controller = window._desktop_playback()

    page.play_requested.emit(songs[0], 0.0, 4.0)
    qtbot.waitUntil(lambda: page.detail.playing)
    # A song that Library starts takes over: it is not Trim's any more.
    window._playback_surface = "library"
    controller.play(songs[1])
    qtbot.waitUntil(lambda: controller._pending == 0)
    assert not page.detail.playing and page.detail.playback.text() == ""
    page._stop_playing()
    assert operations.stops == 0

    page.play_requested.emit(songs[0], 0.0, 4.0)
    qtbot.waitUntil(lambda: page.detail.playing)
    page._stop_playing()
    assert operations.stops == 1
