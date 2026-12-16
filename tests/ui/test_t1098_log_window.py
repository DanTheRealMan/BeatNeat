"""The local Logs page reads only while visible, with no real clipboard or folder access."""

from threading import Event, current_thread

import pytest
from PySide6.QtCore import Qt
from tests.unit.application.test_t1098_tray_logs import record

from beatneat.platform_paths import AppPaths
from beatneat.ui.tray_health import HealthWindow


@pytest.fixture
def local_window(qtbot, tmp_path, monkeypatch):
    paths = AppPaths.from_base(tmp_path)
    paths.log_dir.mkdir(parents=True)
    main = current_thread()
    calls = []

    def paths_for_test():
        assert current_thread() != main
        calls.append(1)
        return paths

    monkeypatch.setattr(AppPaths, "from_platform", staticmethod(paths_for_test))
    window = HealthWindow(lambda: None, lambda _: None)
    qtbot.addWidget(window)
    window.show()
    return window, paths.log_dir, calls


def test_logs_use_safe_filters_and_copy_only_visible_summaries(local_window, qtbot, monkeypatch):
    from beatneat.ui import tray_logs

    window, folder, calls = local_window
    copied, opened = [], []
    monkeypatch.setattr(tray_logs, "_copy", copied.append)
    monkeypatch.setattr(tray_logs, "_open", lambda path: opened.append(path) or True)
    (folder / "beatneat.jsonl").write_bytes(record("settings_saved", 12, message="private"))
    (folder / "mp3-cleaner.jsonl").write_bytes(record("desktop_startup_failed", 14))
    assert not calls and window.tabs.currentIndex() == 0
    qtbot.keyClick(window.tabs, Qt.Key.Key_Right)
    page = window.logs
    qtbot.waitUntil(lambda: page.copy.isEnabled())
    assert len(calls) == 1
    assert not window.check.isVisible() and "private" not in page.lines.toPlainText()
    assert page.day.count() == 3
    page.kind.setCurrentText("Error")
    assert "failed" in page.lines.toPlainText() and "Settings" not in page.lines.toPlainText()
    page.copy.click()
    assert copied == [page.lines.toPlainText()]
    page.kind.setCurrentIndex(0)
    page.day.setCurrentIndex(2)
    assert "Settings saved" in page.lines.toPlainText()
    page.search.setText("never matches")
    assert not page.copy.isEnabled() and not page.lines.toPlainText()
    assert len(calls) == 1
    page.folder.click()
    qtbot.waitUntil(lambda: opened == [folder])
    window.tabs.setCurrentIndex(0)
    assert not page.lines.toPlainText()
    assert window.check.isVisible()


def test_old_completion_cannot_populate_a_reopened_tab(local_window, monkeypatch, qtbot):
    from beatneat.ui import tray_logs

    window, folder, calls = local_window
    entered, release = Event(), Event()
    read = tray_logs.read_logs

    def slow(*args):
        result = read(*args)
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(tray_logs, "read_logs", slow)
    path = folder / "beatneat.jsonl"
    path.write_bytes(record())
    try:
        window.tabs.setCurrentIndex(1)
        qtbot.waitUntil(entered.is_set)
        window.close()
        path.write_bytes(record("settings_saved"))
        window.show()
        assert window.tabs.currentIndex() == 0
        window.tabs.setCurrentIndex(1)
    finally:
        release.set()
    qtbot.waitUntil(lambda: window.logs.copy.isEnabled())
    assert "Settings saved" in window.logs.lines.toPlainText()
    assert "Desktop started" not in window.logs.lines.toPlainText()
    assert len(calls) == 2


def test_missing_logs_can_be_retried_and_follow_stops_on_hide(local_window, qtbot):
    window, folder, calls = local_window
    folder.rmdir()
    window.tabs.setCurrentIndex(1)
    page = window.logs
    qtbot.waitUntil(lambda: "unavailable" in page.note.text())
    assert not page.copy.isEnabled() and str(folder) not in page.note.text()
    folder.mkdir()
    (folder / "beatneat.jsonl").write_bytes(record() + record("plex_automatic_sync"))
    page.refresh.click()
    qtbot.waitUntil(lambda: page.copy.isEnabled())
    assert len(calls) == 2 and not page._next.isActive()
    page.topic.setCurrentText("Plex")
    assert "Plex" in page.lines.toPlainText() and "Desktop" not in page.lines.toPlainText()
    assert page.follow.text().endswith("Off")
    page.follow.setChecked(True)
    assert page.follow.text().endswith("On")
    assert page._next.isActive()
    window.tabs.setCurrentIndex(0)
    assert not page._next.isActive() and not page.follow.isChecked()


