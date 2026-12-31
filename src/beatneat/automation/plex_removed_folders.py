"""The Plex rescan of the folders that removed (or restored) files left (0.7.86).

0.7.85: ``library.duplicates.remove.batches.execute`` (with ``synchronize_plex``) moved copies
to managed recovery, yet Plex kept listing them: their album containers still
counted the tracks, the files missing and nothing marked deleted. The removal's Plex step
synchronizes the kept copies, and that sync scans only folders holding a kept copy (a scan root
without one of its files is dropped), so the removed copies' own folders were never rescanned,
even with Plex's "Empty trash automatically after every scan" on. Scanning the folders the
copies left (``PlexClient.scan_directory``) fixes it: an album such as Dave Matthews Band "Busted
Stuff" goes from three album containers to one.

:class:`PlexFolderRescan` scans each folder of the given files once (deduplicated; a folder
inside another scanned folder is covered by it; a folder that no longer exists is scanned
through its nearest existing parent below the library roots), through the service's Plex
mutation coordinator like the sync's targeted scans (one full-library scan if Plex rejects a
targeted one, as the sync does), waits for Plex's scan (the sync's scan-wait settings), then
verifies: removed files are no longer listed by Plex (``kind`` ``removed``), restored files are
(``kind`` ``restored``). Best effort: the removal or restore stands whatever Plex answers; the
report names what Plex still lists. Run by ``library.duplicates.remove.execute`` (folders the
kept copies' sync already scanned are covered), once per run by
``library.duplicates.remove.batches.execute`` (after its last batch), ``library.delete.execute``,
``library.recovery.restore.execute`` and its Undo (0.9.10).

0.8.37 (part LA): a file a write moved to another folder (a Review Apply, a Bulk Apply, a rename)
left its former folder too: Plex kept the old item, and its playlist entry, until another scan of
that folder. The write's Plex sync scans only the new folder, so the former folders are scanned
as well (``kind`` ``moved``, through ``AutomationService.rescan_former_plex_folders``; the
desktop's automatic sync and ``review.apply.execute``'s). Only the scans are requested
(``wait=False``): the sync has already waited for its own scan, and Plex drops the old items as it
finishes; the report says ``requested``.

0.9.2: an album that gets a new folder leaves none behind. Such a folder is scanned through its
parent, also when that is the library folder itself.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal
from uuid import uuid4

from beatneat.application.home_overview import plural
from beatneat.application.plex_integration import PlexIntegrationError, normalize_plex_path
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

RescanKind = Literal["removed", "restored", "moved"]

# Paths named in a report (counts are always whole).
REPORTED_PATHS: Final = 50
# Paths per verification lookup (Plex resolves them by folder first).
_VERIFY_CHUNK: Final = 256

STILL_LISTED_NOTE: Final = (
    "Plex still lists removed files after a folder scan. If Empty trash automatically "
    "after every scan is off, Plex keeps removed items listed as unavailable until its "
    "trash is emptied. Otherwise, the scan may still be running. Run Plex check to see "
    "what Plex lists."
)
NOT_LISTED_NOTE: Final = (
    "Plex does not list some restored files yet after the folder scan. Its scan may still "
    "be running. Preview and confirm a Plex resync of those files."
)


def _key(path: Path) -> str:
    return str(path).casefold()


class PlexFolderRescan:
    """Scan the folders of removed or restored files once, then verify what Plex lists."""

    # Re-checks after the scan wait (seconds from the previous check) while Plex still lists a
    # removed file (or does not list a restored one).
    verify_delays_seconds: ClassVar[tuple[float, ...]] = (0.0, 5.0, 15.0, 30.0)

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def run(
        self,
        paths: Sequence[Path],
        *,
        kind: RescanKind,
        covered: Collection[Path] = (),
        origin: str,
        is_cancelled: Callable[[], bool] | None = None,
        wait: bool = True,
    ) -> dict[str, Any]:
        """Rescan the folders of ``paths`` once and verify; never raises.

        ``covered``: folders a scan of this operation already requested after the files
        changed (the kept copies' sync); they and their subfolders are not scanned again.
        ``wait`` False (0.8.37): only request the scans (status ``requested``), no wait and no
        verification.
        """

        started = time.monotonic()
        files = list(dict.fromkeys(Path(path) for path in paths))
        report: dict[str, Any] = {
            "kind": kind,
            "origin": origin,
            "path_count": len(files),
            "folder_count": 0,
            "scanned": [],
            "scan_count": 0,
            "library_scan_fallback": False,
            "covered_by_sync": [],
            "unmapped": [],
            "failed": [],
        }
        if not files:
            return report | {"status": "skipped", "verified": True, "elapsed_seconds": 0.0}
        try:
            settings, client, mapper = self._service._configured_plex()
        except (PlexIntegrationError, ValueError) as exc:
            return report | {
                "status": "unavailable",
                "verified": False,
                "message": str(exc) or type(exc).__name__,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        library_key = str(settings.plex_library_key or "")
        activity = WorkflowActivityEventStore(self._service.session_factory)
        scope = f"Plex rescan of the folders of {plural(len(files), f'{kind} file')}"
        operation_id = uuid4().hex
        # The activity history is best effort too: the report is returned anyway.
        with contextlib.suppress(Exception):
            activity.append(
                operation_kind="plex_sync",
                event_type="STARTED",
                source_path=scope,
                message=f"Plex rescan of {kind} files' folders started ({origin}).",
                operation_id=operation_id,
            )
        try:
            outcome = self._run(
                files,
                kind=kind,
                covered=covered,
                report=report,
                client=client,
                mapper=mapper,
                library_key=library_key,
                settings=settings,
                is_cancelled=is_cancelled,
                wait=wait,
            )
        except Exception as exc:  # best effort: the removal or restore stands
            outcome = report | {
                "status": "failed",
                "verified": False,
                "message": str(exc) or type(exc).__name__,
            }
        outcome["elapsed_seconds"] = round(time.monotonic() - started, 3)
        outcome["operation_id"] = operation_id
        status = outcome.get("status")
        with contextlib.suppress(Exception):
            activity.append(
                operation_kind="plex_sync",
                event_type=(
                    "COMPLETED"
                    if status in {"verified", "unverified", "requested"}
                    else "CANCELLED"
                    if status == "cancelled"
                    else "FAILED"
                ),
                source_path=scope,
                message=self._summary(outcome),
                operation_id=operation_id,
            )
        return outcome

    # -- the scans ------------------------------------------------------------------------------

    def _floors(self, settings: Any) -> list[Path]:
        with self._service.session_factory() as session:
            floors = [root.path.absolute() for root in RootRepository(session).list_roots()]
        if settings.plex_windows_root:
            floors.append(Path(settings.plex_windows_root).expanduser().absolute())
        return floors

    @staticmethod
    def _existing_folder(folder: Path, floors: Sequence[Path], *, moved: bool) -> Path:
        """The folder, or its nearest existing parent inside a library root. The root itself
        only for a folder that a moved album left: nothing else tells Plex that it is gone."""

        if folder.is_dir():
            return folder
        current = folder.parent
        while current != current.parent:
            if any(_key(current) == _key(floor) for floor in floors):
                return current if moved and current.is_dir() else folder
            if not any(current.is_relative_to(floor) for floor in floors):
                break
            if current.is_dir():
                return current
            current = current.parent
        return folder

    def _targets(
        self,
        files: Sequence[Path],
        *,
        covered: Collection[Path],
        floors: Sequence[Path],
        report: dict[str, Any],
        moved: bool = False,
    ) -> list[Path]:
        folders = sorted({_key(path.parent): path.parent for path in files}.values(), key=_key)
        report["folder_count"] = len(folders)
        covering = [Path(folder) for folder in covered]
        targets: dict[str, Path] = {}
        for folder in folders:
            if any(
                _key(folder) == _key(other) or folder.is_relative_to(other) for other in covering
            ):
                report["covered_by_sync"].append(str(folder))
                continue
            target = self._existing_folder(folder, floors, moved=moved)
            targets.setdefault(_key(target), target)
        ordered = sorted(targets.values(), key=lambda path: (len(path.parts), _key(path)))
        shallow: list[Path] = []
        for target in ordered:
            if not any(target.is_relative_to(existing) for existing in shallow):
                shallow.append(target)
        return sorted(shallow, key=_key)

    def _run(
        self,
        files: Sequence[Path],
        *,
        kind: RescanKind,
        covered: Collection[Path],
        report: dict[str, Any],
        client: Any,
        mapper: Any,
        library_key: str,
        settings: Any,
        is_cancelled: Callable[[], bool] | None,
        wait: bool = True,
    ) -> dict[str, Any]:
        targets = self._targets(
            files,
            covered=covered,
            floors=self._floors(settings),
            report=report,
            moved=kind == "moved",
        )
        requested = False
        for target in targets:
            if is_cancelled is not None and is_cancelled():
                return report | {"status": "cancelled", "verified": False}
            try:
                directory = mapper.to_plex(target)
            except (PlexIntegrationError, ValueError):
                report["unmapped"].append(str(target))
                continue
            try:
                self._service._run_plex_mutation(client.scan_directory, library_key, directory)
            except PlexIntegrationError as targeted_error:
                # As the sync's targeted scans: one full music-library scan covers every
                # remaining folder when Plex rejects a path-scoped refresh.
                try:
                    self._service._run_plex_mutation(client.scan_library, library_key)
                except PlexIntegrationError as fallback_error:
                    report["failed"].append(
                        {
                            "path": directory,
                            "message": "Plex rejected both the folder scan and the one full "
                            f"music-library scan: {str(fallback_error) or str(targeted_error)}",
                        }
                    )
                else:
                    report["library_scan_fallback"] = True
                    requested = True
                break
            report["scanned"].append(directory)
            report["scan_count"] += 1
            requested = True
        if not wait:
            # 0.8.37 (part LA): the scans of a moved file's former folders, requested only.
            return report | {"status": "requested" if requested else "skipped", "verified": None}
        if requested:
            self._wait(
                client,
                library_key,
                files,
                kind=kind,
                mapper=mapper,
                settings=settings,
                is_cancelled=is_cancelled,
            )
        return self._verify(
            files,
            kind=kind,
            report=report,
            client=client,
            mapper=mapper,
            library_key=library_key,
            is_cancelled=is_cancelled,
        )

    def _wait(
        self,
        client: Any,
        library_key: str,
        files: Sequence[Path],
        *,
        kind: RescanKind,
        mapper: Any,
        settings: Any,
        is_cancelled: Callable[[], bool] | None,
    ) -> None:
        """Plex's scan, with the sync's scan-wait settings; ends early once all converged."""

        from beatneat.automation.service import _PlexConvergenceProbe, _PlexProgressTracker

        def check(chunk: list[Path]) -> set[str]:
            listed = self._listed(client, library_key, chunk, mapper=mapper)
            # The probe tracks local paths, independently of the Plex listing keys.
            return {
                normalize_path(path)
                for path in chunk
                if (_key(path) in listed) == (kind == "restored")
            }

        self._service._wait_for_plex_scan(
            client,
            library_key,
            is_cancelled=is_cancelled,
            tracker=_PlexProgressTracker(total=1, callback=None),
            operation_label=f"{kind} files' folder scan",
            converged=_PlexConvergenceProbe(files, check),
            max_seconds=float(settings.plex_scan_wait_max_seconds),
            follow_activities=bool(settings.plex_scan_end_on_activity),
        )

    # -- the verification -----------------------------------------------------------------------

    @staticmethod
    def _listed(client: Any, library_key: str, files: Sequence[Path], *, mapper: Any) -> set[str]:
        """The case-folded local paths of ``files`` Plex lists as a media part (exact path)."""

        by_plex: dict[str, tuple[str, Path]] = {}
        for path in files:
            try:
                plex_path = normalize_plex_path(mapper.to_plex(path))
            except (PlexIntegrationError, ValueError):
                continue
            by_plex[plex_path.casefold()] = (plex_path, path)
        listed: set[str] = set()
        names = list(by_plex)
        for start in range(0, len(names), _VERIFY_CHUNK):
            chunk = names[start : start + _VERIFY_CHUNK]
            tracks = client.list_tracks_for_paths(
                library_key,
                path_titles={by_plex[name][0]: None for name in chunk},
                allow_catalog_fallback=False,
            )
            for track in tracks:
                for part in (*getattr(track, "file_paths", ()), track.file_path):
                    entry = by_plex.get(normalize_plex_path(str(part)).casefold())
                    if entry is not None:
                        listed.add(_key(entry[1]))
        return listed

    def _verify(
        self,
        files: Sequence[Path],
        *,
        kind: RescanKind,
        report: dict[str, Any],
        client: Any,
        mapper: Any,
        library_key: str,
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[str, Any]:
        wrong: list[Path] = list(files)
        checked = False
        for delay in type(self).verify_delays_seconds:
            if is_cancelled is not None and is_cancelled():
                break
            if delay > 0:
                time.sleep(delay)
            try:
                listed = self._listed(client, library_key, wrong, mapper=mapper)
            except PlexIntegrationError as exc:
                report["verification_error"] = str(exc) or type(exc).__name__
                continue
            checked = True
            wrong = [path for path in wrong if (_key(path) in listed) == (kind == "removed")]
            if not wrong:
                break
        name = "still_listed" if kind == "removed" else "not_listed"
        verified = checked and not wrong
        result = report | {
            "status": "verified" if verified else "unverified",
            "verified": verified,
            f"{name}_count": len(wrong) if checked else None,
            name: [str(path) for path in wrong[:REPORTED_PATHS]] if checked else [],
        }
        if checked and wrong:
            result["note"] = STILL_LISTED_NOTE if kind == "removed" else NOT_LISTED_NOTE
            result["retry"] = {
                "operation": "plex.check" if kind == "removed" else "plex.check.resync.preview",
                "arguments": {"paths": [str(path) for path in wrong[:1_000]]},
            }
        return result

    @staticmethod
    def _summary(outcome: dict[str, Any]) -> str:
        kind = outcome.get("kind")
        status = outcome.get("status")
        scans = plural(int(outcome.get("scan_count") or 0), "scan")
        folders = int(outcome.get("folder_count") or 0)
        files = plural(int(outcome.get("path_count") or 0), f"{kind} file")
        if status == "verified":
            listed = "no longer lists" if kind == "removed" else "lists"
            them = "it" if outcome.get("path_count") == 1 else "them"
            return (
                f"Plex rescan of {plural(folders, 'folder')} of {files}: {scans}; "
                f"Plex {listed} {them}."
            )
        if status == "requested":
            noun = "former folder" if kind == "moved" else "folder"
            return f"Plex rescan of {plural(folders, noun)} of {files}: {scans} requested."
        if status == "unverified":
            count = outcome.get("still_listed_count", outcome.get("not_listed_count"))
            what = "still lists" if kind == "removed" else "does not list"
            return (
                f"Plex rescan of {plural(folders, 'folder')}: {scans}; Plex "
                f"{what} {count} of {files}."
            )
        return f"Plex rescan of {kind} files' folders: {status} ({outcome.get('message', '')})."


__all__ = ["NOT_LISTED_NOTE", "STILL_LISTED_NOTE", "PlexFolderRescan", "RescanKind"]
