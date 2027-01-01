"""Verification probes (0.8.65): playlist recipe jobs followed from a read-only desktop."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest
from tests.ui import test_track_menu_server as _menu
from tests.ui import test_verify_0865_playlists_server as _first

from beatneat.automation import desktop_server as client_module
from beatneat.automation import plex_playlist_recipes
from beatneat.automation.desktop_server import DesktopServer, DesktopServerDisconnected
from beatneat.ui.server_full_auto import ServerFullAuto

full_auto_signals = _menu.full_auto_signals
media_refreshes = _menu.media_refreshes
playlist_models = _menu.playlist_models
selected_fingerprints = _menu.selected_fingerprints
verified_menu_window = _menu.verified_menu_window
pytestmark = pytest.mark.allow_loopback
EXECUTE = "plex.playlists.recipes.execute"


def _ready(qtbot: Any, window: Any, monkeypatch: Any, models: Any, entry: str = "selection") -> Any:
    plex, path = models[0]
    dialog = _first._open(qtbot, window, monkeypatch, entry, plex, path)
    _first._save(qtbot, dialog)
    return plex, dialog


def _preview(qtbot: Any, dialog: Any) -> None:
    dialog.summary.check_button.click()
    _first._settled(qtbot, dialog, 30_000)


def _writes(plex: Any, monkeypatch: Any) -> list[tuple[str, str]]:
    made: list[tuple[str, str]] = []
    for name in (
        "create_static_audio_playlist",
        "add_playlist_item",
        "delete_static_audio_playlist",
    ):
        real = getattr(plex, name)

        def counted(*args: Any, _name: str = name, _real: Any = real, **kwargs: Any) -> Any:
            made.append((_name, threading.current_thread().name))
            return _real(*args, **kwargs)

        monkeypatch.setattr(plex, name, counted)
    return made


def test_a_refused_preview_says_why(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    plex, dialog = _ready(qtbot, verified_menu_window, monkeypatch, playlist_models)
    # Check again reads the targets first. The conflict must arise after that
    # read to exercise an actual refusal while checking the recipe.
    select = plex_playlist_recipes.select_playlist_tracks

    def taken(*args: Any, **kwargs: Any) -> Any:
        plex.lists["9"] = ("Synthetic evening", [])
        return select(*args, **kwargs)

    monkeypatch.setattr(plex_playlist_recipes, "select_playlist_tracks", taken)
    _preview(qtbot, dialog)
    assert "already has that name" in dialog.summary.note_label.text()
    assert not dialog.apply_button.isEnabled()
    assert plex.lists == {"9": ("Synthetic evening", [])}


def test_a_known_name_conflict_keeps_the_order_but_blocks_apply(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    plex, dialog = _ready(qtbot, verified_menu_window, monkeypatch, playlist_models)
    plex.lists["9"] = ("Synthetic evening", [])
    _preview(qtbot, dialog)
    assert dialog.comparison.table.model().rowCount() >= 2
    assert dialog.destination.name_note.isVisibleTo(dialog)
    assert "“Synthetic evening” is in Plex already" in dialog.destination.name_note.text()
    assert dialog.bar.why_label.text() == "Choose a name that is free."
    assert not dialog.apply_button.isEnabled()
    assert plex.lists == {"9": ("Synthetic evening", [])}


def test_a_stale_execute_says_why(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    plex, dialog = _ready(qtbot, verified_menu_window, monkeypatch, playlist_models)
    _preview(qtbot, dialog)
    assert dialog.apply_button.isEnabled()
    first = next(iter(plex.by_path))
    import dataclasses

    plex.by_path[first] = dataclasses.replace(plex.by_path[first], rating_key="999")
    dialog._confirm = lambda _parent, _spec: True
    dialog.apply_button.click()
    qtbot.waitUntil(lambda: dialog.available, timeout=30_000)
    assert not plex.lists
    assert "changed" in _first._said(dialog)


def _held(monkeypatch: Any, after: int = 0) -> tuple[threading.Event, threading.Event]:
    """The selection waits for the test. 0.9.9: Apply previews the saved recipe again first, so
    ``after=1`` holds the change itself."""

    entered, release = threading.Event(), threading.Event()
    read = plex_playlist_recipes.select_playlist_tracks
    calls: list[int] = []

    def held(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) > after:
            entered.set()
            assert release.wait(60)
        return read(*args, **kwargs)

    monkeypatch.setattr(plex_playlist_recipes, "select_playlist_tracks", held)
    return entered, release


def test_cancel_before_the_write_then_apply_once(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    plex, dialog = _ready(qtbot, verified_menu_window, monkeypatch, playlist_models, "review")
    made = _writes(plex, monkeypatch)
    _preview(qtbot, dialog)
    proposed = [row["rating_key"] for row in dialog._preview["after"]]
    dialog._confirm = lambda _parent, _spec: True
    with monkeypatch.context() as patched:
        entered, release = _held(patched, after=1)
        dialog.apply_button.click()
        assert entered.wait(15)
        qtbot.waitUntil(dialog.run_line.cancel_button.isEnabled, timeout=10_000)
        dialog.run_line.cancel_button.click()
        qtbot.wait(1_500)
        release.set()
        qtbot.waitUntil(lambda: dialog.available, timeout=20_000)
    print(
        "\ncancelled:",
        _first._said(dialog),
        made,
        "apply offered:",
        dialog.apply_button.isEnabled(),
    )
    assert not made and not plex.lists
    assert "cancelled" in _first._said(dialog)
    _first._settled(qtbot, dialog, 30_000)
    dialog.apply_button.click()
    qtbot.waitUntil(lambda: dialog.available and bool(plex.lists), timeout=20_000)
    print("applied:", _first._said(dialog), made)
    assert [item.rating_key for item in plex.list_playlist_items("7")] == proposed
    assert [name for name, _ in made].count("create_static_audio_playlist") == 1


def test_cancel_that_arrives_after_the_write_began_reports_the_write(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    plex, dialog = _ready(qtbot, verified_menu_window, monkeypatch, playlist_models)
    _preview(qtbot, dialog)
    entered, release = threading.Event(), threading.Event()
    create = plex.create_static_audio_playlist

    def held(title: str) -> Any:
        entered.set()
        assert release.wait(30)
        return create(title)

    monkeypatch.setattr(plex, "create_static_audio_playlist", held)
    dialog._confirm = lambda _parent, _spec: True
    dialog.apply_button.click()
    assert entered.wait(15)
    # The click lands although the write just began (the window still believed it could).
    dialog._can_cancel.set()
    get = DesktopServer.get

    def stale_controls(server: Any, run_id: str, **kwargs: Any) -> Any:
        run = get(server, run_id, **kwargs)
        if not release.is_set():
            run = {**run, "controls": {**run["controls"], "cancel": True}}
        return run

    monkeypatch.setattr(DesktopServer, "get", stale_controls)
    dialog._cancel_step()
    qtbot.wait(2_500)
    during = dialog.run_line.progress_label.text()
    release.set()
    qtbot.waitUntil(lambda: dialog.available, timeout=20_000)
    print("\nlate cancel during:", during, "| after:", _first._said(dialog), plex.lists.keys())
    assert _first._said(dialog).startswith("Plex verified “Synthetic evening”")
    assert dialog.bar.undo_button.isEnabled()


def test_a_request_the_server_never_got_is_not_repeated_by_itself(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    plex, dialog = _ready(qtbot, verified_menu_window, monkeypatch, playlist_models)
    made = _writes(plex, monkeypatch)
    _preview(qtbot, dialog)
    monkeypatch.setattr(client_module, "_RUN_RECONNECT_SECONDS", 4.0)
    dialog._confirm = lambda _parent, _spec: True
    with monkeypatch.context() as lost:

        def never_sent(*_args: Any) -> Any:
            raise DesktopServerDisconnected("Synthetic loss before the request left.")

        lost.setattr(DesktopServer, "submit", never_sent)
        dialog.apply_button.click()
        qtbot.waitUntil(lambda: dialog.available, timeout=20_000)
    print("\nnever sent:", _first._said(dialog), made, "apply:", dialog.apply_button.isEnabled())
    assert not made and not plex.lists
    _preview(qtbot, dialog)
    dialog.apply_button.click()
    qtbot.waitUntil(lambda: dialog.available and bool(plex.lists), timeout=20_000)
    print("second try:", _first._said(dialog), made)
    assert [name for name, _ in made].count("create_static_audio_playlist") == 1


def test_a_new_server_during_the_job(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    """The writer lease is another process's while the window follows the run."""

    plex, dialog = _ready(qtbot, verified_menu_window, monkeypatch, playlist_models)
    _preview(qtbot, dialog)
    entered, release = _held(monkeypatch, after=1)
    dialog._confirm = lambda _parent, _spec: True
    dialog.apply_button.click()
    assert entered.wait(15)
    qtbot.wait(1_000)
    started = time.monotonic()
    with monkeypatch.context() as moved:
        moved.setattr(client_module, "live_holder_record", lambda _database: None)
        qtbot.waitUntil(lambda: dialog.available, timeout=20_000)
    print(
        f"\nwriter changed after {time.monotonic() - started:.1f} s:",
        _first._said(dialog),
        "| apply offered:",
        dialog.apply_button.isEnabled(),
    )
    release.set()
    qtbot.waitUntil(lambda: bool(plex.lists), timeout=20_000)
    qtbot.wait(500)
    print("the old server still wrote:", {k: len(v[1]) for k, v in plex.lists.items()})


