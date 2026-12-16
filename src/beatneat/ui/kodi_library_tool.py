"""Tools > Kodi library: Kodi's Clean on request and a folder's cover refresh (0.8.63).

Kodi's Clean removes every song whose file Kodi can't find, with its history, so it runs only
from here: **Find** previews the exact songs it would remove (or says why it is refused: a
mapped folder not reachable here or a Kodi music source that looks missing from this
computer, songs outside the mapped folders, Kodi: Clean the library set to Never), and
**Run** sends it as an operation run, so Activity shows its progress with Pause, Continue and
Cancel. A cover refresh lists the cached pictures of one folder's
songs and folder images on every enabled Kodi device, and drops them. Both change Kodi's library
only, never a file, so they use the normal button style.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from beatneat.application.kodi_cover_guidance import COVER_GUIDANCE
from beatneat.ui.kodi_settings import history_words
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_run import ApplyOutcome, AuditOutcome, PreviewOutcome, ToolFilter, ToolRow
from beatneat.ui.write_confirmation import WriteConfirmationSpec

CLEAN_PREVIEW = "media_servers.kodi.clean.preview"
CLEAN = "media_servers.kodi.clean"
COVERS_PREVIEW = "media_servers.kodi.covers.preview"
COVERS = "media_servers.kodi.covers.refresh"


class KodiLibraryTool:
    key = "kodi_library"
    name = "Kodi library"
    description = f"Clean Kodi's library of songs whose files are gone. {COVER_GUIDANCE}"
    help_topic = "media-servers"
    columns: tuple[str, ...] = ("File", "Kodi", "What")
    why_column = "What Kodi keeps"
    noun = "song"
    cancellable = False
    takes_query = True
    apply_kind = "read"
    apply_text = "Run in Kodi"
    show_footnote = False
    full_tool_key = "media_servers_settings"
    full_tool_label = "Set up Kodi"
    filters = (
        ToolFilter(
            "action",
            "Kodi task",
            kind="choice",
            choices=(
                ("Clean the library", "clean"),
                ("Refresh a folder's cached covers", "covers"),
            ),
            tooltip=f"Clean removes songs whose files are gone. {COVER_GUIDANCE}",
        ),
        ToolFilter(
            "device",
            "Kodi device (optional)",
            placeholder="Device name; blank for the first enabled device",
            tooltip="Name a Kodi device from Settings, or leave it blank.",
        ),
        ToolFilter(
            "folder",
            "Local folder (covers)",
            placeholder="Absolute local folder for a replaced cover",
            tooltip=COVER_GUIDANCE,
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
        query = query or {}
        device = str(query.get("device") or "").strip() or None
        arguments: dict[str, Any] = {} if device is None else {"device": device}
        progress(0, 1, "Reading Kodi")
        if query.get("action") == "covers":
            folder = str(query.get("folder") or "").strip()
            if not folder:
                raise ValueError("Enter the absolute local folder whose covers Kodi drops.")
            result = service.invoke(COVERS_PREVIEW, {**arguments, "folder": folder})
            progress(1, 1, "Read Kodi's cached covers")
            rows = tuple(
                ToolRow(
                    f"{line.get('device', '')}:{line.get('n')}",
                    (
                        str(line.get("file") or ""),
                        str(line.get("device") or "Kodi"),
                        f"Drop {plural(len(line.get('textures') or ()), 'cached picture')}",
                    ),
                    COVER_GUIDANCE,
                    payload=result.get("confirmation_id"),
                )
                for line in result.get("lines") or ()
            )
            return AuditOutcome(
                rows,
                str(result.get("headline") or result.get("message") or ""),
                f"{COVER_GUIDANCE} Scan saved folders in Tools > Kodi album covers "
                "or use Kodi's Update library.",
                len(rows),
                read=1,
                total=1,
            )
        result = service.invoke(CLEAN_PREVIEW, arguments)
        progress(1, 1, "Read Kodi's songs")
        if result.get("status") != "ready":
            reasons = result.get("reasons") or [result.get("message") or ""]
            return AuditOutcome(
                (),
                "Clean is refused"
                if result.get("status") == "refused"
                else str(result.get("message") or "Nothing to clean"),
                " ".join(str(reason) for reason in reasons),
                0,
                read=1,
                total=1,
            )
        rows = tuple(
            ToolRow(
                str(line.get("songid")),
                (
                    str(line.get("file") or ""),
                    str(result.get("device") or "Kodi"),
                    "Removed from Kodi's library",
                ),
                history_words(line.get("history")),
                payload=result.get("confirmation_id"),
            )
            for line in result.get("lines") or ()
        )
        more = int(result.get("more") or 0)
        note = str(result.get("message") or "")
        if more:
            note += f" {plural(more, 'more song')} are in the journal's preview."
        return AuditOutcome(
            rows, str(result.get("headline") or ""), note, len(rows), read=1, total=1
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        confirmations = {row.payload for row in rows if isinstance(row.payload, str)}
        if len(confirmations) != 1:
            return PreviewOutcome(None, 0, "Find again: the preview is not current.")
        (confirmation,) = confirmations
        covers = (query or {}).get("action") == "covers"
        if not covers and len(rows) != len([row for row in rows if row.selectable]):
            return PreviewOutcome(None, 0, "Clean removes every listed song.")
        message = (
            f"Ready to drop {plural(len(rows), 'cached cover')} from Kodi. {COVER_GUIDANCE} "
            "Music files stay as they are."
            if covers
            else f"Ready to run Kodi's Clean: it removes {plural(len(rows), 'listed song')} "
            "whose files are gone. Everything is checked again first. Music files stay as they "
            "are; Kodi can't put removed songs back."
        )
        return PreviewOutcome(
            None,
            len(rows),
            message,
            context={"confirmation_id": confirmation, "covers": covers},
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = preview.context if isinstance(preview.context, Mapping) else {}
        confirmation = context.get("confirmation_id")
        if not isinstance(confirmation, str):
            return ApplyOutcome("Find again: the preview is not current.", None)
        operation = COVERS if context.get("covers") else CLEAN
        submit = getattr(service, "submit_operation_run", None)
        if callable(submit):
            run = submit(operation, {"confirmation_id": confirmation}, transport="desktop")
            started = isinstance(run, Mapping) and run.get("run_id")
            return ApplyOutcome(
                "Started. Activity shows its progress and time left. Use Pause, Continue or Cancel."
                if started
                else "The job could not start.",
                None,
                preview.count,
            )
        result = service.invoke(operation, {"confirmation_id": confirmation})
        return ApplyOutcome(str(result.get("message") or "Done."), None, preview.count)

    def undo(self, _service: Any, _operation_id: str) -> str:
        return f"Kodi can't put removed songs back. {COVER_GUIDANCE}"

    def undo_spec(self, _outcome: ApplyOutcome) -> WriteConfirmationSpec:
        raise ValueError("Kodi's Clean and a cover refresh have no Undo.")

    def choose(self, _service: Any, _row: ToolRow, _value: str) -> str:
        return "Clean removes every listed song."


__all__ = ["KodiLibraryTool"]
