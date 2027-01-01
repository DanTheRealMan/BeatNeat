"""Tools > Audio files > Compare with backup copies: its adapter on the shared tool page.

* **Check** runs ``library.backup_compare.audit`` (read-only) off the GUI thread: every audio
  file of each mirror folder is looked for in the Library, and each missing, changed or emptied
  file gets its class. "Run a Library manifest check first" runs ``library.manifest.check``
  before it; the latest check's findings join the list either way. Pause keeps what was found and
  Continue goes on from the first file not compared (the operation keeps a paused comparison, and
  starts it over when a file came or went meanwhile); Cancel forgets the place.
* **The answer first** (0.9.10): ``ui/backup_compare_answer.py`` stands above the table. It shows
  the missing files by album, or an all-clear, and the table of files one click deeper.
* **Review**: a row a recovery copy can bring back is selectable. Missing files are ticked, the
  ones BeatNeat removed on purpose wait for the person's choice.
* **Apply** plans the restore through the recovery's own restore
  (``library.recovery.restore.preview`` with the rows' removal ids), asks once and runs
  ``library.recovery.restore.execute`` (each copy verified, never over a file, Plex synchronized).
  Only the restored files are compared again (``IntegrityOperations.backup_compare_again``).
* **Undo** (0.9.10) checks first (``library.recovery.restore.undo.preview``): the confirmation
  names the files that go back to the recovery folder and those that stay, with the reason. The
  files that were not undone stay listed on the page. *Undo the latest restore…* in the More menu
  does the same after the page was closed.
"""

from __future__ import annotations

import errno
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Any, ClassVar, Final

from beatneat.application import backup_comparison as comparison
from beatneat.application.backup_comparison import CLASS_LABELS, MATCHED_AT_LEAST
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.restored_file import shown_notices
from beatneat.messages import Catalog, Message, display_date, using_catalog
from beatneat.ui import messages_pages as pages
from beatneat.ui import messages_tools_audio as audio_words
from beatneat.ui import review_messages as words
from beatneat.ui.audio_problems import audio_problem
from beatneat.ui.backup_compare_answer import (
    BEFORE,
    MISSING,
    REMOVED,
    UNREAD,
    BackupAnswer,
    BackupFacts,
    ListedAnswer,
    UndoLeft,
    WrongFolder,
    album_folder,
    backup_copies,
    manifest_facts,
    unread_words,
)
from beatneat.ui.changed_files_results import size_text
from beatneat.ui.playlist_file_confirmation import (
    playlist_removal_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.selection_tools import FileSelection
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_left_open import UNREACHABLE, UNREADABLE, LeftOpen
from beatneat.ui.tool_model import Why
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    RowText,
    ToolAction,
    ToolFilter,
    ToolOption,
    ToolRow,
)
from beatneat.ui.tool_server_service import start_run
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.ui.tool_run import ToolRunPage

# The rows one audit lists at most (pages of the kept report).
MAX_ROWS: Final = 20_000
# Why a check left something open, beside the shared reasons.
_EMPTY_FOLDER: Final = "empty_folder"
_EMPTY_COPY: Final = "empty_copy"
_LINK: Final = "link"
_NO_ORIGINAL: Final = "no_original"
_NO_BACKUP: Final = "no_backup"
_WRONG_FOLDER: Final = "wrong_folder"
_BEFORE_FIRST_SCAN: Final = "before_first_scan"
_PAGE: Final = 1_000
# Reasons shown on the page when files of a restore did not come back.
_REASONS: Final = 8
_UNKNOWN: Final = "unknown_operation_ids"
_SYSTEM_ERROR: Final = re.compile(
    r"\A\[(?P<kind>Errno|WinError) (?P<code>\d+)\] (?P<reason>[^:]*)", re.IGNORECASE
)
# What the library database says holds its own SQL.
_DATABASE_ERROR: Final = re.compile(r"\[SQL:|sqlalche\.me/", re.IGNORECASE)
_SYSTEM_REASONS: Final = {
    ("errno", errno.ENOSPC): words.BACKUPS_DISK_FULL,
    ("winerror", 39): words.BACKUPS_DISK_FULL,
    ("winerror", 112): words.BACKUPS_DISK_FULL,
    ("errno", errno.EPERM): words.BACKUPS_NO_ACCESS,
    ("errno", errno.EACCES): words.BACKUPS_NO_ACCESS,
    ("winerror", 5): words.BACKUPS_NO_ACCESS,
    ("winerror", 32): words.BACKUPS_NO_ACCESS,
    ("winerror", 33): words.BACKUPS_NO_ACCESS,
}
_UNDO_REFUSED: Final = re.compile(
    r"\AUndo refused(?: because|[:.])? *(?P<reason>.+)", re.IGNORECASE | re.DOTALL
)
_UNDO_LATEST: Final = "undo_latest"
_UNDO_OPERATION: Final = "library.recovery.restore.undo.execute"

_KINDS: Final = {
    "missing": words.TOOL_META_MISSING,
    "changed": words.TOOL_META_KIND_CHANGED,
    "zero_length": words.TOOL_META_KIND_EMPTY,
    "unreadable": words.BACKUPS_UNREAD,
}
_RECOVERY: Final = {
    "present": words.TOOL_META_RECOVERY_PRESENT,
    "changed": words.TOOL_META_RECOVERY_CHANGED,
    "missing": words.TOOL_META_RECOVERY_MISSING,
    "recycle_bin": words.TOOL_META_RECOVERY_BIN,
    "none": words.TOOL_META_RECOVERY_NONE,
}
RECOVERY_LABELS: Final[dict[str, str]] = {key: value.text for key, value in _RECOVERY.items()}
_NOTES: Final = {
    comparison.CHANGED_SINCE_NOTE: words.BACKUPS_NOTE_SINCE,
    comparison.SMALLER_NOTE: words.BACKUPS_NOTE_SMALLER,
    comparison.SOUND_NOTE: words.BACKUPS_NOTE_SOUND,
    comparison.TAKEN_NOTE: words.BACKUPS_NOTE_TAKEN,
    comparison.OTHER_KIND_NOTE: words.BACKUPS_NOTE_OTHER_KIND,
    comparison.KEPT_CHANGED_NOTE: words.BACKUPS_NOTE_KEPT_CHANGED,
    comparison.BOTH_EMPTY_NOTE: words.BACKUPS_NOTE_BOTH_EMPTY,
    comparison.EMPTY_COPY_NOTE: words.BACKUPS_NOTE_NOT_READ,
    comparison.UNREAD_FILE_NOTE: words.BACKUPS_NOTE_NOT_READ,
    comparison.UNPROVEN_NOTE: words.BACKUPS_NOTE_NO_ORIGINAL,
    comparison.KEPT_UNPROVEN_NOTE: words.BACKUPS_NOTE_KEPT_UNPROVEN,
    comparison.UNREAD_FOLDER_NOTE: words.BACKUPS_NOTE_NOT_READ,
} | {
    message.text: message
    for message in (
        words.BACKUPS_COPY_ONLY,
        words.BACKUPS_COPY_DIFFERS,
        words.TOOL_META_NOTE_POORER,
        words.TOOL_META_NOTE_LOST,
        words.TOOL_META_NOTE_NONE,
        words.TOOL_META_NOTE_REMOVED,
        words.TOOL_META_NOTE_BEFORE,
        words.TOOL_META_NOTE_UNRECORDED,
        words.TOOL_META_NOTE_EMPTY,
        words.TOOL_META_NOTE_UNSCANNED,
        words.TOOL_META_NOTE_CHANGED,
        words.TOOL_META_NOTE_LATER,
    )
}


