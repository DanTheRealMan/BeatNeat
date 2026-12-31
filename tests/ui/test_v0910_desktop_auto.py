"""Exercise the single question and run Undo with actual temporary files and Qt events."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0950_full_auto_folders import _album
from tests.unit.automation.test_v0950_full_auto_names import _prepare

from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_confirmation import StructuredWriteDialog


def test_desktop_one_question_and_undo(tmp_path, monkeypatch, qtbot):
    with named_library(tmp_path) as library, monkeypatch.context() as window_patches:
        songs = _album(library, "right right new")
        before = {song: song.read_bytes() for song in songs}
        _prepare(library, monkeypatch)
        service = library.service
        window = MainWindow(service.session_factory, user_settings=service._settings())
        qtbot.addWidget(window)
        monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
        window_patches.setattr(service, "close", lambda: None)
        window.resize(1400, 940)
        window.show()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        page = window.library_page
        table = page.inventory_table
        table.setFocus()
        qtbot.keyClick(table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        qtbot.waitUntil(page.full_auto_process_button.isEnabled)
        questions = []

        def respond():
            question = QApplication.activeModalWidget()
            # The keys reach the dialog only once its window is the active one.
            if isinstance(question, StructuredWriteDialog) and question.isActiveWindow():
                questions.append(question.windowTitle())
                qtbot.keyClick(question, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)

        timer = QTimer(window)
        timer.timeout.connect(respond)
        timer.start(200)
        page.full_auto_process_button.click()
        panel = page.full_auto_decision_panel
        qtbot.waitUntil(lambda: window.full_auto_controller.job.thread is None, timeout=45000)
        assert len(questions) == 1
        assert panel.run_undo_button.isVisible(), panel.summary_label.text()
        assert all(not song.exists() for song in songs)
        from beatneat.ui.main_window import _load_restart_safe_undo

        saved = _load_restart_safe_undo(service.session_factory)
        assert saved.auto_run == window.full_auto_controller.last_run
        assert len(saved.auto_paths) == len(songs)
        assert window.review_page.undo_file_changes_button.isEnabled()
        qtbot.mouseClick(panel.run_undo_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(questions) > 1, timeout=10000)
        qtbot.waitUntil(lambda: not window.activity_controller._undo_runner.busy, timeout=45000)
        assert len(questions) == 2
        assert {song: song.read_bytes() for song in songs} == before
        timer.stop()
        window.close()
