"""Tools workflow for checking and repairing a device's saved Kodi playlists."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from beatneat.application.playlist_catch_up import undo_id
from beatneat.ui import review_messages as msg
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_run import ApplyOutcome, AuditOutcome, PreviewOutcome, ToolFilter, ToolRow
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

PREVIEW: Final = "media_servers.kodi.playlists.repair.preview"
EXECUTE: Final = "media_servers.kodi.playlists.repair.execute"
UNDO: Final = "library.playlists.catch_up.undo"
_CONFIRMATION_ROWS: Final = 24
_UNCERTAIN: Final = "Playlist result unavailable. Check Activity before trying again."


@dataclass(frozen=True, slots=True)
class _Repair:
    device: str
    confirmation_id: str = field(repr=False)
    paths: frozenset[str]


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


class KodiPlaylistTool:
    key = "kodi_playlists"
    name = "Kodi playlists"
    description = "Repair saved playlist entries that still point to a moved library file."
    help_topic = "media-servers"
    columns: tuple[str, ...] = ("Playlist", "Line", "Old entry", "New entry")
    why_column = "What the check found"
    noun = "entry"
    cancellable = False
    takes_query = True
    apply_kind = "write"
    apply_text = "Repair playlists…"
    undo_text = "Undo playlist repair…"
    full_tool_key = "media_servers_settings"
    full_tool_label = "Set up Kodi"
    filters = (
        ToolFilter(
            "device",
            "Kodi device",
            placeholder="Saved Kodi device name",
            tooltip="Use Kodi for an unnamed device.",
        ),
    )

    def __init__(self, devices: tuple[str, ...] = ()) -> None:
        if devices:
            self.filters = (
                ToolFilter(
                    "device",
                    "Kodi device",
                    kind="choice",
                    choices=tuple((name, name) for name in devices),
                    choices_are_data=True,
                ),
            )
            self.full_tool_key = "kodi_playlist_activity"
            self.full_tool_label = "Open Activity"

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        device = str((query or {}).get("device") or "").strip()
        if not device:
            return AuditOutcome(
                (),
                "Choose a Kodi device",
                "Enter its saved device name.",
                0,
                display_summary=lambda: (
                    msg.TOOL_SERVERAUDIT_DEVICE(),
                    msg.TOOL_SERVERAUDIT_DEVICE_NOTE(),
                ),
            )
        progress(0, 1, "Checking the saved playlist folder")
        result = service.invoke(PREVIEW, {"device": device})
        entries = [
            (playlist["path"], entry)
            for playlist in result.get("playlists", ())
            for entry in playlist["entries"]
        ]
        confirmation = result.get("confirmation_id")
        if entries and (
            str(result.get("device") or "").casefold() != device.casefold()
            or not isinstance(confirmation, str)
            or not re.fullmatch("[a-f0-9]{64}", confirmation)
        ):
            raise ValueError("The playlist check did not match this device. Check it again.")
        payload = (device, confirmation, len(entries))
        rows = [
            ToolRow(
                f"{path}:{entry['line']}",
                (path, str(entry["line"]), entry["before"], entry["after"]),
                "Inventory history proves one current location.",
                selectable=isinstance(confirmation, str),
                display_text=lambda row: (row.cells, msg.TOOL_SERVERAUDIT_LOCATIONS(), row.tooltip),
                payload=payload,
            )
            for path, entry in entries
        ]
        for number, issue in enumerate(result.get("playlist_problems", ())):
            rows.append(
                ToolRow(
                    f"issue:{number}",
                    (str(issue["path"] or ""), "", "", ""),
                    issue["reason"],
                    selectable=False,
                )
            )
        progress(1, 1, "Checked the saved playlists")
        headline = f"{plural(len(entries), 'proposed replacement')}"
        note = "Only the proposed entries will be repaired. Check the other rows in Kodi."
        lines = tuple(
            f"{mapping['local_root']} → {mapping['server_root']}"
            for mapping in result.get("mappings", ())
        )
        count = len(entries)
        return AuditOutcome(
            tuple(rows),
            headline,
            note,
            count,
            read=1,
            total=1,
            lines=lines,
            display_summary=lambda: (
                msg.TOOL_SERVERAUDIT_REPLACEMENTS(n=count),
                msg.TOOL_SERVERAUDIT_REPAIR_NOTE(),
            ),
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        selected = [row for row in rows if row.selectable]
        if not selected:
            return PreviewOutcome(None, 0, msg.TOOL_KODI_NO_ENTRIES())
        device, confirmation, total = selected[0].payload
        if (
            len(selected) != total
            or len({row.key for row in selected}) != total
            or any(row.payload != selected[0].payload for row in selected)
            or (query is not None and str(query.get("device") or "").strip() != device)
        ):
            return PreviewOutcome(None, 0, msg.TOOL_KODI_ALL_ENTRIES())
        summary = msg.TOOL_KODI_REPAIR_COUNT(n=total, device=device)
        note = (
            (msg.TOOL_KODI_LIST_LIMIT(limit=_CONFIRMATION_ROWS),)
            if total > _CONFIRMATION_ROWS
            else ()
        )
        spec = WriteConfirmationSpec(
            title=msg.TOOL_KODI_REPAIR(),
            summary=summary,
            rows=tuple(
                ChangeRow(
                    row.cells[0], msg.TOOL_KODI_LINE(value=row.cells[1]), row.cells[2], row.cells[3]
                )
                for row in selected[:_CONFIRMATION_ROWS]
            ),
            steps=(msg.TOOL_KODI_VERIFY(),),
            problems=note,
            unchanged=(msg.TOOL_KODI_MUSIC(), msg.TOOL_KODI_OTHER_ENTRIES(), msg.TOOL_KODI_SMART()),
            reversibility=msg.TOOL_KODI_REVERSIBLE(),
            confirm_label=msg.TOOL_KODI_CONFIRM(),
            kind="write",
        )
        plan = _Repair(device, confirmation, frozenset(row.cells[0] for row in selected))
        return PreviewOutcome(spec, total, summary, context=plan)

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        plan = preview.context
        if preview.spec is None or not isinstance(plan, _Repair):
            raise ValueError("Check the saved playlists before repairing them.")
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
        return ApplyOutcome(result["message"], undo, len(changed))

    def undo(self, service: Any, operation_id: str) -> str:
        result = _write(service, UNDO, {"operation_id": operation_id})
        if result["operation_id"] != undo_id(operation_id) or not result["restored"]:
            raise ValueError(_UNCERTAIN)
        return str(result["message"])

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return WriteConfirmationSpec(
            title=msg.TOOL_KODI_UNDO(),
            summary=msg.TOOL_KODI_UNDO_SUMMARY(),
            rows=(),
            steps=(msg.TOOL_KODI_UNDO_CHECK(),),
            reversibility=msg.TOOL_KODI_UNDO_NOTE(),
            confirm_label=msg.TOOL_KODI_UNDO_CONFIRM(),
            kind="write",
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        return "Only locations proved by inventory history are offered."