# The same notes for a song that was like that before BeatNeat changed it (``size_before``).
_NOTES_BEFORE: Final = {
    comparison.SMALLER_NOTE: words.BACKUPS_NOTE_SMALLER_BEFORE,
    comparison.SOUND_NOTE: words.BACKUPS_NOTE_SOUND_BEFORE,
}


def _mapping(value: object) -> Mapping[str, Any]:
    if type(value) is dict:  # nearly always, and asked for every row of a long list
        return value
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun if count == 1 else noun + 's'}"


def _class_match(row: ToolRow, value: str) -> bool:
    # The window counts every row for every chip, so this asks as little as it can.
    item = row.payload
    return not value or (type(item) is dict and item.get("class") == value)


def _name(path: object) -> str:
    return PureWindowsPath(str(path or "")).name


def _folded(path: object) -> str:
    return str(PureWindowsPath(str(path or ""))).casefold() if path else ""


def _recovery(item: Mapping[str, Any]) -> str:
    return str(item.get("recovery") or "none") if item.get("removal") else "none"


def _removed(item: Mapping[str, Any]) -> str:
    """When and by what a song was removed in BeatNeat ("": it was not)."""

    removal = _mapping(item.get("removal")) if item.get("class") == REMOVED else {}
    if not (when := _day(removal.get("occurred_at"))):
        return ""
    return {
        "unreadable": words.BACKUPS_NOW_UNREADABLE,
        "duplicate": words.BACKUPS_NOW_DUPLICATE,
    }.get(str(removal.get("reason")), words.BACKUPS_NOW_DELETED)(when=when)


def _comes_back(item: Mapping[str, Any]) -> str:
    """Whether the file can come back, or who still has it."""

    if item.get("class") == UNREAD:
        return words.BACKUPS_NOT_KNOWN()
    if item.get("restore_operation_id"):
        return words.BACKUPS_CAN()
    if item.get("removal") and not (
        item.get("class") == REMOVED
        and item.get("mirror_path")
        and _recovery(item) in ("changed", "missing", "none")
    ):
        return _RECOVERY.get(_recovery(item), words.TOOL_META_RECOVERY_NONE)()
    if not item.get("mirror_path") or item.get("mirror_size") is None:
        return words.BACKUPS_NO_COPY()
    if item.get("kind") == "changed":
        return words.BACKUPS_COPY_DIFFERS()
    return words.BACKUPS_COPY_ONLY()


def _row_text(row: ToolRow) -> RowText:
    """A row's cells, why it is listed and its tip, in the language in use. Only the built-in
    labels and complete stock findings are translated."""

    item = _mapping(row.payload)
    path = str(item.get("library_path") or "")
    kind = str(item.get("kind") or "")
    named = _KINDS.get(kind)
    stock = str(item.get("note") or "")
    note = _NOTES.get(stock)
    if item.get("size_before") is not None:
        note = _NOTES_BEFORE.get(stock, note)
    cells = (
        _name(path),
        album_folder(path).name,
        _removed(item) or (named() if named else kind),
        _comes_back(item),
    )
    tip = path
    if item.get("mirror_path"):
        tip += "\n" + words.TOOL_META_BACKUP_PATH(path=str(item["mirror_path"]))
    if item.get("current_path"):
        tip += "\n" + words.TOOL_META_KEPT_PATH(path=str(item["current_path"]))
    return cells, note() if note else stock, tip


def _apart(size: int, copy_size: int) -> str:
    """A size, and how much it is away from the backup copy's."""

    apart = size_text(abs(size - copy_size))
    if size < copy_size:
        return words.BACKUPS_WHY_LESS(size=size_text(size), less=apart)
    if size > copy_size:
        return words.BACKUPS_WHY_MORE(size=size_text(size), more=apart)
    return size_text(size)


def _unread_reason(item: Mapping[str, Any]) -> str:
    """Why a folder, file or link of a backup copy was not compared (see ``reason_words``)."""

    problem = str(item.get("problem") or "")
    if item.get("note") == comparison.EMPTY_COPY_NOTE:
        return _EMPTY_COPY
    known = {
        "backup": UNREACHABLE,
        "library": UNREACHABLE,
        "nothing": _EMPTY_FOLDER,
        _NO_BACKUP: _NO_BACKUP,
        comparison.LINK: _LINK,
        comparison.NO_ORIGINAL: _NO_ORIGINAL,
        comparison.KEPT_UNPROVEN: comparison.KEPT_UNPROVEN,
    }
    return known.get(problem, UNREADABLE)


def _read_words(facts: BackupFacts) -> str:
    return words.BACKUPS_READ(n=facts.listed, copies=words.BACKUPS_COPIES(n=facts.copies))


def _reasons(files: Sequence[Mapping[str, Any]]) -> tuple[tuple[str, str], ...]:
    return tuple(
        (_name(item.get("path")), audio_problem(str(item.get("message") or ""))) for item in files
    )


def _refused(plan: Mapping[str, Any], preview: PreviewOutcome) -> UndoLeft:
    """The files of an Undo that can't start. Those of one that can stand in its question."""

    return UndoLeft(_reasons(_entries(plan.get("refused")))) if preview.spec is None else UndoLeft()


def plain_reason(message: object) -> str:
    """A restore's reason without the codes of the operating system or the journal's name of a
    restore ("Undo")."""

    text = str(message or "").strip()
    if _DATABASE_ERROR.search(text):
        full = "disk is full" in text.casefold()
        return (words.BACKUPS_DISK_FULL if full else words.BACKUPS_NOT_RECORDED)()
    if found := _SYSTEM_ERROR.match(text):
        known = _SYSTEM_REASONS.get((found["kind"].casefold(), int(found["code"])))
        if known is not None:
            return known()
        text = found["reason"].strip().rstrip(".") + "."
    if found := _UNDO_REFUSED.match(text):
        text = found["reason"]
        text = text[:1].upper() + text[1:]
    return audio_problem(text) or words.BACKUPS_NO_REASON()


