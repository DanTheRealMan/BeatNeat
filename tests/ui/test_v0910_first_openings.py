"""0.9.10: the first opening of Duplicates and Analytics does not stop the window. Their modules
are loaded one in each turn of the event loop once the window shows, not all at the click."""

from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
import textwrap
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0833b_responsive_shell import _window

from beatneat.ui import lazy_pages
from beatneat.ui.look_alikes_controller import LookAlikesController
from beatneat.ui.main_window import MainWindow

# A process of its own: in this one other tests may have loaded the pages already.
_LOAD = """
import importlib, json, sys
from beatneat.ui.startup_launch import PROGRAM_GROUPS
for _label, modules in PROGRAM_GROUPS:
    for name in modules:
        importlib.import_module(name)
import beatneat.ui.app
from beatneat.ui.lazy_pages import LOADED_AHEAD
own = lambda: {name for name in sys.modules if name.startswith("beatneat.")}
start, steps = own(), []
for name in LOADED_AHEAD:
    before = own()
    importlib.import_module(name)
    steps.append(sorted(own() - before))
print(json.dumps({"start": sorted(start), "steps": steps}))
"""


def _loaded_at_the_click(build: Callable[..., Any]) -> set[str]:
    """The modules that a page's builder loads itself."""

    tree = ast.parse(textwrap.dedent(inspect.getsource(build)))
    return {str(node.module) for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}


def test_a_first_opening_finds_its_modules_loaded_a_few_at_a_time() -> None:
    answer = subprocess.run(
        [sys.executable, "-c", _LOAD], capture_output=True, text=True, check=True, timeout=120
    )
    found = json.loads(answer.stdout.splitlines()[-1])
    start, steps = set(found["start"]), found["steps"]
    pages = _loaded_at_the_click(LookAlikesController.build_duplicates_page) | _loaded_at_the_click(
        MainWindow._build_analytics_page
    )
    assert pages and not pages & start  # the start itself loads no more than before
    assert pages <= start.union(*steps)
    assert all(steps), "a module of the list is loaded already: it needs no step of its own"
    assert max(map(len, steps)) <= 4


def test_the_workshop_and_playlists_load_on_a_worker_after_show(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    seen = {}
    pages = {"beatneat.ui.sound_steps", "beatneat.ui.sound_workshop", "beatneat.ui.playlists_page"}
    original = lazy_pages.importlib.import_module

    def load(name, *args, **kwargs):
        module = original(name, *args, **kwargs)
        if name in pages:
            seen[name] = threading.current_thread()
        return module

    monkeypatch.setattr(lazy_pages.importlib, "import_module", load)
    window.lazy_pages.load_ahead()
    window.lazy_pages._load_next()
    assert not seen
    window.show()
    qtbot.waitUntil(lambda: seen.keys() == pages, timeout=10000)
    assert all(thread is not threading.main_thread() for thread in seen.values())
    qtbot.waitUntil(lambda: window.lazy_pages._sound_ready, timeout=10000)
    assert not window.tools_workspace._sound_steps_page.isVisible()
    window.tools_wiring.open_tool("sound_workshop")
    assert window.tools_workspace._sound_steps_page.isVisible()
    assert window.tools_wiring._playlists_page is None


def test_closing_the_window_waits_for_the_tool_imports(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def importing() -> None:
        entered.set()
        if release.wait(10):
            finished.set()

    monkeypatch.setattr(lazy_pages, "_load_tool_modules", importing)
    window = _window(qtbot, tmp_path)
    window.show()
    pages = window.lazy_pages
    pages.load_ahead()
    pages._load_next()
    assert entered.wait(5)
    thread = pages._tool_imports
    assert thread is not None
    join = thread.join

    def release_at_join(*args, **kwargs):
        release.set()
        return join(*args, **kwargs)

    monkeypatch.setattr(thread, "join", release_at_join)
    try:
        assert window.close()
        assert finished.is_set() and not thread.is_alive()
        assert not thread.daemon
        # Delayed startup callbacks may arrive while the closed window awaits deletion.
        pages.load_ahead()
        pages.prebuild_after_start_up()
        assert not pages._load_timer.isActive()
        assert pages._prebuild_timer is None or not pages._prebuild_timer.isActive()
    finally:
        release.set()
        join(5)


def test_the_modules_are_loaded_one_a_turn_once_the_window_shows(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path, defer=False)
    lazy, loaded = window.lazy_pages, []
    monkeypatch.setattr(lazy_pages.importlib, "import_module", loaded.append)
    lazy._to_load = ["example.first", "sys", "example.second", "example.third"]
    lazy._load_next()
    assert loaded == []  # the window comes first
    monkeypatch.setattr(window, "isVisible", lambda: True)
    lazy.load_ahead()
    lazy._load_next()
    assert loaded == ["example.first"]
    lazy._load_next()
    assert loaded == ["example.first", "example.second"]  # what is there needs no turn
    qtbot.waitUntil(lambda: lazy._load_timer is not None and not lazy._load_timer.isActive())
    assert loaded == ["example.first", "example.second", "example.third"]
    lazy.load_ahead()
    qtbot.waitUntil(lambda: not lazy._load_timer.isActive())  # type: ignore[union-attr]
    assert len(loaded) == 3
