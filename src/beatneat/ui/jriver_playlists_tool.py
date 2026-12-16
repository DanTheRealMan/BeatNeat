"""Tools > JRiver playlists: give removed duplicate copies' places to the kept copies (0.8.64).

The desktop route of ``media_servers.jriver.playlists.repair.*``, on the shared five-step page:

* **Find** previews the repair (``.repair.preview``, read-only): each JRiver static playlist place
  a past removal left on a removed copy's old entry, the kept copy that takes it and whether it
  is replaced at the same position or dropped (the playlist holds the kept copy already). The
  Smartlists are listed and never touched. While the JRiver build is not verified for playlist
  edits, the page says the repair waits and offers no Start.
* **Repair…** shows one confirmation and submits ``.repair.execute`` as an operation run, so
  Activity shows "X of Y playlists done", the percentage and the time left, with Pause,
  Continue and Cancel.
* **Undo…** (the newest repair, from ``.journal``) rebuilds each playlist exactly from its
  journaled order (``.repair.undo``).

The repair changes JRiver's library only, never a file, so it uses the normal button style.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.application.jriver_playlists import SMARTLIST_NOTE
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

PREVIEW: Final = "media_servers.jriver.playlists.repair.preview"
EXECUTE: Final = "media_servers.jriver.playlists.repair.execute"
UNDO: Final = "media_servers.jriver.playlists.repair.undo"
JOURNAL: Final = "media_servers.jriver.playlists.journal"
ROWS: Final = 200
_ACTIONS: Final = {
    "replace": "The kept copy takes the place",
    "remove_stale": "Dropped: the playlist holds the kept copy already",
}
WAITS: Final = (
    "Playlist edits wait until your JRiver build is verified on a real install. The preview "
    "shows what the repair would do; it can't be started yet."
)


def _name(path: object) -> str:
    return PureWindowsPath(str(path or "")).name


def _recent_repair(service: Any) -> ApplyOutcome | None:
    try:
        journal = service.invoke(JOURNAL, {"limit": 5})
    except (RuntimeError, ValueError):
        return None
    for repair in journal.get("repairs") or ():
        states = {item.get("state") for item in repair.get("follow_ups") or ()}
        if states & {"COMPLETED", "STOPPED", "UNDO_STARTED", "ENTRY_APPLIED"}:
            count = len(repair.get("playlists") or ())
            return ApplyOutcome(
                f"The last JRiver playlist repair ({plural(count, 'playlist')})",
                str(repair.get("operation_id")),
                count,
            )
    return None


class JRiverPlaylistsTool:
    key = "jriver_playlists"
    name = "JRiver playlists"
    description = (
        "Give the places removed duplicate copies left in JRiver's static playlists to the kept "
        "copies, at the same positions, after an exact preview."
    )
    help_topic = "media-servers"
    columns: tuple[str, ...] = ("Playlist", "Place", "Removed copy", "Kept copy")
    why_column = "What happens"
    noun = "place"
    cancellable = True
    apply_kind = "read"
    apply_text = "Repair…"
    undo_text = "Undo the repair…"
    show_footnote = False
    full_tool_key = "media_servers_settings"
    full_tool_label = "Set up JRiver"
    takes_query = True
    filters = (
        ToolFilter(
            "removals",
            "Removals to check",
            kind="choice",
            choices=(
                ("Since the last repair", "since_last_repair"),
                ("All past removals", "all"),
            ),
            tooltip="By default only the removals since the last repair; Find again with All "
            "past removals to look at older ones too.",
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
        all_removals = (query or {}).get("removals") == "all"
        progress(0, 1, "Reading JRiver's playlists")
        result = service.invoke(PREVIEW, {"all_removals": all_removals})
        progress(1, 1, "Read JRiver's playlists")
        counts = result.get("counts") or {}
        confirmation = result.get("confirmation_id")
        rows = tuple(
            ToolRow(
                f"{item.get('playlist_id')}:{item.get('position')}",
                (
                    str(item.get("playlist_name") or ""),
                    str(item.get("position") or ""),
                    _name(item.get("removed_path")),
                    _name(item.get("target_path")),
                ),
                _ACTIONS.get(str(item.get("action")), str(item.get("message") or "")),
                selectable=bool(confirmation),
                tooltip=f"{item.get('removed_path')} → {item.get('target_path')}",
                payload=confirmation,
            )
            for item in result.get("items") or ()
        )
        smartlists = [str(item.get("name")) for item in result.get("smartlists") or ()]
        lines = [
            f"{plural(int(counts.get('stale_entries') or 0), 'place')} of removed copies in "
            f"{plural(int(counts.get('playlists') or 0), 'static playlist')}: "
            f"{int(counts.get('replace') or 0):,} to the kept copy, "
            f"{int(counts.get('remove_stale') or 0):,} dropped (held already), "
            f"{int(counts.get('target_not_in_jriver') or 0):,} kept copies not in JRiver, "
            f"{int(counts.get('no_retained_copy') or 0):,} without a kept copy"
        ]
        if smartlists:
            lines.append("Smartlists, never touched: " + ", ".join(smartlists))
            lines.append(SMARTLIST_NOTE)
        if result.get("removals_note"):
            lines.append(str(result["removals_note"]))
        note = WAITS if result.get("status") == "waits_for_verification" else ""
        if not note:
            note = (
                "Each playlist is read again before its change; its full order is journaled, so "
                "Undo rebuilds it exactly."
                if rows
                else "No JRiver playlist holds a removed copy's place."
            )
        return AuditOutcome(
            rows,
            lines[0],
            note,
            len(rows),
            read=1,
            total=1,
            lines=tuple(lines),
            recent_undo=_recent_repair(service),
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del service
        all_removals = (query or {}).get("removals") == "all"
        confirmations = {row.payload for row in rows if isinstance(row.payload, str)}
        if not rows:
            return PreviewOutcome(None, 0, "Nothing to repair.")
        if len(confirmations) != 1:
            return PreviewOutcome(None, 0, WAITS)
        if len(rows) != len([row for row in rows if row.selectable]):
            return PreviewOutcome(None, 0, "The repair takes every listed place.")
        (confirmation,) = confirmations
        title = f"Repair {plural(len(rows), 'playlist place')}"
        spec = WriteConfirmationSpec(
            title=title,
            eyebrow="Changes JRiver's playlists",
            kind="change",
            summary=(
                "Each removed copy's place goes to the kept copy at the same position; where the "
                "playlist holds the kept copy already, the place goes. Smartlists and media "
                "files are not touched."
            ),
            rows=tuple(
                ChangeRow(row.cells[0], f"Place {row.cells[1]}", row.cells[2], row.cells[3])
                for row in rows[:ROWS]
            ),
            steps=(
                "Read each playlist again; one that changed since this preview is refused.",
                "Journal the playlist's full order and read it back.",
                "Rebuild the playlist in the new order (Clear, then AddFiles) and read it back.",
                "Put each removed copy whose places all moved back on JRiver's waiting changes, "
                "so its old entry can go in that separate step (only under Remove).",
            ),
            problems=(
                (f"The confirmation lists the first {ROWS}; Results lists them all.",)
                if len(rows) > ROWS
                else ()
            ),
            unchanged=("media files", "Smartlists", "every other playlist entry"),
            reversibility="Undo rebuilds each playlist exactly from its journaled order.",
            confirm_label=title,
        )
        return PreviewOutcome(
            spec,
            len(rows),
            f"Ready to repair {plural(len(rows), 'playlist place')}.",
            context={"confirmation_id": confirmation, "all_removals": all_removals},
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        del progress
        context = preview.context if isinstance(preview.context, Mapping) else {}
        confirmation = context.get("confirmation_id")
        if not isinstance(confirmation, str):
            return ApplyOutcome("Find again: the preview is not current.", None)
        submit = getattr(service, "submit_operation_run", None)
        arguments = {
            "confirmation_id": confirmation,
            "all_removals": bool(context.get("all_removals")),
        }
        if callable(submit):
            run = submit(EXECUTE, arguments, transport="desktop")
            started = isinstance(run, Mapping) and run.get("run_id")
            return ApplyOutcome(
                "Started. Activity shows the playlists done, the time left, Pause, Continue and "
                "Cancel. Undo is offered here once the repair has run."
                if started
                else "The job could not start.",
                None,
                preview.count,
            )
        result = service.invoke(EXECUTE, arguments)
        undo = result.get("undo") or {}
        return ApplyOutcome(
            f"Repaired {plural(int(result.get('repaired_count') or 0), 'playlist')}.",
            str(undo.get("operation_id")) if undo.get("available") else None,
            int(result.get("repaired_count") or 0),
        )

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        result = service.invoke(UNDO, {"operation_id": operation_id})
        left = list(result.get("left_alone") or ())
        lines = tuple(f"Left alone: {item.get('file') or ''} {item.get('reason')}" for item in left)
        return ActionOutcome(
            f"Rebuilt {plural(int(result.get('undone_count') or 0), 'playlist')}"
            + (f"; {plural(len(left), 'playlist')} left alone." if left else "."),
            lines,
            reaudit=True,
        )

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return WriteConfirmationSpec(
            title="Undo the JRiver playlist repair",
            eyebrow="Changes JRiver's playlists",
            kind="change",
            summary=(
                "Each repaired playlist is rebuilt exactly from the order journaled just before "
                "the change. A playlist changed in JRiver since is left alone."
            ),
            rows=(),
            steps=(
                "Read each playlist; one changed in JRiver since is left alone.",
                "Rebuild it in its journaled order (Clear, then AddFiles) and read it back.",
            ),
            unchanged=("media files", "Smartlists"),
            confirm_label="Undo the repair",
        )

    def choose(self, _service: Any, _row: ToolRow, _value: str) -> str:
        return "The repair takes every listed place."


__all__ = ["JRiverPlaylistsTool"]
