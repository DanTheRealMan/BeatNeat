from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QLineEdit,
    QListWidget,
    QPushButton,
    QTableView,
)

from beatneat.application.saved_views import SavedViews
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.domain.saved_views import TrackViewLayout
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.saved_views_dialog import SavedViewsDialog


def test_reorder_save_and_preview_a_named_view(qtbot: Any, tmp_path: Path) -> None:
    sandbox = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-saved-views-dialog")
    service = AutomationService.open(sandbox.app_paths)
    reopened = []
    dialog = SavedViewsDialog(
        None,
        TrackViewLayout(columns=("title", "audio_integrity")),
        invoke=service.invoke,
        apply=reopened.append,
        writable=True,
    )
    qtbot.addWidget(dialog)
    try:
        dialog.show()
        table = dialog.findChild(QTableView, "savedViewRows")
        qtbot.waitUntil(lambda: table.model().rowCount() == 1, timeout=10_000)

        columns = dialog.findChild(QListWidget, "savedViewColumns")
        bounds = columns.visualItemRect(columns.item(0))
        assert bounds.width() >= 24 and bounds.height() >= 24
        columns.setCurrentRow(1)
        dialog.findChild(QPushButton, "savedViewColumnUp").click()
        assert columns.item(0).text() == "Audio integrity"
        custom = dialog.findChild(QLineEdit, "savedViewCustomColumn")
        add_custom = dialog.findChild(QPushButton, "savedViewCustomAdd")
        custom.setText("ShelfCode")
        qtbot.waitUntil(add_custom.isEnabled)
        add_custom.click()
        assert columns.item(2).text() == "ShelfCode"
        assert add_custom.minimumHeight() >= 24

        dialog.findChild(QLineEdit, "savedViewName").setText("Audio findings")
        save = dialog.findChild(QPushButton, "saveNamedViewButton")
        qtbot.waitUntil(save.isEnabled)
        save.click()
        saved = dialog.findChild(QComboBox, "savedViewPicker")
        qtbot.waitUntil(lambda: saved.currentText() == "Audio findings", timeout=10_000)
        reopen = dialog.findChild(QPushButton, "applySavedViewButton")
        qtbot.waitUntil(reopen.isEnabled)
        reopen.click()
        assert reopened[0].columns == ("audio_integrity", "title", "custom:ShelfCode")
    finally:
        dialog.close()
        service.close()


