"""Write one artist or album sidecar beside the music (Tools > Plex music sidecars; 0.9.9).

The page belongs to one scanned track: its album's folder gets ``album.nfo``, the folder above it
``artist.nfo``. The check only reads and shows each field beside what is in the file now. Writing
plans the same file again, asks once, and stops when the folder or the file changed in between.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any, Final, cast
from xml.etree.ElementTree import (  # nosec B405
    Element,
    ParseError,
    XMLPullParser,
    fromstring,
)

from PySide6.QtCore import QLocale, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtGui import QFontDatabase, QGuiApplication, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import display_locale
from beatneat.ui import review_messages as words
from beatneat.ui.playlist_builder_parts import heading, note
from beatneat.ui.plex_nfo_dialog import (
    sidecar_field_label,
    sidecar_preview_spec,
    sidecar_undo_spec,
    sidecar_values,
)
from beatneat.ui.segmented_choice import SegmentedChoice
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.tool_header import PAGE_TOUCHES
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import ago
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.wrapping_check_box import WrappingCheckBox
from beatneat.ui.wrapping_row import WrappingRowLayout
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

type Document = dict[str, Any]

ALBUM: Final = "album"
ARTIST: Final = "artist"
_FIELDS: Final = "fields"
_XML: Final = "xml"
_WRITES: Final = frozenset({"write", "undo"})
_RUNNING: Final = {
    "plan": words.PLEX_SIDECARS_PLANNING,
    "undo": words.PLEX_SIDECARS_UNDOING,
    "plex": words.PLEX_SIDECARS_ASKING_PLEX,
}
# Other programs' sidecars can hold long texts; one line of each is enough here.
_MAX_VALUE: Final = 300


def existing_values(xml: str | None) -> dict[str, str] | None:
    """The fields of a sidecar any program may have written; None when it can't be read. A file
    with a document type of its own is never parsed."""

    if xml is None or "<!doctype" in xml.casefold() or "<!entity" in xml.casefold():
        return None
    try:
        root = fromstring(xml.strip())  # nosec B314 - document types are refused above
    except (ParseError, ValueError):
        return None
    if root.tag not in {ALBUM, ARTIST}:
        return None
    values: dict[str, str] = {}
    for element in root:
        for key, node in (
            [(f"{element.tag}/{child.tag}", child) for child in element]
            if len(element)
            else [(str(element.tag), element)]
        ):
            text = " ".join("".join(node.itertext()).split())
            if text:
                values[key] = f"{values[key]}, {text}" if key in values else text
    return values


def _details(xml: str) -> Counter[tuple[str, str, str]]:
    """What a sidecar holds beside its fields: comments, instructions, attributes, empty
    entries, and text that stands between entries. Read only what ``existing_values`` can."""

    parser: XMLPullParser[Element] = XMLPullParser(events=("start", "end", "comment", "pi"))
    parser.feed(xml.strip())
    found: Counter[tuple[str, str, str]] = Counter()
    path: list[str] = []
    for event, node in cast("Iterator[tuple[str, Element]]", parser.read_events()):
        if event == "start":
            path.append(str(node.tag))
        elif event == "end":
            place = "/".join(path)
            found.update((place, name, value) for name, value in node.attrib.items())
            loose = [child.tail for child in node] + ([node.text] if len(node) else [])
            found.update((place, "text", text.strip()) for text in loose if text and text.strip())
            if not len(node) and not (node.text or "").strip():
                found[place, "empty", ""] += 1
            path.pop()
        else:
            found["", event, node.text or ""] += 1
    return found


def details_that_leave(existing: str | None, new: str) -> int:
    """How many of those the written file no longer has. (An empty entry that gets a value is
    one of the listed fields.)"""

    if existing is None or existing_values(existing) is None:
        return 0
    filled = existing_values(new) or {}
    gone = _details(existing) - _details(new)
    return sum(
        count
        for (place, kind, _text), count in gone.items()
        if not (kind == "empty" and place.partition("/")[2] in filled)
    )


def file_moment(existing: Mapping[str, Any]) -> tuple[str, str]:
    """A sidecar's size and when it was last changed, in words."""

    identity = existing["identity"]
    changed = datetime.fromtimestamp(int(identity["modified_time_ns"]) / 1_000_000_000, UTC)
    size = display_locale().formattedDataSize(
        int(identity["size_bytes"]), 1, QLocale.DataSizeFormat.DataSizeTraditionalFormat
    )
    return size, ago(changed)


