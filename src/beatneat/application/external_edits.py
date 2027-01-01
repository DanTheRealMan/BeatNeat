"""Read-only evidence for a file a writer has already excluded.

No new source identity leaves this module. A comparison can neither update the
Library nor become a replacement plan. An interactive worker can also collect
the notices without putting desktop callbacks in a transaction or transport.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from beatneat.application import exact_files
from beatneat.application.metadata_mutation import checked_source_status
from beatneat.application.mutation_plan import PathIdentity
from beatneat.audio.media import inspect_media
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import InventoryRepository


@dataclass(frozen=True, slots=True)
class ExternalEdit:
    path: Path
    size: int
    modified: int
    digest: str | None
    factory: SessionFactory
    report: dict[str, Any]

    def compare(self) -> dict[str, Any]:
        """One stable read. Even a file changed back needs another preview."""

        try:
            checked_source_status(self.path)
            with exact_files.hold(self.path) as held:
                result = inspect_media(self.path)
                size, digest = held.data
                modified = held.info.st_mtime_ns
                checked_source_status(self.path)
                if not held.unchanged():
                    return {"unread": True}
            differences: dict[str, Any] = {}
            if self.digest is not None and self.digest != digest:
                differences["contents"] = "changed"
            for key, before, now in (
                ("size_bytes", self.size, size),
                ("modified_time_ns", self.modified, modified),
            ):
                if before != now:
                    differences[key] = {"before": before, "now": now}
            with self.factory() as session:
                saved = InventoryRepository(session).get_by_path(self.path)
            if saved is None or result.status == "error":
                return {"differences": differences, "tags_unavailable": True}
            tags = result.metadata
            for key, old, new in (
                ("title", saved.title, tags.title),
                ("artist", saved.artist, "; ".join(tags.artists) or None),
                ("album", saved.album, tags.album),
                ("genre", saved.genre, tags.genre),
            ):
                if old != new:
                    differences[key] = {"before": old, "now": new}
            return {"differences": differences}
        except Exception:
            # A read failure must never replace the refusal or stop other files.
            return {"unread": True}


_collector: ContextVar[list[ExternalEdit] | None] = ContextVar("external_edits", default=None)


@contextmanager
def collect_external_edits() -> Iterator[list[ExternalEdit]]:
    edits: list[ExternalEdit] = []
    token = _collector.set(edits)
    try:
        yield edits
    finally:
        _collector.reset(token)


def external_edit(
    settings: UserSettings,
    factory: SessionFactory,
    path: Path,
    size: int,
    modified: int,
    digest: str | None = None,
) -> dict[str, Any]:
    """Extend a refusal. Skip preserves existing receipts and does no extra I/O."""

    response = settings.external_edit_response
    if response == "skip":
        return {}
    report: dict[str, Any] = {"response": response, "requires_preview": True}
    edit = ExternalEdit(path, size, modified, digest, factory, report)
    if response == "rescan":
        report.update(edit.compare())
    if (edits := _collector.get()) is not None:
        edits.append(edit)
    return {"external_edit": report}


def changed_file(
    settings: UserSettings, factory: SessionFactory, expected: PathIdentity
) -> dict[str, Any]:
    """Describe an independently refused song. Only Ask needs facts for a later read."""

    from beatneat.ui.messages_write_safety import EDIT_SUMMARY

    row = {
        "path": str(expected.path),
        "reason": "source_changed",
        "message": EDIT_SUMMARY(),
        **external_edit(
            settings,
            factory,
            expected.path,
            expected.size_bytes,
            expected.modified_time_ns,
            expected.sha256_hex,
        ),
    }
    if settings.external_edit_response == "ask":
        row["before"] = {
            "size": expected.size_bytes,
            "modified": expected.modified_time_ns,
            "digest": expected.sha256_hex,
        }
    return row


def collect_run_edits(
    factory: SessionFactory, rows: Iterable[dict[str, Any]], selected: Collection[Path]
) -> None:
    """Carry local background run refusals back to the waiting desktop worker."""

    edits = _collector.get()
    if edits is None:
        return
    for row in rows:
        report = row.get("external_edit")
        if not report:
            continue
        path = Path(row["path"])
        if path not in selected:
            continue
        before = row.get("before", {})
        if report.get("response") == "ask" and not before:
            continue
        edits.append(
            ExternalEdit(
                path,
                before.get("size", 0),
                before.get("modified", 0),
                before.get("digest"),
                factory,
                report,
            )
        )
