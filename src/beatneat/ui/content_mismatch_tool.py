"""Files named as another format on the redesigned tool page (0.9.9).

``library.content_mismatch.audit`` reads what every file holds; ``.rename.*`` gives a file its
content's extension in the same folder, in one filename-only transaction with Undo: MP4 (AAC)
audio under an .mp3 name (setting ``content_mismatch_files``) and, while
``matroska_rename_to_mka`` is on, audio-only .webm and .mkv files (kind ``mka_name``).

A row shows the two extensions, since only they differ; the detail pane shows the whole names,
what the file holds, and why a file that is not renamed keeps its name. A file that can't be read,
that the last scan left out or whose format is not known is listed too, and no heading then says
that every name is right.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from beatneat.application.move_warnings import warning_lines
from beatneat.db.left_out_files import UNREAD_REASONS as SCAN_REASONS
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.audio_file_labels import copy_labels
from beatneat.ui.change_undo import names_question
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.messages_pages import LIBRARY_SCOPE_NAMED
from beatneat.ui.named_files import NAMED, files_text, folder_answers, why_answer, with_all
from beatneat.ui.playlist_file_confirmation import (
    playlist_exception_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.selection_tools import FileSelection
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_adapters_tags import RepairTool, reasons_by_file
from beatneat.ui.tool_common import entries, mapping, plural, refused_lines
from beatneat.ui.tool_left_open import UNREADABLE
from beatneat.ui.tool_model import (
    ApplyOutcome,
    AuditOutcome,
    Change,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
    Why,
)
from beatneat.ui.whole_check_tool import (
    REASON_WORDS,
    left_out_badge,
    left_out_items,
    named_reasons,
    open_heading,
    scan_reasons,
    why_left_out,
    with_gone,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

_RENAME: Final = "rename"
_KEEP: Final = "keep"
_UNREAD: Final = "unreadable"
_UNRECOGNIZED: Final = "unrecognized"
# Every file named as another format is listed, up to the audit's own limit.
_LISTED: Final = 5_000
_RENAME_STEP: Final = "library.content_mismatch.rename.preview"
_LAYER_2_STEP: Final = "library.mp2_in_mp3.preview"
_REASON_WORDS: Final[Mapping[str, Message]] = {
    **REASON_WORDS,
    _UNRECOGNIZED: words.TAGS_UNRECOGNIZED,
}
# What a file holds. A format's own name is the same in every language.
_FORMATS: Final[Mapping[str, Message | str]] = {
    "mp4": words.OTHER_FORMAT_MP4,
    "flac": "FLAC",
    "ogg": "Ogg",
    "opus": "Opus",
    "asf": "WMA",
    "ape": "Monkey's Audio",
    "aiff": "AIFF",
    "wavpack": "WavPack",
    "musepack": "Musepack",
    "dsf": "DSD (DSF)",
    "dff": "DSD (DFF)",
    "matroska": words.OTHER_FORMAT_MATROSKA,
    "wav": "WAV",
    "aac_adts": "AAC",
    "mpeg": words.OTHER_FORMAT_MPEG,
    "mpeg_layer_2": "MPEG Layer II",
}


def _name(path: object) -> str:
    return PureWindowsPath(str(path or "")).name


def _extension(path: object) -> str:
    return PureWindowsPath(str(path or "")).suffix


def _folder(query: Mapping[str, Any] | None) -> str:
    return str(mapping(query).get("folder") or "").strip()


def _taken(item: Mapping[str, Any]) -> bool:
    return bool(item.get("suggested_path_exists") or item.get("suggested_path_in_inventory"))


def _renames(item: Mapping[str, Any]) -> bool:
    step = str(mapping(item.get("next_step")).get("operation") or "")
    return step == _RENAME_STEP and not _taken(item)


def _in_chip(row: ToolRow, value: str) -> bool:
    if row.answer:
        return False  # only under All
    return (_RENAME if row.selectable else _UNREAD if row.unread else _KEEP) == value


def _not_checked(items: object) -> list[dict[str, Any]]:
    """The files nothing is known of, as items of the list: which the last scan left out, and
    which could not be read or hold no known format."""

    found = []
    for item in entries(items):
        reason = str(item.get("reason"))
        if reason in SCAN_REASONS:
            found.extend(left_out_items([item]))
        else:
            unknown = reason == _UNRECOGNIZED
            found.append(
                {"path": item.get("path"), "status": _UNRECOGNIZED if unknown else "unreadable"}
            )
    return found


def _holds(item: Mapping[str, Any]) -> str:
    """The format the file holds, in words a person knows."""

    content = str(item.get("content") or "")
    if item.get("kind") == "mka_name":
        webm = _extension(item.get("path")).casefold() == ".webm"
        return (words.OTHER_FORMAT_WEBM_AUDIO if webm else words.OTHER_FORMAT_MATROSKA_AUDIO)()
    known = _FORMATS.get(content)
    if known is None:
        return str(item.get("content_label") or content)
    return known if isinstance(known, str) else known()


def _kept(item: Mapping[str, Any]) -> tuple[str, str]:
    """Why a listed file keeps its name: the badge of its row, and the sentence of the pane."""

    name = _name(item.get("suggested_path"))
    if str(mapping(item.get("next_step")).get("operation") or "") == _LAYER_2_STEP:
        return words.OTHER_FORMAT_LEFT_CONVERT(), words.OTHER_FORMAT_WHY_LAYER_2()
    if item.get("matroska_tracks") == "not_audio_only":
        return words.OTHER_FORMAT_LEFT_VIDEO(), words.OTHER_FORMAT_WHY_VIDEO()
    if item.get("matroska_tracks") is not None:
        return words.RELEASE_IDS_UNREADABLE(), words.OTHER_FORMAT_WHY_TRACKS()
    if item.get("suggested_path_unchecked"):
        return words.OTHER_FORMAT_UNCHECKED(), words.OTHER_FORMAT_WHY_UNCHECKED()
    if item.get("suggested_path_exists"):
        return words.OTHER_FORMAT_LEFT_TAKEN(), words.OTHER_FORMAT_WHY_TAKEN(name=name)
    if item.get("suggested_path_in_inventory"):
        return words.OTHER_FORMAT_LISTED(), words.OTHER_FORMAT_WHY_LISTED(name=name)
    if item.get("suggested_path_claimed"):
        return words.OTHER_FORMAT_SHARED(), words.OTHER_FORMAT_WHY_CLAIMED(name=name)
    return words.OTHER_FORMAT_LEFT_CONVERT(), words.OTHER_FORMAT_WHY_NO_FORMAT()


class ContentMismatchTool(FileSelection, RepairTool):
    key = "content_mismatch"
    name = "Files named as another format"
    page_style = "scope"
    touches = ("files", "can_undo")  # a rename copies no file, so it needs no backup
    subtitle = words.OTHER_FORMAT_SUBTITLE.text
    description = words.OTHER_FORMAT_START.text
    start_text = words.OTHER_FORMAT_START.text
    help_topic = "audio-integrity"
    columns = (
        words.RELEASE_IDS_FILE.text,
        words.OTHER_FORMAT_HOLDS.text,
        words.OTHER_FORMAT_EXTENSION.text,
    )
    change_column = words.OTHER_FORMAT_EXTENSION.text
    column_widths = (240, 160, 170)  # the change is only the extension, but a badge needs room
    why_column = ""  # the detail pane says why
    cancellable = True
    # Pause holds the check between two chunks of files and keeps its position; Continue reads on
    # after the last file read, and its whole list so far replaces the listed one (each new name
    # is settled against every listed file).
    resumable = True
    continue_replaces = True
    progress_unit = "files"
    has_full_tool = False
    takes_query = True
    reason_words = _REASON_WORDS
    found_words = words.OTHER_FORMAT_FOUND
    none_words = words.OTHER_FORMAT_NONE
    filters = (
        ToolFilter(
            "folder",
            words.RELEASE_IDS_LOOK_IN.text,
            placeholder=words.OTHER_FORMAT_LOOK_IN_HINT.text,
            tooltip=words.RELEASE_IDS_LOOK_IN_TIP.text,
            browse="folder",
        ),
        ToolFilter(
            "show",
            words.RELEASE_IDS_SHOW.text,
            kind="chips",
            choices=with_all(
                (
                    (words.OTHER_FORMAT_RENAME.text, _RENAME),
                    (words.OTHER_FORMAT_KEEP.text, _KEEP),
                    (words.RELEASE_IDS_UNREADABLE.text, _UNREAD),
                )
            ),
            match=_in_chip,
            named=NAMED,
        ),
    )

    def __init__(self) -> None:
        # The position the check saved when it paused (its checkpoint), for Continue.
        self._position: dict[str, Any] | None = None
        # The files of the last check's scope.
        self._scope_files = 0
        self._labels: dict[str, str] = {}

    # Scope and check ---------------------------------------------------------------------------

    def scope_text(self, query: Mapping[str, Any]) -> str:
        if paths := self.named_files(query):
            return LIBRARY_SCOPE_NAMED(count=len(paths))
        return _folder(query) or words.OTHER_FORMAT_LOOK_IN_HINT()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        paths = self.named_files(query)
        folder = "" if paths else _folder(query)
        # A fresh check (offset 0) starts from the first file.
        position = self._position if offset else None
        self._position = None

        def keep(document: dict[str, Any]) -> None:
            self._position = dict(document)

        def report(done: int, total: int | None, _said: str) -> None:
            progress(done, total or 0, "")  # the running line names the tool and its files

        with long_lived_build():
            result = mapping(
                service.content_mismatch_audit(
                    **({"paths": list(paths)} if paths else {}),
                    roots=[Path(folder)] if folder else None,
                    limit=_LISTED,
                    offset=0,
                    progress=report,
                    is_cancelled=is_cancelled,
                    checkpoint=position,
                    save_checkpoint=keep,
                )
            )
        items = (*entries(result.get("items")), *_not_checked(result.get("not_checked")))
        self._labels = copy_labels(str(item.get("path") or "") for item in items)
        rows = tuple(self._row(item) for item in items)
        counts = mapping(result.get("counts"))
        # Every number is the whole check's, also after a stop. What the last scan left out is
        # part of the scope, and gone through from the start.
        scan = mapping(counts.get("left_out"))
        before = int(scan.get("count") or 0)
        checked = int(counts.get("checked") or 0)
        files = self._scope_files = before + int(counts.get("files") or checked)
        unreadable = int(counts.get("unreadable") or 0)
        found = int(counts.get("to_rename") or 0)
        named = int(counts.get("mismatched") or 0) + int(counts.get("mka_names") or 0)
        left_out = mapping(counts.get("mka_left_out"))
        kept = (
            (words.OTHER_FORMAT_VIDEO_KEPT, int(left_out.get("not_audio_only") or 0)),
            (words.OTHER_FORMAT_TRACKS_KEPT, int(left_out.get("tracks_unreadable") or 0)),
        )
        tracks = int(left_out.get("tracks_unreadable") or 0)
        unread = named_reasons(
            {
                **scan_reasons(scan.get("by_reason")),
                UNREADABLE: unreadable + tracks,
                _UNRECOGNIZED: int(counts.get(_UNRECOGNIZED) or 0),
            }
        )
        paused = self.stopped_early = bool(result.get("cancelled"))
        if not paused:
            self._position = None
        outcome = AuditOutcome(
            rows=rows,
            # The saved record of the last check stays in English.
            headline=f"{plural(found, 'file')} to rename"
            if found
            else "No file to rename"
            if files
            else "No file to check",
            read_note=" ".join(
                (
                    with_gone(words.OTHER_FORMAT_READ(n=checked - unreadable), scan),
                    *(sentence(n=count) for sentence, count in kept if count),
                )
            ),
            found=found,
            more_available=bool(result.get("truncated")),
            cancelled=paused,
            next_offset=checked if paused and self._position is not None else None,
            read=before + checked,
            total=files,
            counts={_RENAME: found, _KEEP: named - found, _UNREAD: sum(unread.values())},
            unread_reasons=unread,
            # A file named wrong whose name can't change here.
            unsolved=named - found,
        )
        return folder_answers(
            outcome,
            service,
            folder,
            is_right=lambda _row: False,
            columns=len(self.columns),
            column=self.columns.index(self.change_column),
        )

    def answers_text(self, rows: Sequence[ToolRow], _counts: Mapping[str, int]) -> str:
        """How the files of a chosen folder came out (0.9.10)."""

        return files_text(rows, words.OTHER_FORMAT_N_RENAME)

    def found_text(self, found: int) -> str:
        if found or self.stopped_early or self._scope_files:
            return super().found_text(found)
        return words.OTHER_FORMAT_NO_FILES()

    def open_text(self, found: int, checked: int, rest: str) -> str:
        """The heading of a check that leaves files open; ``rest`` names them."""

        said = found or self.stopped_early
        return open_heading(self.found_text(found) if said else "", checked, rest)

    def recheck(
        self,
        service: Any,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> tuple[ToolRow, ...]:
        """The renamed files under the names the list has: a file that is gone from its old name
        is done, and after an Undo it is back."""

        del query
        rows: list[ToolRow] = []
        for start in range(0, len(keys), _LISTED):
            if is_cancelled():
                break
            paths = [Path(key) for key in keys[start : start + _LISTED]]
            result = mapping(
                service.content_mismatch_audit(
                    paths=paths,
                    limit=_LISTED,
                    progress=lambda done, total, _said: progress(done, total or 0, ""),
                    is_cancelled=is_cancelled,
                )
            )
            rows.extend(
                self._row(item)
                for item in (
                    *entries(result.get("items")),
                    # A file that can't be read is not done.
                    *_not_checked(result.get("not_checked")),
                )
            )
        return tuple(rows)

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        return sum(row.selectable for row in rows)

    # Results -----------------------------------------------------------------------------------

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        path, suggested = str(item.get("path") or ""), item.get("suggested_path")
        label = self._labels.get(path, _name(path))
        if "suggested_path" not in item:
            left_out = left_out_badge(item) or words.TAGS_LEFT_UNRECOGNIZED()
            return ToolRow(
                key=path,
                cells=(label, "", ""),
                why="",
                selectable=False,
                tooltip=path,
                payload=item,
                left_out=left_out,
                unread=True,
            )
        renames = _renames(item)
        change = Change(_extension(path), _extension(suggested))
        return ToolRow(
            key=path,
            cells=(label, _holds(item), change.text()),
            why="",
            selectable=renames,
            tooltip=path,
            payload=item,
            change=change if renames else None,
            left_out="" if renames else _kept(item)[0],
            unsolved=not renames,
        )

    def why(self, row: ToolRow) -> Why:
        item = mapping(row.payload)
        if row.answer:
            return why_answer(row, words.OTHER_FORMAT_WHY_RIGHT())
        if row.unread:
            unknown = item.get("status") == _UNRECOGNIZED
            why = words.TAGS_WHY_UNRECOGNIZED if unknown else words.RELEASE_IDS_WHY_UNREADABLE
            return Why(title=row.cells[0], path=row.key, text=why_left_out(item) or why())
        renames = row.selectable
        mka = item.get("kind") == "mka_name"
        reason = words.OTHER_FORMAT_WHY_MKA if mka else words.OTHER_FORMAT_WHY_RENAME
        follows = words.TOOL_ADAPTER_RENAME_NEW if mka else words.OTHER_FORMAT_PLEX_CARRY
        name = Change(_name(row.key), _name(item.get("suggested_path")))
        return Why(
            title=row.cells[0],
            path=row.key,
            text=reason() if renames else _kept(item)[1],
            changes=((words.OTHER_FORMAT_NAME(), name),) if renames else (),
            facts=((words.OTHER_FORMAT_HOLDS(), row.cells[1]),),
            note=follows() if renames else "",
        )

    # Apply and Undo ----------------------------------------------------------------------------

    def apply_label(self, count: int) -> str:
        return words.OTHER_FORMAT_APPLY(n=count)

    preview_title = words.TOOL_ADAPTER_RENAME_FILES
    ready_text = words.TOOL_ADAPTER_RENAME_READY
    raises_limits = False

    def _preview_part(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        paths = [Path(row.key) for row in rows]
        preview = mapping(service.preview_content_mismatch_rename(paths))
        # Never another name than the list showed: a file that would get one now is left out.
        other = self._other_names(rows, preview)
        if other:
            paths = [path for path in paths if path not in other]
            preview = mapping(service.preview_content_mismatch_rename(paths)) if paths else {}
            if not paths or self._other_names(rows, preview):
                return PreviewOutcome(None, 0, words.RELEASE_IDS_OTHER_NOW(n=len(other)))
        items = entries(preview.get("items"))
        ready = [item for item in items if item.get("status") == "ready"]
        left = [item for item in items if item.get("status") != "ready"]
        if ready and preview.get("playlist_refusal"):
            # A local playlist that may name a file cannot be checked.
            problems = entries(preview.get("playlist_problems"))
            named = next((str(item["path"]) for item in problems if item.get("path")), "")
            refusal = str(preview["playlist_refusal"]) + (f" ({named})" if named else "")
            return PreviewOutcome(None, 0, refusal)
        if not ready or not preview.get("confirmation_id"):
            nothing = words.TOOL_ADAPTER_NOTHING_RENAME(excluded=len(left))
            why = f": {left[0].get('message') or left[0].get('reason')}" if left else "."
            return PreviewOutcome(None, 0, nothing + why)
        capacity = mapping(preview.get("recovery_capacity"))
        if capacity.get("allowed") is False:
            return PreviewOutcome(
                None, 0, words.TOOL_ADAPTER_NO_CAPACITY(detail=str(capacity.get("message")))
            )
        count = len(ready)
        files_text = words.TOOL_ADAPTER_NUMBER_FILES(n=count)
        return PreviewOutcome(
            self._confirmation(preview, ready, left, files_text, len(other)),
            count,
            words.TOOL_ADAPTER_RENAME_READY(files_text=files_text),
            planned=tuple(str(item["path"]) for item in ready),
            context={
                "confirmation_id": str(preview["confirmation_id"]),
                "paths": [str(path) for path in paths],
                "keys": [row.key for row in rows],
                "left_out": reasons_by_file(left),
                "capacity": capacity,
            },
        )

    @staticmethod
    def _other_names(rows: Sequence[ToolRow], preview: Mapping[str, Any]) -> set[Path]:
        shown = {Path(row.key): mapping(row.payload).get("suggested_path") for row in rows}
        return {
            path
            for item in entries(preview.get("items"))
            if item.get("status") == "ready"
            and (
                (path := Path(str(item.get("path")))) not in shown
                or str(item.get("target_path")) != str(shown[path])
            )
        }

    def _confirmation(
        self,
        preview: Mapping[str, Any],
        ready: Sequence[Mapping[str, Any]],
        left: Sequence[Mapping[str, Any]],
        files_text: str,
        other: int = 0,
    ) -> WriteConfirmationSpec:
        count = len(ready)
        # The local playlist lines that follow the files.
        playlist_rows = playlist_removal_rows(preview)
        mka = sum(item.get("kind") == "mka_name" for item in ready)
        title = words.TOOL_ADAPTER_RENAME_FILES(n=count)
        rename = (
            words.TOOL_ADAPTER_RENAME_SUMMARY
            if not mka
            else words.TOOL_ADAPTER_RENAME_MKA
            if mka == count
            else words.TOOL_ADAPTER_RENAME_MIXED
        )
        summary = [
            rename(files_text=files_text) + ".",
            words.APPLY_RETAINED_ALL(),
            words.TOOL_ADAPTER_RENAME_NEW() if mka else words.OTHER_FORMAT_PLEX_CARRY(),
        ]
        if playlist_rows:
            summary.append(words.TOOL_ADAPTER_PLAYLIST_LINES(n=len(playlist_rows)))
        return WriteConfirmationSpec(
            title=title,
            summary=" ".join(summary),
            rows=(
                *(
                    ChangeRow(
                        self._labels.get(str(item["path"]), _name(item["path"])),
                        words.TOOL_ADAPTER_FILE_NAME(),
                        _name(item["path"]),
                        _name(item["target_path"]),
                        f"{item['path']} → {item['target_path']}",
                    )
                    for item in ready
                ),
                *playlist_rows,
            ),
            steps=(
                words.TOOL_ADAPTER_CHECK_RENAME(),
                words.TOOL_ADAPTER_BACKUP(),
                words.TOOL_ADAPTER_LOG_RENAME(),
                *((words.TOOL_ADAPTER_WRITE_PLAYLISTS(),) if playlist_rows else ()),
                words.TOOL_ADAPTER_SCAN_RENAME(),
            ),
            # Library folders the playlist search could not look in, for information, and the
            # playlist review's plain notes, which need no choice.
            **playlist_exception_dialog_fields(
                entries(preview.get("playlist_problems")),
                (
                    *((words.RELEASE_IDS_OTHER_NOW(n=other),) if other else ()),
                    *warning_lines(preview),
                    *((str(preview["recovery_notice"]),) if preview.get("recovery_notice") else ()),
                    *refused_lines(left),
                ),
                entries(preview.get("playlist_notes")),
            ),
            unchanged=(
                words.TOOL_ADAPTER_AUDIO(),
                words.TOOL_ADAPTER_TAGS(),
                words.TOOL_ADAPTER_FOLDERS(),
            ),
            confirm_label=title,
            can_undo=True,
        ).for_files(item["path"] for item in ready)

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        return service.execute_content_mismatch_rename(
            paths, confirmation_id=confirmation_id, progress=progress
        )

    def _applied(self, result: Mapping[str, Any]) -> ApplyOutcome:
        done = super()._applied(result)
        said = [words.OTHER_FORMAT_DONE(n=done.count)]
        if playlists := len(entries(result.get("playlist_edits"))):
            said.append(words.OTHER_FORMAT_DONE_PLAYLISTS(n=playlists))
        scan = str(mapping(result.get("registration")).get("scan") or "done")
        return replace(
            done,
            message=" ".join(said),
            result_files=tuple(
                str(item["target"]) for item in entries(result.get("changes")) if item.get("target")
            ),
            problems=(
                *done.problems,
                *(() if scan == "done" else (words.OTHER_FORMAT_NOT_SCANNED(),)),
            ),
        )

    def _written_paths(self, result: Mapping[str, Any]) -> frozenset[Path]:
        changes = entries(result.get("changes"))
        return frozenset(Path(str(item.get("source"))) for item in changes)

    def _apply_lines(self, result: Mapping[str, Any]) -> tuple[str, ...]:
        return tuple(
            f"  {item.get('source')} → {item.get('target')}"
            for item in entries(result.get("changes"))
        )

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        return service.undo_content_mismatch_rename(operation_id)

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return names_question(outcome.count).for_files(outcome.result_files, undo=True)


__all__ = ["ContentMismatchTool"]
