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
from beatneat.ui.playlists_page import PlaylistsPage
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
    # The surrounding Playlists page lists all playlists when first shown.
    # This synthetic server has only static audio playlists.
    monkeypatch.setattr(plex, "list_playlists", plex.list_static_audio_playlists, raising=False)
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
    shown = window.tools_workspace.pages.currentWidget()
    assert isinstance(shown, PlaylistsPage)
    page = shown.builder  # 0.9.11: Build on the Playlists page
    assert isinstance(page, PlexPlaylistsDialog)
    _settled(qtbot, page)
    return page


def _settled(qtbot: Any, dialog: PlexPlaylistsDialog, timeout: int = 20_000) -> None:
    """Wait for the running step, the re-read of the lists and the live preview."""

    def still() -> bool:
        return (
            dialog.available
            and dialog._loaded
            and not dialog._live.busy
            and not dialog._live_timer.isActive()
        )

    qtbot.waitUntil(still, timeout=timeout)
    qtbot.wait(20)
    qtbot.waitUntil(still, timeout=timeout)


def _said(dialog: PlexPlaylistsDialog) -> str:
    return dialog.outcome.message_label.text()


def _save(qtbot: Any, dialog: PlexPlaylistsDialog) -> None:
    dialog.destination.name.setText("Synthetic evening")
    _settled(qtbot, dialog)
    dialog.save_button.click()
    _settled(qtbot, dialog)
    assert dialog.recipe.count() == 1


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
    assert dialog.apply_button.isEnabled(), dialog.bar.why_label.text()
    proposed = [row["rating_key"] for row in dialog._preview["after"]]
    assert dialog.comparison.table.model().rowCount() == len(proposed)
    assert len(proposed) >= 2 and not plex.lists
    dialog._confirm = lambda _parent, _spec: True
    dialog.apply_button.click()
    _settled(qtbot, dialog)
    assert [row.rating_key for row in plex.list_playlist_items("7")] == proposed
    dialog.bar.undo_button.click()
    qtbot.waitUntil(lambda: not plex.lists and dialog.available, timeout=20_000)
    _settled(qtbot, dialog)
    if dialog.recipe.currentIndex() < 0:
        dialog.recipe.setCurrentIndex(0)
    window.show()  # the deletion is confirmed only on a visible page
    qtbot.waitUntil(dialog.isVisible)
    # Showing Build reads the saved recipes again. Don't click a disabled button.
    _settled(qtbot, dialog)
    assert dialog.delete_button.isVisible() and dialog.delete_button.isEnabled()
    assert dialog.recipe.currentText() == "Synthetic evening"
    dialog.delete_button.click()
    qtbot.waitUntil(lambda: dialog.recipe.count() == 0 and dialog.available, timeout=20_000)
    assert not plex.lists


def _slow_selection(monkeypatch: pytest.MonkeyPatch, *, during_apply: bool = False) -> list[float]:
    """Keep a real over-30-second read for both the live preview and the confirmed write."""

    read = plex_playlist_recipes.select_playlist_tracks
    finished: list[float] = []
    reading, polled = Event(), Event()
    if during_apply:
        # Apply first rechecks the preview on the server. Hold that read until the
        # desktop actually follows the running job. A single blocking call cannot do this.
        get = DesktopServer.get

        def observe(server: DesktopServer, run_id: str, **kwargs: Any) -> dict[str, Any]:
            run = get(server, run_id, **kwargs)
            if (
                reading.is_set()
                and run.get("operation") == "plex.playlists.recipes.preview"
                and run.get("status") == "running"
            ):
                polled.set()
            return run

        monkeypatch.setattr(DesktopServer, "get", observe)

    def slow(*args: Any, **kwargs: Any) -> Any:
        if during_apply and not finished:
            reading.set()
            if not polled.wait(12):
                raise AssertionError("The desktop did not follow the running preview.")
        elif len(finished) == (1 if during_apply else 0):
            # A later refresh of the page isn't part of the action under test.
            time.sleep(33)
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
    """A local Review preview must survive a read longer than the usual 30 s request limit.
    The owner must still get the preview; otherwise no Review playlist can ever be applied."""

    window = verified_menu_window
    plex, path = playlist_models[0]
    dialog = _open(qtbot, window, monkeypatch, "review", plex, path)
    _save(qtbot, dialog)
    finished = _slow_selection(monkeypatch)
    dialog.summary.check_button.click()
    qtbot.waitUntil(lambda: bool(finished), timeout=60_000)
    _settled(qtbot, dialog)
    assert dialog.apply_button.isEnabled(), dialog.bar.why_label.text()


@pytest.mark.allow_loopback
def test_a_long_review_execute_reports_its_result(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[Any, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The desktop must follow the recheck and report the result of the long server write."""

    window = verified_menu_window
    plex, path = playlist_models[0]
    dialog = _open(qtbot, window, monkeypatch, "review", plex, path)
    _save(qtbot, dialog)
    assert dialog.apply_button.isEnabled(), dialog.bar.why_label.text()
    finished = _slow_selection(monkeypatch, during_apply=True)
    dialog._confirm = lambda _parent, _spec: True
    dialog.apply_button.click()
    # The recheck and the confirmed write must both finish before the window reports success.
    qtbot.waitUntil(lambda: dialog._runner.phase != "execute", timeout=110_000)
    status, at_return = _said(dialog), bool(plex.lists)
    assert finished, "The desktop did not follow the running preview."
    qtbot.waitUntil(lambda: bool(finished) and bool(plex.lists), timeout=30_000)
    assert len(finished) >= 2
    print(
        "status:",
        status,
        "| playlist there when the window gave up:",
        at_return,
        "| playlist there later:",
        {k: len(v[1]) for k, v in plex.lists.items()},
        "| undo offered:",
        len(dialog.history.changes),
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
    assert dialog.apply_button.isEnabled(), dialog.bar.why_label.text()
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
            lambda: (
                disconnected.is_set()
                and "may still be working" in dialog.run_line.progress_label.text()
            ),
            timeout=12_000,
        )
        assert not dialog.available
    finally:
        allow_reconnect.set()

    qtbot.waitUntil(lambda: dialog.available and len(dialog.history.changes) == 1, timeout=20_000)
    assert _said(dialog).startswith("Plex verified “Synthetic evening”")
    assert len(execute_runs) == 1
    assert dialog.bar.undo_button.isEnabled() and len(plex.lists) == 1
    dialog.bar.undo_button.click()
    qtbot.waitUntil(lambda: dialog.available and not plex.lists, timeout=20_000)
