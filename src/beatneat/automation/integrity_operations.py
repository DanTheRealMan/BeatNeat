"""Library integrity audits (0.8.37 part QX): genres an older write lost, the comparison with
backup copies and the scheduled Library manifest check. Every operation here is read-only for
the Library; each restore goes through an existing, separately confirmed path.

* ``library.genres.loss_audit`` lists every current file an older FLAC, Ogg, MP4, WMA or APE
  write took genres from (``application/genre_loss``): its genres now, the genres its earliest
  backup held and the ones lost. The genre repair (``library.genres.repair.plan``, reason
  ``lost``, setting ``genre_loss_restore``) proposes restoring them; this audit never writes.
* ``library.backup_compare.audit`` compares the Library with its mirror folders
  (``backup_compare_mirror_roots``, else ``genre_restore_mirror_roots``) and classifies each
  missing, changed or emptied file (``application/backup_comparison``), and names what it could
  not look into (``not_compared``): only without one is nothing missing. The report is kept under
  the data folder (``backup-compare/report-<id>.json.gz``): ``report_id`` pages through it again.
  A stopped comparison is kept too and the next run with the same mirrors goes on where it
  stopped (``fresh`` starts over). Each finding a managed-recovery copy can bring back names its
  removal: ``library.recovery.restore.preview`` with those ``operation_ids`` plans the restore
  and ``.execute`` carries it out after its own confirmation. The latest Library manifest
  check's findings join the report (``source`` ``manifest_check``).
* ``library.manifest.check`` writes an incremental Library manifest and compares it with the
  previous check's (``application/manifest_check``); ``status_only`` returns the schedule and
  the latest check. The API server runs it on its schedule (``application/manifest_schedule``,
  :meth:`IntegrityOperations.submit_scheduled_check`).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from beatneat.application import backup_comparison, genre_loss, manifest_check
from beatneat.application import manifest_schedule as schedule
from beatneat.application.backup_comparison import Comparison, Finding
from beatneat.application.library_history import load_history, path_key
from beatneat.db.library_checkup_repository import CheckupRepository
from beatneat.domain.genre_restore import MirrorRoot, parse_mirror_root

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

SCHEMA: Final = "mp3-cleaner-backup-compare-v1"
OPERATION_CHECK: Final = "library.manifest.check"
MAX_PAGE: Final = 1_000
DEFAULT_PAGE: Final = 200
MAX_RESTORE_IDS: Final = 100_000
KEEP_REPORTS: Final = 6
_FOLDER: Final = "backup-compare"
CLASS_ORDER: Final = (*backup_comparison.FINDING_CLASSES,)
RESTORE_NOTE: Final = (
    "Preview restoring the findings from managed recovery. The preview checks each copy "
    "and its original path. Confirm that preview separately to restore the files."
)


def _digest(value: object) -> str:
    text_value = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text_value.encode("ascii")).hexdigest()


def _hex(value: str, name: str) -> str:
    clean = str(value).strip().lower()
    if len(clean) not in (32, 64) or any(char not in "0123456789abcdef" for char in clean):
        raise ValueError(f"{name} is the hexadecimal id an earlier call returned.")
    return clean


class IntegrityOperations:
    """The three audits (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- genres an older write lost ------------------------------------------------------------

    def genre_loss_audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        kinds: Sequence[str] | None = None,
        limit: int = DEFAULT_PAGE,
        offset: int = 0,
        read_backups: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.genres.loss_audit`` (read-only)."""

        if not 1 <= limit <= MAX_PAGE or offset < 0:
            raise ValueError(f"A page holds 1-{MAX_PAGE} rows.")
        unknown = sorted(set(kinds or ()) - set(genre_loss.KIND_LABELS))
        if unknown:
            raise ValueError("kinds are collapsed and replaced; not " + ", ".join(unknown))
        service = self._service
        settings = service._settings()
        report = genre_loss.find_genre_losses(
            service.session_factory,
            settings,
            paths=None if paths is None else [str(Path(path).absolute()) for path in paths],
            read_backups=read_backups,
            is_cancelled=is_cancelled,
            progress=progress,
        )
        selected = [loss for loss in report.losses if not kinds or loss.kind in kinds]
        proposing = settings.genre_values == "multiple" and settings.genre_loss_restore != "off"
        return {
            "read_only": True,
            "status": "stopped" if report.stopped else "completed",
            "stopped": report.stopped,
            "counts": report.counts(),
            "rows_total": len(selected),
            "rows": [loss.document() for loss in selected[offset : offset + limit]],
            "limit": limit,
            "offset": offset,
            "settings": {
                "genre_loss_restore": settings.genre_loss_restore,
                "genre_values": settings.genre_values,
            },
            "labels": {"kinds": genre_loss.KIND_LABELS, "origins": genre_loss.ORIGIN_LABELS},
            "proposed_by_the_genre_repair": proposing,
            "next_step": (
                (
                    "The genre repair plan can find these lost genres. Use Restore lost "
                    "genres to choose missing or collapsed genres or all affected tracks. "
                    "Preview and confirm the verified write."
                )
                if proposing
                else (
                    "The genre repair has no proposal because Restore lost genres is off "
                    "or Genres per track is set to One genre."
                )
            ),
        }

    # -- compare with backup copies -------------------------------------------------------------

    def _folder(self) -> Path:
        folder = Path(self._service.paths.data_dir) / _FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _store(self, name: str, document: Mapping[str, Any], *, keep: str | None = None) -> Path:
        folder = self._folder()
        target = folder / f"{name}.json.gz"
        staging = folder / f".{name}.{uuid4().hex}.tmp"
        payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        with gzip.open(staging, "wb") as handle:
            handle.write(payload.encode("ascii"))
        os.replace(staging, target)
        if keep is not None:
            kept = sorted(
                folder.glob(f"{keep}-*.json.gz"),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
            for old in kept[KEEP_REPORTS:]:
                if old != target:
                    old.unlink(missing_ok=True)  # the comparison's own reports
        return target

    def _read(self, name: str) -> dict[str, Any] | None:
        path = self._folder() / f"{name}.json.gz"
        if not path.is_file():
            return None
        try:
            with gzip.open(path, "rb") as handle:
                document = json.loads(handle.read().decode("ascii"))
        except (OSError, ValueError):
            return None
        if not isinstance(document, dict) or document.get("schema") != SCHEMA:
            return None
        return document

    def mirror_pairs(self, lines: Sequence[str] | None = None) -> tuple[list[MirrorRoot], str]:
        """The pairs compared and where they come from."""

        settings = self._service._settings()
        if lines:
            return [parse_mirror_root(line) for line in lines if line.strip()], "arguments"
        own = list(getattr(settings, "backup_compare_mirror_roots", ()) or ())
        if own:
            return [parse_mirror_root(line) for line in own], "backup_compare_mirror_roots"
        shared = list(getattr(settings, "genre_restore_mirror_roots", ()) or ())
        return [parse_mirror_root(line) for line in shared], "genre_restore_mirror_roots"

    def backup_compare_audit(
        self,
        *,
        mirror_roots: Sequence[str] | None = None,
        report_id: str | None = None,
        classes: Sequence[str] | None = None,
        kinds: Sequence[str] | None = None,
        limit: int = DEFAULT_PAGE,
        offset: int = 0,
        fresh: bool = False,
        manifest_check_first: bool = False,
        checkpoint_namespace: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.backup_compare.audit`` (read-only; see the module)."""

        if not 1 <= limit <= MAX_PAGE or offset < 0:
            raise ValueError(f"A page holds 1-{MAX_PAGE} rows.")
        unknown = sorted(set(classes or ()) - set(backup_comparison.FINDING_CLASSES))
        unknown += sorted(set(kinds or ()) - set(backup_comparison.KINDS))
        if unknown:
            raise ValueError("Unknown classes or kinds: " + ", ".join(unknown))
        if report_id is not None:
            document = self._read(f"report-{_hex(report_id, 'report_id')}")
            if document is None:
                raise ValueError(
                    f"No comparison report {report_id} is kept (the {KEEP_REPORTS} newest are "
                    "kept); compare again."
                )
            return self._page(document, classes=classes, kinds=kinds, limit=limit, offset=offset)
        service = self._service
        settings = service._settings()
        pairs, origin = self.mirror_pairs(mirror_roots)
        if not pairs:
            raise ValueError(
                "Set the comparison mirror folders or the genre recovery mirror folders. "
                "For each Library root, enter the matching mirror folder on this "
                "computer."
            )
        depth = str(getattr(settings, "backup_compare_depth", "sizes"))
        check: dict[str, Any] | None = None
        if manifest_check_first:
            check = self.manifest_check(
                trigger="comparison", is_cancelled=is_cancelled, progress=_widen(progress)
            )
            if check.get("cancelled"):
                return {
                    "read_only": True,
                    "status": "stopped",
                    "stopped": True,
                    "manifest_check": _check_summary(check),
                    "rows": [],
                    "rows_total": 0,
                    "next_offset": 0,
                }
        scope = _digest({"pairs": [pair.text for pair in pairs], "depth": depth})[:32]
        partial_name = f"partial-{scope}"
        checkpoint_scope: dict[str, str | int] | None = None
        if checkpoint_namespace is not None:
            partial_name = f"partial-checkup-{_hex(checkpoint_namespace, 'checkpoint_namespace')}"
            with service.session_factory() as session:
                session.connection().exec_driver_sql("BEGIN")
                repository = CheckupRepository(session)
                checkpoint_scope = {
                    "mirrors": scope,
                    "generation": repository.file_clock().generation,
                    "root_generation": repository.generations()["cover_facts"].scope_generation,
                }
        partial = None if fresh else self._read(partial_name)
        if partial is not None and partial.get("checkpoint_scope") != checkpoint_scope:
            partial = None
        start = int(partial.get("next_offset") or 0) if partial else 0
        history = load_history(service.session_factory)
        comparison = backup_comparison.compare(
            pairs,
            history,
            depth="hashes" if depth == "hashes" else "sizes",
            library_roots=service._library_root_paths(),
            start=start,
            previous_listing_revision=(
                str((partial or {}).get("listing_revision") or "")
                if checkpoint_scope is not None
                else None
            ),
            is_cancelled=is_cancelled,
            progress=progress,
        )
        if comparison.start_offset != start:
            partial = None
        kept: list[dict[str, Any]] = list(partial.get("findings") or []) if partial else []
        findings = [*kept, *_documents(comparison)]
        counts: Counter[str] = Counter(dict(partial.get("counts") or {}) if partial else {})
        counts.update(comparison.counts)
        if comparison.stopped:
            self._store(
                partial_name,
                {
                    "schema": SCHEMA,
                    "pairs": [pair.text for pair in pairs],
                    "depth": depth,
                    "findings": findings,
                    "counts": dict(counts),
                    "next_offset": comparison.next_offset,
                    **(
                        {
                            "checkpoint_scope": checkpoint_scope,
                            "listing_revision": comparison.listing_revision,
                        }
                        if checkpoint_scope is not None
                        else {}
                    ),
                },
            )
            return {
                "read_only": True,
                "status": "stopped",
                "stopped": True,
                "next_offset": comparison.next_offset,
                "listed": comparison.listed,
                "counts": dict(sorted(counts.items())),
                "rows_total": len(findings),
                "rows": _sorted(findings)[:limit],
                "mirrors": comparison.mirrors,
                "note": "Stopped: the next comparison with the same mirrors goes on from here "
                "(fresh starts over).",
            }
        (self._folder() / f"{partial_name}.json.gz").unlink(missing_ok=True)
        # The kept report (a check run here returned only its first findings).
        latest = manifest_check.latest_report(Path(service.paths.data_dir))
        joined = _join_check(
            findings, latest, pairs, start=comparison.listed + comparison.unread_places
        )
        counts["manifest_check_findings"] = joined
        body = {
            "schema": SCHEMA,
            "pairs": [pair.text for pair in pairs],
            "pairs_from": origin,
            "depth": depth,
            "mirrors": comparison.mirrors,
            "listed": comparison.listed,
            "counts": dict(sorted(counts.items())),
            "findings": _sorted(findings),
            "manifest_check": _check_summary(latest),
        }
        identifier = _digest(body)[:32]
        document = {
            **body,
            "report_id": identifier,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        self._store(f"report-{identifier}", document, keep="report")
        return self._page(document, classes=classes, kinds=kinds, limit=limit, offset=offset)

    def _page(
        self,
        document: Mapping[str, Any],
        *,
        classes: Sequence[str] | None,
        kinds: Sequence[str] | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        findings = cast(list[dict[str, Any]], document.get("findings") or [])
        selected = [
            item
            for item in findings
            if (not classes or item["class"] in classes) and (not kinds or item["kind"] in kinds)
        ]
        restorable = [item for item in findings if item.get("restore_operation_id")]
        by_class = Counter(str(item["class"]) for item in findings)
        return {
            "read_only": True,
            "status": "completed",
            "stopped": False,
            "report_id": document.get("report_id"),
            "created_at": document.get("created_at"),
            "pairs": document.get("pairs"),
            "pairs_from": document.get("pairs_from"),
            "depth": document.get("depth"),
            "mirrors": document.get("mirrors"),
            "listed": document.get("listed"),
            "counts": document.get("counts"),
            "by_class": {name: by_class.get(name, 0) for name in CLASS_ORDER},
            "findings_total": len(findings),
            "rows_total": len(selected),
            "rows": selected[offset : offset + limit],
            "limit": limit,
            "offset": offset,
            "restorable": len(restorable),
            "restore_operation_ids": [
                str(item["restore_operation_id"]) for item in restorable[:MAX_RESTORE_IDS]
            ],
            "manifest_check": document.get("manifest_check"),
            "labels": {
                "classes": backup_comparison.CLASS_LABELS,
                "kinds": backup_comparison.KIND_LABELS,
            },
            "restore_note": RESTORE_NOTE,
            "next_step": (
                (
                    "Preview restoring the recovery copies identified by these findings. "
                    "Confirm the preview to restore the files."
                )
                if restorable
                else None
            ),
        }

    # -- the Library manifest check -------------------------------------------------------------

    def _state(self) -> schedule.ManifestCheckStateStore:
        return schedule.ManifestCheckStateStore(
            Path(self._service.paths.data_dir) / schedule.STATE_FILE_NAME
        )

    def schedule_status(self) -> dict[str, Any]:
        settings = schedule.ScheduleSettings.of(self._service._settings())
        monitor = getattr(self._service, "manifest_check_monitor", None)
        return schedule.status_document(
            settings,
            self._state(),
            datetime.now().astimezone(),
            started_at=None if monitor is None else monitor.started_at,
        )

    def manifest_check(
        self,
        *,
        trigger: str = "manual",
        scheduled_for: str | None = None,
        status_only: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.manifest.check`` (writes only its manifest and report; see the module).
        ``scheduled_for`` (the schedule's time a scheduled check was due) is reported back."""

        if trigger not in {"manual", "scheduled", "comparison"}:
            raise ValueError("trigger is manual, scheduled or comparison.")
        service = self._service
        data_dir = Path(service.paths.data_dir)
        if status_only:
            return {
                "read_only": True,
                "schedule": self.schedule_status(),
                "latest": _check_summary(manifest_check.latest_report(data_dir), findings=200),
            }
        from beatneat.audio.quality_analysis import resolve_ffmpeg

        settings = service._settings()
        roots = service._library_root_paths()
        if not roots:
            raise ValueError("Add a library root before checking the Library manifest.")
        missing = [str(root) for root in roots if not root.is_dir()]
        if missing:
            # A share that does not answer would make every file look missing.
            raise ValueError(f"These library roots are not reachable now: {', '.join(missing)}.")
        decode = settings.library_manifest_decoded_md5 == "lossless"
        result = manifest_check.run_check(
            roots,
            data_dir,
            lambda: load_history(service.session_factory),
            scope="audio_only" if settings.library_manifest_scope == "audio_only" else "all_files",
            depth=str(getattr(settings, "library_manifest_check_depth", "hashes")),
            decode_lossless=decode,
            ffmpeg=resolve_ffmpeg(settings.ffmpeg_executable) if decode else None,
            trigger=trigger,
            is_cancelled=is_cancelled,
            progress=progress,
        )
        if trigger == "scheduled":
            self._state().record(last_outcome=str(result.get("status")))
        result["scheduled_for"] = scheduled_for
        findings = cast(list[dict[str, Any]], result.get("findings") or [])
        return {
            **{key: value for key, value in result.items() if key != "findings"},
            "read_only": True,
            "findings": findings[:500],
            "findings_listed": min(len(findings), 500),
            "schedule": self.schedule_status(),
        }

    def submit_scheduled_check(self, scheduled_for: datetime) -> str | None:
        """Start the scheduled check as an operation run (None: a check is running already)."""

        runs = self._service.operation_runs
        # A queued, running or paused check (an operator's pause, a drain) is never doubled.
        active = runs.list_runs(status="active", operation=OPERATION_CHECK, limit=1)
        if int(active.get("total") or 0) > 0:
            return None
        document = runs.submit(
            OPERATION_CHECK,
            {"trigger": "scheduled", "scheduled_for": scheduled_for.isoformat()},
            transport="schedule",
        )
        return str(document.get("run_id") or "") or None


def _widen(
    progress: Callable[[int, int, str], None] | None,
) -> Callable[[int, int | None, str], None] | None:
    if progress is None:
        return None
    reporter = progress

    def report(done: int, total: int | None, message: str) -> None:
        reporter(done, total or 0, message)

    return report


def _documents(comparison: Comparison) -> list[dict[str, Any]]:
    return [finding.document() for finding in comparison.findings]


def _sorted(findings: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    order = {name: position for position, name in enumerate(CLASS_ORDER)}
    return sorted(
        findings,
        key=lambda item: (order.get(str(item["class"]), 9), str(item["library_path"]).casefold()),
    )


def _check_summary(report: Mapping[str, Any] | None, *, findings: int = 0) -> dict[str, Any] | None:
    if not report:
        return None
    summary = {
        "created_at": report.get("created_at"),
        "status": report.get("status"),
        "trigger": report.get("trigger"),
        "baseline": report.get("baseline"),
        "files": report.get("files"),
        "depth": report.get("depth"),
        "counts": report.get("counts"),
        "finding_count": report.get("finding_count"),
        "manifest": report.get("manifest"),
    }
    if findings:
        summary["findings"] = list(report.get("findings") or [])[:findings]
    return summary


def _join_check(
    findings: list[dict[str, Any]],
    report: Mapping[str, Any] | None,
    pairs: Sequence[MirrorRoot],
    *,
    start: int,
) -> int:
    """Add the latest manifest check's findings the comparison did not find itself."""

    if not report:
        return 0
    known = {path_key(str(item["library_path"])) for item in findings}
    added = 0
    for item in report.get("findings") or ():
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        path = str(item["path"])
        if path_key(path) in known:
            continue
        mirror_path, mirror_size = _mirror_copy(path, pairs)
        finding = Finding(
            index=start + added,
            kind=str(item.get("kind") or "changed"),
            klass="unexpected",
            library_path=path,
            mirror_path=mirror_path,
            mirror_size=mirror_size,
            library_size=item.get("size") if isinstance(item.get("size"), int) else None,
            note=f"Library manifest check: {item.get('note') or item.get('kind')}",
            source="manifest_check",
        )
        findings.append(finding.document())
        known.add(path_key(path))
        added += 1
    return added


def _mirror_copy(path: str, pairs: Sequence[MirrorRoot]) -> tuple[str | None, int | None]:
    """The mirror copy at the path's relative path, and its size (None when it has none)."""

    for pair in pairs:
        if not _inside(path, pair.library_root):
            continue
        relative = Path(path).relative_to(Path(pair.library_root))
        candidate = Path(pair.mirror_root).joinpath(*relative.parts)
        try:
            return str(candidate), candidate.stat().st_size
        except OSError:
            return str(candidate), None
    return None, None


def _inside(path: str, root: str) -> bool:
    try:
        Path(path).relative_to(Path(root))
    except ValueError:
        return False
    return True


__all__ = ["OPERATION_CHECK", "RESTORE_NOTE", "IntegrityOperations"]
