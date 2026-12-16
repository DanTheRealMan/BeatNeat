"""Verification probes (0.8.65): Plex playlists from a read-only desktop, the server writing."""

from __future__ import annotations

import time
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from tests.ui import test_track_menu_server as _menu

from beatneat.application.plex_integration import PlexPathMapper, PlexTrack
from beatneat.automation import plex_playlist_recipes
from beatneat.automation.desktop_server import DesktopServer, DesktopServerDisconnected
from beatneat.domain.library import InventoryFilter
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog

full_auto_signals = _menu.full_auto_signals
media_refreshes = _menu.media_refreshes
playlist_models = _menu.playlist_models
selected_fingerprints = _menu.selected_fingerprints
verified_menu_window = _menu.verified_menu_window
MainWindow = _menu.MainWindow
Workspace = _menu.Workspace


def _open(
    qtbot: Any,
    window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    entry: str,
    plex: Any,
    path: Path,
) -> PlexPlaylistsDialog:
    mapper = PlexPathMapper(str(path.parent), "/synthetic/music")
    for key, track in enumerate(sorted(path.parent.glob("*.mp3")), start=200):
        plex.by_path.setdefault(
            mapper.to_plex(track),
            PlexTrack(str(key), mapper.to_plex(track), track.stem, "Lane", None, None, False),
        )
    if entry == "review":
        window.navigation.setCurrentRow(Workspace.REVIEW)
        window.review_page.review_table.clearSelection()
        window.review_page.review_search_box.setText("Synthetic proposal")
        qtbot.waitUntil(
            lambda: (
                window.review_queue_controller.playlist_filter().terms == ("synthetic", "proposal")
            ),
            timeout=12_000,
        )
        menu = window.track_menu_controller.installers["review"].build()
    else:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        qtbot.waitUntil(lambda: window.inventory_model.rowCount() >= 3, timeout=12_000)
        table = window.library_page.inventory_table
        if entry == "selection":
            table.selectAll()
        else:
            table.clearSelection()
            monkeypatch.setattr(
                type(window.inventory_model),
                "shown_filter",
                property(lambda _model: InventoryFilter(text="Proposal", formats=("mp3",))),
            )
        menu = window.track_menu_controller.installers["library"].build()
    assert menu is not None
    action = _menu.menu_action(menu, "plex_playlists")
    assert action is not None and action.isEnabled()
    action.trigger()
    page = window.tools_workspace.pages.currentWidget()
    dialog = page.findChild(PlexPlaylistsDialog)
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.available and dialog.target.count() >= 1, timeout=15_000)
    return dialog


def _save(qtbot: Any, dialog: PlexPlaylistsDialog) -> None:
    dialog.name.setText("Synthetic evening")
    dialog.save_button.click()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 1 and dialog.available, timeout=15_000)


@pytest.mark.allow_loopback
@pytest.mark.parametrize("entry", ["selection", "library", "review"])
def test_create_undo_and_delete_from_a_read_only_desktop(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[Any, Path]],
    monkeypatch: pytest.MonkeyPatch,
    entry: str,
) -> None:
    window = verified_menu_window
    plex, path = playlist_models[0]
    dialog = _open(qtbot, window, monkeypatch, entry, plex, path)
    _save(qtbot, dialog)
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.available, timeout=20_000)
    assert dialog.apply_button.isEnabled(), dialog.status.text()
    shown = [dialog.before.item(row, 1).text() for row in range(dialog.before.rowCount())]
    proposed = [row["rating_key"] for row in dialog._preview["after"]]
    print(entry, shown, proposed)
    assert len(proposed) >= 2 and not plex.lists
    dialog._confirm = lambda _parent, _spec: True
    dialog.apply_button.click()
    qtbot.waitUntil(lambda: dialog.available, timeout=20_000)
    print("after apply:", dialog.status.text())
    assert [row.rating_key for row in plex.list_playlist_items("7")] == proposed
    dialog.undo_button.click()
    qtbot.waitUntil(lambda: not plex.lists and dialog.available, timeout=20_000)
    print("after undo:", dialog.status.text())
    if dialog.recipe.currentIndex() < 0:
        dialog.recipe.setCurrentIndex(0)
    window.show()  # the deletion is confirmed only on a visible page
    qtbot.waitUntil(dialog.isVisible)
    dialog.delete_recipe_button.click()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 0 and dialog.available, timeout=20_000)
    print("after delete:", dialog.status.text())


