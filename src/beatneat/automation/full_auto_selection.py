"""Desktop Full Auto. Keep only the confirmation of each bounded part and the question."""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from beatneat.application.full_auto_albums import album_folder
from beatneat.application.full_auto_results import song_result
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.run_capacity import Allowance, allowed_for_run, proposal
from beatneat.automation import full_auto_recovery
from beatneat.db import full_auto_runs
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui import messages_full_auto as words
from beatneat.ui import messages_review as review

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

PAGE = 256
type Document = dict[str, Any]


def _parts(paths: Sequence[Path]) -> Iterator[tuple[int, int]]:
    """Leave a contiguous album for the next part when it fits there."""
    start = 0
    while start < len(paths):
        end = min(start + PAGE, len(paths))
        if end < len(paths):
            folder = album_folder(paths[end])
            cut = end
            while cut > start and album_folder(paths[cut - 1]) == folder:
                cut -= 1
            if cut > start:
                end = cut
        yield start, end
        start = end


@dataclass
class Space:
    root: Path
    history: bool
    kept_files: int = 0
    kept_bytes: int = 0
    temporary_bytes: int = 0
    temporary_files: int = 0
    conversions: int = 0
    covers: int = 0
    examples: list[str] = field(default_factory=list)
    room: Allowance | None = None
    second: full_auto_recovery.SecondFolder | None = None

    def add(self, part: Document) -> None:
        outer = part["preview"]
        plan = outer.get("full_auto") or outer
        conversion = part.get("lossless_conversion")
        if conversion:
            self.conversions += conversion["ready_count"]
            for item in conversion["items"]:
                if item["status"] == "ready" and len(self.examples) < 5:
                    self.examples.append(item["path"])
            if conversion["replace_originals"]:
                self.kept_files += conversion["ready_count"]
                self.kept_bytes += conversion["ready_bytes"]
        covered = {
            row["path"] for row in plan.get("artwork_choices", ()) if not row.get("keep_current")
        }
        companions = {
            move["source"]["path"]: move["source"]["size_bytes"]
            for group in plan.get("companion_moves", ())
            for move in group.get("companions", ())
        }
        protected = {
            group["path"]
            for group in plan.get("companion_moves", ())
            if group.get("companions") or group.get("retains_album_companions")
        }
        self.kept_files += len(companions)
        self.kept_bytes += sum(companions.values())
        for row in plan.get("sources", ()):
            path, size = row["path"], row["size_bytes"]
            self.covers += int(path in covered)
            if not self.history or path in covered or path in protected:
                self.kept_files += 1
                self.kept_bytes += size
            if self.history and path not in protected:
                # Full Auto commits one song at a time. Even a known cover can be
                # followed by a separate tag write before the next song.
                self.temporary_files = 1
                self.temporary_bytes = max(self.temporary_bytes, size)

    def check(self, service: AutomationService) -> Allowance | None:
        settings = service._settings()
        if (
            settings_backup_root(settings) != self.root
            or (settings.backup_strategy == "database_history") != self.history
        ):
            raise ValueError(review.RUN_SETTING_CHANGED.text)
        assessment = full_auto_recovery.check(
            service,
            self.root,
            self.kept_files + self.temporary_files,
            self.kept_bytes + self.temporary_bytes,
        )
        return proposal(self.root, assessment)


