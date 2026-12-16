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
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_server_service import ToolWriteRoute
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.writer_lease_controller import WriterLeaseController

_PREVIEW = "plex.nfo.preview"
_WRITE = "plex.nfo.execute"
_CHECK = "plex.nfo.check"
_UNDO = "plex.nfo.undo"
_FIELD_LABELS = {
    "name": "Artist name",
    "sortname": "Artist sort name",
    "musicBrainzArtistID": "MusicBrainz artist ID",
    "title": "Album title",
    "musicbrainzalbumid": "MusicBrainz release ID",
    "musicbrainzreleasegroupid": "MusicBrainz release-group ID",
    "albumArtistCredits/artist": "Album artist",
    "albumArtistCredits/musicBrainzArtistID": "MusicBrainz album artist ID",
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
        self.setWindowTitle("Plex music sidecars")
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
        path_label = "Written sidecar" if self._receipt_only else "Selected track"
        layout.addWidget(_label(str(path), path_label, self))
        self.compatibility = _label(PLEX_NFO_SUPPORT_NOTE, "Plex NFO support", self)
        layout.addWidget(self.compatibility)
        form = QFormLayout()
        self.kind = QComboBox(self)
        self.kind.setAccessibleName("Sidecar type")
        self.kind.setMinimumHeight(24)
        self.kind.addItem("Album", "album")
        self.kind.addItem("Artist", "artist")
        form.addRow("&Sidecar type", self.kind)
        self.replace_checkbox = QCheckBox("Preview replacing an existing sidecar", self)
        self.replace_checkbox.setMinimumHeight(24)
        form.addRow(self.replace_checkbox)
        if self._receipt_only:
            self.kind.hide()
            self.replace_checkbox.hide()
            if (kind_label := form.labelForField(self.kind)) is not None:
                kind_label.hide()
        layout.addLayout(form)

        self.target = _label("", "Sidecar and existing file identity", self)
        self.target.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        layout.addWidget(self.target)
        self.details = QPlainTextEdit(self)
        self.details.setAccessibleName("Sidecar fields or Plex check")
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        self.more_button = QToolButton(self)
        self.more_button.setText("&More")
        self.more_button.setAccessibleName("More: exact sidecar XML")
        self.more_button.setCheckable(True)
        self.more_button.setMinimumHeight(24)
        self.more_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.more_button.setArrowType(Qt.ArrowType.RightArrow)
        self.more_button.toggled.connect(self._show_exact_xml)
        self.more_button.hide()
        layout.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignLeft)
        prompt = (
            "Refresh the item in Plex, then check what Plex shows."
            if self._receipt_only
            else "Choose a sidecar type and preview it."
        )
        self.status = _label(prompt, "Sidecar status", self)
        layout.addWidget(self.status)

        actions = QHBoxLayout()
        self.preview_button = QPushButton("&Preview", self)
        self.write_button = QPushButton("&Write sidecar", self)
        self.write_button.setProperty("kind", "write")
        self.check_button = QPushButton("Check what &Plex shows", self)
        self.undo_button = QPushButton("&Undo", self)
        self.undo_button.setProperty("kind", "write")
        self.close_button = QPushButton("&Close", self)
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
        self.status.setText("Preview the selected sidecar to review where it will be written.")
        self.write_button.setText("&Write sidecar")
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
            "Reading the scanned folder and preparing its XML…",
        )

    @Slot()
    def _write(self) -> None:
        reviewed = self._reviewed
        if report_blocker(self._command_blocker(_WRITE), self.status.setText) or reviewed is None:
            return
        if not confirm_write(self, reviewed[1]):
            return
        if self._reviewed is not reviewed:
            self.status.setText("The sidecar choice changed. Preview it again before writing.")
            return
        self._start(_WRITE, {"confirmation_id": reviewed[0]}, "Writing the reviewed sidecar…")

    @Slot()
    def _check(self) -> None:
        if report_blocker(self._command_blocker(_CHECK), self.status.setText):
            return
        self._start(
            _CHECK, {"operation_id": self._operation_id}, "Reading the current Plex metadata…"
        )

    @Slot()
    def _undo(self) -> None:
        operation = self._operation_id
        if report_blocker(self._command_blocker(_UNDO), self.status.setText) or operation is None:
            return
        route = ToolWriteRoute.begin(self._receipt_writer, self.status.setText)
        if route is None or not confirm_write(self, sidecar_undo_spec(self._written_path)):
            return
        if self._operation_id != operation:
            self.status.setText(
                "The saved sidecar changed. Check its entry again before undoing it."
            )
            return
        if route.allows_apply(self.status.setText):
            self._start(
                _UNDO, {"operation_id": operation}, "Saving the sidecar to recovery…", route=route
            )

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
        job = {
            _PREVIEW: "the sidecar preview",
            _WRITE: "writing the sidecar",
            _CHECK: "checking the sidecar in Plex",
            _UNDO: "putting the sidecar in recovery",
        }.get(self._runner.phase, "the sidecar job")
        return waits_for(job)

    def _command_blocker(self, operation: str) -> str:
        if reason := self._busy_reason():
            return reason
        has_receipt = self._operation_id is not None
        if operation == _PREVIEW and (has_receipt or self._receipt_only):
            return "Open a new sidecar preview from a track in Library."
        if operation == _WRITE and (self._reviewed is None or has_receipt):
            return "Preview a new sidecar before writing it."
        if operation in {_CHECK, _UNDO} and not has_receipt:
            return "Write a sidecar or open a saved sidecar from Activity."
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
            self._failed(operation, "The sidecar operation returned an unexpected response.")
            return
        if operation == _PREVIEW and result.get("status") == "ready":
            self._show_preview(result)
        elif operation == _WRITE and result.get("status") == "committed":
            self._clear_review()
            self._operation_id = str(result["operation_id"])
            self._written_path = str(result["path"])
            self.status.setText(
                "Sidecar verified. Refresh the item in Plex, then check what Plex shows."
            )
            self.changed.emit()
        elif operation == _CHECK:
            self._show_check(result)
        elif operation == _UNDO and result.get("status") == "undone":
            self._operation_id = None
            self._written_path = ""
            self.details.clear()
            self.status.setText("Sidecar Undo complete. The written file is in recovery.")
            self.changed.emit()
        else:
            self._failed(operation, "The sidecar operation returned an unexpected response.")
        self._buttons()

    def _show_preview(self, result: dict[str, Any]) -> None:
        try:
            spec = sidecar_preview_spec(result)
        except (ParseError, ValueError):
            self._failed(_PREVIEW, "The sidecar preview could not be read. Preview it again.")
            return
        self.compatibility.setText(str(result["plex_support"]))
        path = str(result["path"])
        previous = result.get("existing")
        details = [f"{path} · {result['scope_track_count']:,} scanned tracks"]
        if isinstance(previous, dict):
            identity = previous["identity"]
            details.append(f"Existing sidecar · {identity['size_bytes']:,} bytes")
            details.append(f"SHA-256 {identity['sha256_hex']}")
        self.target.setText("\n".join(details))
        replaces = result["action"] == "replace"
        self._reviewed = (str(result["confirmation_id"]), spec)
        self._show_exact_xml(False)
        self.more_button.show()
        self.write_button.setText(f"&{spec.title}")
        self.status.setText(
            "Review the fields. Replacing the existing file keeps its verified bytes for Undo."
            if replaces
            else "Review the fields and destination. Writing this sidecar can be undone."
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
        self.details.setAccessibleName("Exact sidecar XML" if shown else "Sidecar fields")
        self.details.setPlainText(
            spec.extra_details
            if shown
            else "\n".join(f"{row.field}: {row.after}" for row in spec.rows)
        )
        self.more_button.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)

    def _show_check(self, result: dict[str, Any]) -> None:
        lines = []
        for row in result.get("fields", ()):
            field = _FIELD_LABELS.get(row["field"], row["field"])
            actual = row["observed"]
            if isinstance(actual, list):
                actual = ", ".join(actual)
            lines.append(
                f"{field} — {row['status'].capitalize()}\n"
                f"Written: {row['written']}\n"
                f"Plex: {actual if actual is not None else 'Unavailable'}"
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
    scope: str, rows: tuple[ChangeRow, ...] = (), *, title: str = "Undo sidecar write"
) -> WriteConfirmationSpec:
    return WriteConfirmationSpec(
        title=title,
        summary=(
            "Move the written sidecar to recovery. If it replaced a sidecar, put the original back."
        ),
        rows=rows,
        steps=(
            "Verify that the sidecar still matches the recorded write.",
            "Keep the written bytes and restore the verified original when there was one.",
            "Record the Undo in the journal.",
        ),
        confirm_label="Undo sidecar write",
        reversibility="The verified copies stay in the recovery folder.",
        scope=scope,
    )


