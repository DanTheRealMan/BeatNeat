"""The batch rewrite of written albums' stale (cl) frames (0.7.96, part B).

``library.stale_frames.audit`` can find most of the files whose album the tool wrote still carrying
the frames a compilation rip left (original-date frames, the compilation flag, a Various Artists
album-artist sort), which make Plex split albums. Rule (cl) aligns them only on a write that sets
the album, and nothing rewrote the files already written: ``review.apply.preview`` of the written
candidate refused, and a values row equal to the file's tags was "nothing to write".

* ``library.stale_frames.rewrite.preview`` (read-only) binds the stale files of ``paths`` (or of
  the audit's page, ``limit`` / ``offset`` over the album-written files) to their current bytes
  with their current values (title, artist, album, album artist, date) and their stale frames,
  and gives the same files as tranche rows (``decision: frames_only``) for a large run.
* ``library.stale_frames.rewrite.execute`` checks the preview again (any change refuses), then for
  each file: still stale (else ``already_aligned``), its current values approved as a reviewer's
  values (``review.approve_values``, the evidence note naming the (cl) frames, the file name kept),
  the Apply preview checked to change nothing but the (cl) frames (title, artist, album, album
  artist, date, genre, track and disc as the file has them; the same path; an album-frame plan:
  else ``other_change``), then written through ``review.apply`` (verified backup,
  saved tags or an original, staged copy, write rehearsal, verification, journal, Undo per file
  with ``review.undo`` or in bulk with ``library.stale_frames.rewrite.undo``), and its frames read
  back. A Various Artists album keeps its frames (the audit never lists it as stale).
* Plex (``synchronize_plex``, default true): the written files are re-synchronized
  (``plex.check.resync``'s engine, which regroups under ``plex_regroup_after_write``), then
  checked; the album splits that remain are listed with their next step. With
  ``stale_frames_rewrite_consolidate`` = ``after_verify`` the same-folder splits whose containers
  share one artist and title are consolidated (``plex.album_duplicates.consolidate``) once the
  check confirmed them; ``confirm`` (default) lists them for a confirmation.

For thousands of files the tranche is the job: its ``frames_only`` rows run in batches
with a pilot gate, storage-outage pause and resume, drain safety, progress and receipts, and its
Plex step (with the regroup). The rewrite operation runs as an operation run too (it stops
between files; a resume needs a new preview).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application import stale_frames_audit as audit
from beatneat.application.metadata_comparison import metadata_values_differ
from beatneat.audio.album_frames import read_album_frames, stale_kinds
from beatneat.audio.media import inspect_media

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.domain.genre_policy import GenrePolicy

MAX_PATHS: Final = 1_000
DEFAULT_LIMIT: Final = 200
_VALUE_FIELDS: Final = ("title", "artist", "album", "album_artist", "date")
_KEPT_FIELDS: Final = (
    "title",
    "artist",
    "album",
    "album_artist",
    "date",
    "genre",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
)


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


class StaleFramesRewriteOperations:
    """Preview, execute and undo the (cl) frames rewrite (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service
        # 0.7.97 part A: each refused file's planned change (by path).
        self.last_other_change: dict[str, dict[str, Any]] = {}

    # -- preview --------------------------------------------------------------------------------

    def preview_rewrite(
        self,
        *,
        paths: Sequence[Path] | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> dict[str, Any]:
        """``library.stale_frames.rewrite.preview`` (read-only)."""

        if not 1 <= limit <= MAX_PATHS or offset < 0:
            raise ValueError(f"A stale-frames rewrite page holds 1-{MAX_PATHS} files.")
        if paths is not None and not 1 <= len(paths) <= MAX_PATHS:
            raise ValueError(f"paths names 1-{MAX_PATHS} files.")
        sessions = self._service.session_factory
        files, _writes = audit.album_written_files(
            sessions,
            # 0.7.98 part B: never resolved (a mapped drive's path resolves to its
            # UNC path, which matched no Library path: count 0 for real album-written files).
            paths=None if paths is None else [Path(path).expanduser().absolute() for path in paths],
        )
        page = files if paths is not None else files[offset : offset + limit]
        items = audit.audit_files(sessions, page)
        counts: dict[str, int] = {}
        bound: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for item in items:
            counts[item.status] = counts.get(item.status, 0) + 1
            if item.status != "stale":
                continue
            try:
                record = inspect_media(item.path).to_record()
                stat = item.path.stat()
            except Exception as error:
                skipped.append({"path": str(item.path), "reason": f"unreadable: {error}"[:200]})
                continue
            values = {name: _text(record.get(name)) for name in _VALUE_FIELDS}
            if not values["title"] or not values["artist"] or not values["album"]:
                skipped.append({"path": str(item.path), "reason": "missing_values"})
                continue
            bound.append(
                {
                    "path": str(item.path),
                    "values": {name: value for name, value in values.items() if value},
                    "stale": item.stale,
                    "stale_kinds": sorted(item.stale),
                    "size_bytes": stat.st_size,
                    "modified_time_ns": stat.st_mtime_ns,
                }
            )
        next_offset = None if paths is not None or offset + limit >= len(files) else offset + limit
        settings = self._service._settings()
        return {
            "items": bound,
            "count": len(bound),
            "skipped": skipped,
            "page_statuses": counts,
            "album_written_files_total": len(files),
            "offset": 0 if paths is not None else offset,
            "limit": limit,
            "next_offset": next_offset,
            "album_write_original_frames": settings.album_write_original_frames,
            "executable": bool(bound) and settings.album_write_original_frames == "align",
            "confirmation_id": _confirmation(bound, settings.backup_strategy) if bound else None,
            # The same files as tranche rows, for a large run (batches, pilot, outage pause,
            # receipts, the Plex step).
            "tranche_rows": [{"path": item["path"], "decision": "frames_only"} for item in bound],
            "media_changed": False,
            "guidance": (
                "A rewrite approves the current values and applies only the stale album "
                "frames. File names and folders are kept. Confirm the preview for the "
                "same files or page. For thousands of files, preview and submit a "
                "reviewed tranche."
            ),
        }

    # -- execute --------------------------------------------------------------------------------

    def execute_rewrite(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path] | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        synchronize_plex: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.stale_frames.rewrite.execute`` (see the module)."""

        service = self._service
        settings = service._settings()
        if settings.album_write_original_frames != "align":
            raise ValueError(
                "Album write: original frames is set to Preserve. The album frames are kept."
            )
        preview = self.preview_rewrite(paths=paths, limit=limit, offset=offset)
        if not preview["items"] or preview["confirmation_id"] != confirmation_id:
            raise ValueError(
                "The confirmation does not match the current stale-frames preview; preview again."
            )
        written: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = list(preview["skipped"])
        total = len(preview["items"])
        for index, item in enumerate(preview["items"]):
            if is_cancelled is not None and is_cancelled():
                skipped.append({"path": item["path"], "reason": "cancelled"})
                continue
            if progress is not None:
                progress(index, total, Path(item["path"]).name)
            done, reason = self._rewrite_one(item)
            if done is not None:
                written.append(done)
            else:
                entry: dict[str, Any] = {"path": item["path"], "reason": reason}
                change = self.last_other_change.pop(str(item["path"]), None)
                if change is not None:
                    # 0.7.97 part A: the value Apply would write (and the rule
                    # that chose it), so a short review can decide the file.
                    entry["other_change"] = change
                skipped.append(entry)
        plex: dict[str, Any] | None = None
        if (
            synchronize_plex
            and written
            and settings.plex_enabled
            and settings.plex_sync_mode != "prepare"
        ):
            plex = self._plex_step([Path(item["target_path"]) for item in written])
        return {
            "written": written,
            "skipped": skipped,
            "counts": {"written": len(written), "skipped": len(skipped), "total": total},
            "plex": plex,
            "undo": {
                "operation": "library.stale_frames.rewrite.undo",
                "arguments": {"operation_ids": [item["operation_id"] for item in written]},
                "per_file": "review.undo",
            },
            "media_changed": bool(written),
        }

    def _rewrite_one(self, item: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
        service = self._service
        source = Path(str(item["path"]))
        try:
            stat = source.stat()
        except OSError as error:
            return None, f"unavailable: {error}"[:200]
        if stat.st_size != item["size_bytes"] or stat.st_mtime_ns != item["modified_time_ns"]:
            return None, "changed_since_preview"
        record = inspect_media(source).to_record()
        frames = read_album_frames(source)
        if frames is None:
            return None, "unreadable"
        stale = stale_kinds(
            frames, date=_text(record.get("date")), album_artist=_text(record.get("album_artist"))
        )
        if not stale:
            return None, "already_aligned"
        values = dict(item["values"])
        note = (
            "Album frames: rewrite the file's own values so only the album frames change "
            f"({', '.join(sorted(stale))}: original-date frames to the album date, the compilation "
            "flag and a Various Artists album-artist sort cleared; library.stale_frames.rewrite)."
        )
        try:
            approval = service.approve_values(
                source,
                _individual_review=False,
                evidence_note=note[:500],
                title=values.get("title"),
                artist=values.get("artist"),
                album=values.get("album"),
                album_artist=values.get("album_artist"),
                date=values.get("date"),
                lock_filename=True,
            )
            candidate_id = str(approval["candidate_id"])
            # 0.8.61: this rewrite keeps its own gates for damaged files.
            preview = service.preview_review_apply(
                source,
                candidate_id,
                lock_filename=True,
                path_update_mode="keep_current",
                damage_handling="as_is",
            )
            if not preview.get("writable", True):
                return None, "write_refused"
            refusal = planned_other_change(preview, record, source, self._service._genre_policy())
            if refusal is not None:
                if refusal.get("field"):
                    self.last_other_change[str(item["path"])] = {
                        key: refusal.get(key)
                        for key in ("field", "current", "written", "rule")
                        if refusal.get(key) is not None
                    }
                return None, str(refusal["reason"])
            result = service.execute_review_apply(
                source,
                candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
                lock_filename=True,
                path_update_mode="keep_current",
                synchronize_plex=False,
                damage_handling="as_is",
            )
        except (OSError, RuntimeError, ValueError) as error:
            return None, f"{type(error).__name__}: {error}"[:300]
        target = Path(str(result.get("target_path") or source))
        after = read_album_frames(target)
        remaining = (
            None
            if after is None
            else stale_kinds(
                after,
                date=_text(record.get("date")),
                album_artist=_text(record.get("album_artist")),
            )
        )
        return (
            {
                "path": str(source),
                "target_path": str(target),
                "operation_id": result.get("operation_id"),
                "candidate_id": candidate_id,
                "aligned": sorted(stale),
                "verified": remaining == {},
                "frames_before": frames,
                "backup_retained": bool(result.get("backup_retained")),
            },
            "",
        )

    def _plex_step(self, paths: Sequence[Path]) -> dict[str, Any]:
        service = self._service
        settings = service._settings()
        result: dict[str, Any] = {}
        try:
            resync = service._plex_check().resync_paths(
                [str(path) for path in paths],
                fields=None,
                batch_size=settings.plex_check_resync_batch_size,
                pause_seconds=settings.plex_check_resync_pause_seconds,
                verify=True,
            )
            result["resync"] = {
                "status": resync.get("status"),
                "verification": resync.get("verification"),
            }
            check = service.plex_check(list(paths))
        except Exception as error:
            result["error"] = f"{type(error).__name__}: {error}"[:500]
            return result
        splits = list(check.get("album_splits") or ())
        consolidate = [
            split
            for split in splits
            if (split.get("next_step") or {}).get("operation")
            == "plex.album_duplicates.consolidate.preview"
        ]
        result["remaining_splits"] = splits[:200]
        result["consolidate_setting"] = settings.stale_frames_rewrite_consolidate
        group_ids = sorted(
            {
                group
                for split in consolidate
                for group in (split["next_step"]["arguments"]["group_ids"])
            }
        )
        if not group_ids:
            return result
        if settings.stale_frames_rewrite_consolidate == "after_verify":
            try:
                # 0.7.97 part B: same-folder parts only (a mixed group's containers
                # in other folders wait for the duplicates pass; the same-folder rule).
                preview = service.preview_plex_album_consolidation(group_ids, scope="same_folder")
                if preview.get("confirmation_id"):
                    result["consolidated"] = service.execute_plex_album_consolidation(
                        group_ids,
                        confirmation_id=str(preview["confirmation_id"]),
                        scope="same_folder",
                    )
                else:
                    result["consolidate"] = preview
            except Exception as error:
                result["consolidate_error"] = f"{type(error).__name__}: {error}"[:500]
        else:
            result["consolidate"] = {
                "operation": "plex.album_duplicates.consolidate.preview",
                "arguments": {"group_ids": group_ids, "scope": "same_folder"},
                "note": (
                    "Your setting requires confirmation before consolidation. Preview "
                    "the consolidation, then confirm it."
                ),
            }
        return result

    # -- undo -----------------------------------------------------------------------------------

    def undo_rewrite(self, operation_ids: Sequence[str]) -> dict[str, Any]:
        """``library.stale_frames.rewrite.undo``: ``review.undo`` of each operation (the
        verified backup the rewrite kept restores the file's bytes)."""

        if not operation_ids:
            raise ValueError("Choose at least one change to undo.")
        undone: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for operation_id in operation_ids:
            try:
                result = self._service.undo_review_apply(str(operation_id))
                undone.append({"operation_id": operation_id, "undo": result.get("operation_id")})
            except (OSError, RuntimeError, ValueError) as error:
                failed.append({"operation_id": operation_id, "reason": str(error)[:300]})
        return {
            "undone": undone,
            "failed": failed,
            "counts": {"undone": len(undone), "failed": len(failed)},
            "media_changed": bool(undone),
        }


def planned_other_change(
    preview: Mapping[str, Any],
    record: Mapping[str, Any],
    source: Path,
    genres: GenrePolicy | None = None,
) -> dict[str, Any] | None:
    """Why the planned write would change more than the (cl) frames, or None (0.7.96 part B;
    0.7.97 part A: shared with the tranche's ``frames_only`` rows and naming the value Apply
    would write).

    The result's ``reason`` is the skip reason (``other_change: album_artist ('The Go-Go's' ->
    'Go-Go's')``); ``field``, ``current`` and ``written`` are the change, and ``rule`` names the
    convergence that chose the written value when the preview knows it
    (``value_convergence``)."""

    manifest = preview.get("manifest") or {}
    managed = manifest.get("managed_values") or {}
    target = preview.get("target_path") or manifest.get("target_path")
    if target is not None and Path(str(target)) != source:
        return {
            "reason": "other_change: the file would be renamed or moved",
            "field": "path",
            "current": str(source),
            "written": str(target),
        }
    convergence = preview.get("value_convergence") or {}
    for field in _KEPT_FIELDS:
        current = record.get(field)
        planned = managed.get(field)
        if field == "genre" and genres is not None and current is not None:
            # 0.8.21, rulings (dm)/(dn): every write drops a junk genre and gives
            # a genre its most common spelling; that is not another change.
            current = genres.written(str(current))
        if metadata_values_differ(
            None if current is None else str(current), None if planned is None else str(planned)
        ):
            found: dict[str, Any] = {
                "reason": f"other_change: {field} ({current!r} -> {planned!r})"[:300],
                "field": field,
                "current": current,
                "written": planned,
            }
            rule = (convergence.get(field) or {}).get("rule")
            if rule:
                found["rule"] = rule
            return found
    if not managed.get("album_frames"):
        return {"reason": "no_album_frame_plan", "field": None}
    return None


def _confirmation(items: Sequence[Mapping[str, Any]], strategy: str) -> str:
    bound = [
        {
            "path": item["path"],
            "size_bytes": item["size_bytes"],
            "modified_time_ns": item["modified_time_ns"],
            "values": item["values"],
        }
        for item in items
    ]
    payload = json.dumps(
        {"items": bound, "backup_strategy": strategy}, sort_keys=True, ensure_ascii=False
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = ["MAX_PATHS", "StaleFramesRewriteOperations", "planned_other_change"]