class FullAutoSelection:
    """One use only. A page is never reauthorized from a later preview."""

    def __init__(self, service: AutomationService, paths: Sequence[Path]) -> None:
        self.service = service
        self.paths = paths
        self._pages: list[tuple[int, int, str]] = []
        self._space: Space | None = None

    def preview(
        self,
        cancelled: Callable[[], bool] | None = None,
        event_callback: Callable[[Document], None] | None = None,
    ) -> Document:
        if self.service._settings().full_auto_recovery_response == "current":
            return self._preview(cancelled, event_callback)
        return full_auto_recovery.choose(
            self.service, lambda: self._preview(cancelled, event_callback)
        )[0]

    def _preview(
        self,
        cancelled: Callable[[], bool] | None,
        event_callback: Callable[[Document], None] | None,
    ) -> Document:
        self._pages.clear()
        self._space = None
        service = self.service
        settings = service._settings()
        root = settings_backup_root(settings)
        if root is None:
            raise ValueError(words.REQUIRED(needs=words.RECOVERY()))
        space = Space(root, settings.backup_strategy == "database_history")
        summary: Document = {}
        preview: Document = {"preview": summary, "space": space}

        def report(row: Document) -> None:
            if event_callback and row.get("event") == "cover_preview":
                event_callback(dict(row, completed=start + row["completed"], total=len(self.paths)))

        for start, end in _parts(self.paths):
            if cancelled and cancelled():
                return {}
            part = list(self.paths[start:end])
            page = (
                service.preview_full_auto(part, event_callback=report)
                if event_callback and settings.artwork_selection == "high_confidence"
                else service.preview_full_auto(part)
            )
            self._pages.append((start, end, page["confirmation_id"]))
            space.add(page)
            if len(self.paths) <= PAGE:
                preview = {**page, "space": space}
                break
            outer = page["preview"]
            plan = outer.get("full_auto") or outer
            for key in ("song_artists_note", "tag_version_note"):
                if page.get(key):
                    preview[key] = page[key]
            if page.get("staying_files"):
                preview.setdefault("staying_files", []).extend(page["staying_files"])
            for key in (
                "companion_moves",
                "album_undo_groups",
                "folder_image_holds",
                "folder_rests",
                "playlist_review_holds",
                "cue_sheet_holds",
                "folder_image_notes",
                "album_years",
            ):
                if plan.get(key):
                    summary.setdefault(key, []).extend(plan[key])
            if plan is not outer and outer.get("cue_sheet_holds"):
                summary.setdefault("cue_sheet_holds", []).extend(outer["cue_sheet_holds"])
            if holds := plan.get("media_server_review_holds"):
                sample = summary.setdefault("media_server_review_holds", [])
                sample.extend(holds[: PAGE - len(sample)])
                summary["held_count"] = summary.get("held_count", 0) + len(holds)
                servers = summary.setdefault("servers", [])
                for row in holds:
                    for name in row["servers"]:
                        if name not in servers:
                            servers.append(name)
            if plan.get("media_server_warning"):
                summary["media_server_warning"] = plan["media_server_warning"]
        if not self._pages:
            raise ValueError(review.RUN_SETTING_CHANGED.text)
        space.room = space.check(service)
        space.second = full_auto_recovery.folder(service)
        self._space = deepcopy(space)
        return preview

    def execute(self, *, raise_limits: bool, **options: Any) -> Document:
        if (
            self._space is not None
            and self.service._settings().full_auto_recovery_response != "current"
        ):
            with full_auto_recovery.using(self.service, self._space.second):
                return self._execute(raise_limits, options)
        return self._execute(raise_limits, options)

    def _execute(self, raise_limits: bool, options: Document) -> Document:
        space = self._space
        if (
            space is None
            or bool(space.room) != raise_limits
            or space.check(self.service) != space.room
        ):
            raise ValueError(review.RUN_SPACE_CHANGED.text)
        self._space = None
        with allowed_for_run(space.room):
            if len(self._pages) == 1:
                return self.service.execute_full_auto(
                    list(self.paths), confirmation_id=self._pages[0][2], **options
                )
            return self._execute_parts(**options)

    def _execute_parts(self, **options: Any) -> Document:
        operation = uuid4().hex
        total = len(self.paths)
        journal = WorkflowActivityEventStore(self.service.session_factory)
        scope = f"{total} Library track" if total == 1 else f"{total} Library tracks"
        journal.append(
            operation_kind="full_auto",
            event_type="STARTED",
            source_path=scope,
            message=words.STARTED(),
            operation_id=operation,
        )
        counts: Counter[str] = Counter()
        capacity_stop: Document = {}
        # Only moved folders need comparing across parts. The temporary table
        # also handles a selection sorted by track number rather than by album.
        cancelled = False
        progress = options.pop("progress", None)
        event = options.pop("event_callback", None)

        def report(done: int, size: int, path: Path) -> None:
            if progress:
                progress(offset + done, total, path)

        def notify(row: Document) -> None:
            if event:
                if isinstance(row.get("completed"), int) and row.get("total") == end - offset:
                    row = dict(row, completed=offset + row["completed"], total=total)
                event(row)

        with full_auto_runs.group(operation), closing(sqlite3.connect("")) as destinations:
            destinations.execute(
                "CREATE TABLE places(album TEXT, target TEXT, PRIMARY KEY(album, target))"
            )
            checked = 0
            for offset, end, token in self._pages:
                if (stop := options.get("is_cancelled")) and stop():
                    cancelled = True
                    break
                if event:
                    event(dict(event="part_started", offset=offset, paths=self.paths[offset:end]))
                part = self.service.execute_full_auto(
                    list(self.paths[offset:end]),
                    confirmation_id=token,
                    progress=report,
                    event_callback=notify,
                    **options,
                )
                for key, value in part.items():
                    if key.endswith("_count") and isinstance(value, int):
                        counts[key] += value
                for key, number in part.get("song_results", {}).items():
                    counts[key] += number
                moved = {
                    Path(row["path"]): Path(row["target_path"])
                    for row in part["items"]
                    if row.get("target_path") and song_result(row) == "written"
                }
                destinations.executemany(
                    "INSERT OR IGNORE INTO places VALUES (?, ?)",
                    (
                        (str(album_folder(p)), str(album_folder(moved.get(p, p))))
                        for p in self.paths[offset:end]
                    ),
                )
                checked = end
                if event:
                    event(dict(event="part_finished", items=part["items"]))
                if part.get("cancelled"):
                    if part.get("stop_reason") == "recovery_capacity_blocked":
                        capacity_stop = dict(
                            capacity_offset=offset,
                            stop_reason=part["stop_reason"],
                            recovery_capacity_block=part["recovery_capacity_block"],
                            capacity_items=part["items"],
                        )
                    cancelled = True
                    break
            if checked < total:
                destinations.executemany(
                    "INSERT OR IGNORE INTO places VALUES (?1, ?1)",
                    ((str(album_folder(self.paths[i])),) for i in range(checked, total)),
                )
            split = [
                row[0]
                for row in destinations.execute(
                    "SELECT album FROM places GROUP BY album HAVING count(*) > 1"
                )
            ]
        counts["applied_count"] = counts["written"]
        counts["no_change_count"] = counts["unchanged"]
        counts["failed_count"] = counts["failed"]
        held = total - counts["written"] - counts["unchanged"] - counts["failed"]
        message = words.SUMMARY(
            written=str(counts["written"]),
            same=str(counts["unchanged"]),
            held=str(held),
            failed=str(counts["failed"]),
        )
        if split:
            message = words.SPLIT(albums=", ".join(split)) + " " + message
        journal.append(
            operation_kind="full_auto",
            event_type="CANCELLED" if cancelled else "COMPLETED",
            source_path=scope,
            message=message,
            operation_id=operation,
        )
        return dict(
            count=total,
            operation_id=operation,
            cancelled=cancelled,
            paged=True,
            split_albums=list(split),
            **capacity_stop,
            **counts,
        )
