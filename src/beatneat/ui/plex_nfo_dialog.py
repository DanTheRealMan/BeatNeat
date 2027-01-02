"""Preview and apply one local Plex music sidecar from a selected Library track."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol
from xml.etree.ElementTree import ParseError, fromstring  # nosec B405

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.plex_music_nfo import MAX_NFO_BYTES, PLEX_NFO_SUPPORT_NOTE
from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.storage_sizes import storage_size
from beatneat.ui.tool_server_service import ToolWriteRoute
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.writer_lease_controller import WriterLeaseController

_PREVIEW = "plex.nfo.preview"
_WRITE = "plex.nfo.execute"
_CHECK = "plex.nfo.check"
_UNDO = "plex.nfo.undo"
_FIELD_LABELS = {
    "name": msg.TOOL_NFO_FIELD_NAME,
    "sortname": msg.TOOL_NFO_FIELD_SORT,
    "musicBrainzArtistID": msg.TOOL_NFO_FIELD_ID,
    "title": msg.TOOL_NFO_FIELD_TITLE,
    "musicbrainzalbumid": msg.TOOL_NFO_FIELD_RELEASE,
    "musicbrainzreleasegroupid": msg.TOOL_NFO_FIELD_GROUP,
    "albumArtistCredits/artist": msg.TOOL_NFO_FIELD_ARTIST,
    "albumArtistCredits/musicBrainzArtistID": msg.TOOL_NFO_FIELD_CREDIT,
}


class _Service(Protocol):
    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


class PlexNfoDialog(QDialog):
    """Review sidecar fields and the exact target before writing."""

    changed = Signal()

    def __init__(
        self,
        service_factory: Callable[[], _Service],
        path: Path,
        *,
        operation_id: str | None = None,
        write_blocker: Callable[[], str | None] = lambda: None,
        receipt_writer: WriterLeaseController | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("plexMusicNfoDialog")
        self.setWindowTitle(msg.TOOL_NFO_TITLE())
        self.resize(704, 490)
        self._factory = service_factory
        self._path = path
        self._write_blocker = write_blocker
        self._receipt_writer = receipt_writer
        self._reviewed: tuple[str, WriteConfirmationSpec] | None = None
        self._operation_id = operation_id
        self._written_path = str(path) if operation_id is not None else ""
        self._receipt_only = operation_id is not None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._buttons)

        layout = QVBoxLayout(self)
        path_label = msg.TOOL_NFO_WRITTEN() if self._receipt_only else msg.TOOL_NFO_TRACK()
        layout.addWidget(_label(str(path), path_label, self))
        self.compatibility = _label(msg.TOOL_NFO_SUPPORT_NOTE(), msg.TOOL_NFO_SUPPORT(), self)
        layout.addWidget(self.compatibility)
        form = QFormLayout()
        self.kind = QComboBox(self)
        self.kind.setAccessibleName(msg.TOOL_SERVER_SIDECAR_TYPE())
        self.kind.setMinimumHeight(24)
        self.kind.addItem(msg.TOOL_SERVER_ALBUM(), "album")
        self.kind.addItem(msg.TOOL_SERVER_ARTIST(), "artist")
        form.addRow(msg.TOOL_NFO_KIND(), self.kind)
        self.replace_checkbox = QCheckBox(msg.TOOL_NFO_REPLACE(), self)
        self.replace_checkbox.setMinimumHeight(24)
        form.addRow(self.replace_checkbox)
        if self._receipt_only:
            self.kind.hide()
            self.replace_checkbox.hide()
            if (kind_label := form.labelForField(self.kind)) is not None:
                kind_label.hide()
        layout.addLayout(form)

        self.target = _label("", msg.TOOL_NFO_IDENTITY(), self)
        self.target.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        layout.addWidget(self.target)
        self.details = QPlainTextEdit(self)
        self.details.setAccessibleName(msg.TOOL_NFO_DETAILS())
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        self.more_button = QToolButton(self)
        self.more_button.setText(msg.TOOL_NFO_MORE())
        self.more_button.setAccessibleName(msg.TOOL_NFO_MORE_SPOKEN())
        self.more_button.setCheckable(True)
        self.more_button.setMinimumHeight(24)
        self.more_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.more_button.setArrowType(Qt.ArrowType.RightArrow)
        self.more_button.toggled.connect(self._show_exact_xml)
        self.more_button.hide()
        layout.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignLeft)
        prompt = msg.TOOL_NFO_RECEIPT() if self._receipt_only else msg.TOOL_NFO_PROMPT()
        self.status = _label(prompt, msg.TOOL_NFO_STATUS(), self)
        layout.addWidget(self.status)

        actions = QHBoxLayout()
        self.preview_button = QPushButton(msg.TOOL_NFO_PREVIEW(), self)
        self.write_button = QPushButton(msg.TOOL_NFO_WRITE_BUTTON(), self)
        self.write_button.setProperty("kind", "write")
        self.check_button = QPushButton(msg.TOOL_NFO_CHECK(), self)
        self.undo_button = QPushButton(msg.TOOL_NFO_UNDO(), self)
        self.undo_button.setProperty("kind", "write")
        self.close_button = QPushButton(msg.TOOL_NFO_CLOSE(), self)
        for button in (
            self.preview_button,
            self.write_button,
            self.check_button,
            self.undo_button,
            self.close_button,
        ):
            button.setMinimumHeight(24)
            button.setAutoDefault(False)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.kind.currentIndexChanged.connect(self._clear_preview)
        self.replace_checkbox.toggled.connect(self._clear_preview)
        self.preview_button.clicked.connect(self._preview)
        self.write_button.clicked.connect(self._write)
        self.check_button.clicked.connect(self._check)
        self.undo_button.clicked.connect(self._undo)
        self.close_button.clicked.connect(self.reject)
        if self._receipt_only:
            self.preview_button.hide()
            self.write_button.hide()
        self._buttons()
        (self.check_button if self._receipt_only else self.preview_button).setFocus()

    @Slot()
    def _clear_preview(self) -> None:
        self._clear_review()
        self.details.clear()
        self.target.clear()
        self.status.setText(msg.TOOL_NFO_CLEAR())
        self.write_button.setText(msg.TOOL_NFO_WRITE_BUTTON())
        self._buttons()

    @Slot()
    def _preview(self) -> None:
        if report_blocker(self._command_blocker(_PREVIEW), self.status.setText):
            return
        self._clear_preview()
        self._start(
            _PREVIEW,
            {
                "path": str(self._path),
                "kind": self.kind.currentData(),
                "replace_existing": self.replace_checkbox.isChecked(),
            },
            msg.TOOL_NFO_READING(),
        )

    @Slot()
    def _write(self) -> None:
        reviewed = self._reviewed
        if report_blocker(self._command_blocker(_WRITE), self.status.setText) or reviewed is None:
            return
        if not confirm_write(self, reviewed[1]):
            return
        if self._reviewed is not reviewed:
            self.status.setText(msg.TOOL_NFO_CHANGED())
            return
        self._start(_WRITE, {"confirmation_id": reviewed[0]}, msg.TOOL_NFO_WRITING())

    @Slot()
    def _check(self) -> None:
        if report_blocker(self._command_blocker(_CHECK), self.status.setText):
            return
        self._start(_CHECK, {"operation_id": self._operation_id}, msg.TOOL_NFO_CHECKING())

    @Slot()
    def _undo(self) -> None:
        operation = self._operation_id
        if report_blocker(self._command_blocker(_UNDO), self.status.setText) or operation is None:
            return
        route = ToolWriteRoute.at_click(
            self._receipt_writer, self.status.setText, action="undo this change", retry=self._undo
        )
        if route is None or not confirm_write(self, sidecar_undo_spec(self._written_path)):
            return
        if self._operation_id != operation:
            self.status.setText(msg.TOOL_NFO_SAVED_CHANGED())
            return
        if route.allows_apply(self.status.setText):
            self._start(_UNDO, {"operation_id": operation}, msg.TOOL_NFO_RECOVERING(), route=route)

    def _start(
        self,
        operation: str,
        arguments: dict[str, Any],
        status: str,
        *,
        route: ToolWriteRoute | None = None,
    ) -> None:
        if report_blocker(self._busy_reason(), self.status.setText):
            return
        if (
            operation != _CHECK
            and (route is None or route.holder is None)
            and (reason := self._write_blocker()) is not None
        ):
            self.status.setText(reason)
            return
        factory = self._factory

        def work(_progress: Progress) -> dict[str, Any]:
            if route is not None and (server := route.connect_server()) is not None:
                return server.call(operation, arguments)
            service = factory()
            try:
                return service.invoke(operation, arguments)
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()

        if self._runner.start(operation, work):
            self.status.setText(status)

    def _busy_reason(self) -> str:
        if not self._runner.busy:
            return ""
        return {
            _PREVIEW: msg.TOOL_NFO_BUSY_PREVIEW,
            _WRITE: msg.TOOL_NFO_BUSY_WRITE,
            _CHECK: msg.TOOL_NFO_BUSY_CHECK,
            _UNDO: msg.TOOL_NFO_BUSY_UNDO,
        }.get(self._runner.phase, msg.TOOL_NFO_BUSY)()

    def _command_blocker(self, operation: str) -> str:
        if reason := self._busy_reason():
            return reason
        has_receipt = self._operation_id is not None
        if operation == _PREVIEW and (has_receipt or self._receipt_only):
            return msg.TOOL_NFO_PICK_TRACK()
        if operation == _WRITE and (self._reviewed is None or has_receipt):
            return msg.TOOL_NFO_PREVIEW_FIRST()
        if operation in {_CHECK, _UNDO} and not has_receipt:
            return msg.TOOL_NFO_RECEIPT_FIRST()
        return ""

    @Slot()
    def _buttons(self) -> None:
        preview_reason = self._command_blocker(_PREVIEW)
        for control in (self.kind, self.replace_checkbox, self.preview_button):
            set_action_blocker(control, preview_reason)
        set_action_blocker(self.write_button, self._command_blocker(_WRITE))
        set_action_blocker(self.check_button, self._command_blocker(_CHECK))
        set_action_blocker(self.undo_button, self._command_blocker(_UNDO))
        set_action_blocker(self.close_button, self._busy_reason())

    @Slot(str, object)
    def _finished(self, operation: str, result: object) -> None:
        if not isinstance(result, dict):
            self._failed(operation, msg.TOOL_NFO_UNEXPECTED())
            return
        if operation == _PREVIEW and result.get("status") == "ready":
            self._show_preview(result)
        elif operation == _WRITE and result.get("status") == "committed":
            self._clear_review()
            self._operation_id = str(result["operation_id"])
            self._written_path = str(result["path"])
            self.status.setText(msg.TOOL_NFO_VERIFIED())
            self.changed.emit()
        elif operation == _CHECK:
            self._show_check(result)
        elif operation == _UNDO and result.get("status") == "undone":
            self._operation_id = None
            self._written_path = ""
            self.details.clear()
            self.status.setText(msg.TOOL_NFO_UNDONE())
            self.changed.emit()
        else:
            self._failed(operation, msg.TOOL_NFO_UNEXPECTED())
        self._buttons()

    def _show_preview(self, result: dict[str, Any]) -> None:
        try:
            spec = sidecar_preview_spec(result)
        except (ParseError, ValueError):
            self._failed(_PREVIEW, msg.TOOL_NFO_REREAD())
            return
        support = str(result["plex_support"])
        self.compatibility.setText(
            msg.TOOL_NFO_SUPPORT_NOTE() if support == PLEX_NFO_SUPPORT_NOTE else support
        )
        path = str(result["path"])
        previous = result.get("existing")
        details = [f"{path} · {msg.TOOL_NFO_SCANNED(count=result['scope_track_count'])}"]
        if isinstance(previous, dict):
            identity = previous["identity"]
            details.append(msg.TOOL_NFO_EXISTING(size=storage_size(identity["size_bytes"])))
            details.append(f"SHA-256 {identity['sha256_hex']}")
        self.target.setText("\n".join(details))
        replaces = result["action"] == "replace"
        self._reviewed = (str(result["confirmation_id"]), spec)
        self._show_exact_xml(False)
        self.more_button.show()
        self.write_button.setText(f"&{spec.title}")
        self.status.setText(
            msg.TOOL_NFO_REVIEW_REPLACE() if replaces else msg.TOOL_NFO_REVIEW_CREATE()
        )

    def _clear_review(self) -> None:
        self._reviewed = None
        self.more_button.setChecked(False)
        self.more_button.hide()

    @Slot(bool)
    def _show_exact_xml(self, shown: bool) -> None:
        if self._reviewed is None:
            return
        spec = self._reviewed[1]
        self.details.setAccessibleName(msg.TOOL_NFO_XML() if shown else msg.TOOL_SERVER_FIELDS())
        self.details.setPlainText(
            spec.extra_details
            if shown
            else "\n".join(f"{row.field}: {row.after}" for row in spec.rows)
        )
        self.more_button.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)

    def _show_check(self, result: dict[str, Any]) -> None:
        lines = []
        for row in result.get("fields", ()):
            label = _FIELD_LABELS.get(row["field"])
            field = label() if label is not None else row["field"]
            state = {
                "matched": msg.TOOL_NFO_MATCHED,
                "different": msg.TOOL_NFO_DIFFERENT,
                "unavailable": msg.TOOL_NFO_UNAVAILABLE,
            }.get(row["status"])
            status = state() if state is not None else row["status"].capitalize()
            actual = row["observed"]
            if isinstance(actual, list):
                actual = ", ".join(actual)
            lines.append(
                f"{field} — {status}\n"
                f"{msg.TOOL_NFO_WRITTEN_VALUE(value=str(row['written']))}\n"
                f"Plex: {actual if actual is not None else msg.TOOL_NFO_UNAVAILABLE()}"
            )
        self.details.setPlainText("\n\n".join(lines))
        self.status.setText(
            " ".join(str(result[key]) for key in ("message", "interpretation") if result.get(key))
        )

    @Slot(str, str)
    def _failed(self, operation: str, message: str) -> None:
        if operation == _WRITE:
            self._clear_review()
            self.changed.emit()
        self.status.setText(message)
        self._buttons()

    def reject(self) -> None:
        if not report_blocker(self._busy_reason(), self.status.setText):
            super().reject()


def _label(text: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setAccessibleName(name)
    label.setWordWrap(True)
    return label


def sidecar_undo_spec(
    scope: str, rows: tuple[ChangeRow, ...] = (), *, title: str | None = None
) -> WriteConfirmationSpec:
    return WriteConfirmationSpec(
        title=msg.ACTIVITY_SIDECAR_TITLE() if title is None else title,
        summary=msg.ACTIVITY_SIDECAR_SUMMARY(),
        rows=rows,
        steps=(
            msg.ACTIVITY_SIDECAR_VERIFY(),
            msg.ACTIVITY_SIDECAR_RESTORE(),
            msg.ACTIVITY_SIDECAR_RECORD(),
        ),
        confirm_label=msg.ACTIVITY_SIDECAR_TITLE(),
        reversibility=msg.ACTIVITY_SIDECAR_COPIES(),
        scope=scope,
    )


def sidecar_preview_spec(result: dict[str, Any]) -> WriteConfirmationSpec:
    xml = str(result["xml"])
    replaces = result["action"] == "replace"
    summary = msg.TOOL_NFO_REPLACE_SUMMARY() if replaces else msg.TOOL_NFO_WRITE_SUMMARY()
    if isinstance(previous := result.get("existing"), dict):
        identity = previous["identity"]
        summary += (
            f"\n{msg.TOOL_NFO_EXISTING(size=storage_size(identity['size_bytes']))}\n"
            f"SHA-256 {identity['sha256_hex']}"
        )
    return WriteConfirmationSpec(
        title=msg.TOOL_NFO_REPLACE_TITLE() if replaces else msg.TOOL_NFO_WRITE_TITLE(),
        summary=summary,
        scope=str(result["path"]),
        rows=sidecar_fields(xml),
        steps=(
            msg.TOOL_NFO_CHECK_TARGET(),
            msg.TOOL_NFO_BACKUP(),
            msg.TOOL_NFO_VERIFY(),
        ),
        unchanged=(msg.TOOL_NFO_AUDIO(),),
        reversibility=msg.TOOL_NFO_UNDO_NOTE(),
        extra_details=xml,
        extra_details_name=msg.TOOL_NFO_XML(),
    )


def sidecar_fields(xml: str) -> tuple[ChangeRow, ...]:
    return tuple(
        ChangeRow("", _FIELD_LABELS[key](), None, value)
        for key, value in sidecar_values(xml).items()
    )


def sidecar_field_label(key: str) -> str:
    """A field's name on screen; the element's own name for one BeatNeat does not write."""

    label = _FIELD_LABELS.get(key)
    return key if label is None else label()


def sidecar_values(xml: str) -> dict[str, str]:
    """The fields of a generated sidecar by element name, in the file's order."""

    # The service generates bounded UTF-8 XML. Exclude every DTD before parsing it.
    if len(xml.encode("utf-8")) > MAX_NFO_BYTES or "<!" in xml:
        raise ValueError("Invalid sidecar XML.")
    root = fromstring(xml)  # nosec B314 - generated preview bytes with DTDs excluded
    if root.tag not in {"album", "artist"}:
        raise ValueError("Invalid sidecar type.")
    values: dict[str, str] = {}
    for element in root:
        nodes = (
            [(f"{element.tag}/{child.tag}", child) for child in element]
            if element.tag == "albumArtistCredits"
            else [(element.tag, element)]
        )
        for key, node in nodes:
            if key not in _FIELD_LABELS or key in values or len(node) or node.text is None:
                raise ValueError("Invalid sidecar field.")
            values[key] = node.text
    if not values:
        raise ValueError("The sidecar has no fields.")
    return values
