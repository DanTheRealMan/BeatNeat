"""The file source and its line-by-line preview inside Plex playlists."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.static_plex_playlist import MAX_NEW_PLAYLIST_ITEMS
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import action_icon
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.wrapping_check_box import WrappingCheckBox
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_MAPPED = {
    "exact": words.M3U_FOUND,
    "relative": words.M3U_FOUND,
    "history": words.M3U_HISTORY,
    "repeat": words.M3U_REPEAT,
    "missing": words.M3U_MISSING,
    "unscanned": words.M3U_UNSCANNED,
    "ambiguous": words.M3U_AMBIGUOUS,
    "unsupported": words.M3U_UNSUPPORTED,
    "outside": words.M3U_OUTSIDE,
    "changed": words.M3U_CHANGED,
}

_SKIPPED = {
    "outside": words.M3U_REASON_OUTSIDE,
    "changed": words.M3U_REASON_CHANGED,
    "ambiguous": words.M3U_REASON_AMBIGUOUS,
    "missing": words.M3U_REASON_MISSING,
    "unsupported": words.M3U_REASON_UNSUPPORTED,
    "unscanned": words.M3U_WAITING,
}


def _label(text: str, style: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    if style:
        label.setProperty("typeStyle", style)
    return label


def _button(text: str, action: Callable[[], None]) -> QPushButton:
    button = QPushButton(text, autoDefault=False)
    button.setMinimumHeight(28)
    button.clicked.connect(action)
    return button


def _counts(report: dict[str, Any]) -> str:
    repeats = report["repeats"]
    summary = words.M3U_SUMMARY(tracks=report["tracks"], missing=report["missing"])
    return (
        summary
        + " · "
        + (words.M3U_ONE_REPEAT() if repeats == 1 else words.M3U_REPEATS(repeats=repeats))
    )


def _reason(row: dict[str, Any]) -> str:
    if row["outcome"] == "repeat":
        return words.M3U_OMITTED(line=row["first_line"])
    return _SKIPPED[row["outcome"]]()


def skipped_lines(
    service: ToolService, preview: dict[str, Any], *, is_cancelled: Callable[[], bool] | None = None
) -> list[dict[str, Any]]:
    """Read only this preview's skipped pages, in the worker before the confirmation."""
    expected = preview["missing"] + preview["repeats"]
    rows: list[dict[str, Any]] = []
    while len(rows) < expected:
        if is_cancelled is not None and is_cancelled():
            raise ValueError(words.RECIPE_EDITOR_CANCELLED())
        page = service.invoke(
            "plex.playlists.m3u.preview",
            {"preview_id": preview["preview_id"], "offset": len(rows), "skipped_only": True},
        )
        if (
            page["confirmation_id"] != preview["confirmation_id"]
            or page["preview_id"] != preview["preview_id"]
            or page["offset"] != len(rows)
            or page["total"] != expected
            or not page["entries"]
            or any(row["position"] is not None for row in page["entries"])
        ):
            raise ValueError(words.RECIPE_EDITOR_CHANGED())
        rows.extend(page["entries"])
    if len(rows) != expected or len({r["line"] for r in rows}) != expected:
        raise ValueError(words.RECIPE_EDITOR_CHANGED())
    return rows


def m3u_confirmation(
    report: dict[str, Any], skipped: list[dict[str, Any]]
) -> WriteConfirmationSpec:
    count = report["tracks"]
    title = (
        words.M3U_CONFIRM_ONE(name=report["name"])
        if count == 1
        else words.M3U_CONFIRM_NAME(name=report["name"], tracks=count)
    )
    left = (
        words.M3U_NONE_LEFT()
        if not skipped
        else words.M3U_ONE_LEFT()
        if len(skipped) == 1
        else words.M3U_LEFT(lines=len(skipped))
    )
    return WriteConfirmationSpec(
        title=words.M3U_CONFIRM(),
        summary=title + "\n" + left,
        scope=report["path"],
        rows=(),
        show_details=True,
        extra_details_name=left,
        extra_details="\n".join(
            "  ·  ".join(
                filter(
                    None,
                    (
                        words.M3U_LINE() + " " + display_number(row["line"]),
                        row["path"],
                        _reason(row),
                    ),
                )
            )
            for row in skipped
        ),
        steps=(words.M3U_SAFE(),),
        reversibility=words.M3U_UNDO(),
        confirm_label=words.M3U_CONFIRM(),
        kind="change",
        eyebrow=words.M3U_CREATES(),
    )


