"""Draft headings and the approval menu are distinguishable at normal size."""

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_german_comparison_and_approval_menu(qtbot: Any, tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-navigation")
    factory = create_session_factory(create_database(seed.app_paths.database_path))
    with using_catalog(load_catalog("de")):
        window = MainWindow(factory, cache_dir=seed.app_paths.cache_dir)
        qtbot.addWidget(window)
        window.resize(1500, 900)
        window.show()
        window.navigation.setCurrentRow(Workspace.REVIEW)
        page = window.review_page
        qtbot.waitUntil(lambda: page.review_table.model().rowCount() > 0, timeout=30000)
        page.review_table.selectRow(0)
        qtbot.waitUntil(page.approve_button.isEnabled, timeout=30000)
        keep = window.findChild(QLabel, "proposalColumnHeadingKeep")
        now = window.findChild(QLabel, "proposalColumnHeadingNow")
        assert keep.width() >= keep.sizeHint().width()
        assert now.x() - keep.geometry().right() - 1 >= 8
        assert page.approve_menu_button.arrowType() == Qt.ArrowType.DownArrow
        assert page.approve_menu_button.accessibleName() != "More ways to approve"