def _failure(item: Mapping[str, Any]) -> str:
    """Why one file did not come back."""

    return words.BACKUPS_NOT_UNDONE_ROW(
        file=_name(item.get("path")), reason=plain_reason(item.get("message") or item.get("code"))
    )


def _why_not(item: Mapping[str, Any]) -> str:
    """Why a restore's plan leaves one file out."""

    reason = plain_reason(item.get("message") or item.get("code"))
    if item.get("carry_unfinished"):
        unfinished = words.LOOK_ALIKES_CARRY_UNFINISHED
        reason = reason.replace(unfinished.text, unfinished())
    return reason


def _stays_out(plan: Mapping[str, Any], names: Mapping[str, str]) -> dict[str, str]:
    """The ticked files that a restore's plan leaves out: {removal: why}. ``names`` holds the
    ticked removals."""

    found = {
        str(item.get("operation_id") or ""): _why_not(item)
        for key in ("refused", "already_restored", "recycle_bin", "folder_art", "standing_refusals")
        for item in _entries(plan.get(key))
    }
    found.update((str(key), words.BACKUPS_UNKNOWN_REMOVAL()) for key in plan.get(_UNKNOWN) or ())
    planned = {str(item.get("operation_id") or "") for item in _entries(plan.get("restorable"))}
    return {key: found.get(key) or words.BACKUPS_NO_REASON() for key in names if key not in planned}


def _changes(plan: Mapping[str, Any]) -> tuple[ChangeRow, ...]:
    """Everything a restore changes: the files, the playlist lines that name them again, and the
    kept copies that give back what they got."""

    files = _entries(plan.get("restorable"))
    rows = [
        ChangeRow(
            _name(item.get("path")),
            words.TOOL_ADAPTER_FILE(),
            words.TOOL_META_MISSING(),
            words.TOOL_META_COMPANION() if item.get("companion") else words.TOOL_META_RESTORED(),
            str(item.get("path") or ""),
        )
        for item in files
    ]
    for item in files:
        for edit in _entries(item.get("playlist_edits")):
            path = str(_mapping(_mapping(edit.get("original")).get("identity")).get("path") or "")
            rows += [
                ChangeRow(
                    _name(path),
                    words.BACKUPS_PLAYLIST_LINE(line=int(entry.get("line") or 0)),
                    str(entry.get("after") or words.TOOL_META_MISSING()),
                    str(entry.get("before") or ""),
                    path,
                )
                for entry in _entries(edit.get("entries"))
            ]
    for flag, what in (
        ("gives_back_ratings", words.BACKUPS_KEPT_RATINGS),
        ("gives_back_tags", words.BACKUPS_KEPT_TAGS),
    ):
        kept = dict.fromkeys(
            str(item["kept_path"]) for item in files if item.get(flag) and item.get("kept_path")
        )
        rows += [
            ChangeRow(
                _name(path), words.TOOL_META_UNDO_KEPT(), words.BACKUPS_KEPT_NOW(), what(), path
            )
            for path in kept
        ]
    return tuple(rows)


def _undo_preview(plan: Mapping[str, Any]) -> PreviewOutcome:
    """The confirmation of a restore's Undo, or why nothing of it can be undone."""

    songs = _entries(plan.get("undoable"))
    stays = tuple(
        words.TOOL_META_UNDO_STAYS(
            file=PureWindowsPath(str(item.get("path") or "")).name,
            reason=audio_problem(str(item.get("message") or "")),
        )
        for item in _entries(plan.get("refused"))
    )
    if not songs or not plan.get("confirmation_id"):
        reason = str(plan.get("recovery_capacity_message") or "") or (stays[0] if stays else "")
        return PreviewOutcome(
            None, 0, words.TOOL_META_UNDO_NONE(reason=reason).strip(), lines=stays
        )
    moving = [*songs, *_entries(plan.get("companions"))]
    gives = _mapping(plan.get("gives_back"))
    given = (
        *((item, words.TOOL_META_UNDO_GETS_RATINGS()) for item in _entries(gives.get("ratings"))),
        *((item, words.TOOL_META_UNDO_GETS_TAGS()) for item in _entries(gives.get("tags"))),
    )
    only_copies = int(plan.get("only_copy_count") or 0)
    notes = (
        *((words.TOOL_META_UNDO_ONLY_COPY(n=only_copies),) if only_copies else ()),
        *(str(note) for note in plan.get("notes") or ()),
        *stays,
    )
    count = len(moving)
    title = words.TOOL_META_UNDO_TITLE(n=count)
    spec = WriteConfirmationSpec(
        title=title,
        eyebrow=words.TOOL_META_UNDO_EYEBROW(),
        kind="remove",
        summary=words.TOOL_META_UNDO_SUMMARY(n=count),
        rows=(
            *(
                ChangeRow(
                    PureWindowsPath(str(item.get("path") or "")).name,
                    words.TOOL_ADAPTER_FILE(),
                    words.TOOL_META_UNDO_FROM(),
                    words.TOOL_META_UNDO_TO(),
                    str(item.get("path") or ""),
                )
                for item in moving
            ),
            *(
                ChangeRow(
                    PureWindowsPath(str(item.get("path") or "")).name,
                    words.TOOL_META_UNDO_KEPT(),
                    words.TOOL_META_UNDO_KEPT_BEFORE(),
                    what,
                    str(item.get("path") or ""),
                )
                for item, what in given
            ),
            *playlist_removal_rows(plan),
        ),
        **playlist_removal_dialog_fields(plan, notes),
        steps=(
            words.TOOL_META_UNDO_STEP_CHECK(),
            words.TOOL_META_UNDO_STEP_GIVE(),
            words.TOOL_META_UNDO_STEP_MOVE(),
        ),
        unchanged=(words.ACTIVITY_TRIM_OTHERS(), words.TOOL_META_UNCHANGED_BACKUPS()),
        reversibility=words.TOOL_META_UNDO_AGAIN(),
        confirm_label=title,
    ).for_files((item.get("path") for item in moving), undo=True)
    context = {
        "restore_run_id": str(plan["restore_run_id"]),
        "confirmation_id": str(plan["confirmation_id"]),
        "synchronize_plex": bool(plan.get("synchronize_plex")),
    }
    if exception := plan.get("playlist_exception_confirmation_id"):
        context["playlist_exception_confirmation_id"] = str(exception)
    return PreviewOutcome(spec, count, title, context=context)


