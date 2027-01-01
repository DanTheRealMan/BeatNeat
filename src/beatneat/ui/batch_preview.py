"""Compare the same proposed batch across tools, using only saved timings."""

from __future__ import annotations

from queue import Empty, SimpleQueue
from threading import Thread

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.parallel_work import file_read_processes
from beatneat.automation.mood_batch import mood_processes
from beatneat.config import UserSettings
from beatneat.db.batch_history import BatchTiming, last_batches
from beatneat.db.engine import SessionFactory
from beatneat.messages import display_number
from beatneat.ui import messages_pages as names
from beatneat.ui import messages_settings as words
from beatneat.ui import review_messages as tools
from beatneat.ui.measuring_page import MeasuringPage


def _clock(seconds: float) -> str:
    minutes, seconds_left = divmod(max(1, round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds_left:02}"


def preview_batches(
    parent: QWidget,
    sessions: SessionFactory,
    settings: UserSettings,
    selected: int,
    local_decode: BatchTiming | None,
) -> None:
    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle(words.BATCH_TITLE())
    dialog.setAccessibleName(dialog.windowTitle())
    layout = QVBoxLayout(dialog)
    note = QLabel(words.BATCH_NOTE())
    note.setWordWrap(True)
    layout.addWidget(note)
    form = QFormLayout()
    layout.addLayout(form)
    count = QSpinBox()
    count.setObjectName("batchTracks")
    count.setAccessibleName(words.BATCH_TRACKS())
    count.setRange(1, 2_147_483_647)
    count.setValue(selected or 1_400)
    count.setMinimumHeight(28)
    form.addRow(words.BATCH_TRACKS(), count)
    first = QCheckBox(words.PLACES_PREVIEW())
    first.setAccessibleName(first.text())
    first.setMinimumHeight(28)
    first.setChecked(settings.tools_write_pilot_first)
    form.addRow(first)
    rows = {
        "tempo": tools.TOOLS_CATALOG_TEMPO_KEY_NAME(),
        "conversion": names.WORKLOAD_CONVERSION(),
        "leveling": tools.TOOLS_CATALOG_AUDIO_LEVELING_NAME(),
        "mood": tools.TOOLS_CATALOG_MOOD_NAME(),
        "fingerprints": tools.HOME_FINGERPRINTS(),
        "decode": names.WORKLOAD_DECODE(),
    }
    from beatneat.ui.table_fit import explain_cut_titles

    table = QTableWidget(len(rows), 5)
    explain_cut_titles(table.horizontalHeader())
    table.setObjectName("batchComparison")
    table.setAccessibleName(dialog.windowTitle())
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setVerticalHeaderLabels(list(rows.values()))
    table.setHorizontalHeaderLabels(
        [
            words.BATCH_AT_ONCE(),
            words.BATCH_FIRST(),
            words.BATCH_LEFT(),
            words.BATCH_LAST(),
            words.BATCH_ESTIMATE(),
        ]
    )
    table.verticalHeader().setMinimumSectionSize(28)
    layout.addWidget(table)
    scope = QLabel(words.BATCH_SCOPE())
    scope.setWordWrap(True)
    layout.addWidget(scope)
    status = QLabel(words.BATCH_WAIT())
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    limits: dict[str, int] = {}
    times: dict[str, BatchTiming] = {}

    def update() -> None:
        size = count.value()
        first.setEnabled(size > MeasuringPage.pilot_from)
        sample = MeasuringPage.pilot_size if first.isEnabled() and first.isChecked() else size
        for index, key in enumerate(rows):
            previous = times.get(key)
            last = estimate = words.BATCH_UNKNOWN()
            if previous:
                last = f"{display_number(previous.tracks)} · {_clock(previous.seconds)}"
                estimate = _clock(previous.seconds * size / previous.tracks)
            values = (
                display_number(min(limits[key], sample)) if key in limits else "…",
                display_number(sample),
                display_number(size - sample),
                last if limits else "…",
                estimate if limits else "…",
            )
            for column, value in enumerate(values):
                table.setItem(index, column, QTableWidgetItem(value))
        table.resizeColumnsToContents()

    replies: SimpleQueue[tuple[dict[str, int], dict[str, BatchTiming]] | None] = SimpleQueue()
    timer = QTimer(dialog)

    def read() -> None:
        try:
            shared = settings.nas_read_lanes
            maxima = {
                "tempo": file_read_processes(settings),
                "conversion": min(settings.conversion_workers, shared),
                "leveling": 1,
                "mood": mood_processes(settings),
                "fingerprints": min(settings.fingerprint_run_workers, shared),
                "decode": min(settings.decode_verify_workers, shared),
            }
            replies.put((maxima, last_batches(sessions, local_decode)))
        except Exception:
            replies.put(None)

    def receive() -> None:
        try:
            result = replies.get_nowait()
        except Empty:
            return
        timer.stop()
        if result is None:
            status.setText(words.BATCH_ERROR())
            return
        limits.update(result[0])
        times.update(result[1])
        status.setText(words.BATCH_PACE())
        update()

    first.toggled.connect(update)
    count.valueChanged.connect(update)
    timer.timeout.connect(receive)
    dialog.finished.connect(timer.stop)
    update()
    dialog.resize(880, 435)
    dialog.open()
    timer.start(40)
    Thread(target=read, daemon=True, name="batch-timings").start()
