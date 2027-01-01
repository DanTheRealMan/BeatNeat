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
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from beatneat.application import backup_comparison, genre_loss, manifest_check
from beatneat.application import manifest_schedule as schedule
from beatneat.application.backup_comparison import (
    KINDS,
    MATCHED_AT_LEAST,
    Comparison,
    Finding,
    PresentNow,
    let_go,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.library_history import LibraryHistory, load_history, path_key
from beatneat.audio.fingerprint import ChromaprintAdapter, FingerprintGenerationError
from beatneat.db.file_comparisons import selected_paths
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
RESTORE_NOTE: Final = (
    "Preview restoring the findings from managed recovery. The preview checks each copy "
    "and its original path. Confirm that preview separately to restore the files."
)


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _digest(value: object) -> str:
    return hashlib.sha256(_json(value).encode("ascii")).hexdigest()


# 0.9.10: a report is written and read a finding at a time. One call for a whole report of
# 10,000 findings held the interpreter lock, and with it the window, for 0.3 to 0.5 s.
_FINDINGS_START: Final = '"findings":['
_FINDINGS_END: Final = "]"


def _finding_lines(document: Mapping[str, Any]) -> Iterator[str]:
    """``document`` as one JSON text: its findings one to a line, everything else around them."""

    findings = document["findings"]
    rest = {key: value for key, value in document.items() if key != "findings"}
    yield f"{_json(rest)[:-1]}{',' if rest else ''}{_FINDINGS_START}\n"
    last = len(findings) - 1
    for index, item in enumerate(findings):
        pause_for_gui()
        yield f"{_json(item)}{',' if index < last else ''}\n"
    yield f"{_FINDINGS_END}}}\n"


def _read_document(lines: Iterable[str], start: int, stop: int | None) -> dict[str, Any] | None:
    """The report that :func:`_finding_lines` wrote, with the findings from ``start`` to
    ``stop``; None for one of an earlier version, which is a single line."""

    left = iter(lines)
    head = next(left, "")
    if not head.endswith(f"{_FINDINGS_START}\n"):
        return None
    document: dict[str, Any] = json.loads(f"{head}]}}")
    findings: list[dict[str, Any]] = document["findings"]
    for index, line in enumerate(left):
        if line.startswith(_FINDINGS_END) or (stop is not None and index >= stop):
            break
        if index >= start:
            pause_for_gui()
            findings.append(json.loads(line.rstrip(",\n")))
    else:
        raise ValueError("The report ends too early.")
    return document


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
        with gzip.open(staging, "wt", encoding="ascii", newline="") as handle:
            handle.writelines(_finding_lines(document))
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

    def _read(self, name: str, *, start: int = 0, stop: int | None = None) -> dict[str, Any] | None:
        path = self._folder() / f"{name}.json.gz"
        if not path.is_file():
            return None
        try:
            with gzip.open(path, "rt", encoding="ascii", newline="") as handle:
                document = _read_document(handle, start, stop)
            if document is None:
                with gzip.open(path, "rb") as whole:
                    document = json.loads(whole.read())
                    document["findings"] = document["findings"][start:stop]
        except (OSError, EOFError, ValueError, TypeError, KeyError):
            return None
        if not isinstance(document, dict) or document.get("schema") != SCHEMA:
            return None
        return document

    def report_rows(self, report_id: str, start: int, stop: int) -> list[dict[str, Any]]:
        """The findings from ``start`` to ``stop`` of a kept report, for a page that lists many of
        them: the report is read once and no further than that, not once for each page."""

        document = self._read(f"report-{_hex(report_id, 'report_id')}", start=start, stop=stop)
        return [] if document is None else cast(list[dict[str, Any]], document["findings"])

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
        paths: Sequence[Path] | None = None,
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
        named = selected_paths([str(path) for path in paths]) if paths is not None else ()
        if named and (
            report_id is not None or manifest_check_first or checkpoint_namespace is not None
        ):
            raise ValueError(
                "Compare selected files separately from a saved report or a Library check."
            )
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
        # "rules": what a comparison counted under older ones is never gone on with.
        scope = _digest({"pairs": [pair.text for pair in pairs], "depth": depth, "rules": 2})[:32]
        if named:
            scope = _digest([scope, *map(str, named)])[:32]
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
        history = LibraryHistory() if named else load_history(service.session_factory)
        comparison = (
            backup_comparison.compare_selected(
                pairs,
                named,
                depth="hashes" if depth == "hashes" else "sizes",
                start=start,
                previous_listing_revision=str((partial or {}).get("listing_revision") or ""),
                is_cancelled=is_cancelled,
                progress=progress,
            )
            if named
            else backup_comparison.compare(
                pairs,
                history,
                depth="hashes" if depth == "hashes" else "sizes",
                library_roots=service._library_root_paths(),
                start=start,
                # 0.9.10: files that came or went since the stop move the place it stopped at: a
                # changed listing is compared from its start, never from the middle.
                previous_listing_revision=str((partial or {}).get("listing_revision") or ""),
                fingerprint=self._fingerprints(),
                is_cancelled=is_cancelled,
                progress=progress,
            )
        )
        if comparison.start_offset != start:
            partial = None
        kept: list[dict[str, Any]] = (partial.get("findings") or []) if partial else []
        findings = [*kept, *_documents(comparison)]
        let_go(kept, comparison.findings)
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
                    "listing_revision": comparison.listing_revision,
                    **(
                        {"checkpoint_scope": checkpoint_scope}
                        if checkpoint_scope is not None
                        else {}
                    ),
                },
            )
            let_go(*history.holders())
            songs = backup_comparison.one_per_song(findings)
            let_go(findings)
            stopped = {
                "read_only": True,
                "status": "stopped",
                "stopped": True,
                "next_offset": comparison.next_offset,
                "listed": comparison.listed,
                **({"selected_count": len(named)} if named else {}),
                "depth": depth,
                "counts": _counted(counts, songs),
                "by_class": _by_class(songs),
                "removed_in_app": _by_class(songs)["removed_by_app"],
                "clear": False,
                "rows_total": len(songs),
                "rows": _sorted(songs)[:limit],
                "mirrors": comparison.mirrors,
                "note": "Stopped: the next comparison with the same mirrors goes on from here "
                "(fresh starts over).",
            }
            let_go(songs)
            return stopped
        (self._folder() / f"{partial_name}.json.gz").unlink(missing_ok=True)
        # The kept report (a check run here returned only its first findings).
        latest = None if named else manifest_check.latest_report(Path(service.paths.data_dir))
        joined = (
            0
            if named
            else _join_check(
                findings,
                latest,
                pairs,
                history,
                start=comparison.listed + comparison.unread_places,
            )
        )
        let_go(*history.holders())
        songs = backup_comparison.one_per_song(findings)
        let_go(findings)
        counts["manifest_check_findings"] = joined
        ordered = _sorted(songs)
        body = {
            "schema": SCHEMA,
            "pairs": [pair.text for pair in pairs],
            "pairs_from": origin,
            **({"selection": scope, "selected_count": len(named)} if named else {}),
            "depth": depth,
            "mirrors": comparison.mirrors,
            "listed": comparison.listed,
            "counts": _counted(counts, songs),
            "findings": ordered,
            "manifest_check": _check_summary(latest),
        }
        digest = hashlib.sha256()
        for line in _finding_lines(body):
            digest.update(line.encode("ascii"))
        identifier = digest.hexdigest()[:32]
        document = {
            **body,
            "report_id": identifier,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        self._store(f"report-{identifier}", document, keep="report")
        page = self._page(document, classes=classes, kinds=kinds, limit=limit, offset=offset)
        let_go(songs, ordered)
        return page

    def backup_compare_again(
        self,
        files: Sequence[Mapping[str, Any]],
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> list[dict[str, Any]]:
        """0.9.10: a few findings of a comparison as they are now (read-only): the ones that
        still stand, with today's recovery copy. A restore and its Undo change only these, and a
        whole comparison reads every folder again. Raises when their Library folder does not
        answer: nothing is called missing then."""

        service = self._service
        pairs, _origin = self.mirror_pairs(None)
        depth = str(getattr(service._settings(), "backup_compare_depth", "sizes"))
        return backup_comparison.compare_again(
            files,
            [pair.library_root for pair in pairs],
            lambda: load_history(service.session_factory),
            depth="hashes" if depth == "hashes" else "sizes",
            fingerprint=self._fingerprints(),
            is_cancelled=is_cancelled,
            progress=progress,
        )

    def _fingerprints(self) -> Callable[[str], str | None]:
        """Reads the sound of a whole file as it is now (None: it can't be read)."""

        tool = ChromaprintAdapter(executable=self._service._settings().fingerprint_executable)

        def fingerprint(path: str) -> str | None:
            try:
                return tool.fingerprint(Path(path), full_track=True).fingerprint
            except (FingerprintGenerationError, OSError, ValueError):
                return None

        return fingerprint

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
        by_class = _by_class(findings)
        return {
            "read_only": True,
            "status": "completed",
            "stopped": False,
            "report_id": document.get("report_id"),
            "created_at": document.get("created_at"),
            "pairs": document.get("pairs"),
            "pairs_from": document.get("pairs_from"),
            **(
                {"selected_count": document["selected_count"]}
                if "selected_count" in document
                else {}
            ),
            "depth": document.get("depth"),
            "mirrors": document.get("mirrors"),
            "listed": document.get("listed"),
            "counts": document.get("counts"),
            "by_class": by_class,
            "removed_in_app": by_class["removed_by_app"],
            "clear": _all_there(document, by_class),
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


def _by_class(findings: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    found = Counter(str(item["class"]) for item in findings)
    return {name: found.get(name, 0) for name in backup_comparison.FINDING_CLASSES}


def _all_there(document: Mapping[str, Any], by_class: Mapping[str, int]) -> bool:
    """Whether every song of the backup copies was looked for, in the right folder, and is in the
    Library. One that BeatNeat removed is not."""

    mirrors = document.get("mirrors") or ()
    return (
        bool(document.get("listed"))
        and not any(by_class[name] for name in by_class if name != "poorer_duplicate")
        and not any(
            mirror.get("skipped")
            or not mirror.get("files")
            or int(mirror.get("matched") or 0) * MATCHED_AT_LEAST < int(mirror["files"])
            for mirror in mirrors
        )
    )


def _counted(counts: Mapping[str, int], songs: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """The counts of a comparison with its findings counted as songs: a song missing in two
    backup copies is one."""

    names = {*backup_comparison.FINDING_CLASSES, *(f"kind_{kind}" for kind in KINDS)}
    found = Counter({name: count for name, count in counts.items() if name not in names})
    found.update(str(item["class"]) for item in songs)
    found.update(f"kind_{item['kind']}" for item in songs)
    return dict(sorted(found.items()))


def _sorted(findings: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    order = {name: position for position, name in enumerate(backup_comparison.FINDING_CLASSES)}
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
    history: LibraryHistory,
    *,
    start: int,
) -> int:
    """Add the latest manifest check's findings the comparison did not find itself, as far as
    they are still true: the check may be a week old, and the file is looked at now."""

    if not report:
        return 0
    known = {path_key(str(item["library_path"])) for item in findings}
    # A song that is not whole is named by its place in the backup. The check names where it is.
    known |= {
        path_key(str(item["current_path"]))
        for item in findings
        if item["class"] == "unexpected" and item.get("current_path")
    }
    gone = {path_key(str(item["library_path"])) for item in findings if item["kind"] == "missing"}
    added = 0
    for reported in report.get("findings") or ():
        if not isinstance(reported, dict) or not isinstance(reported.get("path"), str):
            continue
        path = str(reported["path"])
        if path_key(path) in known:
            continue
        mirror_path, mirror_size = _mirror_copy(path, pairs)
        item = manifest_check.still_true(reported, history, copy_size=mirror_size)
        if item is None:
            continue
        if item.get("kind") == "missing" and _named_before(path_key(path), gone, history):
            continue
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


def _named_before(key: str, gone: set[str], history: LibraryHistory) -> bool:
    """Whether the comparison names the song that was last at ``key`` already, by an earlier path
    of it: the only song of that path that is not there."""

    record = history.record_of(key)
    if record is None:
        return False
    present = PresentNow(history, ())
    for former in {place for place, _until in history.left.get(record, ())} & gone:
        lost = [trail for trail in history.trails(former, present) if not trail.here]
        if [trail.last for trail in lost] == [key]:
            return True
    return False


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
