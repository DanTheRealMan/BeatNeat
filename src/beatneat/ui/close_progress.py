"""Keep the window painting while the close policy waits for safe pause points.

0.9.11: it also names the change that closing waits for.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout, QWidget

from beatneat import APP_NAME
from beatneat.application.job_progress import ScopeProgress
from beatneat.ui.messages_pages import CLOSE_CHANGES, CLOSE_WAIT


def wait_for_pause[T](
    window: QWidget, pause: Callable[[], T], waiting_for: Callable[[], str] = str
) -> T:
    """Run only the service calls on the worker. Keep the close decision single-use.

    ``waiting_for`` is asked on this thread: the change that runs, or an empty text."""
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
            elapsed = progress.snapshot().elapsed
            work = waiting_for()
            label.setText(CLOSE_CHANGES(work=work, n=elapsed) if work else CLOSE_WAIT(n=elapsed))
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