def sidecar_preview_spec(result: dict[str, Any]) -> WriteConfirmationSpec:
    xml = str(result["xml"])
    replaces = result["action"] == "replace"
    summary = (
        "Replace this sidecar after saving its existing bytes to verified recovery."
        if replaces
        else "Create this sidecar and verify the written file."
    )
    if isinstance(previous := result.get("existing"), dict):
        identity = previous["identity"]
        summary += (
            f"\nExisting sidecar · {identity['size_bytes']:,} bytes\n"
            f"SHA-256 {identity['sha256_hex']}"
        )
    return WriteConfirmationSpec(
        title="Replace sidecar" if replaces else "Write sidecar",
        summary=summary,
        scope=str(result["path"]),
        rows=sidecar_fields(xml),
        steps=(
            "Check that the scanned folder and destination still match the preview.",
            "Save any existing sidecar to verified recovery before replacing it.",
            "Write the exact XML and verify the resulting sidecar.",
        ),
        unchanged=("Audio files",),
        reversibility="Use Undo here or in Activity to recover the sidecar.",
        extra_details=xml,
        extra_details_name="Exact sidecar XML",
    )


def sidecar_fields(xml: str) -> tuple[ChangeRow, ...]:
    # The service generates bounded UTF-8 XML. Exclude every DTD before parsing it.
    if len(xml.encode("utf-8")) > MAX_NFO_BYTES or "<!" in xml:
        raise ValueError("Invalid sidecar XML.")
    root = fromstring(xml)  # nosec B314 - generated preview bytes with DTDs excluded
    if root.tag not in {"album", "artist"}:
        raise ValueError("Invalid sidecar type.")
    rows: list[ChangeRow] = []
    for element in root:
        nodes = (
            [(f"{element.tag}/{child.tag}", child) for child in element]
            if element.tag == "albumArtistCredits"
            else [(element.tag, element)]
        )
        for key, node in nodes:
            if key not in _FIELD_LABELS or len(node) or node.text is None:
                raise ValueError("Invalid sidecar field.")
            rows.append(ChangeRow("", _FIELD_LABELS[key], None, node.text))
    if not rows:
        raise ValueError("The sidecar has no fields.")
    return tuple(rows)