def _undo_outcome(result: Mapping[str, Any], *, by_server: bool = False) -> ActionOutcome:
    """``by_server``: the background server does the writing, so its start finishes a record."""

    moved = [*_entries(result.get("moved_to_recovery")), *_entries(result.get("companions_moved"))]
    unfinished = _entries(result.get("unfinished"))
    failed = [*_entries(result.get("failed")), *_entries(result.get("refused"))]
    stopped = result.get("status") == "stopped"
    parts = [words.TOOL_META_UNDO_DONE(n=len(moved))]
    if unfinished:
        text = (
            words.TOOL_META_UNDO_UNFINISHED_SERVER if by_server else words.TOOL_META_UNDO_UNFINISHED
        )
        parts.append(text(n=len(unfinished)))
    waited = result.get("remaining_count")
    if isinstance(waited, int) and waited and not stopped:
        parts.append(words.TOOL_META_UNDO_WAITED(n=waited))
    if failed:
        parts.append(words.BACKUPS_UNDO_LEFT(n=len(failed)))
    if stopped:
        parts.append(words.TOOL_META_UNDO_STOPPED())
    problems = [str(item) for item in result.get("problems") or ()]
    return ActionOutcome(
        " ".join([*parts, *problems]),
        lines=(
            *(words.BACKUPS_MOVED_LINE(path=str(item.get("path"))) for item in moved),
            *(
                f"{item.get('path')}: {plain_reason(item.get('message'))}"
                for item in (*unfinished, *failed)
            ),
            *problems,
        ),
        # The rest can be undone with a new review.
        keep_undo=stopped or bool(_entries(result.get("failed"))) or bool(unfinished),
        result_files=tuple(str(item["path"]) for item in moved if item.get("path")),
    )


def _day(moment: object) -> str:
    try:
        return display_date(datetime.fromisoformat(str(moment)).astimezone().date())
    except ValueError:
        return ""


def _compare_again(
    service: Any,
    files: Sequence[Mapping[str, Any]],
    progress: Progress,
    is_cancelled: Callable[[], bool],
) -> list[dict[str, Any]]:
    from beatneat.automation.integrity_operations import IntegrityOperations

    return IntegrityOperations(service).backup_compare_again(
        files, is_cancelled=is_cancelled, progress=lambda *step: progress(*step)
    )


