"""Recovery capacity is a readout. Cleanup always starts with its own fresh preview."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QWidget

from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
from beatneat.messages import display_number
from beatneat.ui import messages_settings as words
from beatneat.ui.page_parts import show_part
from beatneat.ui.settings_layout import SettingsSubgroup
from beatneat.ui.settings_subgroups import PanelForm, SubgroupHeading
from beatneat.ui.storage_sizes import storage_size, two_sizes


class Meter:
    def __init__(self, layout: QGridLayout, index: int) -> None:
        self.name = QLabel()
        self.used = QLabel()
        self.used.setObjectName("maintenanceTaskName")
        self.left = QLabel()
        self.left.setProperty("capacityLeft", True)
        self.bar = QProgressBar()
        self.bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.bar.setObjectName("capacityBar")
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.bar.setRange(0, 100)
        for column, widget in enumerate((self.name, self.used, self.bar, self.left)):
            if isinstance(widget, QLabel):
                widget.setWordWrap(True)
                widget.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(widget, index * 2, column)
        layout.setRowMinimumHeight(index * 2, 31)
        if index:
            separator = QWidget()
            separator.setObjectName("capacityDivider")
            separator.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            separator.setFixedHeight(1)
            layout.addWidget(separator, index * 2 - 1, 0, 1, 4)

    def present(
        self, title: str, used: str, value: int, maximum: int | None, limit: str, left: str
    ) -> None:
        self.name.setText(title)
        self.used.setText(words.CAP_COMPARE(used=used, limit=limit) if limit else used)
        self.left.setText(left)
        show_part(self.bar, bool(maximum))
        if maximum:
            self.bar.setValue(min(100, value * 100 // maximum))
            self.bar.setAccessibleName(title)
            self.bar.setAccessibleDescription(f"{self.used.text()} · {left}")


class RecoverySpace(PanelForm):
    def __init__(self, free: QPushButton, link: QPushButton) -> None:
        super().__init__("recoverySpace")
        self.setAccessibleName(words.CAPACITY())
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        heading = SubgroupHeading(
            SettingsSubgroup(
                "capacity", "safety", "backups", words.CAPACITY(), " ", "gauge", 1, ()
            ),
            first=True,
        )
        self.heading = heading.title
        self.note = heading.line
        self.form.addRow(heading)
        self.meters = QWidget()
        self.meters.setProperty("settingsTransparent", True)
        grid = QGridLayout(self.meters)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(0)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 8)
        grid.setColumnStretch(3, 3)
        self.files = Meter(grid, 0)
        self.space = Meter(grid, 1)
        self.drive = Meter(grid, 2)
        self.form.addRow(self.meters)
        self.footer = QWidget()
        self.footer.setProperty("settingsTransparent", True)
        summary = QGridLayout(self.footer)
        summary.setContentsMargins(0, 0, 0, 0)
        summary.setVerticalSpacing(1)
        self.eligible = QLabel()
        self.history = QLabel()
        self.history.setProperty("capacityLeft", True)
        self.eligible.setWordWrap(True)
        self.history.setWordWrap(True)
        summary.addWidget(self.eligible, 0, 0)
        summary.addWidget(self.history, 1, 0)
        summary.addWidget(free, 0, 1, 2, 1)
        summary.setColumnStretch(0, 1)
        self.form.addRow(self.footer)
        self.status = QLabel()
        self.status.setObjectName("backupUsageStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.form.addRow(self.status)
        self.link = link
        self.form.addRow(link)
        self.form.setVerticalSpacing(5)
        self.counting()

    def counting(self, reason: str = "") -> None:
        self.heading.setText(reason or words.COUNTING_SPACE())
        self.note.clear()
        self.setAccessibleDescription(self.heading.text())
        self.setToolTip("")
        self.meters.hide()
        self.eligible.hide()
        self.history.hide()
        self.eligible.clear()
        self.status.hide()

    def present(self, a: RecoveryCapacityAssessment, mode: str, volume: str, history: int) -> None:
        count, used = a.current_file_count, a.current_bytes
        files = a.maximum_file_count if mode in {"file_count", "both"} else None
        size = a.maximum_bytes if mode in {"disk_space", "both"} else None
        slots = max(0, files - count) if files is not None else None
        space = max(0, size - used) if size is not None else None
        self.files.present(
            words.CAP_FILES(),
            display_number(count),
            count,
            files,
            display_number(files) if files is not None else "",
            words.CAP_LEFT(amount=display_number(slots)) if slots is not None else words.CAP_NONE(),
        )
        consumed, cap = two_sizes(used, size) if size is not None else (storage_size(used), "")
        self.space.present(
            words.CAP_SPACE(),
            consumed,
            used,
            size,
            cap,
            words.CAP_LEFT(amount=storage_size(space)) if space is not None else words.CAP_NONE(),
        )
        disk = a.disk_total_bytes
        free = a.disk_free_bytes
        if disk:
            self.drive.present(
                words.CAP_DRIVE(volume=volume),
                display_number(
                    100 - a.disk_free_percent, decimals=0 if a.disk_free_percent.is_integer() else 1
                )
                + "%",
                disk - free,
                disk,
                "",
                words.CAP_FREE(
                    free=display_number(
                        a.disk_free_percent, decimals=0 if a.disk_free_percent.is_integer() else 1
                    ),
                    limit=display_number(a.minimum_free_percent),
                ),
            )
        else:
            self.drive.present(
                words.CAP_DRIVE(volume=volume), "—", 0, None, "", words.COUNTS_MISSING()
            )
        # The reserve is advisory. Only compare hard limits and actual space left.
        title = words.CAPACITY()
        hint = ""
        if slots == 0:
            title = words.FILES_FULL()
        elif space == 0:
            title = words.SIZE_FULL()
        elif disk and not free:
            title = words.DRIVE_FIRST()
        elif disk and count and used:
            options = [(free * count // used, words.DRIVE_LIMIT())]
            if slots is not None:
                options.insert(0, (slots, words.FILES_FIRST()))
            if space is not None:
                options.append((space * count // used, words.SIZE_FIRST()))
            if size or files:
                room, hint = min(options, key=lambda item: item[0])
                title = words.CAP_ROOM(n=room)
        if a.low_disk_warning and disk:
            hint = words.DRIVE_WARNING()
        self.heading.setText(title)
        self.note.setText(hint)
        self.history.setText(words.CAP_HISTORY(size=storage_size(history)))
        self.status.hide()
        for part in (self.meters, self.history, self.eligible):
            show_part(part, True)

    def eligibility(self, days: int, eligible: int | None, total: int) -> None:
        if eligible is None or eligible > total:
            self.eligible.setText(words.CAP_UNKNOWN())
        else:
            self.eligible.setToolTip(words.CAP_BLOCKS())
            self.eligible.setText(
                " ".join(
                    (
                        words.CAP_DAYS(n=days),
                        words.CAP_ELIGIBLE(n=eligible),
                        words.CAP_KEPT(n=total - eligible),
                        words.CAP_BLOCKS() if eligible < total else "",
                    )
                )
            )