def test_tracks_albums_and_review_reopen_their_saved_filters(qtbot: Any, tmp_path: Path) -> None:
    sandbox = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-saved-view-entry")
    service = AutomationService.open(sandbox.app_paths)
    window = MainWindow(service.session_factory, cache_dir=sandbox.app_paths.cache_dir)
    qtbot.addWidget(window)
    try:
        service.invoke(
            "library.saved_views.save",
            {
                "view": {
                    "name": "Matching songs",
                    "layout": {"source": "tracks", "text": "synthetic"},
                }
            },
        )
        service.invoke(
            "library.saved_views.save",
            {
                "view": {
                    "name": "Matching albums",
                    "layout": {"source": "albums", "text": "synthetic", "sort": "year"},
                }
            },
        )
        service.invoke(
            "library.saved_views.save",
            {
                "view": {
                    "name": "Evidence review",
                    "layout": {
                        "source": "review",
                        "text": "evidence",
                        "state": "decide",
                        "facets": ["issue:low", "change:album"],
                    },
                }
            },
        )
        window.show()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_page.inventory_search_box.setText("something else")
        window.library_workspace.saved_views_button.click()
        dialog = window.findChild(SavedViewsDialog)
        picker = dialog.findChild(QComboBox, "savedViewPicker")
        qtbot.waitUntil(lambda: picker.isEnabled() and picker.count() == 2, timeout=10_000)
        picker.setCurrentText("Matching songs")
        reopen = dialog.findChild(QPushButton, "applySavedViewButton")
        qtbot.waitUntil(reopen.isEnabled, timeout=10_000)
        reopen.click()
        assert window.inventory_model.inventory_filter.text == "synthetic"
        qtbot.waitUntil(lambda: window.findChild(SavedViewsDialog) is None)

        window.library_workspace.albums_view_button.click()
        window.albums_controller.view.search_box.setText("different album")
        window.library_workspace.saved_views_button.click()
        albums = window.findChild(SavedViewsDialog)
        picker = albums.findChild(QComboBox, "savedViewPicker")
        qtbot.waitUntil(lambda: picker.isEnabled() and picker.count() == 2, timeout=10_000)
        picker.setCurrentText("Matching albums")
        reopen = albums.findChild(QPushButton, "applySavedViewButton")
        qtbot.waitUntil(reopen.isEnabled, timeout=10_000)
        reopen.click()
        assert window.albums_controller.text == "synthetic"
        assert window.albums_controller.state.sort == "year"
        qtbot.waitUntil(lambda: window.findChild(SavedViewsDialog) is None)

        window.navigation.setCurrentRow(Workspace.REVIEW)
        window.review_page.review_search_box.setText("something else")
        queue = window.review_queue_controller
        queue.set_review_state_filter("approved")
        queue.set_review_facets({"issue:copy"})
        rail_button = window.findChild(QPushButton, "reviewSaveFiltersButton")
        assert rail_button.isEnabled()
        rail_button.click()
        review = window.findChild(SavedViewsDialog)
        picker = review.findChild(QComboBox, "savedViewPicker")
        qtbot.waitUntil(lambda: picker.isEnabled() and picker.count() == 2, timeout=10_000)
        review.findChild(QLineEdit, "savedViewName").setText("Copy review")
        review.findChild(QPushButton, "saveNamedViewButton").click()
        qtbot.waitUntil(lambda: picker.isEnabled() and picker.currentText() == "Copy review")
        items = service.invoke("library.saved_views.list", {"source": "review"})["items"]
        captured = next(item["layout"] for item in items if item["name"] == "Copy review")
        assert captured == {
            "source": "review",
            "text": "something else",
            "state": "approved",
            "facets": ["issue:copy"],
        }
        picker.setCurrentText("Evidence review")
        review.findChild(QPushButton, "applySavedViewButton").click()
        assert window.review_page.review_search_box.text() == "evidence"
        assert queue.review_facets == {"issue:low", "change:album"}
        assert window.review_page.review_state_segment.current() == "decide"
        assert service.invoke("library.saved_views.list", {"source": "review"})["count"] == 2
    finally:
        window.close()
        service.close()


def test_replaying_tracks_publishes_the_filter_and_sort_together(
    qtbot: Any, tmp_path: Path
) -> None:
    sandbox = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-saved-view-replay")
    service = AutomationService.open(sandbox.app_paths)
    window = MainWindow(service.session_factory, cache_dir=sandbox.app_paths.cache_dir)
    qtbot.addWidget(window)
    try:
        window.show()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        model = window.inventory_model
        published: list[tuple[str, tuple[int, bool]]] = []
        model.modelReset.connect(
            lambda: published.append((model.inventory_filter.text, model.sql_sort))
        )
        window.library_page._apply_saved_view(
            TrackViewLayout(text="synthetic", sort_column=1, descending=True)
        )
        assert published == [("synthetic", (1, True))]
    finally:
        window.close()
        service.close()


