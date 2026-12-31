"""Map a local spreadsheet and confirm its exact changes in the shared write dialog.

0.8.58: every import ends with a summary: the rows imported, unchanged, skipped and refused, and
each problem row with its spreadsheet row number, column and reason. The summary can be saved as
a CSV report or a text log; Activity records it too.
"""

from __future__ import annotations

from base64 import b64encode
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, cast

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.tag_import import (
    TagImportEncoding,
    TagImportTable,
    read_tag_import_csv,
    read_tag_import_file,
)
from beatneat.application.tag_import_summary import (
    OUTCOME_LABELS,
    counts_text,
    finish_summary,
    save_summary,
)
from beatneat.automation.tag_import import TAG_IMPORT_PREVIEW
from beatneat.domain.tag_editor import custom_tag_name
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tag_preview_choice import TagPreviewChoice
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

type _Document = dict[str, Any]
type TagImportInvoke = Callable[[str, _Document], _Document]
_APPLY: Final = "library.tags.apply"
_INLINE_REFUSALS: Final = 4
_ENCODINGS: Final[tuple[tuple[str, TagImportEncoding], ...]] = (
    ("UTF-8 (with or without byte-order mark)", "utf-8-sig"),
    ("Windows-1252", "cp1252"),
    ("UTF-16 (with byte-order mark)", "utf-16"),
)