def test_report_preview_is_the_only_text_saved(local_window, qtbot, monkeypatch):
    from tests.unit.application.test_t1098_tray_report import POISON, tainted_records

    from beatneat.ui import tray_report

    window, folder, calls = local_window
    path = folder / "beatneat.jsonl"
    path.write_bytes(tainted_records())
    target = folder / "report.txt"
    monkeypatch.setattr(tray_report, "_choose", lambda _: target)
    window.tabs.setCurrentIndex(1)
    page = window.logs
    qtbot.waitUntil(lambda: page.copy.isEnabled())
    page.kind.setCurrentText("Error")
    assert "Settings saved" not in page.lines.toPlainText()
    page.report.click()
    dialog = page.findChild(tray_report.ReportDialog)
    assert dialog.isVisible() and dialog.preview.isReadOnly() and not target.exists()
    text = dialog.preview.toPlainText()
    assert "Settings saved" in text and all(term not in text for term in POISON)
    path.write_bytes(record("desktop_closed"))
    dialog.save.click()
    qtbot.waitUntil(lambda: "saved" in page.note.text())
    assert target.read_bytes() == text.encode("utf-8") and len(calls) == 1


def test_large_type_can_open_and_cancel_report(qtbot, tmp_path, monkeypatch):
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    from beatneat.ui import tray_report

    paths = AppPaths.from_base(tmp_path)
    paths.log_dir.mkdir(parents=True)
    monkeypatch.setattr(AppPaths, "from_platform", staticmethod(lambda: paths))
    normal = QApplication.font()
    font = QFont(normal)
    font.setPointSize(18)
    QApplication.setFont(font)
    try:
        window = HealthWindow(lambda: None, lambda _: None)
        qtbot.addWidget(window)
        window.resize(550, 480)
        window.show()
        window.tabs.setCurrentIndex(1)
        page = window.logs
        qtbot.waitUntil(lambda: page.refresh.isEnabled())
        assert window.width() == 550 and window.height() == 480
        assert page.lines.height() >= 2 * page.lines.fontMetrics().height()
        for button in (page.follow, page.report, page.copy, page.folder, page.refresh):
            point = button.mapTo(window, button.rect().topLeft())
            assert window.rect().contains(button.rect().translated(point))
            assert button.width() >= button.fontMetrics().horizontalAdvance(button.text())
            assert button.height() >= 24 and button.accessibleName() == button.text()
        page.report.click()
        dialog = page.findChild(tray_report.ReportDialog)
        dialog.resize(550, 480)
        qtbot.waitUntil(lambda: dialog.isVisible())
        assert dialog.width() == 550 and dialog.height() == 480
        assert dialog.preview.height() >= 2 * dialog.preview.fontMetrics().height()
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        assert not dialog.isVisible() and not list(paths.log_dir.iterdir())
        (paths.log_dir / "beatneat.jsonl").write_bytes(
            record("settings_saved")
            + record(
                "workflow_activity",
                14,
                operation_kind="library.loudness_tags.audit",
                event_type="FAILED",
                error_type="PermissionError",
                winerror=5,
            )
        )
        page.refresh.click()
        qtbot.waitUntil(lambda: page.copy.isEnabled())
        table = page.lines
        qtbot.waitUntil(lambda: not table._fit.isActive())
        assert table.item(1, 1).text() == "Info"
        assert table.item(1, 1).data(Qt.ItemDataRole.AccessibleTextRole) == "Information"
        assert table.item(0, 0).textAlignment() & Qt.AlignmentFlag.AlignTop
        assert not table.horizontalScrollBar().isVisible()
        assert table.rowHeight(0) <= table.viewport().height()
        window.close()
    finally:
        QApplication.setFont(normal)


def test_aligned_log_rows_have_an_error_mark_and_accessible_text(local_window, qtbot):
    window, folder, _calls = local_window
    (folder / "beatneat.jsonl").write_bytes(
        record("settings_saved", 12)
        + record(
            "workflow_activity",
            13,
            operation_kind="library.loudness_tags.audit",
            event_type="FAILED",
        )
    )
    window.tabs.setCurrentIndex(1)
    page = window.logs
    qtbot.waitUntil(lambda: page.copy.isEnabled())
    table = page.lines
    assert [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())] == [
        "Local time",
        "Kind",
        "Summary",
    ]
    assert table.rowCount() == 2
    assert table.item(0, 1).text() == "! Error"
    assert table.item(0, 1).foreground() != table.item(1, 1).foreground()
    assert "Checking ReplayGain tags failed" in table.item(0, 2).text()
    assert "Settings saved" in table.item(1, 2).text()
    page.kind.setCurrentText("Information")
    assert table.rowCount() == 1 and "Error" not in table.toPlainText()