class _LineTable(QTableWidget):
    """Keep at least half of a narrow viewport for the song path."""

    _compact = False
    _NARROW = 560

    def __init__(self) -> None:
        super().__init__(0, 4)
        self._icons = self.iconSize()
        width = max(self.fontMetrics().horizontalAdvance(label()) for label in _MAPPED.values())
        self._match_width = max(142, width + 68)
        self.setColumnWidth(1, 60)
        self.setColumnWidth(0, 56)
        self.setColumnWidth(3, self._match_width)
        fit_table(self, TableFit(elastic={2: 8}))

    def set_compact(self, compact: bool) -> None:
        if self._compact == compact:
            return
        self._compact = compact
        self.setColumnHidden(1, compact)
        self.setIconSize(QSize(0, 0) if compact else self._icons)
        self.setColumnWidth(0, 46 if compact else 56)
        self._fit_match()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.set_compact(self.width() < self._NARROW)
        self._fit_match()

    def _fit_match(self) -> None:
        width = self._match_width
        if self._compact:
            width = min(width, max(40, self.viewport().width() // 2 - self.columnWidth(0)))
        self.setColumnWidth(3, width)


class M3uPanel(QObject):
    edited = Signal()
    # A file was chosen (its suggested name is entered already).
    chosen = Signal()
    requested = Signal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._report: dict[str, Any] = {}
        self.editor = QWidget(parent)
        self.editor.setProperty("settingsTransparent", True)
        fields = QVBoxLayout(self.editor)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(5)
        fields.addWidget(_label(words.M3U_FILE(), "heading"))
        self.path = QLineEdit()
        self.source: Path | None = None
        self.path.setReadOnly(True)
        self.path.setAcceptDrops(False)
        self.path.setAccessibleName(words.M3U_FILE())
        self.path.setPlaceholderText(words.M3U_DROP())
        fields.addWidget(self.path)
        self.browse = _button(words.M3U_OPEN(), self.choose_file)
        fields.addWidget(self.browse)
        name_label = _label(words.M3U_NAME(), "heading")
        fields.addWidget(name_label)
        self.name = QLineEdit()
        self.name.setAccessibleName(words.M3U_NAME())
        self.name.setAcceptDrops(False)
        self.name.setMaxLength(120)
        self.name.textChanged.connect(self.edited)
        name_label.setBuddy(self.name)
        fields.addWidget(self.name)
        self.conflict = _label("")
        fields.addWidget(self.conflict)
        self.suggest = _button(words.M3U_SUGGEST(), self._use_suggestion)
        fields.addWidget(self.suggest)
        fields.addWidget(_label(words.M3U_INTRO()))
        fields.addWidget(_label(words.M3U_SAFE(), "caption"))
        self.help_button = QPushButton(words.M3U_HELP(), autoDefault=False)
        self.help_button.setMinimumHeight(28)
        self.help_button.setCheckable(True)
        self.advice = _label(words.M3U_ADVICE() + " " + words.M3U_RECOVERY())
        self.advice.hide()
        self.help_button.toggled.connect(self.advice.setVisible)
        fields.addWidget(self.help_button, 0, Qt.AlignmentFlag.AlignLeft)
        fields.addWidget(self.advice)

        self.review = QWidget(parent)
        column = QVBoxLayout(self.review)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        top = QHBoxLayout()
        self.summary = _label(words.M3U_REVIEW(), "heading")
        top.addWidget(self.summary, 1)
        self.skipped = WrappingCheckBox()
        self.skipped.setMinimumHeight(28)
        self.skipped.clicked.connect(lambda: self.requested.emit(0))
        top.addWidget(self.skipped)
        column.addLayout(top)
        self.details = _label("")
        column.addWidget(self.details)
        self.table = _LineTable()
        self.table.setObjectName("plexPlaylistOrder")
        self.table.setAccessibleName(words.M3U_REVIEW())
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(
            max(32, self.table.fontMetrics().height() + 12)
        )
        self.table.setHorizontalHeaderLabels(
            [words.M3U_LINE(), words.M3U_POSITION(), words.M3U_SONG(), words.M3U_MATCH()]
        )
        self.table.setWordWrap(False)
        self.table.setMinimumHeight(280)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.currentCellChanged.connect(self._describe)
        column.addWidget(self.table, 1)
        self.detail = _label("")
        self.detail.setMaximumHeight(self.detail.fontMetrics().lineSpacing() * 3 + 6)
        self.detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.detail.setAccessibleName(words.M3U_MATCH())
        column.addWidget(self.detail)
        self.pager = QWidget()
        pages = QHBoxLayout(self.pager)
        pages.setContentsMargins(0, 0, 0, 0)
        self.previous = _button(words.M3U_PREVIOUS(), lambda: self._page(-1))
        self.next_button = _button(words.M3U_NEXT(), lambda: self._page(1))
        self.page_info = _label("")
        self.page_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pages.addWidget(self.previous)
        pages.addWidget(self.page_info, 1)
        pages.addWidget(self.next_button)
        column.addWidget(self.pager)
        self.only_matches = WrappingCheckBox()
        self.only_matches.setMinimumHeight(28)
        self.only_matches.clicked.connect(lambda: self.requested.emit(-1))
        self.last_folder = ""
        self.only_matches.setParent(self.review)
        self.clear()

    def choose_file(self) -> None:
        name, _filter = QFileDialog.getOpenFileName(
            self.editor, words.M3U_OPEN(), self.path.text() or self.last_folder, words.M3U_FILTER()
        )
        if name:
            self.choose(Path(name))

    def choose(self, source: Path) -> None:
        self.last_folder = str(source.parent)
        self.source = source
        self.path.setText(str(source))
        self.path.setToolTip(str(source))
        self.name.setText(source.stem)
        self.name.setFocus()
        self.name.selectAll()
        self.chosen.emit()

    def _use_suggestion(self) -> None:
        self.name.setText(self._report["suggested_name"])
        self.name.setFocus()

    def _page(self, step: int) -> None:
        offset = self._report["offset"] + step * self._report["limit"]
        self.requested.emit(max(0, offset))

    def arguments(self, offset: int) -> dict[str, Any]:
        if offset >= 0:
            return {
                "preview_id": self._report["preview_id"],
                "offset": offset,
                "skipped_only": self.skipped.isChecked(),
            }
        return {
            "path": str(self.source),
            "name": self.name.text(),
            "allow_missing": self.only_matches.isChecked(),
        }

    def clear(self) -> None:
        self._report = {}
        self.summary.setText(words.M3U_REVIEW())
        self.details.show()
        self.details.setText(words.M3U_CHOOSE() if not self.source else words.M3U_INTRO())
        self.table.setRowCount(0)
        self.detail.clear()
        self.pager.hide()
        self.skipped.hide()
        self.skipped.setChecked(False)
        self.only_matches.setChecked(False)
        self.only_matches.hide()
        self.conflict.hide()
        self.suggest.hide()

    @property
    def requires_choice(self) -> bool:
        report = self._report
        return bool(
            report.get("missing")
            and 0 < report["tracks"] <= MAX_NEW_PLAYLIST_ITEMS
            and not report.get("suggested_name")
        )

    @property
    def blocked(self) -> str:
        if self._report.get("suggested_name"):
            return words.M3U_FREE()
        if self.requires_choice and not self.only_matches.isChecked():
            count = self._report["missing"] + self._report["repeats"]
            return words.M3U_CHECK_ONE() if count == 1 else words.M3U_CHECK(lines=count)
        return ""

    def show_preview(self, result: dict[str, Any]) -> None:
        self._report = result
        rows = result["entries"]
        self.summary.setText(_counts(result))
        skipped = result["missing"] + result["repeats"]
        self.skipped.setVisible(bool(skipped))
        self.skipped.setText(words.M3U_SKIPPED(lines=skipped))
        self.skipped.setChecked(result.get("skipped_only", False))
        details = []
        if result["missing"]:
            details.append(words.M3U_ENCODING(encoding=result["encoding"].upper()))
        suggestion = result.get("suggested_name")
        self.suggest.setVisible(bool(suggestion))
        self.conflict.setVisible(bool(suggestion))
        if suggestion:
            self.conflict.setText(words.M3U_TAKEN(name=suggestion))
        possible = 0 < result["tracks"] <= MAX_NEW_PLAYLIST_ITEMS and not suggestion
        self.only_matches.setVisible(self.requires_choice)
        self.only_matches.setChecked(result["allow_missing"])
        self.only_matches.setText(
            words.M3U_USE_ONE() if result["tracks"] == 1 else words.M3U_USE(tracks=result["tracks"])
        )
        if not result["tracks"]:
            details.append(words.M3U_EMPTY())
        elif not possible and not suggestion:
            details.append(words.M3U_TOO_LARGE(tracks=result["tracks"]))
        self.details.setText("   ·   ".join(details))
        self.details.setVisible(bool(details))
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            kept = row["position"] is not None
            method = row["method"] if kept else row["outcome"]
            values = (
                display_number(row["line"]),
                display_number(row["position"]) if kept else "—",
                row["path"] or "—",
                _MAPPED[method](),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column == 3:
                    item.setIcon(action_icon("check" if kept else "warning"))
                self.table.setItem(index, column, item)
        if rows:
            selected = next((i for i, row in enumerate(rows) if row["position"] is None), 0)
            self.table.setCurrentCell(selected, 0)
            # The reason and the choice can wrap below the table. Scroll after their layout.
            QTimer.singleShot(0, self, self._reveal)
        offset, total = result["offset"], result["total"]
        self.previous.setEnabled(offset > 0)
        self.next_button.setEnabled(offset + len(rows) < total)
        self.page_info.setText(
            words.M3U_RANGE(first=offset + 1, last=offset + len(rows), total=total)
        )
        self.pager.setVisible(total > result["limit"])

    def _reveal(self) -> None:
        if item := self.table.currentItem():
            self.table.scrollToItem(item)

    def _describe(self, index: int) -> None:
        if index < 0 or index >= len(self._report.get("entries", ())):
            self.detail.clear()
            return
        row = self._report["entries"][index]
        info = row["path"]
        if row["position"] is not None and row["method"] != "history":
            method = words.M3U_EXACT() if row["method"] == "exact" else words.M3U_RELATIVE()
            info = method + "  ·  " + info
        if row.get("current_path"):
            info += "  ·  " + words.M3U_LOCATION(path=row["current_path"])
        if row["position"] is None:
            info = "  ·  ".join(filter(None, (info, _reason(row))))
        self.detail.setText(info)
        self.detail.setToolTip(info)
