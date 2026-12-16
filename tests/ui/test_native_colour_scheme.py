"""The application must tell the native style which colours it is about to show."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.ui import appearance


@pytest.mark.parametrize("windows_dark", [False, True])
@pytest.mark.parametrize(
    ("theme", "expected"), [("midnight", Qt.ColorScheme.Dark), ("light", Qt.ColorScheme.Light)]
)
def test_the_scheme_precedes_the_style_and_follows_each_change(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    windows_dark: bool,
    theme: str,
    expected: Qt.ColorScheme,
) -> None:
    calls: list[object] = []
    hints = SimpleNamespace(
        setColorScheme=calls.append, unsetColorScheme=lambda: calls.append("follow")
    )
    monkeypatch.setattr(QGuiApplication, "styleHints", staticmethod(lambda: hints))
    monkeypatch.setattr(appearance, "windows_prefers_dark", lambda: windows_dark)
    monkeypatch.setattr(appearance, "install_key_style", lambda app, name, size: calls.append(name))
    monkeypatch.setattr(
        appearance, "set_application_style_sheet", lambda app, sheet: calls.append("sheet")
    )
    monkeypatch.setattr(appearance, "key_style", lambda app: None)
    appearance.install_window_appearance(qapp, theme, "medium")
    assert calls == [expected, theme]
    window = QWidget()
    other = "midnight" if theme == "light" else "light"
    appearance.apply_window_appearance(window, other, "medium")
    assert calls[2:] == [
        Qt.ColorScheme.Dark if other == "midnight" else Qt.ColorScheme.Light,
        "sheet",
    ]
    shown = appearance.apply_window_appearance(window, "system", "medium")
    assert calls[4:] == ["follow", "sheet"]
    assert shown == ("midnight" if windows_dark else "light")
    appearance.apply_appearance(qapp, theme, "medium")
    assert calls[6:] == [expected, "sheet"]
    appearance.install_window_appearance(qapp, "system", "medium")
    assert calls[8:] == ["follow", shown]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own preference")
@pytest.mark.parametrize(
    ("error", "expected"), [(FileNotFoundError(), False), (PermissionError(), None)]
)
def test_windows_without_a_chosen_mode_is_light(
    monkeypatch: pytest.MonkeyPatch, error: OSError, expected: bool | None
) -> None:
    """Windows and Qt show light controls then. Midnight around them would hide the boxes."""

    import winreg

    def missing(*_args: object) -> object:
        raise error

    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: "windows"))
    monkeypatch.setattr(winreg, "QueryValueEx", missing)
    assert appearance.windows_prefers_dark() is expected


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native item-view indicators")
def test_empty_boxes_on_both_row_colours_in_the_windows_style() -> None:
    # A separate, invisible process owns Windows' style hints. The test runner stays offscreen.
    probe = Path(__file__).with_name("native_colour_scheme.py")
    for scheme in ("Dark", "Light"):
        for theme in ("light", "midnight"):
            result = subprocess.run(
                [sys.executable, str(probe), scheme, theme],
                env={**os.environ, "QT_QPA_PLATFORM": "windows"},
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            assert result.returncode == 0, result.stdout + result.stderr
