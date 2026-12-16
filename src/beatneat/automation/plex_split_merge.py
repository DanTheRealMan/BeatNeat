"""Keep Plex albums whole around BeatNeat's batched writes (0.8.x, unreleased; part Y9).

Example: after the genre repair wrote Kitaro's "Dream" folder, Plex created three
new unmatched albums for that one folder within three minutes, although all ten files carry the
same album tags; "Silk Road Suite" and "Nilsson Schmilsson" split the same way. The run's batches
had cut those folders in two, and each batch's Plex re-sync rescanned half a folder.
In one library ``plex.album_duplicates.audit`` found 304 folders split into 2-4 album
containers.

Two parts:

* :func:`folder_batches` cuts a run's rows into write batches at folder boundaries (a folder
  larger than the batch size gets batches of its own), and :class:`FolderSyncGate` holds a
  folder's Plex re-sync until every row of that folder in the run was written or left out, so a
  folder is never re-synchronized half-written (the genre repair uses both).
* :func:`merge_split_albums_after_writes`, after a run's Plex re-sync, checks the written folders
  (``plex.check``'s ``album_splits``): one folder whose tracks sit in two or more album containers
  of one artist and title is merged through the consolidate engine
  (``plex.album_duplicates.consolidate`` with ``scope`` = ``same_folder``: journaled, verified,
  never across folders, never a group the audit keeps separate), as
  ``plex_merge_split_albums_after_writes`` says: ``automatic`` (default), ``ask`` (listed in the
  run's result and on Home's Library health, kept in ``plex-split-albums.json`` in the app's data
  folder until merged) or ``off``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

PENDING_FILE: Final = "plex-split-albums.json"
_MAX_PENDING: Final = 1_000
_CHECK_CHUNK: Final = 5_000


def folder_key(path: str | Path) -> str:
    """The folder a file sits in, folded (Windows paths on every platform)."""

    text = str(path)
    pure = PureWindowsPath(text) if ("\\" in text or ":" in text) else Path(text)
    return str(pure.parent).casefold()


def folder_batches[T](
    rows: Sequence[T], batch_size: int, path_of: Callable[[T], str | Path]
) -> list[list[T]]:
    """``rows`` in batches of at most ``batch_size`` that never cut a folder: whole folders are
    packed in order of their first row; a folder of more rows than ``batch_size`` gets
    consecutive batches of its own (its Plex re-sync then waits for its last batch:
    :class:`FolderSyncGate`)."""

    size = max(1, int(batch_size))
    folders: dict[str, list[T]] = {}
    for row in rows:
        folders.setdefault(folder_key(path_of(row)), []).append(row)
    batches: list[list[T]] = []
    current: list[T] = []
    for members in folders.values():
        if len(members) > size:
            if current:
                batches.append(current)
                current = []
            batches.extend(members[start : start + size] for start in range(0, len(members), size))
            continue
        if current and len(current) + len(members) > size:
            batches.append(current)
            current = []
        current.extend(members)
    if current:
        batches.append(current)
    return batches


class FolderSyncGate:
    """Holds the written files of a folder until every row of that folder in the run is done."""

    def __init__(self, paths: Iterable[str | Path]) -> None:
        self._remaining: dict[str, int] = {}
        for path in paths:
            key = folder_key(path)
            self._remaining[key] = self._remaining.get(key, 0) + 1
        self._pending: dict[str, list[Path]] = {}
        self.deferred = 0

    def done(self, processed: Iterable[str | Path], written: Iterable[str | Path]) -> list[Path]:
        """Note the rows a batch processed (written or left out) and the files it wrote; the
        written files of every folder now complete, ready for their Plex re-sync."""

        for path in written:
            self._pending.setdefault(folder_key(path), []).append(Path(path))
        for path in processed:
            key = folder_key(path)
            if key in self._remaining:
                self._remaining[key] -= 1
        ready: list[Path] = []
        for key in list(self._pending):
            if self._remaining.get(key, 0) <= 0:
                ready.extend(self._pending.pop(key))
        self.deferred = sum(len(paths) for paths in self._pending.values())
        return ready

    def flush(self) -> list[Path]:
        """Every file still held (a run that stopped, or rows the run never reached)."""

        ready = [path for paths in self._pending.values() for path in paths]
        self._pending.clear()
        self.deferred = 0
        return ready


# -- the same-folder splits after a run's re-sync --------------------------------------------


def _pending_path(service: AutomationService) -> Path:
    return Path(service.paths.data_dir) / PENDING_FILE


def read_pending(data_dir: Path) -> dict[str, Any]:
    """The splits ``ask`` listed and nothing merged since (empty when none or unreadable)."""

    target = Path(data_dir) / PENDING_FILE
    try:
        document = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def forget_merged(service: AutomationService, group_ids: Iterable[str]) -> None:
    """Drop merged groups from the listed splits (a consolidation of them succeeded)."""

    merged = {str(group) for group in group_ids}
    pending = read_pending(Path(service.paths.data_dir)).get("groups") or []
    if not merged or not pending:
        return
    kept = [
        item
        for item in pending
        if isinstance(item, dict) and str(item.get("group_id")) not in merged
    ]
    if len(kept) != len(pending):
        _write_pending(service, kept)


def pending_line(data_dir: Path) -> str | None:
    """Home's line for the splits ``ask`` listed ("3 albums are split in Plex after BeatNeat's
    writes"); None when there are none."""

    groups = [item for item in read_pending(data_dir).get("groups") or [] if isinstance(item, dict)]
    if not groups:
        return None
    count = len(groups)
    return (
        f"{count:,} {'album is' if count == 1 else 'albums are'} split in Plex after "
        "BeatNeat's writes"
    )


