"""Tools > Kodi library: Kodi's Clean on request and a folder's cover refresh (0.8.63).

Kodi's Clean removes every song whose file Kodi can't find, with its history, so it runs only
from here: **Find** previews the exact songs it would remove (or says why it is refused: a
mapped folder not reachable here or a Kodi music source that looks missing from this
computer, songs outside the mapped folders, Kodi: Clean the library set to Never), and
**Run** asks for confirmation before starting the operation. Activity shows its progress
with Pause, Continue and Cancel. A cover refresh lists the cached pictures of one folder's
songs and folder images on every enabled Kodi device, and drops them. Both change Kodi's library
only, never a file, so they use the normal button style.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from beatneat.application.kodi_cover_guidance import COVER_GUIDANCE
from beatneat.domain.listener_history import points_to_stars
from beatneat.messages import display_number
from beatneat.ui import review_messages as msg
from beatneat.ui.kodi_settings import history_words
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_run import ApplyOutcome, AuditOutcome, PreviewOutcome, ToolFilter, ToolRow
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

CLEAN_PREVIEW = "media_servers.kodi.clean.preview"
CLEAN = "media_servers.kodi.clean"
COVERS_PREVIEW = "media_servers.kodi.covers.preview"
COVERS = "media_servers.kodi.covers.refresh"


def _removed_song(history: object, row: ToolRow) -> tuple[tuple[str, ...], str, str]:
    why = row.why
    if isinstance(history, Mapping):
        rating = history.get("rating")
        score = msg.EFFECT_NONE()
        if isinstance(rating, int | float):
            stars = points_to_stars(float(rating))
            if stars is not None:
                score = msg.EFFECT_STARS(rating=display_number(rating), n=stars)
        why = msg.EFFECT_PLAYS(
            rating=score,
            n=int(history.get("plays") or 0),
            last=str(history.get("last_played") or "") or msg.EFFECT_NEVER(),
        )
    return (*row.cells[:2], msg.TOOL_SERVERAUDIT_REMOVED()), why, row.tooltip


def _cached_pictures(count: int, row: ToolRow) -> tuple[tuple[str, ...], str, str]:
    return (
        (*row.cells[:2], msg.TOOL_SERVERAUDIT_DROP(n=count)),
        msg.TOOL_KODI_COVER_GUIDANCE(),
        row.tooltip,
    )


@dataclass(frozen=True, slots=True)
class _CleanScope:
    """Clean is device-wide even when the server returns only the first rows."""

    confirmation: str
    device: str
    keys: frozenset[str]
    count: int


class KodiLibraryTool:
    key = "kodi_library"
    name = "Kodi library"
    # 0.9.8: Kodi can't put cleaned songs back: no Undo step on the step rail.
    has_undo = False
    description = f"Clean Kodi's library of songs whose files are gone. {COVER_GUIDANCE}"
    help_topic = "media-servers"
    columns: tuple[str, ...] = ("File", "Kodi", "What")
    why_column = "What Kodi keeps"
    noun = "song"
    cancellable = False
    takes_query = True
    apply_kind = "read"
    apply_text = "Run in Kodi"

    @staticmethod
    def apply_style(query: Mapping[str, Any]) -> str:
        """0.9.8: Clean removes songs from Kodi's library with no Undo: the red button (a
        folder's cover refresh stays the ordinary one)."""

        return "remove" if (query.get("action") or "clean") == "clean" else ""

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
                    display_text=partial(_cached_pictures, len(line.get("textures") or ())),
                )
                for line in result.get("lines") or ()
            )
            headline = str(result.get("headline") or result.get("message") or "")
            return AuditOutcome(
                rows,
                headline,
                f"{COVER_GUIDANCE} Scan saved folders in Tools > Kodi album covers "
                "or use Kodi's Update library.",
                len(rows),
                read=1,
                total=1,
                display_summary=lambda: (
                    headline,
                    msg.TOOL_KODI_COVER_GUIDANCE() + " " + msg.TOOL_SERVERAUDIT_SCAN(),
                ),
            )
        result = service.invoke(CLEAN_PREVIEW, arguments)
        progress(1, 1, "Read Kodi's songs")
        if result.get("status") != "ready":
            reasons = result.get("reasons") or [result.get("message") or ""]
            refused = result.get("status") == "refused"
            response = str(result.get("message") or "")
            reasons_text = " ".join(str(reason) for reason in reasons)
            return AuditOutcome(
                (),
                "Clean is refused" if refused else response or "Nothing to clean",
                reasons_text,
                0,
                read=1,
                total=1,
                display_summary=lambda: (
                    msg.TOOL_SERVERAUDIT_REFUSED()
                    if refused
                    else response or msg.TOOL_SERVERAUDIT_NOTHING(),
                    reasons_text,
                ),
            )
        lines = result.get("lines") or ()
        more = int(result.get("more") or 0)
        count = int(result.get("count", len(lines) + more))
        confirmation = result.get("confirmation_id")
        keys = tuple(str(line.get("songid")) for line in lines)
        listed = frozenset(keys)
        if (
            not isinstance(confirmation, str)
            or not confirmation.strip()
            or more < 0
            or count != len(lines) + more
            or len(listed) != len(keys)
        ):
            return AuditOutcome(
                (),
                "Find again: the preview is not current.",
                "",
                0,
                display_summary=lambda: (msg.TOOL_KODI_PREVIEW_CHANGED(), ""),
            )
        scope = _CleanScope(confirmation, str(result.get("device") or "Kodi"), listed, count)
        rows = tuple(
            ToolRow(
                key,
                (
                    str(line.get("file") or ""),
                    scope.device,
                    "Removed from Kodi's library",
                ),
                history_words(line.get("history")),
                display_text=partial(_removed_song, line.get("history")),
                payload=scope,
            )
            for key, line in zip(keys, lines, strict=True)
        )
        headline = str(result.get("headline") or "")
        response = str(result.get("message") or "")
        note = response
        if more:
            note += f" Clean also removes {plural(more, 'more song')} beyond these rows."
        return AuditOutcome(
            rows,
            headline,
            note,
            len(rows),
            read=1,
            total=1,
            display_summary=lambda: (
                headline,
                response + " " + msg.EFFECT_EXTRA(n=more) if more else response,
            ),
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        first = rows[0].payload if rows else None
        if (query or {}).get("action") == "covers":
            if (
                not isinstance(first, str)
                or not first.strip()
                or any(row.payload != first for row in rows)
            ):
                return PreviewOutcome(None, 0, msg.TOOL_KODI_PREVIEW_CHANGED())
            return PreviewOutcome(
                None,
                len(rows),
                " ".join(
                    (
                        msg.TOOL_KODI_DROP(n=len(rows)),
                        msg.TOOL_KODI_COVER_GUIDANCE(),
                        msg.TOOL_KODI_MUSIC_SAME(),
                    )
                ),
                context={"confirmation_id": first, "covers": True},
                refresh_operation=COVERS,
            )
        if not isinstance(first, _CleanScope):
            return PreviewOutcome(None, 0, msg.TOOL_KODI_PREVIEW_CHANGED())
        # The table supplies rows in display order. Require every listed song exactly
        # once from this audit, independently of sorting and the device-wide total.
        if (
            len(rows) != len(first.keys)
            or {row.key for row in rows} != first.keys
            or any(row.payload is not first or not row.selectable for row in rows)
        ):
            return PreviewOutcome(None, 0, msg.TOOL_KODI_ALL_SONGS())
        spec = WriteConfirmationSpec(
            title=msg.EFFECT_TITLE(n=first.count),
            kind="change",
            eyebrow=msg.EFFECT_SCOPE(),
            scope=first.device,
            summary=msg.EFFECT_SUMMARY(n=first.count, device=first.device),
            rows=tuple(
                ChangeRow(
                    row.cells[0],
                    msg.EFFECT_HISTORY(),
                    row.text_for_display()[1],
                    msg.TOOL_SERVERAUDIT_REMOVED(),
                )
                for row in rows[:10]
            ),
            steps=(msg.EFFECT_CHECK(), msg.EFFECT_ALL()),
            unchanged=(msg.EFFECT_FILES(),),
            reversibility=msg.EFFECT_LOST(),
        )
        return PreviewOutcome(
            spec,
            first.count,
            msg.EFFECT_READY(n=first.count),
            context={"confirmation_id": first.confirmation, "covers": False},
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