def test_export_job_can_pause_continue_and_outlive_the_saved_view_dialog(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    sandbox = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-saved-view-job")
    service = AutomationService.open(sandbox.app_paths)
    window = MainWindow(service.session_factory, cache_dir=sandbox.app_paths.cache_dir)
    qtbot.addWidget(window)
    arrived, release = threading.Event(), threading.Event()
    read_rows = SavedViews._track_rows
    destination = tmp_path / "window.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(destination), "CSV"))

    def gate(self, rows, layout):
        if threading.current_thread().name.startswith("mp3-cleaner-run-"):
            arrived.set()
            if not release.wait(timeout=10):
                raise TimeoutError("The test did not release the export.")
        return read_rows(self, rows, layout)

    monkeypatch.setattr(SavedViews, "_track_rows", gate)
    try:
        window.show()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        launch = window.library_workspace.saved_views_button
        launch.click()
        dialog = window.findChild(SavedViewsDialog)
        export = dialog.findChild(QPushButton, "exportSavedViewButton")
        qtbot.waitUntil(export.isEnabled, timeout=10_000)
        export.click()
        # 0.8.61: Pause, Continue and Cancel; no Stop.
        assert dialog.findChild(QPushButton, "savedViewExportStopButton") is None
        assert dialog.findChild(QPushButton, "savedViewExportCancelButton") is not None
        pause = dialog.findChild(QPushButton, "savedViewExportPauseButton")
        assert pause is not None
        qtbot.waitUntil(lambda: arrived.is_set() and pause.isEnabled(), timeout=10_000)
        assert dialog.close()
        qtbot.waitUntil(lambda: window.findChild(SavedViewsDialog) is None)
        launch.click()
        reopened = window.findChild(SavedViewsDialog)
        pause = reopened.findChild(QPushButton, "savedViewExportPauseButton")
        qtbot.waitUntil(pause.isEnabled)
        pause.click()
        run_job = next(job for job in window.tool_jobs() if job.key == "saved_view_csv")
        qtbot.waitUntil(lambda: run_job.state in {"paused", "pausing"})
        release.set()
        go = reopened.findChild(QPushButton, "savedViewExportContinueButton")
        qtbot.waitUntil(go.isEnabled, timeout=10_000)
        assert not destination.exists()
        go.click()
        qtbot.waitUntil(destination.is_file, timeout=10_000)
        assert destination.read_text(encoding="utf-8-sig").startswith("Title,")
    finally:
        release.set()
        window.close()
        service.close()


def test_close_discards_an_in_flight_preview_without_destroying_the_worker(qtbot: Any) -> None:
    started = threading.Event()
    release = threading.Event()

    def invoke(operation, _arguments):
        if operation.endswith(".list"):
            return {
                "items": [],
                "columns": [{"key": "filename", "label": "Filename", "group": "Tracks"}],
            }
        started.set()
        assert release.wait(10)
        return {
            "columns": [{"key": "filename", "label": "Filename"}],
            "rows": [["stale.mp3"]],
            "offset": 0,
            "total": 1,
            "message": "",
        }

    dialog = SavedViewsDialog(
        None,
        TrackViewLayout(columns=("filename",)),
        invoke=invoke,
        apply=lambda _layout: None,
        writable=False,
    )
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.open()
    destroyed = threading.Event()
    results = []
    dialog.destroyed.connect(lambda: destroyed.set())
    dialog._runner.succeeded.connect(lambda phase, _data: results.append(phase))
    try:
        qtbot.waitUntil(started.is_set)
        close = dialog.findChild(QPushButton, "closeSavedViewsButton")
        assert close.isEnabled()
        close.click()
        assert not dialog.isVisible()
        assert not destroyed.is_set()
    finally:
        release.set()
        if dialog.isVisible():
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
            qtbot.waitUntil(lambda: not dialog._runner.busy)
            dialog.close()
    qtbot.waitUntil(destroyed.is_set)
    assert "read" not in results


def test_the_preview_marks_a_measured_bpm_and_key(qtbot: Any) -> None:
    """0.8.64: a value measured from the audio reads "(measured)" with a tooltip saying why."""

    from PySide6.QtCore import QObject

    from beatneat.ui.saved_views_dialog import _ViewRows

    owner = QObject()
    rows = _ViewRows(owner)
    rows.set_page(
        {
            "columns": [
                {"key": "title", "label": "Title"},
                {"key": "bpm", "label": "BPM"},
                {"key": "initial_key", "label": "Musical key"},
            ],
            "rows": [["Tagged", 120.5, "am"], ["Measured", 98.5, "f#m"]],
            "measured": [[], ["bpm", "initial_key"]],
        }
    )
    display, tip = Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole
    assert rows.data(rows.index(0, 1), display) == "120.5"
    assert rows.data(rows.index(1, 1), display) == "98.5 (measured)"
    assert rows.data(rows.index(1, 2), display) == "f#m (measured)"
    assert rows.data(rows.index(1, 1), tip) == "Measured from the audio: the file has no BPM tag."
    assert rows.data(rows.index(1, 2), tip) == "Measured from the audio: the file has no key tag."
    rows.set_page(
        {"columns": [{"key": "bpm", "label": "BPM"}], "rows": [[98.5]], "retained": [["bpm"]]}
    )
    assert rows.data(rows.index(0, 0), display) == "98.5 (unconfirmed)"
    assert "couldn't confirm" in rows.data(rows.index(0, 0), tip)
    # A page without the list (an older server) shows the values as they are.
    rows.set_page({"columns": [{"key": "bpm", "label": "BPM"}], "rows": [[98.5]]})
    assert rows.data(rows.index(0, 0), display) == "98.5"


def test_saved_view_preview_remembers_size_without_changing_the_saved_view(
    qtbot: Any, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QLabel, QToolButton

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.page_controls import PageControls

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    limits: list[tuple[int, int]] = []
    layout = TrackViewLayout(columns=("title", "artist"))

    def invoke(operation: str, args: dict[str, Any]) -> dict[str, Any]:
        if operation.endswith(".list"):
            return {
                "items": [],
                "columns": [
                    {"key": "title", "label": "Title", "group": "Tags"},
                    {"key": "artist", "label": "Artist", "group": "Tags"},
                ],
            }
        limit, offset = args["limit"], args["offset"]
        limits.append((limit, offset))
        assert args["layout"]["columns"] == ["title", "artist"]
        return {
            "columns": [{"key": "title", "label": "Title"}, {"key": "artist", "label": "Artist"}],
            "rows": [("First song", "North Band")],
            "offset": offset,
            "total": 151,
            "message": "",
        }

    def build() -> SavedViewsDialog:
        dialog = SavedViewsDialog(
            None,
            layout,
            invoke=invoke,
            apply=lambda _layout: None,
            writable=True,
            session_factory=factory,
        )
        qtbot.addWidget(dialog)
        dialog.show()
        return dialog

    dialog = build()
    pager = dialog.findChild(PageControls)
    picker = pager.findChild(QComboBox)
    status = pager.findChild(QLabel, "pageControlsStatus")
    qtbot.waitUntil(lambda: pager.isEnabled() and status.text() == "Page 1 of 2")
    picker.setCurrentIndex(picker.findData(25))
    qtbot.waitUntil(lambda: pager.isEnabled() and limits[-1] == (25, 0))
    pager.findChild(QToolButton, "pageControlsLast").click()
    qtbot.waitUntil(lambda: pager.isEnabled() and limits[-1] == (25, 150))
    table = dialog.findChild(QTableView, "savedViewRows")
    table.horizontalHeader().moveSection(1, 0)
    table.setColumnWidth(0, 254)
    dialog.close()

    reopened = build()
    pager = reopened.findChild(PageControls)
    qtbot.waitUntil(lambda: pager.isEnabled() and limits[-1] == (25, 0))
    table = reopened.findChild(QTableView, "savedViewRows")
    assert table.horizontalHeader().logicalIndex(0) == 1
    assert table.columnWidth(0) == 254


def test_narrow_saved_view_keeps_page_number_and_size_visible(qtbot, qapp):
    from unittest.mock import patch

    from PySide6.QtWidgets import QLabel

    from beatneat.ui.service_task import TaskRunner

    with patch.object(TaskRunner, "start", return_value=False):
        dialog = SavedViewsDialog(
            None,
            TrackViewLayout(columns=("title", "audio_integrity")),
            invoke=lambda *_: {},
            apply=lambda _: None,
            writable=True,
        )
        qtbot.addWidget(dialog)
        dialog.resize(620, 590)
        dialog.show()
        dialog._pager.set_state(8, 100, 4600)
        qapp.processEvents()
        for label in dialog._pager.findChildren(QLabel):
            assert label.width() >= label.minimumSizeHint().width()
        assert dialog._pager._sizes.width() >= dialog._pager._sizes.minimumSizeHint().width()
