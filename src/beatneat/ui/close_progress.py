"""Keep the window painting while the close policy waits for safe pause points."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout, QWidget

from beatneat import APP_NAME
from beatneat.application.job_progress import ScopeProgress
from beatneat.ui.messages_pages import CLOSE_WAIT


def wait_for_pause[T](window: QWidget, pause: Callable[[], T]) -> T:
    """Run only the service calls on the worker. Keep the close decision single-use."""
    progress = ScopeProgress()
    progress.start(None)
    with ThreadPoolExecutor(max_workers=1) as worker:
        result = worker.submit(pause)
        # A fast close needs no dialog. Don't dispatch user actions after accepting close.
        if wait([result], timeout=0.035).done:
            return result.result()
        dialog = QDialog(window)
        dialog.setWindowTitle(APP_NAME)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        column = QVBoxLayout(dialog)
        label = QLabel()
        label.setObjectName("closeWaitReason")
        label.setWordWrap(True)
        column.addWidget(label)
        bar = QProgressBar()
        bar.setRange(0, 0)
        column.addWidget(bar)
        loop = QEventLoop()
        timer = QTimer(dialog)

        def refresh() -> None:
            label.setText(CLOSE_WAIT(n=progress.snapshot().elapsed))
            bar.setAccessibleName(label.text())
            if result.done():
                loop.quit()

        timer.timeout.connect(refresh)
        refresh()
        timer.start(100)
        dialog.show()
        try:
            if not result.done():
                loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        finally:
            timer.stop()
            dialog.hide()
            dialog.deleteLater()
        return result.result()
