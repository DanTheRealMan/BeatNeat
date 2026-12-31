"""Tools > Media servers > Kodi > Playlists: repair the entries that point to a moved file.

**Check** reads the playlists one Kodi saved (``media_servers.kodi.playlists.repair.preview``).
BeatNeat's own history has to show exactly one place where the file is now. The repair changes
every listed entry together, keeps verified copies of the playlists, and has an Undo."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from beatneat.application.playlist_catch_up import undo_id
from beatneat.ui import review_messages as words
from beatneat.ui.media_servers_page import (
    KODI_PLAYLISTS,
    KodiTask,
    device_of,
    file_and_folder,
    first_names,
)
from beatneat.ui.path_words import path_ends
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import plural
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
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

PREVIEW: Final = "media_servers.kodi.playlists.repair.preview"
EXECUTE: Final = "media_servers.kodi.playlists.repair.execute"
UNDO: Final = "library.playlists.catch_up.undo"
_REPAIR: Final = "repair"
_LEFT: Final = "left"
_UNCERTAIN: Final = "Playlist result unavailable. Check Activity before trying again."


@dataclass(frozen=True, slots=True)
class _Repair:
    device: str
    confirmation_id: str = field(repr=False)
    paths: frozenset[str]
    # The listed entries, with the playlist each is in.
    entries: tuple[tuple[str, str], ...] = ()


def _write(service: Any, operation: str, arguments: dict[str, str]) -> Mapping[str, Any]:
    """A lost reply may follow a commit. Never retry it or infer success."""
    try:
        result = service.invoke(operation, arguments)
    except Exception as error:
        raise ValueError(f"{error} {_UNCERTAIN}") from error
    if not isinstance(result, Mapping):
        raise ValueError(_UNCERTAIN)
    receipt = result.get("operation_id")
    message = result.get("message")
    files = result.get("changed" if operation == EXECUTE else "restored")
    if (
        not isinstance(receipt, str)
        or not re.fullmatch("[a-f0-9]{32}", receipt)
        or not isinstance(message, str)
        or not message.strip()
        or not isinstance(files, list)
        or any(not isinstance(path, str) or not path.strip() for path in files)
        or len(set(files)) != len(files)
    ):
        raise ValueError(_UNCERTAIN)
    return result


@dataclass(frozen=True, slots=True)
class _Playlist:
    """The playlist of an entry to repair, shared by its rows (``entries``: each line's whole
    change; ``ToolRow.change`` has its ends), or (``plan`` None) one with an entry that can't be
    repaired and why."""

    path: str
    reason: str = ""
    plan: tuple[str, object, int] | None = None
    entries: dict[str, Change] = field(default_factory=dict, compare=False)


def _in_chip(row: ToolRow, value: str) -> bool:
    return row.selectable == (value == _REPAIR)


class KodiPlaylistTool(KodiTask):
    key = "kodi_playlists"
    task = KODI_PLAYLISTS
    takes_all = words.KODI_ENTRIES_ALL
    description = words.KODI_PLAYLISTS_START.text
    start_text = words.KODI_PLAYLISTS_START.text
    touches = ("server", "undo")
    columns: tuple[str, ...] = (
        words.KODI_PLAYLIST.text,
        words.KODI_LINE.text,
        words.KODI_ENTRY.text,
    )
    change_column = words.KODI_ENTRY.text
    column_widths = (230, 70, 480)
    item_heading = words.KODI_PLAYLIST.text
    noun = "entry"
    cancellable = False
    apply_kind = "write"
    undo_text = words.KODI_ENTRIES_UNDO.text
    # The confirmation of the list that was repaired, until a check brings a new list.
    _sent: str | None = None
    other_filters = (
        ToolFilter(
            "show",
            words.SERVERS_SHOW.text,
            kind="chips",
            choices=(
                (words.KODI_TO_REPAIR.text, _REPAIR),
                (words.KODI_CANT_REPAIR.text, _LEFT),
            ),
            match=_in_chip,
            tooltip=words.KODI_COVERS_HELD_TIP.text,
        ),
    )

    @property
    def server_name(self) -> str:
        return words.KODI_PLAYLISTS_TOUCHED()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        del is_cancelled
        device = device_of(query)
        if not device:
            raise ValueError(words.KODI_DEVICE_FIRST())
        progress(0, 1, "")
        result = service.invoke(PREVIEW, {"device": device})
        playlists = result.get("playlists", ())
        problems = result.get("playlist_problems", ())
        if not playlists:
            # The folder itself can't be read: that is no "nothing to repair".
            for issue in problems:
                if issue.get("kind") == "folder":
                    raise ValueError(str(issue["reason"]))
        found = sum(len(playlist["entries"]) for playlist in playlists)
        confirmation = result.get("confirmation_id")
        if found and (
            str(result.get("device") or "").casefold() != device.casefold()
            or not isinstance(confirmation, str)
            or not re.fullmatch("[a-f0-9]{64}", confirmation)
        ):
            raise ValueError(words.SERVERS_CHECK_AGAIN())
        plan = (device, confirmation, found)
        self._sent = None
        rows: list[ToolRow] = []
        for playlist in playlists:
            path = str(playlist["path"])
            name, payload = file_and_folder(path)[0], _Playlist(path, plan=plan)
            for entry in playlist["entries"]:
                line, before, after = str(entry["line"]), entry["before"], entry["after"]
                payload.entries[line] = Change(before, after)
                now, then = path_ends(before, after)
                rows.append(
                    ToolRow(
                        f"{path}:{line}",
                        (name, line, f"{now} → {then}"),
                        "",
                        tooltip=f"{path}\n{before} → {after}",
                        change=Change(now, then, whole=f"{before} → {after}"),
                        payload=payload,
                    )
                )
        # A playlist that was not checked to its end has no answer; the lines that can't be put
        # right have one.
        unread = [str(path) for path in result.get("unread_playlists") or ()]
        unlisted = int(result.get("unlisted_problems") or 0)
        seen = 0
        for number, issue in enumerate(problems):
            path = str(issue["path"] or "")
            open_line = path not in unread and not (unlisted and not path)
            seen += open_line
            rows.append(
                ToolRow(
                    f"issue:{number}",
                    (file_and_folder(path)[0], "", ""),
                    "",
                    selectable=False,
                    tooltip=path,
                    payload=_Playlist(path, str(issue["reason"])),
                    left_out=words.KODI_CANT_REPAIR(),
                    unread=path in unread,
                    unsolved=open_line,
                )
            )
        progress(1, 1, "")
        notes = [words.KODI_ENTRIES_READ(device=device)]
        if found:
            notes.append(words.KODI_ENTRIES_HOW())
        if unread:
            names = first_names([file_and_folder(path)[0] for path in unread])
            notes.append(words.KODI_LISTS_UNREAD(n=len(unread), names=names))
        if unlisted:
            notes.append(words.KODI_PROBLEMS_MORE(n=unlisted))
        return self.ended(
            AuditOutcome(
                tuple(rows),
                # The saved record of the last check stays in English.
                f"{plural(found, 'proposed replacement')}",
                " ".join(notes),
                found,
                lines=tuple(
                    f"{mapping['local_root']} → {mapping['server_root']}"
                    for mapping in result.get("mappings", ())
                ),
                counts={_REPAIR: found, _LEFT: len(problems) + max(unlisted - 1, 0)},
            ),
            unread={UNREADABLE: len(unread)},
            unsolved=seen + unlisted,
        )

    def found_text(self, found: int) -> str:
        return words.KODI_ENTRIES(n=found) if found else self.nothing_found(words.KODI_ENTRIES_NONE)

    def why(self, row: ToolRow) -> Why:
        playlist: _Playlist = row.payload
        if row.change is None:
            return Why(title=row.cells[0], path=playlist.path, text=playlist.reason)
        return Why(
            title=row.cells[0],
            path=playlist.path,
            text=words.KODI_WHY_ENTRY(),
            changes=((words.TOOL_KODI_LINE(value=row.cells[1]), playlist.entries[row.cells[1]]),),
            note=words.KODI_WHY_ENTRY_NOTE(),
        )

    def apply_label(self, count: int) -> str:
        return words.KODI_ENTRIES_APPLY(n=count)

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        selected = [row for row in rows if row.selectable]
        if not selected:
            return PreviewOutcome(None, 0, words.TOOL_KODI_NO_ENTRIES())
        plan = selected[0].payload.plan
        device, confirmation, total = plan
        if confirmation == self._sent:
            # Repaired, or undone since: the playlists have to be read again first.
            return PreviewOutcome(None, 0, words.SERVERS_SENT())
        if (
            len(selected) != total
            or len({row.key for row in selected}) != total
            or any(row.payload.plan is not plan or row.change is None for row in selected)
            or (query is not None and device_of(query) != device)
        ):
            return PreviewOutcome(None, 0, words.KODI_ENTRIES_ALL())
        summary = words.TOOL_KODI_REPAIR_COUNT(n=total, device=device)
        spec = WriteConfirmationSpec(
            title=words.TOOL_KODI_REPAIR(),
            summary=summary,
            rows=tuple(
                ChangeRow(
                    row.cells[0],
                    words.TOOL_KODI_LINE(value=row.cells[1]),
                    row.change.now,
                    row.change.after or "",
                    tooltip=row.tooltip,
                )
                for row in selected
                if row.change is not None
            ),
            steps=(words.TOOL_KODI_VERIFY(),),
            unchanged=(
                words.TOOL_KODI_MUSIC(),
                words.TOOL_KODI_OTHER_ENTRIES(),
                words.TOOL_KODI_SMART(),
            ),
            reversibility=words.TOOL_KODI_REVERSIBLE(),
            confirm_label=words.TOOL_KODI_CONFIRM(),
            kind="write",
        )
        repair = _Repair(
            device,
            confirmation,
            frozenset(row.payload.path for row in selected),
            tuple((row.key, row.payload.path) for row in selected),
        )
        return PreviewOutcome(spec, total, summary, context=repair)

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        plan = preview.context
        if preview.spec is None or not isinstance(plan, _Repair):
            raise ValueError(words.SERVERS_CHECK_AGAIN())
        result = _write(
            service, EXECUTE, {"device": plan.device, "confirmation_id": plan.confirmation_id}
        )
        changed = frozenset(result["changed"])
        stopped = result.get("stopped")
        undo = result.get("undo_operation_id")
        if (
            not isinstance(stopped, bool)
            or not changed.issubset(plan.paths)
            or (not stopped and changed != plan.paths)
            or (undo is not None and undo != result["operation_id"])
        ):
            raise ValueError(_UNCERTAIN)
        self._sent = plan.confirmation_id
        # The write names playlists, and the list has their entries.
        written = tuple(key for key, path in plan.entries if path in changed)
        return ApplyOutcome(result["message"], undo, len(written), written=written)

    def undo(self, service: Any, operation_id: str) -> str:
        result = _write(service, UNDO, {"operation_id": operation_id})
        if result["operation_id"] != undo_id(operation_id) or not result["restored"]:
            raise ValueError(_UNCERTAIN)
        return str(result["message"])

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return WriteConfirmationSpec(
            title=words.TOOL_KODI_UNDO(),
            summary=words.TOOL_KODI_UNDO_SUMMARY(),
            rows=(),
            steps=(words.TOOL_KODI_UNDO_CHECK(),),
            reversibility=words.TOOL_KODI_UNDO_NOTE(),
            confirm_label=words.TOOL_KODI_UNDO_CONFIRM(),
            kind="write",
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        return words.KODI_WHY_ENTRY()


__all__ = ["KodiPlaylistTool"]