class BackupCompareTool(FileSelection):
    """The comparison's part of the shared tool page (see the module)."""

    key = "backup_compare"
    name = "Compare with backup copies"
    page_style = "scope"
    # Activity lists a restore without an Undo; it is here, also for an earlier one (More).
    touches = ("files", "undo_here")
    description = words.TOOL_META_BACKUP_INTRO.text
    subtitle = words.BACKUPS_SUBTITLE.text
    start_text = words.BACKUPS_START.text
    check_text = words.BACKUPS_COMPARE.text
    help_topic = "tool-backup-compare"
    columns = (
        words.BACKUPS_FILE.text,
        words.BACKUPS_ALBUM.text,
        words.BACKUPS_NOW.text,
        words.BACKUPS_BACK.text,
    )
    change_column = words.BACKUPS_BACK.text
    column_widths = (210, 120, 250, 240)  # the third holds "Deleted in Library" and its date
    why_column = ""
    noun = "file"
    item_heading = words.BACKUPS_FILE.text
    cancellable = True
    resumable = True
    # A comparison that goes on returns everything it found, also before the stop.
    continue_replaces = True
    takes_query = True
    has_full_tool = False
    # The page shows a list with a panel of its own (``build_picture_panel``) without pages.
    fill_in_batches = True
    progress_unit = "files"
    filters = (
        ToolFilter(
            "class",
            words.BACKUPS_SHOW.text,
            kind="chips",
            choices=(
                (words.BACKUPS_MISSING.text, MISSING),
                (words.BACKUPS_BEFORE.text, BEFORE),
                (words.BACKUPS_UNREAD.text, UNREAD),
                (words.BACKUPS_REMOVED.text, REMOVED),
                (words.BACKUPS_BETTER.text, "poorer_duplicate"),
                (words.BACKUPS_ALL.text, ""),
            ),
            notes=(
                words.BACKUPS_MISSING_TIP.text,
                words.BACKUPS_BEFORE_TIP.text,
                words.BACKUPS_UNREAD_TIP.text,
                words.BACKUPS_REMOVED_TIP.text,
                words.BACKUPS_BETTER_TIP.text,
            ),
            match=_class_match,
        ),
    )
    # The heading's words for what a check left open ("1 folder doesn't answer").
    reason_words: ClassVar[Mapping[str, Message]] = {
        UNREACHABLE: words.BACKUPS_OPEN_FOLDERS,
        _NO_BACKUP: words.BACKUPS_OPEN_NO_BACKUP,
        _EMPTY_FOLDER: words.BACKUPS_OPEN_EMPTY,
        _EMPTY_COPY: words.BACKUPS_OPEN_EMPTY_COPIES,
        _LINK: words.BACKUPS_OPEN_LINKS,
        _NO_ORIGINAL: words.BACKUPS_OPEN_NO_ORIGINAL,
        comparison.KEPT_UNPROVEN: words.BACKUPS_OPEN_KEPT,
        _WRONG_FOLDER: words.BACKUPS_OPEN_WRONG,
        _BEFORE_FIRST_SCAN: words.BACKUPS_FOUND_BEFORE,
        REMOVED: words.BACKUPS_REMOVED_COUNT,
    }
    undo_text = words.TOOL_META_UNDO_RESTORE.text
    actions = (
        ToolAction(
            _UNDO_LATEST,
            words.TOOL_META_UNDO_LATEST.text,
            words.TOOL_META_UNDO_LATEST_TIP.text,
            progress_text=words.TOOL_META_UNDO_CHECKING.text,
            writes="remove",
        ),
    )
    options = (
        ToolOption(
            "manifest_check",
            audio_words.SOUND_MANIFEST.text,
            audio_words.SOUND_MANIFEST_NOTE.text,
            # It adds a check before the next comparison. The files listed now stay true.
            apply_only=True,
        ),
    )

    def __init__(
        self,
        compare_again: Callable[..., Sequence[Mapping[str, Any]]] = _compare_again,
    ) -> None:
        self._compare_again = compare_again
        # What the last comparison read, for the answer above the table (None: none ended).
        self.facts: BackupFacts | None = None
        # The files the last Undo did not take back or finish, each with the reason.
        self.undo_left = UndoLeft()
        # The findings by their row, to compare a few of them again.
        self._findings: dict[str, Mapping[str, Any]] = {}
        # What the rows of the last check say, for the panel above the list.
        self.listed = ListedAnswer()
        # The same as they stand now, and how many files each class holds.
        self._now: dict[str, Mapping[str, Any]] = {}
        self._mixed = False
        self._held: Counter[str] = Counter()
        # Listed songs that BeatNeat removed and can't bring back.
        self._lost = 0
        self._units: dict[str, tuple[str, str]] = {}
        self._sizes: Counter[tuple[str, str]] = Counter()

    def build_picture_panel(self, page: ToolRunPage) -> None:
        """The page calls this last when it opens the tool: the answer goes above its table. The
        selected file keeps the page's usual pane."""

        BackupAnswer(page, self).attach()

    def coverage(self, service: Any, query: Mapping[str, Any]) -> str:
        from beatneat.automation.integrity_operations import IntegrityOperations

        if self.named_files(query):
            return audio_words.BACKUPS_SELECTED()
        if not hasattr(service, "_settings"):
            return ""
        pairs, _ = IntegrityOperations(service).mirror_pairs()
        if not pairs:
            return audio_words.SOUND_PAIR()
        return audio_words.SOUND_BACKUPS(folders=", ".join(pair.mirror_root for pair in pairs))

    def scope_text(self, query: Mapping[str, Any]) -> str:
        if paths := self.named_files(query):
            return pages.LIBRARY_SCOPE_NAMED(count=len(paths))
        return words.BACKUPS_SCOPE()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        values = dict(query or {})
        self.undo_left = UndoLeft()
        paths = self.named_files(values)

        def report(done: int, total: int, text: str) -> None:
            progress(done, total, text)

        result = _mapping(
            service.backup_compare_audit(
                paths=paths or None,
                fresh=offset == 0,
                manifest_check=not paths and bool(values.get("manifest_check")) and offset == 0,
                limit=_PAGE,
                is_cancelled=is_cancelled,
                progress=report,
            )
        )
        if paths and not result.get("stopped") and result.get("selected_count") != len(paths):
            raise ValueError(words.BACKUPS_CLEAR_PART())
        documents = _entries(result.get("rows"))
        report_id = result.get("report_id")
        total = int(result.get("rows_total") or 0)
        if report_id and len(documents) < min(total, MAX_ROWS):
            from beatneat.automation.integrity_operations import IntegrityOperations

            documents.extend(
                IntegrityOperations(service).report_rows(str(report_id), len(documents), MAX_ROWS)
            )
        away = self._away(result)
        if paths:
            documents = [{**item, "restore_operation_id": None} for item in documents]
        rows = tuple(self._rows((*away, *documents)))
        self._findings = {row.key: row.payload for row in rows}
        self._now = dict(self._findings)
        self._count_listed()
        self._read_restore_scope(service, is_cancelled)
        listed = int(result.get("listed") or 0)
        stopped = bool(result.get("stopped"))
        whole = len(documents) >= total
        by_class = {
            str(key): int(value or 0) for key, value in _mapping(result.get("by_class")).items()
        }
        if not by_class:
            listed_classes = Counter(str(item.get("class")) for item in documents)
            by_class = {key: listed_classes.get(key, 0) for key in comparison.FINDING_CLASSES}
        by_class[UNREAD] = by_class.get(UNREAD, 0) + len(away)
        self._held = Counter(by_class)
        self.facts = facts = self._facts(
            service, result, by_class, cut_at=0 if whole else len(documents)
        )
        self.listed = ListedAnswer.of(rows, facts.library_roots)
        found = by_class.get(MISSING, 0)
        reasons = Counter(
            _unread_reason(item) for item in (*away, *documents) if item.get("class") == UNREAD
        )
        reasons[_WRONG_FOLDER] = len(facts.wrong)
        # What could not be looked into has no place among the listed files.
        outside = (
            len(away)
            + len(facts.wrong)
            + sum(
                item.get("class") == UNREAD and int(item.get("index") or 0) >= listed
                for item in documents
            )
        )
        restorable = sum(
            row.selectable and _mapping(row.payload).get("class") == MISSING for row in rows
        )
        # The saved record of the last check stays in English.
        headline = (
            f"{_plural(found, 'file')} missing, changed or empty, {restorable:,} restorable"
            if found
            else words.BACKUPS_CLEAR_PART.text
            if stopped or by_class[UNREAD] or not facts.all_compared
            else audio_words.BACKUPS_SELECTED_CLEAR.text
            if paths
            else "Nothing is missing from the Library"
        )
        with using_catalog(Catalog("en")):
            read_note = _read_words(facts)
        return AuditOutcome(
            rows=rows,
            headline=headline,
            read_note=read_note,
            found=found,
            # Never 0 unless all of it was compared, in the right folder (or the check goes on).
            unread=max(
                by_class[UNREAD] + len(facts.wrong), int(not (facts.all_compared or stopped))
            ),
            unread_reasons=reasons,
            unsolved=by_class.get(BEFORE, 0) + by_class.get(REMOVED, 0),
            unsolved_reasons={
                _BEFORE_FIRST_SCAN: by_class.get(BEFORE, 0),
                REMOVED: by_class.get(REMOVED, 0),
            },
            more_available=not whole and not stopped,
            cancelled=stopped,
            next_offset=result.get("next_offset") if stopped else None,
            read=int(result.get("next_offset") or 0) if stopped else listed + outside,
            total=listed if stopped else listed + outside,
            lines=self._lines(result),
            counts={**by_class, "": total + len(away)},
            counts_whole=True,
            display_summary=lambda: (self.found_text(found), _read_words(facts)),
        )

    @staticmethod
    def _away(result: Mapping[str, Any]) -> list[dict[str, Any]]:
        """The folders that were not compared at all, as rows: they are named like a file that
        could not be read."""

        rows: list[dict[str, Any]] = []
        for number, mirror in enumerate(_entries(result.get("mirrors"))):
            alone = mirror.get("skipped") == _NO_BACKUP
            library = alone or mirror.get("skipped") == "library_unreachable"
            empty = not mirror.get("skipped") and not int(mirror.get("files") or 0)
            if not mirror.get("skipped") and (not empty or result.get("stopped")):
                continue
            place = mirror.get("library_root" if library else "mirror_root")
            rows.append(
                {
                    "index": f"folder{number}",
                    "kind": "unreadable",
                    "class": UNREAD,
                    "library_path": str(mirror.get("library_root") or ""),
                    "mirror_path": str(mirror.get("mirror_root") or ""),
                    "mirror_size": None,
                    "library_size": None,
                    "note": comparison.UNREAD_FOLDER_NOTE,
                    "unread_path": str(place or ""),
                    "problem": (
                        _NO_BACKUP
                        if alone
                        else "library"
                        if library
                        else "nothing"
                        if empty
                        else "backup"
                    ),
                }
            )
        return rows

    @staticmethod
    def _facts(
        service: Any,
        result: Mapping[str, Any],
        by_class: Mapping[str, int],
        *,
        cut_at: int,
    ) -> BackupFacts:
        """What the comparison read, and which folders it had to leave out."""

        mirrors = _entries(result.get("mirrors"))
        stopped = bool(result.get("stopped"))
        read = [mirror for mirror in mirrors if not mirror.get("skipped")]
        wrong = tuple(
            WrongFolder(
                str(mirror.get("mirror_root") or ""),
                str(mirror.get("library_root") or ""),
                int(mirror["matched"]),
                int(mirror["files"]),
            )
            for mirror in read
            if not result.get("selected_count")
            and isinstance(mirror.get("matched"), int)
            and int(mirror["matched"]) * MATCHED_AT_LEAST < int(mirror.get("files") or 0)
        )
        status = getattr(service, "check_library_manifest", None)
        manifest: dict[str, Any] = {}
        if callable(status) and not stopped and not result.get("selected_count"):
            known = _mapping(status(status_only=True))
            manifest = manifest_facts(
                _mapping(known.get("schedule")), _mapping(known.get("latest"))
            )
        return BackupFacts(
            complete=not stopped,
            selected=bool(result.get("selected_count")),
            listed=int(result.get("listed") or 0),
            copies=sum(bool(int(mirror.get("files") or 0)) for mirror in read),
            library_roots=tuple(str(mirror.get("library_root") or "") for mirror in mirrors),
            by_class=by_class,
            folders_away=len(read) < len(mirrors) or not mirrors,
            system_folders=tuple(
                str(folder) for mirror in read for folder in mirror.get("system_folders") or ()
            ),
            wrong=wrong,
            by_size=result.get("depth") != "hashes",
            cut_at=cut_at,
            **manifest,
        )

    def _count_listed(self) -> None:
        """Whether some missing files are still there, but changed or empty, or have no copy in
        the backup, and how many removed songs can't come back. Counted beside the check: the
        window only reads the answer."""

        self._lost = sum(
            item.get("class") == REMOVED and not item.get("restore_operation_id")
            for item in self._now.values()
        )
        self._mixed = any(
            item.get("class") == MISSING
            and (item.get("kind") != "missing" or not backup_copies(item))
            for item in self._now.values()
        )

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        """The files that nothing explains; what BeatNeat removed on purpose is not missing."""

        return sum(_mapping(row.payload).get("class") == MISSING for row in rows)

    def found_text(self, found: int) -> str:
        """The answer. What the check left open stands beside it (``open_text``)."""

        if found:
            return (words.BACKUPS_FOUND_MIXED if self._mixed else words.BACKUPS_FOUND)(n=found)
        if self.facts is None or not self.facts.all_compared:
            return words.BACKUPS_CLEAR_PART()
        if self.facts.selected:
            if self._held[UNREAD]:
                return words.BACKUPS_CLEAR_PART()
            return audio_words.BACKUPS_SELECTED_CLEAR()
        return words.BACKUPS_CLEAR_ELSE() if self._held[REMOVED] else words.BACKUPS_CLEAR()

    def open_text(self, found: int, _checked: int, left: str) -> str:
        """The heading while something is left open: "Nothing is missing" would not be true."""

        facts = self.facts or BackupFacts()
        if found:
            return f"{self.found_text(found)} · {left}"
        if facts.wrong:
            return words.BACKUPS_WRONG()
        if facts.all_compared and not (self._held[BEFORE] or self._held[UNREAD]):
            return self.found_text(found)  # all that is open are the songs that BeatNeat removed
        return left if facts.listed else words.BACKUPS_NONE_READ()

    def review_left(self, left: LeftOpen) -> str:
        """The line under the step Review. A song that BeatNeat removed comes back when somebody
        ticks it: only the others "can't be put right here"."""

        stuck = min(left.unsolved, self._held[BEFORE] + self._lost)
        removed = left.unsolved - stuck
        return " · ".join(
            part
            for part in (
                words.BACKUPS_REVIEW_REMOVED(n=removed) if removed else "",
                LeftOpen(left.unread, stuck).short(),
            )
            if part
        )

    def _read_restore_scope(self, service: Any, cancelled: Callable[[], bool]) -> None:
        """Read once on the comparison worker. Only a fresh preview can authorize a restore."""
        self._units = {}
        self._sizes = Counter()
        ids = list(
            dict.fromkeys(
                str(item["restore_operation_id"])
                for item in self._now.values()
                if item.get("restore_operation_id")
            )
        )
        if not ids or cancelled():
            return
        try:
            plan = _mapping(service.preview_recovery_restore(operation_ids=ids, retry_refused=True))
        except (ValueError, OSError, RuntimeError):
            return  # The comparison still stands. Do not claim an unverified file count.
        for item in _entries(plan.get("restorable")):
            operation = str(item["operation_id"])
            run, album = item.get("run_id"), item.get("whole_album_unit_id")
            # One album removed on two occasions has two separate restore units.
            unit = (str(run), str(album)) if run and album else ("", operation)
            self._units[operation] = unit
        self._sizes = Counter(self._units.values())

    def restore_count(self, rows: Sequence[ToolRow]) -> tuple[int, bool]:
        units = set()
        for row in rows:
            unit = self._units.get(str(_mapping(row.payload).get("restore_operation_id")))
            if unit is None:
                return 0, False
            units.add(unit)
        count = sum(self._sizes[unit] for unit in units)
        return count, len(units) == 1 and count > len(rows)

    def apply_label(self, count: int, query: Mapping[str, Any], rows: Sequence[ToolRow]) -> str:
        total, album = self.restore_count(rows[:count])
        if not total:
            return words.BACKUPS_REVIEW_SCOPE()
        return (words.BACKUPS_APPLY_ALBUM if album else words.BACKUPS_APPLY)(n=total)

    def _lines(self, result: Mapping[str, Any]) -> tuple[str, ...]:
        lines: list[str] = []
        for mirror in _entries(result.get("mirrors")):
            skipped = mirror.get("skipped")
            if skipped == _NO_BACKUP:
                lines.append(f"{mirror.get('library_root')}: left out, it has no backup copy here")
                continue
            lines += [
                f"{folder}: left out, a folder of the system"
                for folder in mirror.get("system_folders") or ()
            ]
            lines.append(
                f"{mirror.get('mirror_root')} → {mirror.get('library_root')}: "
                + (
                    "left out, the mirror does not answer"
                    if skipped == "mirror_unreachable"
                    else "left out, the Library folder does not answer"
                    if skipped == "library_unreachable"
                    else f"{int(mirror.get('files') or 0):,} audio files"
                )
            )
        counts = _mapping(result.get("counts"))
        for key in ("unchanged", "moved_by_app", "written_by_app"):
            if counts.get(key):
                lines.append(f"{CLASS_LABELS[key]}: {int(counts[key]):,}")
        for key, value in _mapping(result.get("by_class")).items():
            lines.append(f"{CLASS_LABELS.get(str(key), str(key))}: {int(value or 0):,}")
        if result.get("selected_count"):
            return tuple(lines)
        check = _mapping(result.get("manifest_check"))
        if check:
            lines.append(
                f"Latest Library manifest check: {str(check.get('created_at') or '')[:16]}, "
                f"{int(check.get('finding_count') or 0):,} findings"
            )
        else:
            lines.append("No Library manifest check has run yet.")
        return tuple(lines)

    def _rows(self, items: Sequence[Mapping[str, Any]]) -> Iterator[ToolRow]:
        for item in items:
            pause_for_gui()
            yield self._row(item)

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        payload = dict(item)
        restore = bool(item.get("restore_operation_id"))
        key = f"{item.get('index')}:{item.get('library_path') or ''}"
        # The listed row and the saved record stay in English; ``display_text`` translates.
        with using_catalog(Catalog("en")):
            cells, why, tooltip = _row_text(ToolRow(key, (), "", payload=payload))
        return ToolRow(
            key=key,
            cells=cells,
            why=why,
            # What BeatNeat removed on purpose comes back only when the person ticks it.
            needs_choice=restore and item.get("class") != MISSING,
            selectable=restore,
            tooltip=tooltip,
            display_text=_row_text,
            payload=payload,
            # No ``left_out``: the last column says "Not known" or "Only in the backup".
            unread=item.get("class") == UNREAD,
            unsolved=item.get("class") in (BEFORE, REMOVED),
        )

    def recheck(
        self,
        service: Any,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> tuple[ToolRow, ...]:
        """After a restore or its Undo: these files as they are now. What is back in the Library
        leaves the list; what an Undo took away names its new recovery copy."""

        del query
        files = [self._findings[key] for key in keys if key in self._findings]
        rows = tuple(
            self._row(item) for item in self._compare_again(service, files, progress, is_cancelled)
        )
        if is_cancelled():
            return rows  # the page keeps what it had
        self._findings.update((row.key, row.payload) for row in rows)
        for key in keys:
            if before := self._now.pop(key, None):
                self._held[str(before.get("class"))] -= 1
        for row in rows:
            self._now[row.key] = row.payload
            self._held[str(_mapping(row.payload).get("class"))] += 1
        self._count_listed()
        self._read_restore_scope(service, is_cancelled)
        return rows

    def why(self, row: ToolRow) -> Why:
        """What is known of one file, and what can be done about it."""

        item = _mapping(row.payload)
        cells, text, _tip = _row_text(row)
        removal = _mapping(item.get("removal"))
        path = str(item.get("library_path") or "")
        facts = [(words.BACKUPS_NOW(), cells[2]), (words.BACKUPS_BACK(), cells[3])]
        facts += [(words.BACKUPS_WHY_COPY(), copy) for copy in backup_copies(item)]
        if item.get("current_path"):
            facts.append((words.BACKUPS_WHY_KEPT(), str(item["current_path"])))
        target = str(removal.get("path") or "")
        if row.selectable and target and target.casefold() != path.casefold():
            facts.append((words.BACKUPS_WHY_BACK(), target))
        if when := _day(removal.get("occurred_at")):
            facts.append((words.BACKUPS_WHY_WHEN(), when))
        copy_size = item.get("mirror_size")
        for name, size in (
            (words.BACKUPS_WHY_SIZE, item.get("library_size")),
            (words.BACKUPS_WHY_SIZE_BEFORE, item.get("size_before")),
        ):
            if (
                item.get("kind") == "changed"
                and isinstance(size, int)
                and isinstance(copy_size, int)
            ):
                facts.append((name(), _apart(size, copy_size)))
        note = ""
        if item.get("class") == UNREAD:
            text = unread_words(item)
        elif row.needs_choice:
            note = words.BACKUPS_NOTE_CHOICE()
        elif item.get("kind") != "missing" or comparison.place_taken(item):
            note = words.BACKUPS_NOTE_THERE()
        elif not row.selectable and not row.left_out and backup_copies(item):
            note = words.BACKUPS_NOTE_COPY()
        return Why(
            title=cells[0],
            path=path,
            text=row.left_out or text,
            facts=tuple(facts),
            note=note,
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del query
        removals = {
            row.key: str(_mapping(row.payload)["restore_operation_id"])
            for row in rows
            if _mapping(row.payload).get("restore_operation_id")
        }
        ids = list(dict.fromkeys(removals.values()))
        if not ids:
            return PreviewOutcome(None, 0, words.TOOL_META_RESTORE_TICK())
        # The person asks for these files now: an earlier failure (a full drive) does not keep
        # them out.
        plan = _mapping(service.preview_recovery_restore(operation_ids=ids, retry_refused=True))
        names = {
            str(_mapping(row.payload).get("restore_operation_id") or ""): str(
                _mapping(row.payload).get("library_path") or ""
            )
            for row in rows
        }
        out = _stays_out(plan, dict.fromkeys(ids, ""))
        stays = [
            words.BACKUPS_STAYS_OUT(file=_name(names[key]), reason=reason)
            for key, reason in out.items()
        ]
        restorable = _entries(plan.get("restorable"))
        if not restorable or not plan.get("confirmation_id"):
            reason = next(iter(out.values()), words.TOOL_META_RESTORE_NONE())
            return PreviewOutcome(
                None,
                0,
                "\n".join([words.TOOL_META_RESTORE_REASON(reason=reason), *stays[:_REASONS]]),
                lines=tuple(stays),
            )
        # A whole album may be restored even if the person ticked only one member.
        # Follow exactly the extra operations named by this confirmation, including on Undo.
        confirmed = {str(item.get("operation_id")) for item in restorable}
        for key, finding in self._now.items():
            operation = finding.get("restore_operation_id")
            if operation and str(operation) in confirmed:
                removals[key] = str(operation)
        count = len(restorable)
        companions = int(plan.get("album_companion_count") or 0)
        problems = stays[:_REASONS]
        if (more := len(out) - _REASONS) > 0:
            problems.append(words.BACKUPS_STAY_OUT_MORE(n=more))
        from beatneat.ui.messages_tools_audio import RESTORE_PATHS

        changes = _changes(plan)
        paths = tuple(dict.fromkeys(row.tooltip for row in changes if row.tooltip))
        kept_tags = any(item.get("gives_back_tags") for item in restorable)
        spec = WriteConfirmationSpec(
            title=words.TOOL_META_RESTORE_TITLE(n=count),
            summary=(
                words.TOOL_META_RESTORE_SUMMARY(n=count)
                + (" " + words.TOOL_META_RESTORE_MORE(n=companions) if companions else "")
            ),
            rows=changes,
            steps=(
                words.TOOL_META_RESTORE_CHECK(),
                words.TOOL_META_RESTORE_MOVE(),
                words.TOOL_META_RESTORE_CARRIES(),
                words.TOOL_META_RESTORE_SCAN(),
            ),
            problems=tuple(problems),
            extra_details="\n".join((*paths, *stays)),
            extra_details_name=RESTORE_PATHS(),
            unchanged=(
                words.ACTIVITY_TRIM_OTHERS(),
                *(() if kept_tags else (words.TOOL_ADAPTER_TAGS(),)),
                words.TOOL_META_UNCHANGED_BACKUPS(),
            ),
            confirm_label=words.TOOL_META_RESTORE_TITLE(n=count),
            reversibility=words.TOOL_META_RESTORE_UNDO_NOTE(),
            can_undo=True,
        ).for_files(item.get("path") for item in restorable)
        return PreviewOutcome(
            spec,
            count,
            words.TOOL_META_RESTORE_PREVIEW(n=count),
            lines=paths,
            context={
                "confirmation_id": str(plan["confirmation_id"]),
                "operation_ids": ids,
                "removals": removals,
                "left_out": {
                    key: out[removal] for key, removal in removals.items() if removal in out
                },
            },
            planned=tuple(key for key, removal in removals.items() if removal not in out),
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        return self.apply_with_stop(service, preview, progress, lambda: False)

    def apply_with_stop(
        self,
        service: Any,
        preview: PreviewOutcome,
        progress: Progress,
        is_cancelled: Callable[[], bool],
    ) -> ApplyOutcome:
        """Restore the planned files. Cancel ends it after the file it is at."""

        context = _mapping(preview.context)
        self.undo_left = UndoLeft()
        result = _mapping(
            service.execute_recovery_restore(
                confirmation_id=str(context["confirmation_id"]),
                operation_ids=list(context.get("operation_ids") or ()),
                retry_refused=True,
                is_cancelled=is_cancelled,
                progress=progress,
            )
        )
        back = _entries(result.get("restored"))
        failed = _entries(result.get("failed"))
        removals = _mapping(context.get("removals"))
        done = {str(item.get("operation_id") or "") for item in back}
        # These broke off after the file was back: what is right about them, only Activity knows.
        doubt = sum(bool(item.get("recovery_required")) for item in failed)
        why = {
            str(item.get("operation_id") or ""): " ".join(
                (
                    plain_reason(item.get("message") or item.get("code")),
                    *((words.BACKUPS_MAY_BE_BACK(n=1),) if item.get("recovery_required") else ()),
                )
            )
            for item in failed
        }
        left_out = {
            **_mapping(context.get("left_out")),
            **{key: why[removal] for key, removal in removals.items() if removal in why},
        }
        written = tuple(key for key, removal in removals.items() if removal in done)
        waiting = tuple(key for key in removals if key not in left_out and key not in written)
        # A page has room for a few reasons; "Show every step" lists them all.
        problems = [_failure(item) for item in failed[:_REASONS]]
        if doubt:
            problems.insert(0, words.BACKUPS_MAY_BE_BACK(n=doubt))
        if len(failed) > _REASONS:
            problems.append(words.BACKUPS_NOT_UNDONE_MORE(n=len(failed) - _REASONS))
        if waiting:
            text = (
                words.BACKUPS_NOT_RESTORED_YET
                if result.get("stop_reason") == "cancelled"
                else words.BACKUPS_NOT_TRIED
            )
            problems.append(text(n=len(waiting)))
        # The file is back. A recovery copy had to stay, and the text says where.
        problems += shown_notices([str(item["notice"]) for item in back if item.get("notice")])
        lines = [
            *(f"Restored {item.get('path')}" for item in back),
            *(_failure(item) for item in failed[_REASONS:]),
        ]
        restored = int(result.get("restored_count") or len(back))
        undo = _mapping(result.get("undo"))
        run_id = undo.get("restore_run_id") if undo.get("available") else None
        if restored:
            message = words.TOOL_META_RESTORE_DONE(n=restored)
        else:
            message = "" if doubt else words.BACKUPS_NOTHING_BACK()
        refused = words.TOOL_META_RESTORE_REFUSED(n=len(failed) - doubt)
        return ApplyOutcome(
            message=" · ".join(filter(None, (message, refused if len(failed) > doubt else ""))),
            undo_operation_id=str(run_id) if run_id else None,
            count=restored,
            problems=tuple(problems),
            lines=tuple(lines),
            written=written,
            result_files=tuple(str(item["path"]) for item in back if item.get("path")),
            left_out=left_out,
            not_reached=waiting,
        )

    # The Undo is planned and confirmed like a removal: the page asks for its review first.

    def needs_undo_review(self, outcome: ApplyOutcome) -> bool:
        return bool(outcome.undo_operation_id)

    def review_undo(
        self, service: Any, outcome: ApplyOutcome, progress: Progress
    ) -> PreviewOutcome:
        plan = _mapping(
            service.preview_recovery_restore_undo(
                restore_run_id=str(outcome.undo_operation_id), progress=progress
            )
        )
        preview = _undo_preview(plan)
        self.undo_left = _refused(plan, preview)
        if preview.spec is None:
            raise ValueError(preview.message)
        return preview

    def undo_reviewed(
        self,
        service: Any,
        review: Mapping[str, Any],
        progress: Progress,
        is_cancelled: Callable[[], bool],
    ) -> ActionOutcome:
        result = _mapping(
            service.execute_recovery_restore_undo(
                **review, is_cancelled=is_cancelled, progress=progress
            )
        )
        self.undo_left = UndoLeft(
            _reasons([*_entries(result.get("failed")), *_entries(result.get("refused"))]),
            _reasons(_entries(result.get("unfinished"))),
        )
        return _undo_outcome(result, by_server=bool(getattr(service, "writes_via_server", False)))

    def undo(self, service: Any, operation_id: str) -> str:
        """Never used: every Undo here has a review of its own. It changes nothing."""

        del service, operation_id
        return words.TOOL_RUN_UNDO_CHANGED()

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        del outcome
        return WriteConfirmationSpec(
            title=words.TOOL_META_UNDO_RESTORE(),
            summary=words.TOOL_RUN_UNDO_CHANGED(),
            rows=(),
            steps=(),
        )

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], query: Mapping[str, Any]
    ) -> PreviewOutcome:
        del key, rows, query
        plan = _mapping(service.preview_recovery_restore_undo())
        preview = _undo_preview(plan)
        self.undo_left = _refused(plan, preview)
        return preview

    def apply_action(
        self, service: Any, key: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        """The confirmed Undo runs as a job: the page can't stop an action, and Activity can."""

        del key, progress
        run = start_run(service, _UNDO_OPERATION, _mapping(preview.context))
        if not isinstance(run, Mapping) or not run.get("run_id"):
            return ApplyOutcome(words.TOOL_META_UNDO_NOT_STARTED(), None)
        return ApplyOutcome(words.TOOL_META_UNDO_STARTED(), None)

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return ""


__all__ = ["MAX_ROWS", "RECOVERY_LABELS", "BackupCompareTool"]
