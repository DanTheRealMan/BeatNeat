"""0.8.58: the installer's Qt check never waits on Qt's own message box.

The check (``installer/bridge.py qt-check``) constructs a ``QGuiApplication`` in the new
version's interpreter, started with no window. When none of the platform plugins it asks for
starts, Qt shows "no Qt platform plugin could be initialized" in a message box named after the
program ("python"), waits for a click and then ends the program with 0xC0000409. Three installer
end-to-end runs sat on that box on 2026-11-26. On Windows,
with no platform named, the check now asks for the windows plugin with offscreen behind it and
reports a windows plugin that does not start as its failure; with debug on, Qt's own messages go
to stderr (a program with no console sends them to the debugger) and the asked-for platform is
the first phase line.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

import pytest

from beatneat.installer import bridge


def test_windows_asks_for_the_windows_plugin_with_offscreen_behind_it() -> None:
    assert bridge.qt_platform_request({}, "win32") == ("windows;offscreen", "windows")
    assert bridge.qt_platform_request({"QT_QPA_PLATFORM": ""}, "win32") == (
        "windows;offscreen",
        "windows",
    )


def test_a_named_platform_and_other_systems_are_left_as_they_are() -> None:
    assert bridge.qt_platform_request({"QT_QPA_PLATFORM": "offscreen"}, "win32") == (None, None)
    assert bridge.qt_platform_request({}, "linux") == (None, None)
    assert bridge.qt_platform_request({}, "darwin") == (None, None)


def _qt_check(environment: dict[str, str]) -> tuple[int, dict[str, Any], str]:
    options: dict[str, Any] = {}
    if sys.platform == "win32":
        # A hidden console: were the check to fail inside Qt, it ends at once (no message box).
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0
        options = {"creationflags": subprocess.CREATE_NEW_CONSOLE, "startupinfo": info}
    completed = subprocess.run(
        [sys.executable, "-m", "beatneat.installer.bridge", "qt-check"],
        input=json.dumps({"debug": True}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        timeout=300,
        check=False,
        **options,
    )
    lines = [line for line in completed.stdout.splitlines() if line.startswith(bridge.MARKER)]
    answer = json.loads(lines[-1][len(bridge.MARKER) :]) if lines else {}
    return completed.returncode, answer, completed.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="the windows platform plugin")
def test_the_check_reports_the_windows_plugin_and_logs_what_it_asked_for() -> None:
    environment = {key: value for key, value in os.environ.items() if key != "QT_QPA_PLATFORM"}
    code, answer, errors = _qt_check(environment)
    assert code == 0, errors[-2_000:]
    assert answer["ok"] is True
    assert answer["platform"] == "windows"
    assert "platform asked for: windows;offscreen" in errors
    assert "qt.qpa" in errors  # Qt's own account, on stderr


def test_a_named_platform_is_checked_as_named() -> None:
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    code, answer, errors = _qt_check(environment)
    assert code == 0, errors[-2_000:]
    assert answer["platform"] == "offscreen"
    assert "platform asked for: offscreen" in errors