@dataclass(frozen=True, slots=True)
class _ReadProgress:
    """How far a check or a write has read the folder, as an operation run reports it."""

    progress: Progress

    def hooks(self, kind: str) -> dict[str, Any]:
        return {"progress": self.progress} if kind == "progress" else {}


class PlexSidecarsPage(ToolShell):
    """One track, its album's or its artist's sidecar, and the change in it."""

    settings_requested = Signal(str)
    library_requested = Signal()

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        enabled: Callable[[], bool] = lambda: True,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
    ) -> None:
        super().__init__(
            words.TOOLS_CATALOG_PLEX_SIDECARS_NAME(),
            "plex",
            description=words.PLEX_SIDECARS_SUBTITLE(),
            touches=PAGE_TOUCHES["plex_sidecars"],
            writing=lambda: self._runner.phase in _WRITES,
            running=lambda: self._runner.busy and self._runner.phase != "check",
        )
        self.header.touches.set_tip("files", words.PLEX_SIDECARS_FILES_TIP())
        self.header.touches.set_tip("undo", words.PLEX_SIDECARS_UNDO_TIP())
        self._factory = service_factory
        self._confirm = confirm
        self.library_selection: Callable[[], tuple[Path, ...]] | None = None
        self._setting = enabled
        self._path: Path | None = None
        self._first: Path | None = None
        self._selected = 0
        self._enabled = enabled()
        self._proposal: Document = {}
        self._checked_at: datetime | None = None
        self._problem = ""
        self._written: Document = {}
        self._plex_values: dict[str, Document] = {}
        self._read = (0, 0)
        # The track that was opened while a file was written: (track, selected, first).
        self._waiting: tuple[Path | None, int | None, Path | None] | None = None
        self._runner = TaskRunner(self)
        self._runner.progress.connect(self._show_progress)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._refresh_page)

        self._build_scope()
        self._build_panels()
        self.apply_button = self.bar.apply_button
        self.other_button = self._button(words.PLEX_SIDECARS_MAKE_ARTIST())
        self.plex_button = self._button(words.PLEX_SIDECARS_CHECK_PLEX())
        self.plex_button.setToolTip(words.PLEX_SIDECARS_CHECK_PLEX_TIP())
        buttons = cast(WrappingRowLayout, self.bar.buttons.layout())
        for button in (self.other_button, self.plex_button):
            buttons.addWidget(button)
        # The amber button stays the last one of the bar.
        buttons.removeWidget(self.apply_button)
        buttons.addWidget(self.apply_button)
        self.on_write(self.apply_button, "write a Plex sidecar", self._write, self._shown_now)
        self.on_write(self.bar.undo_button, "undo a Plex sidecar", self._undo, self._undo_target)
        self.summary.check_button.clicked.connect(self._check)
        self.other_button.clicked.connect(self._other_kind)
        self.plex_button.clicked.connect(self._ask_plex)
        self._refresh_page()

    # The page's parts -------------------------------------------------------------------------

    def _button(self, text: str) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.setProperty("actionIcon", "none")
        return button

    def _build_scope(self) -> None:
        self.track_label = QLabel()
        self.track_label.setProperty("typeStyle", "bodyStrong")
        self.track_label.setTextFormat(Qt.TextFormat.PlainText)
        self.track_label.setWordWrap(True)
        self.add_scope(self.track_label)
        bar = QWidget()
        row = WrappingRowLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.kind = SegmentedChoice(
            words.PLEX_SIDECARS_KIND(),
            ((ALBUM, words.PLEX_SIDECARS_ALBUM()), (ARTIST, words.PLEX_SIDECARS_ARTIST())),
        )
        self.kind.chosen.connect(lambda _kind: self._start_again())
        row.addWidget(self.kind)
        self.badge = QLabel()
        self.badge.setObjectName("toolPageTouch")
        row.addWidget(self.badge)
        self.add_scope(bar)

    def _build_panels(self) -> None:
        self.start_panel = QFrame()
        self.start_panel.setObjectName("toolPageReadOnly")
        column = QVBoxLayout(self.start_panel)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(8)
        self.start_heading = heading("")
        self.start_note = note()
        column.addWidget(self.start_heading)
        column.addWidget(self.start_note)
        actions = QWidget()
        actions.setProperty("settingsTransparent", True)
        row = WrappingRowLayout(actions)
        row.setContentsMargins(0, 0, 0, 0)
        self.settings_button = self._button(words.PLEX_SIDECARS_OFF_BUTTON())
        self.settings_button.setProperty("kind", "primary")
        self.first_button = self._button("")
        self.library_button = self._button(words.PLEX_SIDECARS_OPEN_LIBRARY())
        self.about_button = self._button(words.PLEX_SIDECARS_OFF_HELP())
        self.about_button.setProperty("kind", "quiet")
        for button in (
            self.settings_button,
            self.first_button,
            self.library_button,
            self.about_button,
        ):
            row.addWidget(button)
        column.addWidget(actions)
        self.settings_button.clicked.connect(
            lambda: self.settings_requested.emit("plex_music_nfo_enabled")
        )
        self.first_button.clicked.connect(self._use_first)
        self.library_button.clicked.connect(self.library_requested)
        self.about_button.clicked.connect(lambda: self.help_requested.emit(self.help_topic))

        self.file_panel = QFrame()
        self.file_panel.setObjectName("toolPageWhy")
        column = QVBoxLayout(self.file_panel)
        column.setContentsMargins(14, 12, 14, 12)
        column.setSpacing(4)
        column.addWidget(heading(words.PLEX_SIDECARS_DESTINATION()))
        self.target_label = note()
        self.target_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.target_label.setAccessibleName(words.PLEX_SIDECARS_DESTINATION())
        column.addWidget(self.target_label)
        column.addSpacing(6)
        self.there_heading = heading(words.PLEX_SIDECARS_THERE_NOW())
        column.addWidget(self.there_heading)
        self.existing_label = note()
        column.addWidget(self.existing_label)
        self.replace_box = WrappingCheckBox()
        self.replace_box.setText(words.PLEX_SIDECARS_REPLACE())
        self.replace_box.setProperty("settingsTransparent", True)
        self.replace_box.toggled.connect(self._refresh_page)
        column.addWidget(self.replace_box)
        self.replace_note = note(words.PLEX_SIDECARS_REPLACE_NOTE())
        column.addWidget(self.replace_note)

        self.content = QWidget()
        column = QVBoxLayout(self.content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        views = QWidget()
        row = WrappingRowLayout(views)
        row.setContentsMargins(0, 0, 0, 0)
        self.view = SegmentedChoice(
            words.PLEX_SIDECARS_VIEW(),
            ((_FIELDS, words.PLEX_SIDECARS_FIELDS()), (_XML, words.PLEX_SIDECARS_XML())),
        )
        self.view.chosen.connect(lambda _view: self._refresh_page())
        row.addWidget(self.view)
        self.copy_button = self._button(words.PLEX_SIDECARS_COPY())
        self.copy_button.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(str(self._proposal.get("xml") or ""))
        )
        row.addWidget(self.copy_button)
        column.addWidget(views)
        self.table = QTableWidget(0, 4)
        self.table.setObjectName("plexSidecarFields")
        self.table.setAccessibleName(words.PLEX_SIDECARS_FIELDS())
        self.table.setHorizontalHeaderLabels(
            [
                words.PLEX_SIDECARS_FIELD(),
                words.PLEX_SIDECARS_NOW(),
                words.PLEX_SIDECARS_AFTER(),
                words.PLEX_SIDECARS_PLEX_SHOWS(),
            ]
        )
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setMinimumHeight(240)
        fit_table(self.table, TableFit(elastic={1: 9, 2: 9, 3: 8}, weights={1: 1, 2: 1, 3: 0.8}))
        column.addWidget(self.table, 1)
        self.xml_view = QPlainTextEdit()
        self.xml_view.setObjectName("plexSidecarXml")
        self.xml_view.setAccessibleName(words.PLEX_SIDECARS_XML())
        self.xml_view.setReadOnly(True)
        self.xml_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.xml_view.setTabChangesFocus(True)
        self.xml_view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.xml_view.setMinimumHeight(240)
        column.addWidget(self.xml_view, 1)
        self.field_note = note()
        column.addWidget(self.field_note)

        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        column.addWidget(self.start_panel, 0, Qt.AlignmentFlag.AlignTop)
        column.addWidget(self.file_panel)
        column.addWidget(self.content, 1)
        self.set_body(body)

    # The scope --------------------------------------------------------------------------------

    def open_for(
        self, path: Path | None, *, selected: int | None = None, first: Path | None = None
    ) -> None:
        """Show the sidecar of one track; without one, say that the page needs exactly one
        (``first`` of the ``selected`` tracks can then be used). A running write ends first."""

        if self.writing:
            self._waiting = None if path == self._path else (path, selected, first)
            return
        self._waiting = None
        self._path, self._first = path, first
        self._selected = (0 if path is None else 1) if selected is None else selected
        self._enabled = self._setting()
        self._start_again()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.library_selection is not None:
            paths = self.library_selection()
            path = paths[0] if len(paths) == 1 else None
            first = paths[0] if len(paths) > 1 else None
            if (path, first, len(paths)) != (self._path, self._first, self._selected):
                self.open_for(path, selected=len(paths), first=first)
                return
        if self._setting() != self._enabled and not self.writing:
            # Back from Settings with the setting turned on (or off).
            self._enabled = self._setting()
            self._start_again()

    @property
    def busy_step(self) -> bool:
        """Whether a step runs that the page has to wait for (a check can be dropped)."""

        return self._runner.busy and self._runner.phase != "check"

    @property
    def track(self) -> Path | None:
        return self._path

    @Slot()
    def _use_first(self) -> None:
        if self._first is not None and not self.busy_step:
            self._path, self._selected = self._first, 1
            self._start_again()

    @Slot()
    def _other_kind(self) -> None:
        self.kind.set_value(ARTIST if self.kind.value() == ALBUM else ALBUM)
        self._start_again()

    def _start_again(self) -> None:
        """Another file: nothing that was shown, ticked or written belongs to it."""

        self._written, self._plex_values = {}, {}
        self.bar.done.hide()
        self.outcome.show_outcome("")
        self._check()

    def _open_waiting(self) -> None:
        """The write ended: show the track that was opened meanwhile. The card still says how
        the write ended, and for which file."""

        if self._waiting is None or self.writing:
            return
        path, selected, first = self._waiting
        text, tone = self.outcome.message_label.text(), self.outcome.tone
        self.open_for(path, selected=selected, first=first)
        self.outcome.show_outcome(text, tone)

    def _file_words(self, path: object) -> str:
        """A sidecar's name, with its folder while the page is about to show another one."""

        file = Path(str(path))
        return file.name if self._waiting is None else str(Path(file.parent.name) / file.name)

    def _shown_now(self) -> object:
        return str(self._path), self.kind.value(), self._proposal.get("sha256")

    def _undo_target(self) -> object:
        return self._written.get("operation_id")

    # Checking: this only reads ------------------------------------------------------------------

    @Slot()
    def _check(self) -> None:
        self._proposal, self._problem = {}, ""
        self._runner.discard()
        # The tick belongs to the file that was shown, so a new check needs a new one.
        with QSignalBlocker(self.replace_box):
            self.replace_box.setChecked(False)
        if self._path is None or not self._enabled:
            self._refresh_page()
            return
        arguments = {"path": str(self._path), "kind": self.kind.value()}
        self._runner.replace_when_idle(
            lambda: self._start("check", "plex.nfo.audit", arguments, reads=True)
        )

    def _start(
        self, phase: str, operation: str, arguments: Document, *, reads: bool = False
    ) -> None:
        factory = self._factory

        def work(progress: Progress) -> Document:
            service = factory()
            if reads and isinstance(service, ToolServerService):
                # This window reads the file and Plex itself, also while another program writes.
                service = service._local
            return service.invoke(operation, arguments, controls=_ReadProgress(progress))

        self._read = (0, 0)
        self._runner.start(phase, work)
        self._refresh_page()

    @Slot(str, int, int, str)
    def _show_progress(self, phase: str, done: int, total: int, _message: str) -> None:
        """An artist's folder can hold hundreds of songs, and a plan reads each of them."""

        if phase == self._runner.phase:
            self._read = (done, total)
            if phase == "check":
                self.summary.note_label.setText(self._read_words())
            else:
                self._show_running()

    def _read_words(self) -> str:
        done, total = self._read
        return words.PLEX_SIDECARS_READ_COUNT(done=done, total=total) if total else ""

    # Writing ------------------------------------------------------------------------------------

    @property
    def _replaces(self) -> bool:
        return self._proposal.get("action") == "replace"

    def _write(self) -> None:
        """Plan the shown file; the plan is confirmed before anything is written."""

        if not self._proposal or self._runner.busy or self._path is None:
            return
        self._start(
            "plan",
            "plex.nfo.preview",
            {
                "path": str(self._path),
                "kind": self.kind.value(),
                "replace_existing": self.replace_box.isChecked(),
            },
        )

    def _confirm_plan(self, plan: Document) -> None:
        if any(
            plan.get(key) != self._proposal.get(key)
            for key in ("path", "action", "existing", "sha256")
        ):
            self._changed_since()
            return
        if not self.isVisible():
            # The plan ended while another page was open: ask nothing there.
            self.outcome.show_outcome(words.PLEX_SIDECARS_LEFT())
            return
        spec = self._write_spec(plan)
        if not self._confirm(self, spec):
            self.outcome.show_outcome(words.PLEX_SIDECARS_DECLINED())
            return
        if self.write_refused(
            "write a Plex sidecar", self._write, self.apply_button.text(), self._shown_now
        ):
            return
        self._start("write", "plex.nfo.execute", {"confirmation_id": str(plan["confirmation_id"])})

    def _write_spec(self, plan: Document) -> WriteConfirmationSpec:
        """The shared sidecar confirmation, with this page's title and what is there now."""

        from dataclasses import replace

        file = Path(str(plan["path"])).name
        spec = sidecar_preview_spec(plan)
        there = existing_values(self._proposal.get("existing_xml")) or {}
        after = sidecar_values(str(plan["xml"]))
        # Only what changes, also what leaves the file; the whole text is under More. A file with
        # the same fields in another layout lists them all.
        changes = tuple(
            ChangeRow("", sidecar_field_label(key), there.get(key), after.get(key))
            for key in dict.fromkeys((*after, *there))
            if there.get(key) != after.get(key)
        )
        title = (
            words.PLEX_SIDECARS_CONFIRM_REPLACE
            if plan["action"] == "replace"
            else words.PLEX_SIDECARS_CONFIRM_WRITE
        )(file=file)
        problems = list(spec.problems)
        if self._unreadable:
            problems.append(words.PLEX_SIDECARS_UNREADABLE_GOES())
        elif left := self._details_that_leave():
            problems.append(words.PLEX_SIDECARS_ALSO_LEAVES(n=left))
        return replace(
            spec,
            title=title,
            confirm_label=title,
            rows=changes or spec.rows,
            problems=tuple(problems),
        )

    @property
    def _unreadable(self) -> bool:
        """The folder has a file of that name, and it can't be read as a sidecar."""

        return self._replaces and existing_values(self._proposal.get("existing_xml")) is None

    def _details_that_leave(self) -> int:
        if not self._replaces:
            return 0
        return details_that_leave(self._proposal.get("existing_xml"), str(self._proposal["xml"]))

    def _changed_since(self) -> None:
        self.outcome.show_outcome(words.PLEX_SIDECARS_CHANGED_SINCE(), "danger")
        self._check()

    def _undo(self) -> None:
        written = self._written
        if not written or self._runner.busy:
            return
        if not self._confirm(self, sidecar_undo_spec(str(written["path"]))):
            return
        if self._written is not written or self.write_refused(
            "undo a Plex sidecar", self._undo, self.bar.undo_button.text(), self._undo_target
        ):
            return
        self._start("undo", "plex.nfo.undo", {"operation_id": written["operation_id"]})

    @Slot()
    def _ask_plex(self) -> None:
        """Compare what Plex shows with the written fields. This only reads."""

        if self._written and not self._runner.busy:
            self._start(
                "plex",
                "plex.nfo.check",
                {"operation_id": self._written["operation_id"]},
                reads=True,
            )

    # How a step ended ---------------------------------------------------------------------------

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        result = cast("Document", outcome)
        if phase == "check":
            self._proposal = result
            self._checked_at = datetime.now(UTC)
        elif phase == "plan":
            self._confirm_plan(result)
        elif phase == "write" and result.get("status") == "committed":
            self._written = result
            self._plex_values = {}
            self.bar.done.show()
            self.outcome.show_outcome(
                words.PLEX_SIDECARS_DONE(file=self._file_words(result["path"])), "ok"
            )
        elif phase == "undo" and result.get("status") == "undone":
            message = (
                words.PLEX_SIDECARS_UNDONE_REPLACED
                if result.get("action") == "replace"
                else words.PLEX_SIDECARS_UNDONE_NEW
            )
            self._start_again()
            self.outcome.show_outcome(message(file=self._file_words(result["path"])), "ok")
        elif phase == "plex":
            self._show_plex(result)
        else:
            # Never "nothing was written": the service gave another answer than it promises.
            self.outcome.show_outcome(words.PLEX_SIDECARS_UNSURE(), "danger")
            self._check()
        self._open_waiting()
        self._refresh_page()

    def _show_plex(self, result: Document) -> None:
        fields = list(result.get("fields") or ())
        self._plex_values = {str(row["field"]): row for row in fields}
        if result.get("status") != "checked" or not fields:
            self._plex_values = {}
            detail = str(result.get("message") or "")
            text = words.PLEX_SIDECARS_PLEX_NONE()
            self.outcome.show_outcome(f"{text}\n{detail}" if detail else text)
            return
        matched = sum(row["status"] == "matched" for row in fields)
        text = words.PLEX_SIDECARS_PLEX_COUNT(matched=matched, n=len(fields))
        names = [sidecar_field_label(row["field"]) for row in fields if row["status"] == "matched"]
        if names:
            text += " " + words.PLEX_SIDECARS_MATCHED_FIELDS(names=", ".join(names))
        self.outcome.show_outcome(
            f"{text} {words.PLEX_SIDECARS_PLEX_NOTE()}",
            "ok" if matched == len(fields) else "neutral",
        )

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if phase == "check":
            self._problem = message
        else:
            self.outcome.show_outcome(message, "danger")
        if phase in {"plan", "write"}:
            # The folder can be other than it was shown: read it again.
            self._check()
        self._open_waiting()
        self._refresh_page()

    # What the page shows ------------------------------------------------------------------------

    @Slot()
    def _refresh_page(self) -> None:
        if not hasattr(self, "plex_button"):
            return  # the first signals arrive while the page is built
        ready = self._enabled and self._path is not None
        self.scope.setVisible(ready)
        self.summary.setVisible(ready)
        self.bar.setVisible(ready)
        self.start_panel.setVisible(not ready)
        if not ready:
            self._show_start()
        proposal, busy = self._proposal, self._runner.busy
        self.file_panel.setVisible(ready and bool(proposal))
        self.content.setVisible(ready and bool(proposal))
        self.kind.setEnabled(not self.busy_step)
        self.replace_box.setEnabled(not self.busy_step)
        self._show_summary()
        self._show_file()
        self._show_running()
        self.bar.undo_button.setEnabled(not busy)
        self._show_bar(busy)
        self._show_steps()

    def _show_start(self) -> None:
        self.settings_button.setVisible(not self._enabled)
        self.about_button.setVisible(not self._enabled)
        self.first_button.setVisible(self._enabled and self._first is not None)
        self.library_button.setVisible(self._enabled)
        if not self._enabled:
            title, text = words.PLEX_SIDECARS_OFF(), words.PLEX_SIDECARS_OFF_NOTE()
        else:
            title = words.PLEX_SIDECARS_CHOOSE_ONE()
            text = (
                words.PLEX_SIDECARS_MANY_NOTE(n=self._selected)
                if self._selected > 1
                else words.PLEX_SIDECARS_CHOOSE_NOTE()
            )
        if self._first is not None:
            self.first_button.setText(
                words.PLEX_SIDECARS_USE_FIRST(track=self._first.stem).replace("&", "&&")
            )
        self.start_heading.setText(title)
        self.start_note.setText(text)

    def _show_summary(self) -> None:
        proposal = self._proposal
        track = "" if self._path is None else self._path.stem
        self.track_label.setText(words.PLEX_SIDECARS_FOR(track=track))
        self.track_label.setToolTip("" if self._path is None else str(self._path))
        # What was written is what is there now.
        action = "unchanged" if self._written and proposal else proposal.get("action")
        badge = {
            "create": words.PLEX_SIDECARS_NEW_FILE,
            "replace": words.PLEX_SIDECARS_REPLACES,
            "unchanged": words.PLEX_SIDECARS_CURRENT,
        }.get(str(action))
        self.badge.setText("" if badge is None else badge())
        self.badge.setVisible(badge is not None)
        file = Path(str(proposal.get("path") or "")).name
        check = self.summary.check_button
        check.setText(words.TOOL_PAGE_CHECK_AGAIN())
        check.setAccessibleName(check.text())
        check.setEnabled(not self._runner.busy)
        if self._problem:
            title, text = words.PLEX_PLAYLISTS_STOPPED(), self._problem
        elif not proposal:
            title, text = words.PLEX_SIDECARS_CHECKING(), self._read_words()
        else:
            title = {
                "create": lambda: words.PLEX_SIDECARS_READY_NEW(file=file),
                "replace": lambda: words.PLEX_SIDECARS_CHANGED_COUNT(n=self._changed_fields()),
                "unchanged": lambda: words.PLEX_SIDECARS_SAME_FIELDS(file=file),
            }[str(action)]()
            if self._unreadable and not self._written:
                title = words.PLEX_SIDECARS_UNREADABLE(file=file)
            text = words.PLEX_SIDECARS_NOTE(
                tracks=words.PLEX_SIDECARS_TRACKS(n=int(proposal["scope_track_count"])),
                when=ago(self._checked_at),
            )
        self.summary.headline_label.setText(title)
        self.summary.note_label.setText(text)

    def _changed_fields(self) -> int:
        """How many fields of the file get another value, appear or leave."""

        there = existing_values(self._proposal.get("existing_xml")) or {}
        after = sidecar_values(str(self._proposal["xml"]))
        return sum(there.get(key) != after.get(key) for key in {*there, *after})

    def _show_file(self) -> None:
        proposal = self._proposal
        if not proposal:
            return
        target = Path(str(proposal["path"]))
        existing = proposal.get("existing")
        self.target_label.setText(str(target))
        for part in (self.there_heading, self.existing_label):
            part.setVisible(not self._written)
        if existing is None:
            self.existing_label.setText(words.PLEX_SIDECARS_NOTHING_THERE(file=target.name))
        else:
            size, when = file_moment(existing)
            self.existing_label.setText(
                words.PLEX_SIDECARS_EXISTING(file=target.name, size=size, when=when)
            )
        self.replace_box.setVisible(self._replaces and not self._written)
        self.replace_note.setVisible(self._replaces and not self._written)
        fields = self.view.value() == _FIELDS
        self.table.setVisible(fields)
        self.xml_view.setVisible(not fields)
        self.copy_button.setVisible(not fields)
        xml = str(proposal["xml"])
        if self.xml_view.toPlainText() != xml:
            self.xml_view.setPlainText(xml)
        self._show_fields(xml, existing is not None and not self._written)

    def _show_fields(self, xml: str, exists: bool) -> None:
        after = sidecar_values(xml)
        there = existing_values(self._proposal.get("existing_xml")) if exists else None
        unread = exists and there is None
        before = there or {}
        rows: list[tuple[str, str | None, str | None]] = [
            (key, before.get(key), value) for key, value in after.items()
        ]
        # What another program wrote and BeatNeat doesn't: it leaves the file.
        rows += [(key, value, None) for key, value in before.items() if key not in after]
        self.table.setColumnHidden(1, not exists)
        self.table.setColumnHidden(3, not self._plex_values)
        self.table.setRowCount(len(rows))
        for index, (key, now, new) in enumerate(rows):
            cells = (
                sidecar_field_label(key),
                "—" if unread else self._value(now),
                words.PLEX_SIDECARS_SAME() if now == new else self._value(new),
                self._plex_words(key),
            )
            tips = (key, now or "", new or "", cells[3])
            for column, (text, tip) in enumerate(zip(cells, tips, strict=True)):
                cell = QTableWidgetItem(text)
                # Another program's text is shown as text, never read as markup.
                cell.setToolTip(f"<p>{escape(tip)}</p>" if tip else "")
                self.table.setItem(index, column, cell)
        self.table.resizeColumnToContents(0)
        left = 0 if unread or not exists else self._details_that_leave()
        lines = [words.PLEX_SIDECARS_NOT_READ() if unread else words.PLEX_SIDECARS_IMPORT_NOTE()]
        if left:
            lines.insert(0, words.PLEX_SIDECARS_ALSO_LEAVES(n=left))
        self.field_note.setText("\n".join(lines))

    @staticmethod
    def _value(value: str | None) -> str:
        if value is None:
            return words.PLEX_SIDECARS_NOT_THERE()
        return value if len(value) <= _MAX_VALUE else f"{value[:_MAX_VALUE]}…"

    def _plex_words(self, key: str) -> str:
        row = self._plex_values.get(key)
        if row is None:
            return ""
        if row["status"] == "matched":
            return words.PLEX_SIDECARS_PLEX_MATCHES()
        if row["status"] == "different":
            seen = row.get("observed")
            shown = ", ".join(map(str, seen)) if isinstance(seen, list) else str(seen or "")
            return words.PLEX_SIDECARS_PLEX_DIFFERENT(value=shown)
        return words.PLEX_SIDECARS_PLEX_MISSING()

    def _show_running(self) -> None:
        phase, line = self._runner.phase, self.run_line
        file = Path(str(self._proposal.get("path") or "")).name
        if phase == "write":
            title = words.PLEX_SIDECARS_WRITING(file=file)
        elif phase in _RUNNING:
            title = _RUNNING[phase]()
        else:
            line.hide()
            return
        # The write is one small file: it can't be stopped half-way.
        line.set_step(title, "", writes=phase in _WRITES)
        for button in (line.pause_button, line.continue_button, line.cancel_button):
            button.hide()
        done, total = self._read
        # All read: the file itself is written or checked, and that has no count.
        line.progress_bar.setRange(0, total if done < total else 0)
        line.progress_bar.setValue(done)
        line.progress_label.setText(self._read_words())
        line.show()

    def _show_bar(self, busy: bool) -> None:
        proposal, written = self._proposal, bool(self._written)
        action = proposal.get("action")
        why = ""
        if written or action == "unchanged":
            why = words.PLEX_SIDECARS_NOTHING_TO_WRITE()
        elif busy or not proposal:
            why = self._problem or words.PLEX_SIDECARS_WHY_CHECK()
        elif self._replaces and not self.replace_box.isChecked():
            why = words.PLEX_SIDECARS_WHY_TICK()
        self.bar.set_apply(
            words.PLEX_SIDECARS_WRITE(), why or words.PLEX_SIDECARS_WHY_WRITE(), enabled=not why
        )
        self.apply_button.setVisible(not written)
        file = Path(str(proposal.get("path") or "")).name
        text = ""
        if proposal and not written and action != "unchanged":
            text = (
                words.PLEX_SIDECARS_ONE_REPLACES if self._replaces else words.PLEX_SIDECARS_ONE
            )(file=file)
        self.bar.set_selection(text)
        self.other_button.setText(
            (
                words.PLEX_SIDECARS_MAKE_ARTIST
                if self.kind.value() == ALBUM
                else words.PLEX_SIDECARS_MAKE_ALBUM
            )()
        )
        self.other_button.setVisible(written or action == "unchanged")
        self.other_button.setEnabled(not busy)
        self.plex_button.setVisible(written)
        self.plex_button.setEnabled(not busy)

    def _show_steps(self) -> None:
        proposal, facts = self._proposal, {}
        if self._path is not None and self._enabled:
            facts[PAGE_SCOPE] = self._path.stem
        if proposal:
            facts[PAGE_CHECK] = words.PLEX_SIDECARS_TRACKS(n=int(proposal["scope_track_count"]))
            facts[PAGE_REVIEW] = words.PLEX_SIDECARS_FIELD_COUNT(
                n=len(sidecar_values(str(proposal["xml"])))
            )
        self.steps.set_facts(facts)
        phase = self._runner.phase
        if phase in _WRITES or phase == "plan":
            step = PAGE_APPLY
        elif self._written:
            step = PAGE_DONE
        elif proposal:
            step = PAGE_REVIEW
        elif self._path is not None and self._enabled:
            step = PAGE_CHECK
        else:
            step = PAGE_SCOPE
        self.steps.set_current(step, stopped=bool(self._problem) and step == PAGE_CHECK)

    def shutdown(self) -> None:
        self._runner.discard()


__all__ = ["ALBUM", "ARTIST", "PlexSidecarsPage", "existing_values", "file_moment"]
