"""Plex sidecars on the shared Audit, Review, Preview, Apply and Undo page."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from beatneat.domain.plex_music_nfo import PLEX_NFO_SUPPORT_NOTE
from beatneat.ui import review_messages as msg
from beatneat.ui.plex_nfo_dialog import sidecar_fields, sidecar_preview_spec, sidecar_undo_spec
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolOption,
    ToolRow,
)
from beatneat.ui.write_confirmation import WriteConfirmationSpec


class PlexSidecarsTool:
    key = "plex_sidecars"
    name = "Plex music sidecars"
    description = f"Write one artist or album sidecar from a scanned track. {PLEX_NFO_SUPPORT_NOTE}"
    help_topic = "plex"
    columns: tuple[str, ...] = ("Destination", "Type", "Change")
    why_column = "Sidecar fields"
    noun = "sidecar"
    cancellable = False
    has_full_tool = False
    takes_query = True
    apply_text = "Write sidecar…"
    filters = (
        ToolFilter(
            "kind",
            "Sidecar type",
            kind="choice",
            choices=(("Album", "album"), ("Artist", "artist")),
        ),
    )
    options = (
        ToolOption(
            "replace_existing",
            "Include an existing sidecar",
            "Allow a preview of replacement. The exact original bytes are saved for Undo.",
        ),
    )

    def __init__(self, path: Path, write_blocker: Callable[[], str | None]) -> None:
        self._path = path
        self._write_blocker = write_blocker

    def audit(
        self,
        service: Any,
        progress: Progress,
        _is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        chosen = query or {}
        kind = str(chosen.get("kind") or "album")
        progress(0, 1, "Reading sidecar fields")
        proposal = service.invoke("plex.nfo.audit", {"path": str(self._path), "kind": kind})
        target = str(proposal["path"])
        count = proposal["scope_track_count"]
        tracks = "track" if count == 1 else "tracks"
        scope = f"{count:,} scanned {tracks} in the {kind} folder."
        progress(1, 1, "Read the sidecar fields")

        def display_scope() -> str:
            label = {
                "artist": msg.TOOL_SERVERAUDIT_IN_ARTIST,
                "album": msg.TOOL_SERVERAUDIT_IN_ALBUM,
            }.get(kind)
            return label(n=count) if label is not None else scope

        if proposal["action"] == "unchanged":
            return AuditOutcome(
                (),
                "The sidecar is up to date",
                scope,
                0,
                read=1,
                total=1,
                display_summary=lambda: (msg.TOOL_SERVERAUDIT_CURRENT(), display_scope()),
            )
        replaces = proposal["action"] == "replace"
        selectable = not replaces or bool(chosen.get("replace_existing"))
        change = "Replace existing" if replaces else "New file"
        xml = str(proposal["xml"])
        fields = sidecar_fields(xml)
        details = "\n".join(f"{row.field}: {row.after}" for row in fields)
        details += f"\n{scope}"
        if not selectable:
            details += (
                "\nChoose Include an existing sidecar and audit again to preview replacement."
            )

        def display_text(row: ToolRow) -> tuple[tuple[str, ...], str, str]:
            label = {"album": msg.TOOL_SERVER_ALBUM, "artist": msg.TOOL_SERVER_ARTIST}.get(kind)
            name = label() if label is not None else row.cells[1]
            action = msg.TOOL_SERVERAUDIT_REPLACE() if replaces else msg.TOOL_SERVERAUDIT_CREATE()
            values = [f"{field.field}: {field.after}" for field in sidecar_fields(xml)]
            values.append(display_scope())
            if not selectable:
                values.append(msg.TOOL_SERVERAUDIT_INCLUDE())
            return (target, name, action), "\n".join(values), row.tooltip

        return AuditOutcome(
            (
                ToolRow(
                    target,
                    (target, kind.capitalize(), change),
                    details,
                    selectable=selectable,
                    display_text=display_text,
                ),
            ),
            "One sidecar to review",
            f"{scope} Review the fields and destination before previewing.",
            int(selectable),
            read=1,
            total=1,
            display_summary=lambda: (
                msg.TOOL_SERVERAUDIT_ONE(),
                display_scope() + " " + msg.TOOL_SERVERAUDIT_REVIEW(),
            ),
        )

    def row_paths(self, _row: ToolRow) -> tuple[Path, ...]:
        """Offer Library navigation for the scanned source track."""

        return (self._path,)

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        if (
            not getattr(service, "writes_via_server", False)
            and not service.derived_writes_allowed()
        ):
            return PreviewOutcome(None, 0, msg.TOOL_NFO_WRITE_READY())
        if len(rows) != 1:
            return PreviewOutcome(None, 0, msg.TOOL_NFO_SELECT())
        chosen = query or {}
        result = service.invoke(
            "plex.nfo.preview",
            {
                "path": str(self._path),
                "kind": str(chosen.get("kind") or "album"),
                "replace_existing": bool(chosen.get("replace_existing")),
            },
        )
        spec = sidecar_preview_spec(result)
        return PreviewOutcome(
            spec,
            1,
            msg.TOOL_NFO_REVIEW(),
            context=str(result["confirmation_id"]),
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        if (
            not getattr(service, "writes_via_server", False)
            and not service.derived_writes_allowed()
        ):
            return ApplyOutcome(
                "Write the sidecar when this window can write to the database.", None
            )
        progress(0, 1, "Writing the reviewed sidecar")
        result = service.invoke("plex.nfo.execute", {"confirmation_id": preview.context})
        if result.get("status") != "committed":
            return ApplyOutcome("The sidecar write did not commit.", None)
        path = str(result["path"])
        progress(1, 1, "Verified the sidecar")
        return ApplyOutcome(
            f"Verified sidecar · {path}",
            str(result["operation_id"]),
            1,
            lines=(path,),
            context=path,
        )

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        if (
            not getattr(service, "writes_via_server", False)
            and not service.derived_writes_allowed()
        ):
            return ActionOutcome("Undo when this window can write to the database.", keep_undo=True)
        result = service.invoke("plex.nfo.undo", {"operation_id": operation_id})
        if result.get("status") != "undone":
            return ActionOutcome("The sidecar could not be restored.", keep_undo=True)
        return ActionOutcome(
            "Sidecar Undo complete. The written file is in recovery.", reaudit=True
        )

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return sidecar_undo_spec(str(outcome.context))

    def write_blocker(self, _paths: Sequence[Path]) -> str | None:
        return self._write_blocker()

    def choose(self, _service: Any, _row: ToolRow, _value: str) -> str:
        return "Choose the sidecar type before auditing."
