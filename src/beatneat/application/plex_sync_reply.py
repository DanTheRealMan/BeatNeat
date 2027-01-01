"""Reconcile Plex's request failures with the songs actually sent and read back."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SyncReply:
    failed: set[Path]
    unconfirmed: set[Path]
    failure_count: int

    @property
    def pending(self) -> set[Path]:
        return self.failed | self.unconfirmed


def sync_reply(paths: Sequence[Path], result: Mapping[str, Any]) -> SyncReply:
    """A failed request can name a song twice, a folder, an album or nothing at all."""
    scope = set(paths)
    errors = result.get("failed_items") or []
    failed: set[Path] = set()
    unknown = 0
    for error in errors:
        name = error.get("path") if isinstance(error, Mapping) else None
        if isinstance(name, (str, Path)) and name and (path := Path(name)) in scope:
            failed.add(path)
        else:
            unknown += 1
    count = result.get("failed_count", 0)
    valid = type(count) is int and count >= 0
    if valid:
        unknown += max(0, count - len(errors))
    status = result.get("status")
    if status == "failed" or (not errors and unknown == len(scope)):
        return SyncReply(scope, set(), len(scope))

    attention = result.get("attention_items") or []
    pending = {Path(item["path"]) for item in attention if item.get("path")}
    pending.update(Path(path) for gap in result.get("not_compared") or () for path in gap["paths"])
    pending.update(Path(path) for path in result.get("album_unconfirmed") or ())
    pending.update(
        Path(row["path"])
        for row in result.get("sync_rows") or ()
        if row.get("path") and row.get("state") != "verified"
    )
    if "verification" in result:
        matched: set[Path] = set()
        verification = result.get("verification")
        items = verification.get("items") if isinstance(verification, Mapping) else ()
        for item in items or ():
            if isinstance(item, Mapping) and isinstance(
                name := item.get("source_path"), (str, Path)
            ):
                path = Path(name)
                if item.get("status") == "synchronized" and not item.get("not_compared"):
                    matched.add(path)
                else:
                    pending.add(path)
        pending.update(scope - matched)
    elif (
        status not in ("accepted", "completed")
        and not failed
        and not scope.intersection(pending)
        and not (status is None and result.get("failed_count") == 0)
    ):
        pending.update(scope)
    if (
        unknown
        or not valid
        or result.get("cancelled")
        or status == "cancelled"
        or (result.get("attention_count") or 0) > len(attention)
    ):
        pending.update(scope)
    return SyncReply(failed, (pending & scope) - failed, min(len(scope), len(failed) + unknown))
