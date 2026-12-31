"""Tools > Media servers > Kodi: Clean library and Cached pictures (0.8.63, one page since 0.9.9).

**Clean library.** Kodi's Clean removes every song whose file Kodi can't find, with its history, and
Kodi can't put a song back. So it runs only from here: **Check** previews the exact songs
(``media_servers.kodi.clean.preview``), or says why it is refused: a mapped folder that this
computer can't reach or that looks missing, a Kodi music source that does, songs outside the mapped
folders, or Kodi: Clean the library set to Never. Nothing is ticked at first. It is library-wide: a
part of the list can't be chosen, and the red button stays off until all are ticked. It asks for a
confirmation that names every song and has a check box; Clean then runs as a job in Activity, with
Pause, Continue and Cancel. The job looks again and refuses when the songs are not exactly those of
the check; the page says so, with **Check again** (``server_job_watch``).

A whole folder without a song on disk was deleted, or its drive is off. The page names the largest
five (``GoneFolders``), the red button waits until the person ticks that they were really deleted,
the question names them again, and the job gets exactly their names.

**Cached pictures** lists the pictures Kodi keeps for the songs and images of one folder, on one
Kodi or on all, and drops them, so Kodi reads the files again. Nothing is lost, so it asks nothing.

Both change Kodi's own library only, never a file. Their checks keep the list that is sent later, so
they go to whoever writes: this window, or the background server (as a run, with progress and Stop).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.server_checks import CLEAN_CHECK, PICTURES_CHECK
from beatneat.domain.listener_history import points_to_stars
from beatneat.ui import review_messages as words
from beatneat.ui.media_servers_page import (
    KODI_CLEAN,
    KODI_PICTURES,
    OUTSIDE,
    CheckControls,
    KodiTask,
    StartedJob,
    device_of,
    file_and_folder,
    kodi_said,
    was_stopped,
)
from beatneat.ui.path_words import path_end
from beatneat.ui.server_job_watch import JobEnd
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping, plural
from beatneat.ui.tool_left_open import UNREACHABLE
from beatneat.ui.tool_model import (
    ApplyOutcome,
    AuditOutcome,
    NextStep,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
    Why,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.ui.tool_run import ToolRunPage

# The folders that the page and the question name; the rest are counted.
NAMED_FOLDERS: Final = 5
CLEAN_PREVIEW: Final = "media_servers.kodi.clean.preview"
CLEAN: Final = "media_servers.kodi.clean"
COVERS_PREVIEW: Final = "media_servers.kodi.covers.preview"
COVERS: Final = "media_servers.kodi.covers.refresh"


def started_job(service: Any, operation: str, arguments: Mapping[str, Any]) -> str | None:
    """Start ``operation`` as a job of Activity: its run, "" when it did not start. None: this
    service has no jobs, so the caller runs the operation itself."""

    submit = getattr(service, "submit_operation_run", None)
    if not callable(submit):
        return None
    run = submit(operation, dict(arguments), transport="desktop")
    return str(run.get("run_id") or "") if isinstance(run, Mapping) else ""


def _ended(result: Mapping[str, Any], counted: str) -> ApplyOutcome:
    """What an operation that ran right here did: it counts what it says it changed, and an end
    that is not complete is a problem, in the operation's own words."""

    message = str(result.get("message") or "")
    complete = result.get("status") == "completed"
    count = int(result.get(counted) or 0)
    return ApplyOutcome(message, None, count, problems=() if complete else (message,))


def job_outcome(run_id: str, message: str) -> ApplyOutcome:
    """What the page says once a job was asked for. Nothing has changed yet, so it counts
    nothing. Activity has the job; the page says how it ends (``server_job_watch``)."""

    if not run_id:
        return ApplyOutcome(words.SERVERS_NOT_STARTED(), None)
    return ApplyOutcome(
        message,
        None,
        context=StartedJob(run_id),
        next_step=NextStep(words.SERVERS_OPEN_ACTIVITY(), "kodi_playlist_activity"),
    )


