"""The key style costs no Python until the first switch (0.8.36, part RB, U-17).

0.8.35's key style polished every widget through a Python ``polish``; at start-up the first keyed
sheet polishes the whole window (5,495 of 6,341 widgets on a production copy), each call taking
the interpreter lock back from the start-up's threads: the start-up's GUI block grew from 5.6 s
to 8.8 s on the live database. The style now overrides nothing Qt calls; the keys come from a
marker put under it when the keys first leave the base.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QApplication, QPushButton

from beatneat.ui.theme_restyle import (
    TEXT_PROPERTY,
    THEME_PROPERTY,
    ThemeKeyStyle,
    install_key_style,
    key_style,
    restyle,
)


def test_the_key_style_overrides_nothing_qt_calls() -> None:
    overridden = {
        name
        for klass in ThemeKeyStyle.__mro__
        if klass.__module__.startswith("beatneat")
        for name in vars(klass)
        if not name.startswith("_") and callable(vars(klass)[name])
    }
    qt_virtuals = {name for name in dir(QApplication.style()) if not name.startswith("_")}
    assert overridden & qt_virtuals == set()


def test_the_marker_joins_at_the_first_switch_and_keys_new_widgets(qtbot: Any) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    style = install_key_style(application, "midnight", "medium")
    assert style is not None and key_style(application) is style
    platform = style.baseStyle().name()
    before = QPushButton("before")
    qtbot.addWidget(before)
    before.ensurePolished()
    assert not style.marking and style.baseStyle().name() == platform
    assert before.property(THEME_PROPERTY) is None

    style.keys = ("light", "medium")
    assert style.marking
    marker = style.baseStyle()
    assert marker.objectName() == "mp3ThemeKeyMarker"
    assert marker.baseStyle().name() == platform
    restyle(before)
    after = QPushButton("after")
    qtbot.addWidget(after)
    after.ensurePolished()
    assert before.property(THEME_PROPERTY) == "light"
    assert after.property(THEME_PROPERTY) == "light"
    assert after.property(TEXT_PROPERTY) is None  # the base Text size: no key needed

    # Back to the base keys: the marker stays, and gives the base keys.
    style.keys = style.base_keys
    restyle(before)
    assert before.property(THEME_PROPERTY) == "midnight"
    assert style.baseStyle() is marker
