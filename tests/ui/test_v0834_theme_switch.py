"""The theme switch and Help's full guide stay quick (0.8.34, part SC).

Measured on the synthetic library (offscreen, 7,208 widgets): switching the theme blocked the
window for 6.7-7.7 s, and 41-66 s once Help's whole guide was built; opening a section of the
guide took 1-4.5 s (a 16 s stall), more the more sections were built. The causes:

* Qt replaces an application style sheet in place by polishing each styled widget again and
  walking its children again, so a widget is polished once per styled ancestor (a label 13
  levels deep gets 14 style changes). Clearing the sheet, then setting the new one, polishes
  each widget once (``set_application_style_sheet``).
* Restyling the built guide (4,500 widgets) still took 12-15 s; it is deleted before the sheet
  changes (about 0.1 s) and what the reader was looking at is built again under the new sheet.
* Every built rich-text paragraph rendered its text again on each switch; now only the ones
  painted do, when they are painted.
* Each section opened delivered every pending layout request of the whole window six times
  over; now only the guide and the widgets that hold it are laid out.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QVBoxLayout, QWidget

from beatneat.ui.appearance import set_application_style_sheet
from beatneat.ui.documentation_model import SettingsLink
from beatneat.ui.documentation_rendering import (
    FlowLayout,
    RichLabel,
    SettingsLinkButton,
    documentation_theme,
)
from beatneat.ui.documentation_workspace import DocumentationWorkspace
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

MIDNIGHT = stylesheet_for_theme("midnight")
LIGHT = stylesheet_for_theme("light")


class EventCounter(QObject):
    """Counts the events of one type its watched objects receive."""

    def __init__(self, kind: QEvent.Type) -> None:
        super().__init__()
        self.kind = kind
        self.count = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == self.kind:
            self.count += 1
        return False


@pytest.fixture
def application() -> Iterator[QApplication]:
    """The running application under Midnight (the UI conftest restores its sheet after)."""

    instance = QApplication.instance()
    assert isinstance(instance, QApplication)
    set_application_style_sheet(instance, MIDNIGHT)
    yield instance


def _chain(depth: int) -> tuple[QWidget, QLabel]:
    root = QWidget()
    parent = root
    QVBoxLayout(root)
    for _ in range(depth):
        child = QWidget()
        QVBoxLayout(child)
        parent_layout = parent.layout()
        assert parent_layout is not None
        parent_layout.addWidget(child)
        parent = child
    leaf = QLabel("A paragraph")
    leaf.setObjectName("documentationParagraph")
    leaf_layout = parent.layout()
    assert leaf_layout is not None
    leaf_layout.addWidget(leaf)
    return root, leaf


def _text_colour(label: QLabel) -> str:
    return label.palette().color(label.foregroundRole()).name()


def test_replacing_the_style_sheet_polishes_each_widget_once(
    qtbot: Any, application: QApplication
) -> None:
    root, leaf = _chain(12)
    qtbot.addWidget(root)
    root.show()
    application.processEvents()
    midnight_text = _text_colour(leaf)
    counter = EventCounter(QEvent.Type.StyleChange)
    leaf.installEventFilter(counter)

    # Qt's own replacement: once for the label and once for each of its 13 styled ancestors.
    application.setStyleSheet(LIGHT)
    assert counter.count >= 13
    light_text = _text_colour(leaf)
    assert light_text != midnight_text

    counter.count = 0
    assert set_application_style_sheet(application, MIDNIGHT) is True
    assert counter.count <= 2
    assert _text_colour(leaf) == midnight_text
    counter.count = 0
    assert set_application_style_sheet(application, LIGHT) is True
    assert _text_colour(leaf) == light_text
    # An unchanged sheet is not applied again.
    assert set_application_style_sheet(application, LIGHT) is False
    assert application.styleSheet() == LIGHT


@pytest.fixture
def guide(
    qtbot: Any, application: QApplication, request: pytest.FixtureRequest
) -> DocumentationWorkspace:
    width, size = getattr(request, "param", (1200, "medium"))
    set_application_style_sheet(application, stylesheet_for_theme("midnight", size))
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(width, 800)
    workspace.show()
    workspace.build_all()
    application.processEvents()
    return workspace


def test_a_theme_switch_renders_only_the_paragraphs_painted(
    qtbot: Any, application: QApplication
) -> None:
    area = QScrollArea()
    qtbot.addWidget(area)
    column = QWidget()
    layout = QVBoxLayout(column)
    labels = [
        RichLabel(
            f'Paragraph {index} with <a href="doc:overview">a link</a> and <code>a.b</code>.',
            "documentationParagraph",
            lambda _href: None,
        )
        for index in range(300)
    ]
    for label in labels:
        layout.addWidget(label)
    area.setWidget(column)
    area.setWidgetResizable(True)
    area.resize(600, 400)
    area.show()
    application.processEvents()
    for label in labels:
        label.sync_theme()  # every one rendered for Midnight first
    assert all(THEME_TOKENS["midnight"]["accent2"] in label.text() for label in labels)

    set_application_style_sheet(application, LIGHT)
    application.processEvents()

    # Every label's palette says Daylight, but only those painted were rendered again (before:
    # all 300, as the change reached each one).
    assert all(documentation_theme(label) == "light" for label in labels)
    rendered = [label for label in labels if THEME_TOKENS["light"]["accent2"] in label.text()]
    assert len(rendered) < 100
    # Painting one renders it for the new theme; sync_theme renders one now.
    stale = labels[-1]
    assert THEME_TOKENS["midnight"]["accent2"] in stale.text()
    assert stale.grab().width() > 0
    assert THEME_TOKENS["light"]["accent2"] in stale.text()
    other = labels[-2]
    other.sync_theme()
    assert THEME_TOKENS["light"]["accent2"] in other.text()


@pytest.mark.parametrize(
    ("guide", "size"),
    [((1200, "medium"), "medium"), ((880, "large"), "large")],
    indirect=["guide"],
    ids=["medium", "narrow-large"],
)
def test_a_style_sheet_change_lets_go_of_the_built_guide_and_keeps_the_place(
    guide: DocumentationWorkspace, application: QApplication, size: str, monkeypatch: Any
) -> None:
    anchor = next(iter(guide._collapsibles))
    guide.open_section(anchor)
    application.processEvents()
    assert guide._collapsibles[anchor].expanded
    shown = guide._topmost_shown()
    assert shown is not None
    piece = shown[0]
    old_panels = [build.panel for build in guide._sections if build.panel is not None]
    assert len(old_panels) == len(guide._sections)  # build_all

    if size == "large":
        # A busy turn has time to rebuild only the visible screen first.
        monkeypatch.setattr(guide, "OPEN_SECONDS", 0.0)
    set_application_style_sheet(application, stylesheet_for_theme("light", size))

    # The built guide was deleted before the sheet changed (restyling its 4,500 widgets was
    # most of a switch), and nothing of it is built until the next event-loop turn.
    assert all(not shiboken6.isValid(panel) for panel in old_panels)
    assert all(build.panel is None for build in guide._sections)
    application.processEvents()
    # What was at the top of the view is built again under the new sheet, at the top of the
    # view, and the open Show/Hide group is open again.
    assert guide._sections[piece[0]].panel is not None
    again = guide._topmost_shown()
    assert again is not None and again[0] == piece
    assert anchor in guide._collapsibles and guide._collapsibles[anchor].expanded
    # A part opened afterwards is built as before, in the new theme.
    guide.open_section("duplicates")
    assert guide.is_built("duplicates")
    label = next(label for label in guide.findChildren(RichLabel) if "href=" in label.markup)
    label.grab()
    assert THEME_TOKENS["light"]["accent2"] in label.text()


def test_opening_a_section_lays_out_only_the_guide(qtbot: Any, application: QApplication) -> None:
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1200, 800)
    workspace.show()
    application.processEvents()
    elsewhere = QWidget()
    qtbot.addWidget(elsewhere)
    QVBoxLayout(elsewhere).addWidget(QLabel("Another page"))
    elsewhere.show()
    application.processEvents()
    counter = EventCounter(QEvent.Type.LayoutRequest)
    elsewhere.installEventFilter(counter)

    QCoreApplication.postEvent(elsewhere, QEvent(QEvent.Type.LayoutRequest))
    workspace.open_section("duplicates")

    # Before 0.8.34 the guide delivered the other page's layout request (every pending one in
    # the application, six times over) while it opened the section.
    assert counter.count == 0
    assert workspace.is_built("duplicates")
    application.processEvents()
    assert counter.count == 1


def test_the_chips_layout_keeps_its_heights_until_it_changes(qtbot: Any) -> None:
    holder = QWidget()
    qtbot.addWidget(holder)
    flow = FlowLayout(holder, fit_width=True)
    calls: list[int] = []

    class CountingChip(QLabel):
        def sizeHint(self) -> Any:
            calls.append(1)
            return super().sizeHint()

    for index in range(6):
        flow.addWidget(CountingChip(f"Settings chip number {index}"))
    first = flow.heightForWidth(300)
    asked = len(calls)
    assert asked >= 6
    assert flow.heightForWidth(300) == first
    assert len(calls) == asked  # kept: no chip was asked again
    assert flow.heightForWidth(2000) <= first
    flow.addWidget(CountingChip("One more chip"))
    assert flow.heightForWidth(300) >= first
    assert len(calls) > asked


def test_a_settings_chip_keeps_its_size_hint_for_its_font_and_words(
    qtbot: Any, application: QApplication
) -> None:
    chip = SettingsLinkButton(SettingsLink("naming", label="Rename"), lambda _href: None)
    qtbot.addWidget(chip)
    chip.show()
    hint = chip.sizeHint()
    assert chip.sizeHint() == hint
    font = chip.font()
    font.setPointSizeF(font.pointSizeF() * 1.5)
    chip.setFont(font)
    assert chip.sizeHint().width() > hint.width()


def test_a_cached_settings_chip_size_avoids_reserializing_the_font(
    qtbot: Any, application: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    chip = SettingsLinkButton(SettingsLink("naming", label="Rename"), lambda _href: None)
    qtbot.addWidget(chip)
    chip.show()
    expected = chip.sizeHint()
    calls = 0
    current_font = chip.font

    def font() -> Any:
        nonlocal calls
        calls += 1
        return current_font()

    monkeypatch.setattr(chip, "font", font)
    assert chip.sizeHint() == expected
    assert calls == 0


def test_switching_the_theme_with_the_whole_guide_built_is_quick(
    guide: DocumentationWorkspace, application: QApplication
) -> None:
    widgets = len(guide.findChildren(QWidget))
    assert widgets > 3000
    started = time.perf_counter()
    set_application_style_sheet(application, LIGHT)
    application.processEvents()
    light = time.perf_counter() - started
    started = time.perf_counter()
    set_application_style_sheet(application, MIDNIGHT)
    application.processEvents()
    midnight = time.perf_counter() - started
    # Before 0.8.34: 12.6 s and 14.8 s here (about 1 s each after); a generous budget for CI.
    assert max(light, midnight) < 4.0, (light, midnight, widgets)