@dataclass(frozen=True, slots=True)
class _CleanScope:
    """Clean is device-wide even when the server returns only the first rows."""

    confirmation: str
    device: str
    keys: frozenset[str]
    count: int
    # The folders without a song on disk, the largest first, each with its number of songs. Kodi's
    # ``small`` ones had a few songs each; the Clean doesn't ask for their names.
    gone: tuple[tuple[str, int], ...] = ()
    small: tuple[tuple[str, int], ...] = ()

    def gone_lines(self) -> tuple[str, ...]:
        """These folders in words: the largest by name, and how many more (none: no words)."""

        named = self.gone[:NAMED_FOLDERS]
        more = len(self.gone) - len(named)
        return (
            *((words.KODI_FOLDERS_GONE(n=len(self.gone)),) if self.gone else ()),
            *(words.KODI_FOLDER_SONGS(folder=folder, n=songs) for folder, songs in named),
            *((words.KODI_FOLDERS_MORE(n=more),) if more else ()),
            *((self.small_line(),) if self.small else ()),
        )

    def small_line(self) -> str:
        """How many small folders are gone, and how many songs they had together."""

        said = words.KODI_FOLDERS_SMALLER if self.gone else words.KODI_FOLDERS_SMALL
        songs = words.KODI_SONG_COUNT(n=sum(songs for _folder, songs in self.small))
        return said(n=len(self.small), songs=songs)

    def every_folder(self) -> str:
        """All of them, one in a line."""

        return "\n".join(
            words.KODI_FOLDER_SONGS(folder=folder, n=songs)
            for folder, songs in (*self.gone, *self.small)
        )


@dataclass(frozen=True, slots=True)
class _GoneSong:
    scope: _CleanScope
    path: str
    last_played: str


class _KeptWords(dict[tuple[Any, Any], str]):
    """The plays and the rating that BeatNeat saves, in words: "12 plays · 4 stars". Songs share
    them, so a long list asks for each pair once."""

    def __missing__(self, key: tuple[Any, Any]) -> str:
        plays, rating = key
        parts = []
        if count := int(plays or 0):
            parts.append(words.KODI_PLAYS(n=count))
        stars = points_to_stars(float(rating)) if isinstance(rating, int | float) else None
        if stars is not None:
            parts.append(words.KODI_STARS(n=stars))
        self[key] = text = " · ".join(parts) or words.KODI_NO_HISTORY()
        return text


class GoneFolders(QWidget):
    """Above the list of a Clean: the folders without a song on disk, and the check box that says
    they were really deleted. Hidden while the listed check has none, or its Clean was sent."""

    def __init__(self, tool: KodiLibraryTool, page: ToolRunPage) -> None:
        super().__init__()
        self.setObjectName("kodiGoneFolders")
        self._tool, self._page = tool, page
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 0, 12, 0)
        column.setSpacing(4)
        self.folders = self._label("kodiGoneFolderList")
        self.folders.setProperty("tone", "danger")
        self.advice = self._label("kodiGoneFolderAdvice")
        self.show_small = QPushButton(words.KODI_FOLDERS_SHOW())
        self.show_small.setObjectName("kodiShowSmallFolders")
        self.show_small.setCheckable(True)
        self.show_small.toggled.connect(self.refresh)
        self.small = QPlainTextEdit()
        self.small.setObjectName("kodiSmallFolderList")
        self.small.setAccessibleName(words.KODI_FOLDERS_LIST())
        self.small.setReadOnly(True)
        self.small.setMaximumHeight(150)
        self.box = QCheckBox()
        self.box.setObjectName("kodiFoldersDeleted")
        self.box.toggled.connect(self._said)
        for widget in (self.folders, self.small, self.advice, self.box):
            column.addWidget(widget)
        column.insertWidget(1, self.show_small, 0, Qt.AlignmentFlag.AlignLeft)
        page.busy_changed.connect(self._later)
        page.audited.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _label(name: str) -> QLabel:
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setWordWrap(True)
        return label

    @Slot()
    def _later(self) -> None:
        """The page fills its list right after this signal."""

        self.box.setEnabled(not self._page.busy)
        QTimer.singleShot(0, self, self.refresh)

    @Slot()
    def refresh(self) -> None:
        scope = next(
            (
                row.payload.scope
                for row in self._page.rows
                if row.selectable and isinstance(row.payload, _GoneSong)
            ),
            None,
        )
        gone = scope.gone if scope is not None else ()
        small = scope.small if scope is not None else ()
        self.setVisible(bool(gone or small) and not self._tool.was_sent)
        if scope is None or not (gone or small):
            return
        self.show_small.setVisible(bool(small))
        self.small.setVisible(bool(small) and self.show_small.isChecked())
        self.small.setPlainText(
            "\n".join(words.KODI_FOLDER_SONGS(folder=folder, n=songs) for folder, songs in small)
        )
        self.box.setVisible(bool(gone))
        self.folders.setText("\n".join(scope.gone_lines()))
        self.advice.setText(words.KODI_DRIVE_OFF())
        self.box.setText(
            (words.KODI_FOLDER_DELETED if len(gone) == 1 else words.KODI_FOLDERS_DELETED)()
        )
        self.box.setAccessibleDescription(self.folders.text())
        blocked = self.box.blockSignals(True)
        self.box.setChecked(self._tool.deleted_in == scope.confirmation)
        self.box.blockSignals(blocked)
        self.box.setEnabled(not self._page.busy)

    @Slot(bool)
    def _said(self, deleted: bool) -> None:
        self._tool.say_deleted(self._page.rows, deleted)
        self._page._update()