class TagImportDialog(QDialog):
    """Read CSV headers off-thread, then submit the chosen columns to the shared preview."""

    changed = Signal(object)

    def __init__(
        self,
        source: Path,
        *,
        invoke: TagImportInvoke,
        field_labels: Mapping[str, str],
        max_rows: int,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        write_blocker: Callable[[Sequence[Path]], str | None] = lambda _paths: None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("tagImportDialog")
        self.setWindowTitle("Import tags from CSV")
        self.setAccessibleName("Import tags from a spreadsheet")
        self.resize(600, 510)
        self._source = source
        self._invoke = invoke
        self._field_labels = field_labels
        self._max_rows = max_rows
        self._confirm = confirm
        self._block_write = write_blocker
        self._data: bytes | None = None
        self._mapping: dict[str, str] = {}
        self._pending_paths: tuple[Path, ...] = ()
        self._choice = TagPreviewChoice()
        self._summary: _Document = {}
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._refresh)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        file_name = QLabel(source.name, self)
        file_name.setTextFormat(Qt.TextFormat.PlainText)
        file_name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        file_name.setToolTip(str(source))
        file_name.setWordWrap(True)
        form.addRow("Spreadsheet", file_name)

        self.encoding = self._combo("Text encoding")
        for label, value in _ENCODINGS:
            self.encoding.addItem(label, value)
        self.read_button = self._button("Read columns", self._read)
        encoding_row = QHBoxLayout()
        encoding_row.addWidget(self.encoding, 1)
        encoding_row.addWidget(self.read_button)
        form.addRow("Text encoding", encoding_row)

        self.identity_kind = self._combo("How to match tracks")
        self.identity_kind.addItem("Exact absolute path", "path")
        self.identity_kind.addItem("Track ID", "id")
        self.identity_column = self._combo("CSV column containing track identity")
        form.addRow("Match tracks by", self.identity_kind)
        form.addRow("Track identity column", self.identity_column)

        self.field_column = self._combo("CSV column to map")
        self.field_name = self._combo("Tag to change")
        self.field_name.addItem("Choose a tag", None)
        for field, label in sorted(field_labels.items(), key=lambda item: item[1].casefold()):
            self.field_name.addItem(label, field)
        self.map_button = self._button("Add mapping", self._add_mapping)
        map_row = QHBoxLayout()
        map_row.addWidget(self.field_column, 1)
        map_row.addWidget(self.field_name, 1)
        map_row.addWidget(self.map_button)
        form.addRow("Map a tag", map_row)

        self.mappings = QTableWidget(0, 2, self)
        self.mappings.setAccessibleName("CSV columns mapped to tags")
        self.mappings.setHorizontalHeaderLabels(["CSV column", "Tag to change"])
        self.mappings.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.mappings.verticalHeader().setVisible(False)
        self.mappings.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.mappings.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.mappings.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        factory = getattr(parent.window(), "_session_factory", None) if parent else None
        remember_table_layout(self.mappings, factory, "tag-import-mappings")
        layout.addWidget(self.mappings, 1)

        self.problems = QPlainTextEdit(self, readOnly=True)
        self.problems.setAccessibleName("CSV import refused rows")
        self.problems.setVisible(False)
        self.problems.setMaximumHeight(115)
        layout.addWidget(self.problems)
        self._build_summary(layout)
        remember_table_layout(self.summary_rows, factory, "tag-import-problems")
        self.status = QLabel("Choose the spreadsheet's encoding, then read its columns.", self)
        self.status.setAccessibleName("CSV import status")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        footer = QHBoxLayout()
        self.remove_button = self._button("Remove mapping", self._remove_mapping)
        self.close_button = self._button("Close", self.reject)
        self.preview_button = self._button("Preview changes", self._preview)
        self.preview_button.setProperty("kind", "primary")
        footer.addWidget(self.remove_button)
        footer.addStretch(1)
        footer.addWidget(self.close_button)
        footer.addWidget(self.preview_button)
        layout.addLayout(footer)
        self.encoding.currentIndexChanged.connect(self._changed_encoding)
        for control in (self.identity_column, self.field_column, self.field_name):
            control.currentIndexChanged.connect(self._refresh)
        self.mappings.itemSelectionChanged.connect(self._refresh)
        self._set_columns(())

    def _build_summary(self, layout: QVBoxLayout) -> None:
        """The import's summary: its counts, its problem rows and Save summary."""

        self.summary_box = QWidget(self)
        self.summary_box.setObjectName("tagImportSummary")
        self.summary_box.setVisible(False)
        box = QVBoxLayout(self.summary_box)
        box.setContentsMargins(0, 0, 0, 0)
        self.summary_counts = QLabel("", self.summary_box)
        self.summary_counts.setAccessibleName("CSV import summary")
        self.summary_counts.setTextFormat(Qt.TextFormat.PlainText)
        self.summary_counts.setWordWrap(True)
        box.addWidget(self.summary_counts)
        self.summary_rows = QTableWidget(0, 5, self.summary_box)
        self.summary_rows.setObjectName("tagImportSummaryRows")
        self.summary_rows.setAccessibleName("CSV rows that did not import, with their reasons")
        self.summary_rows.setHorizontalHeaderLabels(
            ["Row", "Column", "Problem", "Result", "Reason"]
        )
        header = self.summary_rows.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.summary_rows.verticalHeader().setVisible(False)
        self.summary_rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.summary_rows.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.summary_rows.setMaximumHeight(170)
        box.addWidget(self.summary_rows)
        row = QHBoxLayout()
        row.addStretch(1)
        self.save_summary_button = self._button("Save summary…", self._save_summary)
        self.save_summary_button.setObjectName("tagImportSaveSummaryButton")
        self.save_summary_button.setToolTip(
            "Save the counts and every problem row as a CSV report or a text log."
        )
        row.addWidget(self.save_summary_button)
        box.addLayout(row)
        layout.addWidget(self.summary_box)

    def _show_summary(self, summary: _Document | None, note: str = "") -> None:
        if not summary:
            return
        self._summary = {**summary, "source": summary.get("source") or self._source.name}
        rows = int(self._summary.get("rows") or 0)
        text = f"{rows:,} {'row' if rows == 1 else 'rows'}: {counts_text(self._summary)}."
        self.summary_counts.setText(f"{text} {note}".strip())
        problems = list(self._summary.get("problems") or [])
        self.summary_rows.setRowCount(len(problems))
        for index, item in enumerate(problems):
            outcome = str(item.get("outcome") or "")
            for column, value in enumerate(
                (
                    str(item.get("row")),
                    str(item.get("column") or "Whole row"),
                    str(item.get("problem_label") or item.get("problem") or ""),
                    OUTCOME_LABELS.get(outcome, outcome),
                    str(item.get("reason") or ""),
                )
            ):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                self.summary_rows.setItem(index, column, cell)
        self.summary_rows.setVisible(bool(problems))
        self.summary_box.setVisible(True)
        self.problems.hide()

    @Slot()
    def _save_summary(self) -> None:
        if not self._summary:
            return
        suggested = self._source.with_name(f"{self._source.stem} import summary.csv")
        selected, chosen = QFileDialog.getSaveFileName(
            self,
            "Save import summary",
            str(suggested),
            "CSV report (*.csv);;Text log (*.txt)",
        )
        if not selected:
            return
        target = Path(selected)
        if not target.suffix:
            target = target.with_suffix(".txt" if chosen.startswith("Text") else ".csv")
        try:
            saved = save_summary(target, self._summary)
        except (OSError, ValueError) as exc:
            self.status.setText(f"The summary could not be saved: {exc}")
            return
        self.status.setText(f"Saved the import summary to {saved.name}.")

    def _button(self, text: str, clicked: Callable[[], None]) -> QPushButton:
        control = QPushButton(text, self, autoDefault=False)
        control.setMinimumHeight(24)
        control.clicked.connect(clicked)
        return control

    def _combo(self, name: str) -> QComboBox:
        control = QComboBox(self)
        control.setAccessibleName(name)
        control.setMinimumHeight(24)
        control.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        control.setMinimumContentsLength(14)
        return control

    def _set_columns(self, headers: tuple[str, ...]) -> None:
        self._mapping.clear()
        self.mappings.setRowCount(0)
        for combo in (self.identity_column, self.field_column):
            combo.clear()
            combo.addItem("Choose a column", None)
            for header in headers:
                combo.addItem(header, header)
        self._refresh()

    @Slot()
    def _changed_encoding(self) -> None:
        self._data = None
        self._set_columns(())
        self.problems.hide()
        self.status.setText("Read the columns again with the selected encoding.")

    @Slot()
    def _read(self) -> None:
        self._data = None
        self._set_columns(())
        self.problems.hide()
        self.status.setText("Reading CSV columns.")
        source = self._source
        encoding = cast(TagImportEncoding, self.encoding.currentData())
        max_rows = self._max_rows

        def work(_progress: Progress) -> tuple[bytes, TagImportTable]:
            data = read_tag_import_file(source)
            return data, read_tag_import_csv(data, encoding=encoding, max_rows=max_rows)

        self._runner.start("read", work)

    @Slot()
    def _add_mapping(self) -> None:
        if not self.map_button.isEnabled():
            return
        column, field = self.field_column.currentData(), self.field_name.currentData()
        self._mapping[column] = field
        row = self.mappings.rowCount()
        self.mappings.insertRow(row)
        source = QTableWidgetItem(column)
        source.setData(Qt.ItemDataRole.UserRole, column)
        self.mappings.setItem(row, 0, source)
        self.mappings.setItem(row, 1, QTableWidgetItem(self._field_labels[field]))
        self.field_column.setCurrentIndex(0)
        self.field_name.setCurrentIndex(0)
        self._refresh()
        if self.preview_button.isEnabled():
            self.status.setText("Preview changes to review the current and proposed tags.")

    @Slot()
    def _remove_mapping(self) -> None:
        row = self.mappings.currentRow()
        if (item := self.mappings.item(row, 0)) is not None:
            self._mapping.pop(item.data(Qt.ItemDataRole.UserRole), None)
            self.mappings.removeRow(row)
            self._refresh()

    @Slot()
    def _preview(self) -> None:
        self._start_preview(TagPreviewChoice())

    def _start_preview(self, scope: TagPreviewChoice) -> None:
        data = self._data
        if data is None or not self.preview_button.isEnabled():
            return
        self._choice = scope
        self.problems.hide()
        self.status.setText("Checking current tags for the matched tracks.")
        arguments = {
            "encoding": self.encoding.currentData(),
            "identity_kind": self.identity_kind.currentData(),
            "identity_column": self.identity_column.currentData(),
            "field_columns": dict(self._mapping),
            **scope.arguments(),
        }
        invoke = self._invoke
        self._runner.start(
            "preview",
            lambda _progress: invoke(
                TAG_IMPORT_PREVIEW, {**arguments, "csv_base64": b64encode(data).decode("ascii")}
            ),
        )

    @Slot(str, object)
    def _finished(self, phase: str, result: object) -> None:
        if phase == "read":
            self._data, table = cast(tuple[bytes, TagImportTable], result)
            self._set_columns(table.headers)
            self.status.setText("Choose a track identity column and map the tags you want to edit.")
            return
        document = cast(_Document, result)
        if phase == "preview":
            self._review(document)
        elif document["status"] == "written":
            count = document["written"]
            tracks = "track" if count == 1 else "tracks"
            self.status.setText(f"Wrote tags for {count} {tracks}. Undo is in Activity.")
            self._show_summary(document.get("import_summary"), "The summary is in Activity.")
            self.changed.emit(self._pending_paths)
        else:
            self.status.setText("The tag import could not finish. See Activity for the outcome.")
            self._show_summary(document.get("import_summary"))

    def _review(self, preview: _Document) -> None:
        problems = tuple(
            f"Row {item['line']}. {item['reason']}" if "line" in item else str(item["reason"])
            for key in ("csv_refusals", "refusals")
            for item in preview.get(key, [])
        )
        self.problems.setPlainText("\n".join(problems))
        self.problems.setVisible(bool(problems))
        unchanged = len(preview.get("csv_unchanged_lines", [])) + len(preview.get("unchanged", []))
        summary = f" {unchanged} unchanged." if unchanged else ""
        if preview["status"] != "ready":
            self.status.setText("There are no changes ready to apply." + summary)
            self._show_summary(preview.get("import_summary"), "Nothing was imported.")
            return
        self._show_summary(preview.get("import_summary"), "Ready to review and confirm.")
        count = preview["write_count"]
        tracks = "track" if count == 1 else "tracks"
        refused = f" {len(problems)} refused." if problems else ""
        self.status.setText(f"{count} {tracks} ready to review." + refused + summary)
        paths = tuple(Path(item["path"]) for item in preview["items"])
        if reason := self._block_write(paths):
            self.status.setText(reason)
            return
        smaller = "To leave out waiting songs, open a smaller CSV and preview it again."
        if preview.get("navidrome_unread_moves"):
            self.status.setText(f"{count} {tracks} ready to review. {smaller}")
        try:
            scope = self._choice.review(self, preview, can_exclude=False)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if scope is None:
            self.status.setText(f"Cancelled. No tags were changed. {smaller}")
            return
        if scope is not self._choice:
            self._start_preview(scope)
            return
        more_refusals = len(problems) > _INLINE_REFUSALS
        specification = WriteConfirmationSpec(
            title=f"Write tags for {count} {tracks}",
            summary="Writes the listed tag values. A verified backup is kept for each track.",
            rows=tuple(
                ChangeRow(
                    f"Row {item['line']} · {path.name}",
                    self._field_labels.get(
                        change["field"],
                        custom_tag_name(change["field"]) or change["field"],
                    ),
                    "\n".join(change["before"]) or None,
                    "\n".join(change["after"]) or None,
                    str(path),
                )
                for path, item in zip(paths, preview["items"], strict=True)
                for change in item["changes"]
            ),
            steps=("Verify each track again.", "Back up and journal the confirmed changes."),
            problems=(
                (f"{len(problems)} rows were refused. Open More to read each reason.",)
                if more_refusals
                else problems
            ),
            extra_details="\n".join(problems) if more_refusals else "",
            extra_details_name="Refused CSV rows",
            reversibility="One Undo in Activity restores the batch.",
        )
        if not self._confirm(self, scope.confirmation(preview, specification)):
            self._show_summary(
                preview.get("import_summary"), "Nothing was written: the confirmation was closed."
            )
            return
        self._pending_paths = paths
        self.status.setText("Backing up tracks and writing the confirmed tags.")
        arguments = {"confirmation_id": preview["confirmation_id"], **scope.arguments()}
        invoke = self._invoke
        self._runner.start("apply", lambda _p: invoke(_APPLY, arguments))

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        self.status.setText(message)
        if phase == "apply" and self._summary.get("status") == "ready":
            # The service recorded the same outcome in Activity.
            self._show_summary(
                finish_summary(self._summary, written=False, reason=message, log=False)
            )

    @Slot()
    def _refresh(self) -> None:
        idle = not self._runner.busy
        mapped = idle and self._data is not None
        identity = self.identity_column.currentData()
        column, field = self.field_column.currentData(), self.field_name.currentData()
        self.encoding.setEnabled(idle)
        self.read_button.setEnabled(idle)
        self.close_button.setEnabled(idle)
        for control in (
            self.identity_kind,
            self.identity_column,
            self.field_column,
            self.field_name,
        ):
            control.setEnabled(mapped)
        self.map_button.setEnabled(
            mapped
            and column is not None
            and column != identity
            and column not in self._mapping
            and field is not None
            and field not in self._mapping.values()
        )
        self.remove_button.setEnabled(mapped and bool(self.mappings.selectedItems()))
        self.preview_button.setEnabled(
            mapped
            and identity is not None
            and identity not in self._mapping
            and bool(self._mapping)
        )

    def reject(self) -> None:
        if not self._runner.busy:
            super().reject()
