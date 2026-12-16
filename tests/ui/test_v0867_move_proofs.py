"""T0867-MOVE: what whole programs showed when an invented library moved (red on 5af3ca18c).

1. The Plex plays are in the cache folder, next to the data folder. They are no plain cache: they
   keep plays that Plex no longer lists. After the move BeatNeat answered "never read".
2. A refusal came back at every start. Its window has only Close, and Close leaves the request.
3. On a full drive the window said that the drive can't rename the folder.
"""

from __future__ import annotations

import errno
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from tests.unit.application.test_v0867_data_move import DB
from tests.unit.application.test_v0867_data_move import pair as pair

from beatneat import data_folders, platform_paths
from beatneat.application import data_move as move
from beatneat.application import data_move_start as start
from beatneat.application.upgrade_reservation import API_SERVER_KIND
from beatneat.db.plex_plays import STORE_NAME, PlexHistoryEntry, PlexPlaysItem, PlexPlaysStore
from beatneat.db.writer_lease import LeaseHolder
from beatneat.file_locations import DataFolderStartupError
from beatneat.platform_paths import AppPaths
from beatneat.ui import data_move as window


@pytest.fixture
def real_layout(
    pair: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> tuple[AppPaths, AppPaths]:
    """The cache folder where the programs have it: beside the data folder, not inside it."""

    def beside(data: Path) -> AppPaths:
        return AppPaths(data, data.parent / "Cache" / "v0", data.parent / "Logs", data / DB)

    families = beside(pair[0]), beside(pair[1])
    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: families)
    return families


def test_the_plex_plays_go_along_in_both_directions(
    real_layout: tuple[AppPaths, AppPaths],
) -> None:
    old, new = real_layout

    def record(folder: Path, play: str) -> None:
        store = PlexPlaysStore(folder)
        read = store.open_read("config", "server", "library")
        store.stage_items(read, [PlexPlaysItem("song", 0, "path", 0)])
        store.stage_history(read, [PlexHistoryEntry(play, 1, "song", 1_700_000_000)])
        store.publish(read, tracks=1, outside=0, accounts={1: "A"}, history_read=True)

    record(old.cache_dir, "one")
    original = (old.cache_dir / STORE_NAME).read_bytes()
    move.execute(move.preview(old.data_dir, new.data_dir))
    found = PlexPlaysStore(new.data_dir).summary("config")
    assert found and found["history_plays"] == 1, "After the move BeatNeat knows no plays."
    record(new.data_dir, "two")  # Plex no longer lists the first play.
    move.execute(move.preview(old.data_dir, new.data_dir))
    back = PlexPlaysStore(old.data_dir).summary("config")
    assert back and back["history_plays"] == 2
    assert (old.cache_dir / STORE_NAME).read_bytes() == original
    assert not (new.cache_dir / STORE_NAME).exists()


@pytest.mark.parametrize("reason", ["the server runs", "the drive can't do it"])
def test_a_refusal_does_not_come_back_at_every_start(
    pair: tuple[Path, Path], reason: str, monkeypatch: pytest.MonkeyPatch, qtbot
) -> None:
    old, new = pair
    start.request(old, new)
    item = start.pending(old, new)
    assert item is not None

    def refuse(*_: object) -> None:
        if reason == "the server runs":
            raise move._busy(LeaseHolder(API_SERVER_KIND, 1, "invented"))
        raise DataFolderStartupError(move._UNSAFE)

    monkeypatch.setattr(move, "preview", refuse)
    dialog = window.MoveDialog(item)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    temporary = reason == "the server runs"
    assert dialog.later.text() == ("Not now" if temporary else "Close")
    assert dialog.later.isDefault()
    assert dialog.retry.isVisible() == temporary
    if temporary:
        assert dialog.retry.text() == "Try again at the next start"
    qtbot.mouseClick(dialog.later, Qt.MouseButton.LeftButton)
    assert start.pending(old, new) is None, "The same window opens again at the next start."


def test_a_full_drive_is_named_as_the_reason(
    pair: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = pair
    plan = move.preview(old, new)

    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(move, "_write", full)
    with pytest.raises(data_folders.DataFolderStartupError) as refusal:
        move.execute(plan)
    assert "space" in str(refusal.value).lower(), str(refusal.value)
    assert (old / DB).is_file() and not new.exists()


def test_settings_names_a_full_drive_when_the_request_cannot_be_saved(
    pair, monkeypatch, qtbot
) -> None:
    import os
    import shutil
    from types import SimpleNamespace

    from PySide6.QtWidgets import QLabel

    from beatneat.ui.install_offers import InstallOffers

    old, new = pair
    platform_paths.admit_platform_paths(
        platform_paths.platform_data_families()[0], retained_root=False
    )
    status = QLabel()
    qtbot.addWidget(status)
    offers = InstallOffers(SimpleNamespace(_safe_mode=False, status_label=status), old)
    button = offers.move_button()
    assert button is not None
    qtbot.addWidget(button)

    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(os, "fsync", full)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    button.click()
    assert "space" in status.text() and "0 bytes" in status.text()
    assert button.isEnabled() and start.pending(old, new) is None