class KodiLibraryTool(KodiTask):
    """Clean library."""

    key = "kodi_library"
    audit_key = CLEAN_CHECK
    task = KODI_CLEAN
    takes_all = words.KODI_CLEAN_ALL
    # The check keeps the list that Clean is confirmed with.
    audit_uses_writer = True
    description = words.KODI_CLEAN_START.text
    start_text = words.KODI_CLEAN_START.text
    touches = ("server", "no_undo")
    server_name = "Kodi"
    has_undo = False
    columns: tuple[str, ...] = (
        words.KODI_SONG.text,
        words.KODI_SONG_FOLDER.text,
        words.KODI_JOURNAL.text,
    )
    column_widths = (300, 380, 170)
    noun = "song"
    cancellable = True
    # Clean runs as a job in Activity: the page itself writes nothing to a file.
    apply_kind = "read"
    # 0.9.8: Clean removes songs from Kodi's library with no Undo: the red button.
    apply_style = "remove"

    def __init__(self, devices: Sequence[str] = ()) -> None:
        super().__init__(devices)
        self._total = 0
        # What a check without a list says ("" when it has one).
        self._why_empty = ""
        # The confirmation of the list whose gone folders the person says were really deleted.
        # Every new check forgets it, also one that fails and leaves the list as it was.
        self.deleted_in: str | None = None

    def result_note(self, page: ToolRunPage) -> GoneFolders:
        return GoneFolders(self, page)

    @property
    def was_sent(self) -> bool:
        return self._sent is not None

    def say_deleted(self, rows: Sequence[ToolRow], deleted: bool) -> None:
        scope = next((row.payload.scope for row in rows if row.selectable), None)
        self.deleted_in = scope.confirmation if deleted and scope is not None else None

    def _unanswered(self, scope: _CleanScope) -> bool:
        """Whether whole folders are gone and nobody said that they were deleted."""

        return bool(scope.gone) and self.deleted_in != scope.confirmation

    def apply_blocker(self, rows: Sequence[ToolRow], total: int) -> str:
        if why := super().apply_blocker(rows, total):
            return why
        ask = (
            bool(rows)
            and isinstance(rows[0].payload, _GoneSong)
            and self._unanswered(rows[0].payload.scope)
        )
        return words.KODI_DELETED_FIRST() if ask else ""

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        device = device_of(query)
        if not device:
            raise ValueError(words.KODI_DEVICE_FIRST())
        self._total, self._why_empty, self.deleted_in = 0, "", None
        progress(0, 0, "")
        # Every song, not the first ones: the confirmation has to name what can't come back.
        controls = CheckControls(progress, is_cancelled)
        result = service.invoke(
            CLEAN_PREVIEW, {"device": device, "every_song": True}, controls=controls
        )
        if was_stopped(result):
            return controls.stopped()
        status = result.get("status")
        if status == "not_answering":
            password = result.get("reason") == "credential_rejected"
            raise ValueError(kodi_said(str(result.get("message") or ""), password=password))
        device = str(result.get("device") or device)
        if status != "ready":
            refused = status == "refused"
            self._why_empty = words.KODI_CLEAN_REFUSED() if refused else ""
            reasons = result.get("reasons") or [result.get("message") or ""]
            if refused and (renamed := entries(result.get("renamed"))):
                note = words.KODI_SCAN_FIRST(
                    n=len(renamed), gone=int(result.get("gone_count") or 0)
                )
                if len(reasons) > 1:
                    note += " " + " ".join(str(reason) for reason in reasons[1:])
                rows = []
                kept = _KeptWords()
                for index, line in enumerate(renamed):
                    old = str(line["file"])
                    candidates = tuple(str(path) for path in line["candidates"])
                    history = mapping(line.get("history"))
                    rows.append(
                        ToolRow(
                            str(index),
                            (
                                file_and_folder(old)[0],
                                " · ".join(candidates),
                                kept[history.get("plays"), history.get("rating")],
                            ),
                            "",
                            selectable=False,
                            starts_unchecked=True,
                            unsolved=True,
                            tooltip="\n".join((old, *candidates)),
                            payload=(old, candidates),
                        )
                    )
                return self.ended(
                    AuditOutcome(
                        tuple(rows),
                        "Clean is refused",
                        note,
                        0,
                        read=int(result.get("listed") or 0),
                    ),
                    unsolved=len(rows),
                )
            return self.ended(
                AuditOutcome(
                    (),
                    # The saved record of the last check stays in English.
                    "Clean is refused" if refused else "Nothing to clean",
                    " ".join(str(reason) for reason in reasons)
                    if refused
                    else words.KODI_CLEAN_READ(device=device),
                    0,
                ),
                # Nobody can tell which of its songs are gone (at least one library is unread).
                unread={"refused": max(int(result.get("listed") or 0), 1)} if refused else None,
            )
        lines = entries(result.get("lines"))
        count = int(result.get("count", len(lines)))
        confirmation = result.get("confirmation_id")
        keys = tuple(str(line.get("songid")) for line in lines)
        listed = frozenset(keys)
        if (
            not isinstance(confirmation, str)
            or not confirmation.strip()
            or count != len(lines)
            or len(listed) != len(keys)
        ):
            raise ValueError(words.SERVERS_CHECK_AGAIN())
        gone, small = (
            tuple((str(item.get("folder")), int(item.get("songs") or 0)) for item in entries(found))
            for found in (
                result.get("gone_folders"),
                mapping(result.get("small_folders")).get("folders"),
            )
        )
        scope = _CleanScope(confirmation, device, listed, count, gone, small)
        self._sent = None
        kept = _KeptWords()
        self._total = count
        from beatneat.ui.messages_tools_plex import SERVERS_KODI_MOVES

        note = (
            f"{words.KODI_CLEAN_READ(device=device)} {words.KODI_CLEAN_HOW()} "
            + SERVERS_KODI_MOVES()
        )
        return self.ended(
            AuditOutcome(
                tuple(
                    self._row(key, scope, line, kept) for key, line in zip(keys, lines, strict=True)
                ),
                f"{plural(count, 'song')} to remove",
                note,
                count,
            )
        )

    @staticmethod
    def _row(key: str, scope: _CleanScope, line: Mapping[str, Any], kept: _KeptWords) -> ToolRow:
        path = str(line.get("file") or "")
        name, folder = file_and_folder(path)
        history = mapping(line.get("history"))
        return ToolRow(
            key,
            (name, path_end(folder), kept[history.get("plays"), history.get("rating")]),
            "",
            starts_unchecked=True,  # there is no Undo: the person ticks it
            tooltip=path,
            payload=_GoneSong(scope, path, str(history.get("last_played") or "")),
        )

    def found_text(self, found: int) -> str:
        return words.KODI_GONE(n=found) if found else self._why_empty or words.KODI_GONE_NONE()

    def open_text(self, found: int, _checked: int, _left: str) -> str:
        return self.found_text(found)  # "Clean can't run now": the reasons stand below

    def why(self, row: ToolRow) -> Why:
        if not isinstance(row.payload, _GoneSong):
            old, candidates = row.payload
            return Why(
                title=row.cells[0],
                path=old,
                text=words.KODI_POSSIBLE_MOVE(),
                facts=tuple((words.KODI_NEW_PATH(), path) for path in candidates),
            )
        song: _GoneSong = row.payload
        facts = [(words.KODI_JOURNAL(), row.cells[2])]
        if song.last_played:
            facts.append((words.KODI_LAST_PLAYED(), song.last_played))
        return Why(
            title=row.cells[0],
            path=song.path,
            text=words.KODI_WHY_GONE(),
            facts=tuple(facts),
            note=words.KODI_WHY_GONE_NOTE(),
        )

    def apply_label(self, count: int) -> str:
        # Whatever is ticked: Kodi removes them all.
        return words.KODI_CLEAN_APPLY(n=self._total or count)

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del service, query
        first = rows[0].payload.scope if rows and isinstance(rows[0].payload, _GoneSong) else None
        if first is None:
            return PreviewOutcome(None, 0, words.SERVERS_CHECK_AGAIN())
        if first.confirmation == self._sent:
            return PreviewOutcome(None, 0, words.SERVERS_SENT())
        # The table supplies rows in display order. Require every listed song exactly
        # once from this check, independently of sorting and the device-wide total.
        if (
            len(rows) != len(first.keys)
            or {row.key for row in rows} != first.keys
            or any(row.payload.scope is not first or not row.selectable for row in rows)
        ):
            return PreviewOutcome(None, 0, words.KODI_CLEAN_ALL())
        if self._unanswered(first):
            return PreviewOutcome(None, 0, words.KODI_DELETED_FIRST())
        spec = WriteConfirmationSpec(
            title=words.EFFECT_TITLE(n=first.count),
            kind="remove",
            eyebrow=words.EFFECT_SCOPE(),
            scope=first.device,
            summary=words.KODI_CLEAN_SUMMARY(n=first.count, device=first.device),
            rows=tuple(
                ChangeRow(
                    row.cells[0],
                    words.KODI_HISTORY(),
                    row.cells[2],
                    words.TOOL_SERVERAUDIT_REMOVED(),
                    tooltip=row.tooltip,
                )
                for row in rows
            ),
            problems=first.gone_lines(),
            # The line of the smaller folders opens the list of them all.
            details_problem=first.small_line() if first.small else "",
            extra_details=first.every_folder(),
            extra_details_name=words.KODI_FOLDERS_LIST(),
            steps=(words.EFFECT_CHECK(), words.KODI_CLEAN_STEP()),
            unchanged=(words.EFFECT_FILES(),),
            reversibility=words.KODI_CLEAN_NO_UNDO(),
            no_undo=True,
            required_acknowledgement=words.KODI_CLEAN_TICK(),
        )
        return PreviewOutcome(
            spec,
            first.count,
            words.KODI_CLEAN_SUMMARY(n=first.count, device=first.device),
            context=first,
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        del progress
        scope = preview.context
        if preview.spec is None or not isinstance(scope, _CleanScope):
            return ApplyOutcome(words.SERVERS_CHECK_AGAIN(), None)
        arguments: dict[str, Any] = {"confirmation_id": scope.confirmation}
        if scope.gone:
            # Exactly the folders of the question. The Clean refuses any other list.
            arguments["deleted_folders"] = [folder for folder, _songs in scope.gone]
        started = started_job(service, CLEAN, arguments)
        if started is None:
            return _ended(service.invoke(CLEAN, arguments), "removed")
        if started:
            self._sent = scope.confirmation
        return job_outcome(started, words.KODI_CLEAN_STARTED())

    def job_ended(self, page: ToolRunPage, run: Mapping[str, Any]) -> JobEnd:
        result = mapping(run.get("result"))
        if run.get("status") == "completed" and result.get("status") == "completed":
            return JobEnd(words.KODI_CLEAN_DONE(n=int(result.get("removed") or 0)), "ok")
        return super().job_ended(page, run)

    def undo(self, _service: Any, _operation_id: str) -> str:
        return words.KODI_CLEAN_NO_UNDO()

    def undo_spec(self, _outcome: ApplyOutcome) -> WriteConfirmationSpec:
        raise ValueError(words.KODI_CLEAN_NO_UNDO())

    def choose(self, _service: Any, _row: ToolRow, _value: str) -> str:
        return words.KODI_CLEAN_ALL()


def _unread_words(item: Mapping[str, Any]) -> str:
    """What a check of the cached pictures did not look at, and why."""

    if item.get("reason") == "folder_unread":
        return words.KODI_PICTURES_FOLDER()
    if item.get("reason") == "too_many_files":
        return words.KODI_PICTURES_LIMIT(n=int(item.get("limit") or 0))
    return words.KODI_PICTURES_SILENT(
        device=str(item.get("device") or "Kodi"), reason=str(item.get("message") or "")
    )


@dataclass(frozen=True, slots=True)
class _CachedScope:
    confirmation: str
    count: int


@dataclass(frozen=True, slots=True)
class _CachedFile:
    scope: _CachedScope
    path: str
    pictures: int = 0


class KodiCachedPicturesTool(KodiTask):
    needs_folder = True
    """Cached pictures. It shares the key of Kodi library, whose second task it was."""

    key = "kodi_library"
    audit_key = PICTURES_CHECK
    task = KODI_PICTURES
    takes_all = words.KODI_PICTURES_ALL
    audit_uses_writer = True  # as in Clean library
    description = words.KODI_PICTURES_START.text
    start_text = words.KODI_PICTURES_START.text
    touches = ("server", "no_undo")
    server_name = "Kodi"
    has_undo = False
    columns: tuple[str, ...] = (
        words.KODI_FILE.text,
        words.KODI_DEVICE.text,
        words.KODI_PICTURES_CHANGE.text,
    )
    change_column = words.KODI_PICTURES_CHANGE.text
    column_widths = (340, 180, 240)
    noun = "file"
    cancellable = True
    apply_kind = "read"
    every_device = True
    # What an empty list says ("": Kodi keeps no picture).
    _why_empty = ""
    other_filters = (
        ToolFilter(
            "folder",
            words.KODI_FOLDER.text,
            placeholder=words.KODI_FOLDER_HINT.text,
            tooltip=words.KODI_FOLDER_TIP.text,
            browse="folder",
        ),
    )

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        folder = str(mapping(query).get("folder") or "").strip()
        if not folder:
            raise ValueError(words.SERVERS_FOLDER_NEEDED())
        device = device_of(query)
        self._why_empty = ""
        progress(0, 0, "")
        controls = CheckControls(progress, is_cancelled)
        result = service.invoke(
            COVERS_PREVIEW,
            {**({"device": device} if device else {}), "folder": folder},
            controls=controls,
        )
        if was_stopped(result):
            return controls.stopped()
        # What wasn't looked at is named; the pictures of the other devices are listed.
        left = entries(result.get("not_checked"))
        said = [_unread_words(item) for item in left]
        reasons = Counter(str(item.get("reason")) for item in left)
        if result.get("status") in {"not_answering", "not_checked"}:
            reason = " ".join(said) if left else str(result.get("message") or "")
            if result.get("status") == "not_checked":
                raise ValueError(reason)
            password = reasons.total() > 0 and reasons.keys() == {"credential_rejected"}
            raise ValueError(kodi_said(reason, password=password))
        devices = reasons.total() - reasons["folder_unread"] - reasons["too_many_files"]
        silent = reasons["not_answering"] + reasons["credential_rejected"]
        if devices and devices == reasons.total():
            self._why_empty = words.KODI_PICTURES_REST()
        lines = entries(result.get("lines"))
        confirmation = result.get("confirmation_id")
        if lines and (not isinstance(confirmation, str) or not confirmation.strip()):
            raise ValueError(words.SERVERS_CHECK_AGAIN())
        scope = _CachedScope(str(confirmation or ""), len(lines))
        self._sent = None
        return self.ended(
            AuditOutcome(
                tuple(self._row(scope, line) for line in lines),
                # The saved record of the last check stays in English.
                f"Kodi keeps pictures of {plural(len(lines), 'file')}"
                if lines
                else "Kodi keeps no picture of this folder",
                " ".join(
                    (
                        *said,
                        *((words.KODI_PICTURES_HOW(),) if lines else ()),
                        words.KODI_PICTURES_NEW(),
                    )
                ),
                len(lines),
            ),
            unread={
                UNREACHABLE: silent,
                OUTSIDE: reasons["not_mapped"],
                "other": devices - silent - reasons["not_mapped"] + reasons["folder_unread"],
                "limit": sum(
                    int(item.get("count") or 0) - int(item.get("limit") or 0)
                    for item in left
                    if item.get("reason") == "too_many_files"
                ),
            },
        )

    @staticmethod
    def _row(scope: _CachedScope, line: Mapping[str, Any]) -> ToolRow:
        path, pictures = str(line.get("file") or ""), len(line.get("textures") or ())
        return ToolRow(
            f"{line.get('device', '')}:{line.get('n')}",
            (
                file_and_folder(path)[0],
                str(line.get("device") or "Kodi"),
                words.KODI_DROPS(n=pictures),
            ),
            "",
            starts_unchecked=True,  # Kodi can't put a picture back: it reads the file again
            tooltip=path,
            payload=_CachedFile(scope, path, pictures),
        )

    def found_text(self, found: int) -> str:
        if found:
            return words.KODI_PICTURES_FOUND(n=found)
        return self._why_empty or self.nothing_found(words.KODI_PICTURES_NONE)

    def why(self, row: ToolRow) -> Why:
        return Why(
            title=row.cells[0],
            path=row.payload.path,
            text=words.KODI_WHY_PICTURE(),
            facts=((words.KODI_DEVICE(), row.cells[1]),),
        )

    def apply_label(self, count: int) -> str:
        return words.KODI_PICTURES_ASK(n=count)

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del service, query
        first = rows[0].payload.scope if rows and isinstance(rows[0].payload, _CachedFile) else None
        if first is None or any(row.payload.scope is not first for row in rows):
            return PreviewOutcome(None, 0, words.SERVERS_CHECK_AGAIN())
        if first.confirmation == self._sent:
            return PreviewOutcome(None, 0, words.SERVERS_SENT())
        # The confirmation holds every file of the check: a part of them can't be sent.
        if len({row.key for row in rows}) != first.count:
            return PreviewOutcome(None, 0, words.KODI_PICTURES_ALL())
        devices = ", ".join(dict.fromkeys(row.cells[1] for row in rows))
        title = words.KODI_PICTURES_APPLY(n=first.count)
        # It writes no file, so it isn't red like Clean: Kodi reads the pictures again.
        spec = WriteConfirmationSpec(
            title=title,
            confirm_label=title,
            kind="change",
            eyebrow=words.EFFECT_SCOPE(),
            scope=devices,
            summary=words.KODI_PICTURES_SUMMARY(n=first.count, device=devices),
            rows=tuple(
                ChangeRow(
                    f"{row.cells[0]} \u00b7 {row.cells[1]}",
                    words.KODI_PICTURES(),
                    f"{row.payload.pictures:,}",
                    row.cells[2],
                    tooltip=row.tooltip,
                )
                for row in rows
            ),
            item_heading=words.KODI_FILE(),
            steps=(
                words.KODI_DROPS(n=sum(row.payload.pictures for row in rows)),
                words.KODI_PICTURES_NEW(),
            ),
            unchanged=(words.EFFECT_FILES(),),
            reversibility=words.KODI_PICTURES_NO_UNDO(),
            no_undo=True,
            required_acknowledgement=words.ALBUM_DUPLICATES_ACCEPT(),
        )
        ready = words.TOOL_KODI_DROP(n=first.count)
        return PreviewOutcome(spec, first.count, ready, context=first.confirmation)

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        del progress
        if preview.spec is None or not isinstance(preview.context, str):
            return ApplyOutcome(words.SERVERS_CHECK_AGAIN(), None)
        arguments = {"confirmation_id": preview.context}
        started = started_job(service, COVERS, arguments)
        if started is None:
            return _ended(service.invoke(COVERS, arguments), "done_count")
        if started:
            self._sent = preview.context
        return job_outcome(started, words.KODI_PICTURES_STARTED())

    def job_ended(self, page: ToolRunPage, run: Mapping[str, Any]) -> JobEnd:
        end = super().job_ended(page, run)
        if end.tone != "ok":
            return end
        removed = int(mapping(run.get("result")).get("removed") or 0)
        return replace(end, text=words.KODI_PICTURES_DONE(n=removed))

    def undo(self, _service: Any, _operation_id: str) -> str:
        return words.KODI_PICTURES_NO_UNDO()

    def undo_spec(self, _outcome: ApplyOutcome) -> WriteConfirmationSpec:
        raise ValueError(words.KODI_PICTURES_NO_UNDO())

    def choose(self, _service: Any, _row: ToolRow, _value: str) -> str:
        return words.KODI_PICTURES_ALL()


__all__ = ["KodiCachedPicturesTool", "KodiLibraryTool", "job_outcome", "started_job"]