def _slow_selection(monkeypatch: pytest.MonkeyPatch, seconds: float) -> list[float]:
    """The server's whole Review queue read takes ``seconds`` (30.7 s was measured for 150,000
    pending tracks); nothing else changes."""

    read, finished = plex_playlist_recipes.select_playlist_tracks, []

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(seconds)
        try:
            return read(*args, **kwargs)
        finally:
            finished.append(time.monotonic())

    monkeypatch.setattr(plex_playlist_recipes, "select_playlist_tracks", slow)
    return finished


@pytest.mark.allow_loopback
def test_a_long_review_preview_reaches_the_read_only_desktop(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[Any, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Review filter over a large queue takes longer than the desktop's 30 s request limit.
    The owner must still get the preview; otherwise no Review playlist can ever be applied."""

    window = verified_menu_window
    plex, path = playlist_models[0]
    dialog = _open(qtbot, window, monkeypatch, "review", plex, path)
    _save(qtbot, dialog)
    finished = _slow_selection(monkeypatch, 33)
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.available and bool(finished), timeout=60_000)
    print("status:", dialog.status.text())
    assert dialog.apply_button.isEnabled(), dialog.status.text()


@pytest.mark.allow_loopback
def test_a_long_review_execute_reports_its_result(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[Any, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The confirmed write goes on in the server after the desktop gave up waiting. The window
    must report the playlist it made, not a failure."""

    window = verified_menu_window
    plex, path = playlist_models[0]
    dialog = _open(qtbot, window, monkeypatch, "review", plex, path)
    _save(qtbot, dialog)
    dialog.preview_button.click()
    qtbot.waitUntil(dialog.apply_button.isEnabled, timeout=20_000)
    finished = _slow_selection(monkeypatch, 33)
    dialog._confirm = lambda _parent, _spec: True
    dialog.apply_button.click()
    qtbot.waitUntil(lambda: dialog.available, timeout=60_000)
    status, at_return = dialog.status.text(), bool(plex.lists)
    qtbot.waitUntil(lambda: bool(finished) and bool(plex.lists), timeout=30_000)
    qtbot.wait(500)
    print(
        "status:",
        status,
        "| playlist there when the window gave up:",
        at_return,
        "| playlist there later:",
        {k: len(v[1]) for k, v in plex.lists.items()},
        "| undo offered:",
        dialog.changes.count(),
    )
    assert at_return and "usable response" not in status


@pytest.mark.allow_loopback
@pytest.mark.parametrize("drop_during", ["submit", "poll"])
def test_lost_execute_response_follows_the_same_run_and_offers_undo(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[Any, Path]],
    monkeypatch: pytest.MonkeyPatch,
    drop_during: str,
) -> None:
    plex, path = playlist_models[0]
    dialog = _open(qtbot, verified_menu_window, monkeypatch, "review", plex, path)
    _save(qtbot, dialog)
    dialog.preview_button.click()
    qtbot.waitUntil(dialog.apply_button.isEnabled, timeout=20_000)
    submit, get = DesktopServer.submit, DesktopServer.get
    execute_runs: list[str] = []
    disconnected = Event()
    allow_reconnect = Event()

    def drop() -> None:
        disconnected.set()
        raise DesktopServerDisconnected("Synthetic connection loss.")

    def submit_once(server, operation, arguments):
        result = submit(server, operation, arguments)
        if operation == "plex.playlists.recipes.execute":
            execute_runs.append(result["run_id"])
            if drop_during == "submit":
                drop()
        return result

    def get_after_drop(server, run_id, **kwargs):
        if run_id in execute_runs:
            if drop_during == "poll" and not disconnected.is_set():
                drop()
            if not allow_reconnect.wait(8):
                raise AssertionError("The window never reported the interruption.")
        return get(server, run_id, **kwargs)

    monkeypatch.setattr(DesktopServer, "submit", submit_once)
    monkeypatch.setattr(DesktopServer, "get", get_after_drop)
    dialog._confirm = lambda _parent, _spec: True
    try:
        dialog.apply_button.click()
        qtbot.waitUntil(
            lambda: disconnected.is_set() and "may still be running" in dialog.status.text(),
            timeout=12_000,
        )
        assert not dialog.available
    finally:
        allow_reconnect.set()

    qtbot.waitUntil(lambda: dialog.available and dialog.changes.count() == 1, timeout=20_000)
    assert dialog.status.text() == "Plex verified the playlist order."
    assert len(execute_runs) == 1
    assert dialog.undo_button.isEnabled() and len(plex.lists) == 1
    dialog.undo_button.click()
    qtbot.waitUntil(lambda: dialog.available and not plex.lists, timeout=20_000)