def _write_pending(service: AutomationService, groups: Sequence[dict[str, Any]]) -> None:
    target = _pending_path(service)
    if not groups:
        target.unlink(missing_ok=True)
        return
    document = {
        "schema": "mp3-cleaner-plex-split-albums-v1",
        "updated_at": datetime.now(UTC).isoformat(),
        "groups": list(groups)[:_MAX_PENDING],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(document, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(target)


def _splits(service: AutomationService, paths: Sequence[Path]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for start in range(0, len(paths), _CHECK_CHUNK):
        check = service.plex_check(list(paths[start : start + _CHECK_CHUNK]))
        found.extend(dict(split) for split in check.get("album_splits") or ())
    return found


def merge_split_albums_after_writes(
    service: AutomationService, paths: Sequence[Path | str], *, origin: str
) -> dict[str, Any]:
    """Check the written folders for same-folder album splits and merge, list or leave them as
    ``plex_merge_split_albums_after_writes`` says (see the module). Never raises: a failure is
    reported in the result."""

    settings = service._settings()
    mode = getattr(settings, "plex_merge_split_albums_after_writes", "automatic")
    result: dict[str, Any] = {"setting": mode, "origin": origin}
    files = [Path(path) for path in dict.fromkeys(str(path) for path in paths)]
    if mode == "off" or not files or not settings.plex_enabled:
        result["status"] = "off" if mode == "off" else "not_needed"
        return result
    try:
        splits = _splits(service, files)
    except Exception as error:  # the writes stand; the check is reported
        result.update(status="check_failed", error=f"{type(error).__name__}: {error}"[:500])
        return result
    mergeable = [
        split
        for split in splits
        if (split.get("next_step") or {}).get("operation")
        == "plex.album_duplicates.consolidate.preview"
    ]
    result["splits"] = len(splits)
    # Splits whose containers carry other artists or titles go to the regroup, never merged.
    result["left_for_regroup"] = len(splits) - len(mergeable)
    group_ids = sorted(
        {
            str(group)
            for split in mergeable
            for group in (split["next_step"].get("arguments") or {}).get("group_ids") or ()
        }
    )
    listed = [
        {
            "group_id": group,
            "folders": sorted(
                {
                    str(split.get("folder") or "")
                    for split in mergeable
                    if group in ((split["next_step"].get("arguments") or {}).get("group_ids") or ())
                }
            ),
            "origin": origin,
        }
        for group in group_ids
    ]
    if not group_ids:
        result["status"] = "none"
        return result
    next_step = {
        "operation": "plex.album_duplicates.consolidate.preview",
        "arguments": {"group_ids": group_ids[:256], "scope": "same_folder"},
    }
    if mode == "ask":
        pending = read_pending(Path(service.paths.data_dir)).get("groups") or []
        known = {str(item.get("group_id")) for item in pending if isinstance(item, dict)}
        _write_pending(
            service, [*pending, *(item for item in listed if item["group_id"] not in known)]
        )
        result.update(status="listed", groups=listed, next_step=next_step)
        return result
    merged: list[dict[str, Any]] = []
    errors: list[str] = []
    for start in range(0, len(group_ids), 256):
        chunk = group_ids[start : start + 256]
        try:
            preview = service.preview_plex_album_consolidation(chunk, scope="same_folder")
            if not preview.get("confirmation_id"):
                result.setdefault("not_merged", []).append(preview)
                continue
            merged.append(
                service.execute_plex_album_consolidation(
                    chunk, confirmation_id=str(preview["confirmation_id"]), scope="same_folder"
                )
            )
        except Exception as error:  # the writes stand; the merge is reported
            errors.append(f"{type(error).__name__}: {error}"[:500])
    result.update(
        status="merged" if merged and not errors else "failed" if errors else "not_merged",
        groups=listed,
        consolidated=merged,
    )
    if errors:
        result["errors"] = errors
        result["next_step"] = next_step
    return result


__all__ = [
    "PENDING_FILE",
    "FolderSyncGate",
    "folder_batches",
    "folder_key",
    "forget_merged",
    "merge_split_albums_after_writes",
    "pending_line",
    "read_pending",
]
