"""Desktop Full Auto through the writer that produced its reviewed preview.

0.8.62 (round 3): a run paused on the automation server survives a restart of the window. The
controller keeps its run id, segment and tracks left on disk (``ui/durable_job``) and, at the
next start, ``ServerFullAuto.paused(...)`` takes it back without asking the server anything. Its
Continue reads the run first: a run that is no longer paused (finished, cancelled, continued
elsewhere) or a server that no longer holds the writer sets ``gone_reason`` in plain words, so
the window forgets it and says why. A Continue the server answers "already continued" (another
client won the single-winner Continue) never follows that other client's run.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from beatneat.application.move_warnings import summary_counts
from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    DesktopServer,
    DesktopServerRefused,
    DesktopServerUnavailable,
    RunContinuedElsewhere,
)
from beatneat.db.inventory_scope import normalize_path

EXECUTE = "library.full_auto.execute"
_SEGMENT_LISTS: Final = {
    "items",
    "album_undo_groups",
    "companion_review_paths",
    "cue_sheet_hold_paths",
}
# Why a paused Full Auto run can no longer continue from this window, by its status now.
NOT_PAUSED: Final = {
    "completed": "it finished on the background server meanwhile",
    "cancelled": "it was cancelled on the background server",
    "failed": "it ended on the background server",
    "refused": "it ended on the background server",
    "queued": "it was already continued elsewhere (Home's Running and next or another window)",
    "running": "it was already continued elsewhere (Home's Running and next or another window)",
}
GONE: Final = "the background server no longer has it"
NOT_WRITER: Final = (
    "the background server no longer holds the database writer (Home's Running and next still "
    "lists it)"
)


class ServerFullAuto:
    """Keep the verified holder and durable paused run across a new consent dialog."""

    def __init__(self, connect: Callable[[], DesktopServer]) -> None:
        self._connect = connect
        self._writer: DesktopServer | None = None
        self.paused_run: str | None = None
        self.remaining_paths: tuple[Path, ...] = ()
        self._paused_segment: int | None = None
        self._partial_summary: dict[str, Any] = {}
        # 0.8.62 (round 3): set when the paused run can't continue from here, in plain words.
        self.gone_reason: str | None = None
        # Taken back from disk after a restart: the writer is checked again on Continue.
        self.restored = False

    @classmethod
    def paused(
        cls,
        connect: Callable[[], DesktopServer],
        run_id: str,
        *,
        segment: int | None,
        remaining: tuple[Path, ...],
    ) -> ServerFullAuto:
        """0.8.62 (round 3): a run an earlier session left paused on the server (from disk)."""

        server = cls(connect)
        server.paused_run = run_id
        server._paused_segment = segment
        server.remaining_paths = remaining
        server.restored = True
        return server

    @property
    def paused_segment(self) -> int | None:
        return self._paused_segment

    @property
    def writer(self) -> DesktopServer:
        if self._writer is None:
            try:
                self._writer = self._connect()
            except DesktopServerUnavailable:
                if self.restored and self.paused_run:
                    self.gone_reason = NOT_WRITER
                raise
        return self._writer

    def preview_full_auto(self, paths: list[Path]) -> dict[str, Any]:
        if self.paused_run:
            self._require_same_remaining(paths)
        preview = self.writer.call(
            "library.full_auto.preview",
            {"paths": list(map(str, paths))},
            timeout=LONG_PREVIEW_TIMEOUT_SECONDS,
        )
        authority = preview.get("preview")
        if (
            not isinstance(authority, dict)
            or _preview_paths(authority) != set(map(normalize_path, paths))
            or preview.get("count") != len(paths)
            or not isinstance(preview.get("confirmation_id"), str)
            or not preview["confirmation_id"]
        ):
            raise DesktopServerUnavailable("The server did not return the exact Full Auto preview.")
        return preview

    def execute(
        self,
        paths: tuple[Path, ...],
        confirmation_id: str,
        *,
        progress: Callable[[int, int, str], None],
        control: Callable[[], str | None],
        completed: Callable[[dict[str, Any]], None],
    ) -> dict[str, Any]:
        paused = self.paused_run
        arguments: dict[str, Any] = {"confirmation_id": confirmation_id}
        if paused is None:
            arguments["paths"] = list(map(str, paths))
        else:
            self._require_same_remaining(paths)
        try:
            result = self.writer.run_operation(
                EXECUTE,
                arguments,
                progress=progress,
                control=control,
                resume_id=paused,
                # 0.8.62 (round 3): another client's Continue won: never follow its run.
                follow_continued=paused is None,
            )
        except RunContinuedElsewhere as exc:
            self.gone_reason = NOT_PAUSED["running"]
            raise DesktopServerUnavailable(
                f"The paused Full Auto run can't continue: {self.gone_reason}."
            ) from exc
        self.restored = False
        self.paused_run = result.get("desktop_paused_run_id")
        if self.paused_run:
            self.remaining_paths, self._paused_segment = self._remaining(self.paused_run)
            result["desktop_remaining_paths"] = self.remaining_paths
        else:
            self.remaining_paths = ()
            self._paused_segment = None
        for item in result.get("items", ()):
            completed({**item, "event": "track_failed" if item.get("error") else "track_completed"})
        summary = dict(result)
        for key, previous in self._partial_summary.items():
            if key == "count" or key.endswith("_count"):
                summary[key] = previous + int(result.get(key, 0))
            elif key in _SEGMENT_LISTS:
                summary[key] = [*previous, *result.get(key, ())]
        if self._partial_summary and (count := summary.get("media_server_review_count")):
            summary.update(
                summary_counts(
                    count,
                    (
                        *self._partial_summary.get("media_server_review_servers", ()),
                        *result.get("media_server_review_servers", ()),
                    ),
                )
            )
        if self.paused_run:
            self._partial_summary = {
                key: value
                for key, value in summary.items()
                if ((key == "count" or key.endswith("_count")) and type(value) is int)
                or (
                    (key in _SEGMENT_LISTS or key == "media_server_review_servers")
                    and isinstance(value, list)
                )
            }
        return summary

    def end_paused(self) -> dict[str, Any]:
        run_id, segment = self.paused_run, self._paused_segment
        if run_id is None or segment is None:
            raise DesktopServerUnavailable("The paused Full Auto run is unavailable.")
        writer = self.writer
        try:
            run = writer.call(
                "operations.runs.cancel", {"run_id": run_id, "paused_segment": segment}
            )
        except DesktopServerUnavailable:
            # The same segment may already have ended, or the Stop response was lost.
            run = writer.get(run_id, items_limit=0)
        if (
            run.get("run_id") != run_id
            or run.get("operation") != EXECUTE
            or run.get("status") != "cancelled"
            or run.get("segment") != segment
        ):
            raise DesktopServerUnavailable(
                "The server could not confirm that the paused run ended."
            )
        self.paused_run = self._paused_segment = None
        self.remaining_paths = ()
        result = {**self._partial_summary, "cancelled": True}
        self._partial_summary = {}
        return result

    def _require_same_remaining(self, paths: list[Path] | tuple[Path, ...]) -> None:
        if self.paused_run is None:
            raise DesktopServerUnavailable("The paused Full Auto run is unavailable.")
        remaining, segment = self._remaining(self.paused_run)
        if segment != self._paused_segment or tuple(map(normalize_path, paths)) != tuple(
            map(normalize_path, remaining)
        ):
            raise DesktopServerUnavailable("The remaining Full Auto scope changed. See Activity.")

    def _remaining(self, run_id: str) -> tuple[tuple[Path, ...], int]:
        try:
            run = self.writer.get(run_id, items_limit=256)
        except DesktopServerRefused:
            if self.restored:
                self.gone_reason = GONE
            raise
        remaining: list[Path] = []
        status = run.get("status")
        if self.restored and run.get("run_id") == run_id and status != "paused":
            # 0.8.62 (round 3): a run an earlier session paused moved on meanwhile.
            self.gone_reason = NOT_PAUSED.get(str(status), GONE)
            raise DesktopServerUnavailable(
                f"The paused Full Auto run can't continue: {self.gone_reason}."
            )
        if (
            run.get("run_id") != run_id
            or run.get("operation") != EXECUTE
            or run.get("status") != "paused"
            or type(run.get("segment")) is not int
            or not isinstance(run.get("items"), list)
            or type(run.get("item_count")) is not int
        ):
            raise DesktopServerUnavailable("The confirmed Full Auto run changed. See Activity.")
        offset, page = 0, run
        while True:
            items = page.get("items")
            if (
                any(
                    page.get(key) != run[key]
                    for key in ("run_id", "operation", "segment", "status", "item_count")
                )
                or page.get("items_offset", 0) != offset
                or not isinstance(items, list)
                or offset + len(items) > run["item_count"]
                or (not items and offset < run["item_count"])
            ):
                raise DesktopServerUnavailable("The confirmed Full Auto run changed. See Activity.")
            remaining.extend(
                Path(row["item"])
                for row in items
                if row["state"] in {"pending", "running", "skipped"}
            )
            offset += len(items)
            if offset == run["item_count"]:
                return tuple(remaining), run["segment"]
            page = self.writer.get(run_id, items_limit=256, items_offset=offset)


def _preview_paths(authority: dict[str, Any]) -> set[str]:
    if "paths" in authority:
        listed = authority["paths"]
        if isinstance(listed, list) and all(isinstance(path, str) for path in listed):
            return {normalize_path(Path(path)) for path in listed}
        return set()
    # Mixed WAV/SHN scopes split into a conversion part and the existing Library preview.
    nested = authority.get("full_auto")
    conversion = authority.get("lossless_conversion")
    pending = authority.get("conversion_pending")
    sources = _preview_paths(nested) if isinstance(nested, dict) else set()
    if isinstance(conversion, dict):
        sources.update(_preview_paths(conversion))
    if isinstance(pending, list) and all(isinstance(path, str) for path in pending):
        sources.update(normalize_path(Path(path)) for path in pending)
    return sources
