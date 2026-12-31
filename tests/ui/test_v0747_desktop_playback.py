"""0.7.47: Library Play / Stop use the built-in player (a fake engine; no audio is played)."""

from __future__ import annotations

from pathlib import Path
from threading import get_ident
from typing import Any

import pytest

from beatneat.audio.playback import PlaybackError, PlaybackUnavailable
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.ui.main_window import MainWindow
from beatneat.ui.playback_controller import DesktopPlaybackController, describe_status


class FakeEngine:
    def __init__(self) -> None:
        self.state = "idle"
        self.path: str | None = None

    def status(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "path": self.path,
            "position_seconds": 3.0,
            "duration_seconds": 180.0,
        }

    def close(self) -> None:
        return None


class FakeOperations:
    def __init__(self, failure: Exception | None = None) -> None:
        self.engine_object = FakeEngine()
        self.played: list[tuple[Path, str]] = []
        self.stops = 0
        self.failure = failure

    def engine(self) -> FakeEngine:
        return self.engine_object

    def play(self, *, path: str, player: str, **_options: Any) -> dict[str, Any]:
        self.played.append((Path(path), player))
        if self.failure is not None:
            raise self.failure
        self.engine_object.state = "playing"
        self.engine_object.path = path
        return self.engine_object.status()

    def stop(self) -> dict[str, Any]:
        self.stops += 1
        self.engine_object.state = "stopped"
        return self.engine_object.status()


def _window(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, operations: FakeOperations
) -> tuple[MainWindow, list[Path]]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = [tmp_path / "library" / "a.mp3", tmp_path / "library" / "b.mp3"]
    songs[0].parent.mkdir()
    with session_factory() as session:
        for song in songs:
            song.write_bytes(b"synthetic mp3")
            InventoryRepository(session).upsert_discovered_file(
                path=song,
                size_bytes=song.stat().st_size,
                modified_time_ns=song.stat().st_mtime_ns,
                status="ok",
            )
        session.commit()
    monkeypatch.setattr(MainWindow, "_playback_operations", lambda self: operations)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    return window, songs


def test_library_play_and_stop_use_the_built_in_player(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    operations = FakeOperations()
    opened: list[str] = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    window, _songs = _window(qtbot, monkeypatch, tmp_path, operations)

    window.library_page.inventory_table.clearSelection()
    assert not window.library_page.play_track_button.isEnabled()
    assert not window.library_page.stop_playback_button.isEnabled()
    window.library_page.inventory_table.selectAll()
    assert not window.library_page.play_track_button.isEnabled()  # one track at a time
    window.library_page.inventory_table.clearSelection()
    window.library_page.inventory_table.selectRow(0)
    assert window.library_page.play_track_button.isEnabled()
    selected = window.library_actions_controller.selected_inventory_paths()[0]

    window.library_page.play_track_button.click()
    qtbot.waitUntil(lambda: operations.played == [(selected, "builtin")], timeout=30_000)
    qtbot.waitUntil(
        lambda: window.status_label.text() == f"Playing {selected.name} · 0:03 / 3:00",
        timeout=30_000,
    )
    assert window.library_page.stop_playback_button.isEnabled()
    assert opened == []

    window.library_page.stop_playback_button.click()
    assert operations.stops == 1
    assert window.status_label.text() == f"Stopped {selected.name}."
    assert not window.library_page.stop_playback_button.isEnabled()
    assert window.library_page.play_track_button.accessibleName() == "Play the selected track"
    assert window.library_page.stop_playback_button.minimumSizeHint().height() >= 24


def test_an_unavailable_player_falls_back_to_the_registered_player(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    operations = FakeOperations(PlaybackUnavailable("This PC has no audio output device."))
    opened: list[str] = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    window, _songs = _window(qtbot, monkeypatch, tmp_path, operations)
    window.library_page.inventory_table.selectRow(1)
    selected = window.library_actions_controller.selected_inventory_paths()[0]

    window.library_page.play_track_button.click()

    qtbot.waitUntil(lambda: len(opened) == 1, timeout=30_000)
    assert Path(opened[0]) == selected
    assert window.status_label.text().startswith("Built-in player unavailable")


def test_a_refused_file_is_reported_without_opening_anything(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    operations = FakeOperations(PlaybackError("The file is outside the saved library roots."))
    opened: list[str] = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    window, _songs = _window(qtbot, monkeypatch, tmp_path, operations)
    window.library_page.inventory_table.selectRow(0)

    window.library_page.play_track_button.click()

    qtbot.waitUntil(
        lambda: window.status_label.text() == "The file is outside the saved library roots.",
        timeout=30_000,
    )
    assert opened == []


def test_past_samples_play_five_then_now_pairs_on_the_shared_player(qtbot: Any) -> None:
    operations = FakeOperations()
    opened: list[Path] = []

    def fallback(path: Path) -> tuple[bool, str]:
        opened.append(path)
        return True, ""

    player = DesktopPlaybackController(lambda: operations, fallback=fallback)
    playing: list[tuple[str, bool]] = []
    before = get_ident()

    def play(key: str, preferred: bool, is_cancelled: Any) -> None:
        assert get_ident() != before and not is_cancelled()
        operations.engine().state = "playing"
        operations.engine().path = f"{key}.mp3"
        playing.append((key, preferred))

    keys = [f"sample{index}" for index in range(7)]
    player.play_swap_samples(keys, play)
    for index in range(10):
        qtbot.waitUntil(lambda index=index: len(playing) > index)
        operations.engine().state = "finished"
    qtbot.waitUntil(lambda: not player._timer.isActive())
    assert playing == [(key, preferred) for key in keys[:5] for preferred in (False, True)]
    assert opened == []


def test_describe_status_sentences() -> None:
    # The file's name as this host splits its path (M:\Music\a.mp3 on Windows).
    path = str(Path("M:/Music") / "a.mp3")
    base = {"path": path, "position_seconds": 65.2, "duration_seconds": 200.0}
    assert describe_status({**base, "state": "loading"}) == "Loading a.mp3…"
    assert describe_status({**base, "state": "paused"}) == "Paused a.mp3 · 1:05 / 3:20"
    assert (
        describe_status(
            {**base, "state": "playing", "preview_seconds": 30, "ends_at_seconds": 95.0}
        )
        == "Playing a.mp3 · 1:05 / 3:20 (preview to 1:35)"
    )
    assert describe_status({**base, "state": "finished"}) == "Finished playing a.mp3."
    assert describe_status({"state": "error", "message": "Boom"}) == "Boom"
    assert describe_status({"state": "idle"}) == "Nothing is playing."