@pytest.mark.parametrize("phase", ["preview", "execute"])
def test_closing_the_window_while_the_server_works(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any, phase: str
) -> None:
    window = verified_menu_window
    plex, dialog = _ready(qtbot, window, monkeypatch, playlist_models)
    if phase == "execute":
        _preview(qtbot, dialog)
    entered, release = _held(monkeypatch, after=int(phase == "execute"))
    dialog._confirm = lambda _parent, _spec: True
    (dialog.summary.check_button if phase == "preview" else dialog.apply_button).click()
    try:
        # The list response must reach the GUI before it can start the preview.
        qtbot.waitUntil(entered.is_set, timeout=15_000)
        started = time.monotonic()
        closed = window.close()
        took = time.monotonic() - started
        print(
            f"\nclose during {phase}: accepted {closed} in {took:.2f} s;",
            window.status_label.text(),
        )
    finally:
        release.set()
    qtbot.wait(3_000)
    if phase == "preview":
        assert not plex.lists
    print("playlists afterwards:", {k: len(v[1]) for k, v in plex.lists.items()})


def test_closing_the_window_during_a_long_removal_preview(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    """A preview writes nothing: an unanswered one must not hold the window for 15 minutes."""

    window = verified_menu_window
    _plex, path = playlist_models[0]
    original = path.read_bytes()
    monkeypatch.setattr(window, "_show_notice_box", lambda *_a, **_k: None)
    entered, release = threading.Event(), threading.Event()
    call, limits = DesktopServer.call, []

    def held(server: Any, operation: str, arguments: Any, *, timeout: float | None = None) -> Any:
        if operation != "library.delete.preview":
            return call(server, operation, arguments, timeout=timeout)
        limits.append(timeout)
        entered.set()
        release.wait(60)
        raise DesktopServerDisconnected("Synthetic: the server never answered.")

    monkeypatch.setattr(DesktopServer, "call", held)
    window.library_delete_controller.start_recoverable_library_delete((path,))
    qtbot.waitUntil(entered.is_set, timeout=15_000)
    started = time.monotonic()
    closed = window.close()
    took = time.monotonic() - started
    print(
        f"\nclose during removal preview (limit {limits}): accepted {closed} in {took:.2f} s;",
        window.status_label.text(),
    )
    qtbot.wait(4_000)
    print(
        "preview still holds the window after 4 s:", window.library_delete_controller.job.running()
    )
    release.set()
    qtbot.waitUntil(lambda: not window.library_delete_controller.job.running(), timeout=10_000)
    qtbot.wait(1_000)
    print("once answered, the window closed by itself:", not window.isVisible())
    assert closed
    assert not window.isVisible() and path.read_bytes() == original


def test_closing_during_full_auto_preview_cannot_start_the_write(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    window = verified_menu_window
    _plex, path = playlist_models[0]
    original = path.read_bytes()
    entered, release, done = threading.Event(), threading.Event(), threading.Event()
    attempted = []

    def preview(_server: Any, _paths: Any) -> dict[str, Any]:
        entered.set()
        assert release.wait(30)
        return {"preview": {}, "confirmation_id": "late-synthetic-confirmation"}

    def execute(*_args: Any, **_kwargs: Any) -> dict[str, int]:
        attempted.append(True)
        return {"count": 1}

    monkeypatch.setattr(ServerFullAuto, "preview_full_auto", preview)
    monkeypatch.setattr(ServerFullAuto, "execute", execute)
    monkeypatch.setattr(window, "_show_notice_box", lambda *_a, **_k: None)
    controller = window.full_auto_controller
    monkeypatch.setattr(controller, "_server_scope_selected", lambda _paths: True)
    monkeypatch.setattr(controller, "full_auto_setup_blocker", lambda: None)
    monkeypatch.setattr(
        "beatneat.ui.full_auto_controller.confirm_write", lambda *_args, **_options: True
    )
    controller._start_full_auto((path,))
    thread = controller.job.thread
    assert thread is not None, window.status_label.text()
    thread.finished.connect(done.set)
    try:
        qtbot.waitUntil(entered.is_set, timeout=15_000)
        assert window.close()
    finally:
        release.set()
    qtbot.waitUntil(done.is_set, timeout=10_000)
    assert not window.isVisible()
    assert not attempted and path.read_bytes() == original
