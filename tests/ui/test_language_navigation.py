"""Draft navigation stays bound to workspace IDs, even when the labels change."""

from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QListWidget, QPushButton, QVBoxLayout, QWidget

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.navigation_map import (
    NAV_COUNT_ROLE,
    NAV_ENTRIES,
    NAV_WORKSPACE_ROLE,
    NavigationRail,
    Workspace,
)


@pytest.mark.parametrize(
    "language,home,library",
    [
        ("de", "Start", "Bibliothek"),
        ("fr", "Accueil", "Bibliothèque"),
        ("es", "Inicio", "Biblioteca"),
    ],
)
def test_draft_rail_keeps_ids_and_localizes_counts(
    qtbot: Any, language: str, home: str, library: str
) -> None:
    with using_catalog(load_catalog(language)):
        view = QListWidget()
        qtbot.addWidget(view)
        rail = NavigationRail(view, lambda _: QIcon())
        assert view.item(Workspace.HOME).text() == home
        assert view.item(Workspace.LIBRARY).text() == library
        for entry in NAV_ENTRIES:
            item = view.item(entry.workspace)
            assert item.data(NAV_WORKSPACE_ROLE) == int(entry.workspace)
            assert item.isHidden() == entry.hidden
            assert item.toolTip() != entry.tooltip
            assert item.data(Qt.ItemDataRole.AccessibleDescriptionRole) == item.toolTip()
        for count in (1, 2, 12345):
            rail.set_count(Workspace.REVIEW, count)
            item = view.item(Workspace.REVIEW)
            assert item.data(NAV_COUNT_ROLE) == count
            assert "proposal" not in item.toolTip()
            assert item.data(Qt.ItemDataRole.AccessibleTextRole).startswith(item.text())
            assert rail.overlays[Workspace.REVIEW].chip.text() in item.toolTip()
    assert NAV_ENTRIES[Workspace.HOME].label == "Home"


@pytest.mark.parametrize("language", ["en", "de", "fr", "es", "pseudo"])
def test_collapsed_rail_keeps_the_latest_count_and_tooltip(qtbot: Any, language: str) -> None:
    from beatneat.ui.appearance import appearance_stylesheet
    from beatneat.ui.fonts import register_bundled_fonts
    from beatneat.ui.job_surface_controller import JobSurfaceController
    from beatneat.ui.tools_wiring import ToolsWiring

    with using_catalog(load_catalog(language)):
        register_bundled_fonts()
        view = QListWidget()
        panel = QWidget()
        panel.setStyleSheet(appearance_stylesheet("midnight", "large"))
        collapse = QPushButton(panel)
        collapse.setObjectName("navigationCollapseButton")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(collapse)
        panel.show()
        qtbot.addWidget(view)
        qtbot.addWidget(panel)
        rail = NavigationRail(view, lambda _: QIcon())
        view.setCurrentRow(Workspace.DUPLICATES)
        window = SimpleNamespace(
            navigation=view,
            navigation_panel=panel,
            navigation_rail=rail,
            navigation_collapse_button=collapse,
            _navigation_expanded_width=rail.needed_width(),
            workspace_stack=SimpleNamespace(currentIndex=view.currentRow),
            lazy_pages=SimpleNamespace(is_built=lambda _: False),
        )
        surface = SimpleNamespace(_window=window)
        wiring = SimpleNamespace(_window=window, _duplicate_counts=(1, 2))
        ToolsWiring.apply_duplicates_menu(wiring)
        item = view.item(Workspace.DUPLICATES)
        label = item.text()
        tooltip = item.toolTip()
        JobSurfaceController.toggle_navigation_panel(surface)
        assert not item.text() and item.toolTip() == f"{label}\n{tooltip}"
        assert item.data(NAV_COUNT_ROLE) == 3 and rail.count(Workspace.DUPLICATES) == 3
        if language != "en":
            assert collapse.accessibleName() != "Expand workspace menu"
            assert "past removal" not in tooltip
            assert panel.width() >= collapse.sizeHint().width()
        else:
            assert panel.width() == 76
            assert tooltip.endswith("1 group of copies and 2 past removals waiting.")
        wiring._duplicate_counts = (2, 1)
        ToolsWiring.apply_duplicates_menu(wiring)
        refreshed = item.toolTip()
        assert refreshed.startswith(f"{label}\n") and tooltip not in refreshed
        rail.set_count(Workspace.REVIEW, 12345)
        review = view.item(Workspace.REVIEW)
        assert review.toolTip().startswith(rail.entry(Workspace.REVIEW).label)
        JobSurfaceController.toggle_navigation_panel(surface)
        assert item.text() == label and item.toolTip() == refreshed.removeprefix(f"{label}\n")
        assert item.data(NAV_COUNT_ROLE) == 3 and review.data(NAV_COUNT_ROLE) == 12345
        assert view.currentRow() == Workspace.DUPLICATES
        if language != "en":
            assert collapse.text() != "Collapse menu"
            assert panel.width() >= collapse.sizeHint().width()


@pytest.mark.parametrize(
    "language,home,settings,help_name,assistant",
    [
        ("de", "Start", "Einstellungen", "Hilfe", "Assistent"),
        ("fr", "Accueil", "Paramètres", "Aide", "Assistant"),
        ("es", "Inicio", "Ajustes", "Ayuda", "Asistente"),
    ],
)
def test_workspace_history_and_panel_controls(
    qtbot: Any, language: str, home: str, settings: str, help_name: str, assistant: str
) -> None:
    from beatneat.ui.design_system import TopBar
    from beatneat.ui.navigation_places import capture_place

    with using_catalog(load_catalog(language)):
        bar = TopBar(theme="light")
        qtbot.addWidget(bar)
        assert bar.help_button.text() == bar.help_button.accessibleName() == help_name
        assert bar.assistant_button.text() == bar.assistant_button.accessibleName() == assistant
        assert (
            "Ctrl+Shift+A" in bar.assistant_button.toolTip() and "F1" in bar.help_button.toolTip()
        )
        assert not bar.forward_button.isEnabled() and not bar.back_button.isEnabled()
        assert bar.back_button.accessibleName() != "Back"
        view = QListWidget()
        qtbot.addWidget(view)
        rail = NavigationRail(view, lambda _: QIcon())
        assert rail.entry(Workspace.SETTINGS).label == settings
        assert rail.entry(Workspace.DOCUMENTATION).compact_label != "Docs"
        window = SimpleNamespace(workspace_stack=SimpleNamespace(currentIndex=lambda: 0))
        place = capture_place(window)
        assert place and place.label == home
        bar.set_history(place.label, settings)
        assert home in bar.back_button.toolTip()
        assert settings in bar.forward_button.toolTip()
        assert bar.back_button.isEnabled() and bar.forward_button.isEnabled()
