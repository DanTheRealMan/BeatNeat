"""Rewrite the MusicBrainz artist ids of files that name the wrong same-named act (0.7.98 B).

0.7.98 part B. Example: two acts share the name "The Other Ones" (a Grateful Dead offshoot and an
Australian-German band); some of the offshoot's files carried the MusicBrainz id of the band Plex
had matched (221bdb79...), not the offshoot's (a4c13824...), so the agent-match check confirmed
the wrong match. After a reviewer's
``guids`` choice fixes the Plex match (``plex.artists.agent_mismatch.execute``), the files' ids
must say the same, or the next check reads the wrong act again.

* ``plex.artists.agent_mismatch.file_ids.preview`` (read-only) plans 1-256 files: each file whose
  "MusicBrainz Album Artist Id" or "MusicBrainz Artist Id" carries one of ``from_musicbrainz_ids``
  gets ``to_musicbrainz_id`` in its place (the other ids of the field, a featured artist's, stay
  in their order); every other managed value is the file's own, read again; the file keeps its
  path. A file that carries none of the ids is skipped (``not_carrying``), one its format writer
  would refuse is refused (write readiness). Every file's path, size, modification time, values
  and identifiers are bound into a confirmation id.
* ``.execute`` re-plans (any change refuses), then writes through the metadata transaction like
  a release-identity repair (one approved ``release-ids`` decision and execution snapshot per
  file, journal, verified backup, staged copy, verification of every managed value and
  identifier, promotion, projection), isolating a file whose write fails.
* ``.undo`` restores one rewrite's files from their verified backups
  (``library.release_ids.repair.undo``'s engine: the decisions are ``release-ids`` decisions).

``plex_agent_match_file_ids`` = ``off`` refuses the rewrite (the contradicting ids are not
checked); ``flag_only`` and ``offer_rewrite`` allow it when called.

0.7.99: under ``plex_agent_match_same_name_acts`` = ``keep_apart`` (default) each
file carrying a ``from`` id is weighed on its own (``automation/plex_agent_same_name``): a file
its own id's act fits better is skipped ``distinct_act_same_name`` (example: the Australian-
German band's "Holiday" under "The Other Ones"), one the evidence cannot decide (or MusicBrainz
did not answer) ``identity_unknown``; a reviewer who decides such a file carries the wrong act's
id names it in ``include_paths`` (bound into the confirmation). ``rewrite_all``: every file.

0.8.0, the same-name split (``plex.artists.agent_mismatch.preview``'s
``file_ids.split_offer``): ``fill_missing_ids`` also gives ``to_musicbrainz_id`` to a file that
carries none of the ``from`` ids in each empty id field whose name is the act's ("MusicBrainz
Album Artist Id" for its album artist, or its artist when it has none; "MusicBrainz Artist Id" for
its track artist). Each such file is weighed like a contradicting one (the ``from`` ids, the other
same-named act, against ``to``), whatever ``plex_agent_match_same_name_acts`` says: only a file the
``to`` act fits better is filled unless ``include_paths`` names it; a file with nothing to fill is
skipped (``nothing_to_fill``, ``names_another_act``). The confirmation binds the mode.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.mutation_plan import keep_artist_list_version
from beatneat.application.over_long_paths import (
    KeptPathRefused,
    fit_summary,
    kept_write_target,
)
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.tool_run_activity import record_left_out
from beatneat.application.write_readiness import (
    planned_path_refusal,
    stored_integrity,
    write_refusal,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.automation.chunked_runs import chunk_fields, chunked_write, undo_run
from beatneat.automation.isolated_writes import (
    IsolatedMetadataWriter,
    WriteOutcome,
    no_move_scope,
    stop_document,
    sync_renamed,
)
from beatneat.automation.plex_agent_same_name import (
    SPLIT_OFFER_NOTE,
    FileContext,
    SameNameActCheck,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.release_identity_repository import (
    RELEASE_IDS_CANDIDATE_PREFIX,
    record_release_ids_decision,
)
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.genre_policy import GenrePolicy, genre_write_fields
from beatneat.domain.joint_credit_ids import same_act
from beatneat.domain.naming import with_visible_filename
from beatneat.domain.plex_agent_mismatch import musicbrainz_id
from beatneat.domain.release_identity import MusicBrainzIdentifiers, MusicBrainzTags

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_FILES: Final = 256
_FIELDS: Final = ("album_artist_ids", "artist_ids")
# Files a preview skips (not refusals): carrying none of the ids, and 0.7.99's same-name check.
_SKIPS: Final = {
    "not_carrying": "The file carries none of the MusicBrainz artist ids named.",
    "distinct_act_same_name": (
        "The file's own MusicBrainz artist id names another act of the same name, which fits the "
        "file better than the chosen match: it is right and is not rewritten (include_paths "
        "names it if a reviewer decides otherwise)."
    ),
    "identity_unknown": (
        "Nothing shows the file's own MusicBrainz artist id is the wrong act's (the evidence is "
        "even, or MusicBrainz did not answer): it is not rewritten unless include_paths names it."
    ),
    # 0.8.0: fill_missing_ids.
    "nothing_to_fill": (
        "The file carries none of the ids named and no empty MusicBrainz artist id field to fill."
    ),
    "names_another_act": (
        "The file's album artist and artist name another act than to_musicbrainz_id's: no id "
        "is filled."
    ),
}
UNDO_NOTE: Final = (
    "Undo restores every file from this rewrite from its verified backups. "
    "With the 'Database history only' backup strategy the backups are released after the "
    "write and it cannot be undone."
)


@dataclass(frozen=True, slots=True)
class FileIdsPlan:
    """One file of a rewrite: what it carries now and the identifiers it is written with."""

    record_id: int
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: ManagedID3Values
    target_relative: PureWindowsPath
    changes: tuple[dict[str, Any], ...]

    @property
    def target_path(self) -> Path:
        return self.library_root.joinpath(*self.target_relative.parts)

    def authority(self) -> dict[str, Any]:
        musicbrainz = cast(MusicBrainzTags, self.values.musicbrainz)
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "musicbrainz": musicbrainz.document(),
            "values": {
                name: getattr(self.values, name)
                for name in self.values.confirmation_fields()
                if name != "musicbrainz"
            },
            "target": str(self.target_path),
        }

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "target_path": str(self.target_path),
            "changes": list(self.changes),
        }


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()


def _replaced(values: Sequence[str], wrong: set[str], right: str) -> tuple[str, ...] | None:
    """``values`` with each wrong id replaced by ``right`` (once, in place), else None."""

    if not any(musicbrainz_id(value) in wrong for value in values):
        return None
    out: list[str] = []
    for value in values:
        clean = musicbrainz_id(value)
        replacement = right if clean in wrong else (clean or value)
        if replacement not in out:
            out.append(replacement)
    return tuple(out)


class PlexAgentFileIdsOperations:
    """Preview, execute and undo the file-id rewrite (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _settings(self) -> UserSettings:
        return self._service._settings()

    def _plan(
        self,
        paths: Sequence[Path],
        from_ids: Sequence[str],
        to_id: str,
        include_paths: Sequence[Path] = (),
        fill_missing_ids: bool = False,
    ) -> dict[str, Any]:
        settings = self._settings()
        if settings.plex_agent_match_file_ids == "off":
            raise ValueError(
                "Plex agent match: files' MusicBrainz ids is off. The files' contradicting "
                "MusicBrainz artist IDs stay as they are."
            )
        if not 1 <= len(paths) <= MAX_FILES:
            raise ValueError(f"A file-id rewrite names 1-{MAX_FILES} files.")
        right = musicbrainz_id(to_id)
        wrong = {clean for value in from_ids if (clean := musicbrainz_id(value))}
        if right is None:
            raise ValueError("to_musicbrainz_id is a MusicBrainz artist id.")
        if not wrong or right in wrong:
            raise ValueError(
                "from_musicbrainz_ids names 1 or more MusicBrainz artist ids other than "
                "to_musicbrainz_id."
            )
        if not settings.backup_directory:
            raise ValueError("Choose a backup directory in Safety settings first.")
        backup_root = Path(settings.backup_directory).expanduser().resolve(strict=False)
        factory = self._service.session_factory
        requested = {
            normalize_path(Path(path).expanduser().absolute()): Path(path) for path in paths
        }
        # 0.7.99: files a reviewer includes although the per-file check would keep
        # them apart, and the check itself (keep_apart).
        included = {
            normalize_path(Path(path).expanduser().absolute()) for path in include_paths or ()
        }
        if not included <= set(requested):
            raise ValueError("include_paths names files of paths only.")
        checker = (
            SameNameActCheck(
                self._service._musicbrainz_artist_profiles_or_none(),
                catalog_titles=settings.plex_agent_match_catalog_titles == "compare",
            )
            # 0.8.0: a fill is always weighed (the split is about same-name acts).
            if settings.plex_agent_match_same_name_acts == "keep_apart" or fill_missing_ids
            else None
        )
        with factory() as session:
            roots = RootRepository(session).list_roots()
            rows = {
                str(row.normalized_path): row
                for row in session.execute(
                    select(
                        InventoryRecordModel.id,
                        InventoryRecordModel.path,
                        InventoryRecordModel.normalized_path,
                        InventoryRecordModel.audio_integrity_state,
                        InventoryRecordModel.audio_integrity_findings,
                    ).where(InventoryRecordModel.normalized_path.in_(list(requested)))
                )
            }
        # 0.8.63: each file's verdict as the damaged-source rule reads it (an outdated one is
        # judged again in memory, bounded; write_readiness.stored_integrity).
        integrity = stored_integrity(factory, (int(row.id) for row in rows.values()))
        plans: list[FileIdsPlan] = []
        refused: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for key, given in requested.items():
            row = rows.get(key)
            if row is None:
                refused.append(
                    {
                        "path": str(given),
                        "reason": "not_current_inventory",
                        "message": "The file is not a current Library file; scan its folder.",
                    }
                )
                continue
            outcome = self._plan_file(
                Path(str(row.path)),
                int(row.id),
                integrity.get(int(row.id), (None, None)),
                wrong=wrong,
                right=right,
                roots=roots,
                settings=settings,
                checker=None if key in included else checker,
                fill=checker if fill_missing_ids else None,
            )
            if isinstance(outcome, FileIdsPlan):
                plans.append(outcome)
            elif outcome.get("reason") in _SKIPS:
                skipped.append(outcome)
            else:
                refused.append(outcome)
        authority = {
            "operation": "plex.artists.agent_mismatch.file_ids",
            "backup_root": str(backup_root),
            "from": sorted(wrong),
            "to": right,
            "files": [plan.authority() for plan in plans],
            "included": sorted(included),
            "same_name_acts": settings.plex_agent_match_same_name_acts,
            # 0.8.0: bound only when used (earlier confirmations stay the same).
            **({"fill_missing_ids": True} if fill_missing_ids else {}),
        }
        return {
            "files": plans,
            "confirmation_id": _digest(authority) if plans else None,
            "refused": refused,
            "skipped": skipped,
            "backup_root": backup_root,
            "settings": settings,
            "from": sorted(wrong),
            "to": right,
            "included": sorted(included),
            "fill_missing_ids": fill_missing_ids,
            "identity_check": (
                "off"
                if checker is None
                else "unavailable"
                if checker.blind_checks or not checker.available
                else "weighed"
            ),
            "lookup_problems": [] if checker is None else checker.problems[:5],
        }

    def _plan_file(
        self,
        path: Path,
        record_id: int,
        integrity: tuple[str | None, str | None],
        *,
        wrong: set[str],
        right: str,
        roots: Sequence[Any],
        settings: UserSettings,
        checker: SameNameActCheck | None = None,
        fill: SameNameActCheck | None = None,
    ) -> FileIdsPlan | dict[str, Any]:
        def refuse(reason: str, message: str) -> dict[str, Any]:
            return {"path": str(path), "reason": reason, "message": message}

        try:
            stat = path.stat()
        except OSError:
            return refuse("unavailable", "The file is not available.")
        identifiers = read_musicbrainz_identifiers(path)
        if identifiers is None:
            return refuse("unreadable", "The file's tags could not be read.")
        replaced = {
            field: ids
            for field in _FIELDS
            if (ids := _replaced(identifiers.value(field), wrong, right)) is not None
        }
        if not replaced and fill is not None:
            # 0.8.0: the split fills the empty fields that name the act.
            return self._fill_plan(
                path,
                record_id,
                integrity,
                stat=stat,
                identifiers=identifiers,
                wrong=wrong,
                right=right,
                roots=roots,
                settings=settings,
                checker=checker,
                names=fill,
            )
        if not replaced:
            return refuse(
                "not_carrying", "The file carries none of the MusicBrainz artist ids named."
            )
        if checker is not None:
            # 0.7.99: never rewrite another same-named act's own id.
            carried = [
                clean
                for field in _FIELDS
                for value in identifiers.value(field)
                if (clean := musicbrainz_id(value)) in wrong
            ]
            context = FileContext.read(path)
            judged = checker.check(
                context,
                own_ids=carried,
                target_id=right,
                artist_title=context.album_artist or context.artist,
            )
            if judged.verdict != "rewrite":
                return {
                    **refuse(judged.verdict, _SKIPS[judged.verdict]),
                    "identity": judged.document(),
                }
        return identifier_write_plan(
            path,
            record_id,
            integrity,
            stat=stat,
            identifiers=identifiers,
            replaced=replaced,
            roots=roots,
            settings=settings,
            session_factory=self._service.session_factory,
        )

    def _fill_plan(
        self,
        path: Path,
        record_id: int,
        integrity: tuple[str | None, str | None],
        *,
        stat: os.stat_result,
        identifiers: MusicBrainzIdentifiers,
        wrong: set[str],
        right: str,
        roots: Sequence[Any],
        settings: UserSettings,
        checker: SameNameActCheck | None,
        names: SameNameActCheck,
    ) -> FileIdsPlan | dict[str, Any]:
        """0.8.0: ``to`` written to the file's empty id fields that name its act
        (``fill_missing_ids``); ``checker`` None: a reviewer included the file."""

        def skip(reason: str, **extra: Any) -> dict[str, Any]:
            return {"path": str(path), "reason": reason, "message": _SKIPS[reason], **extra}

        context = FileContext.read(path)
        facts = names.facts(right)
        act = None if facts is None else facts.name
        album_name = context.album_artist or context.artist
        replaced: dict[str, tuple[str, ...]] = {}
        if (
            not identifiers.album_artist_ids
            and album_name
            and (act is None or same_act(album_name, act))
        ):
            replaced["album_artist_ids"] = (right,)
        if (
            not identifiers.artist_ids
            and context.artist
            and (
                same_act(context.artist, act)
                if act is not None
                else same_act(context.artist, album_name)
            )
        ):
            replaced["artist_ids"] = (right,)
        if not replaced:
            empty = not identifiers.album_artist_ids or not identifiers.artist_ids
            return skip("names_another_act" if empty and act is not None else "nothing_to_fill")
        if checker is not None:
            judged = checker.check(
                context, own_ids=sorted(wrong), target_id=right, artist_title=album_name
            )
            if judged.verdict != "rewrite":
                return skip(judged.verdict, identity=judged.document())
        return identifier_write_plan(
            path,
            record_id,
            integrity,
            stat=stat,
            identifiers=identifiers,
            replaced=replaced,
            roots=roots,
            settings=settings,
            session_factory=self._service.session_factory,
        )

    def preview(
        self,
        *,
        paths: Sequence[Path],
        from_ids: Sequence[str],
        to_id: str,
        include_paths: Sequence[Path] = (),
        fill_missing_ids: bool = False,
    ) -> dict[str, Any]:
        """``plex.artists.agent_mismatch.file_ids.preview`` (read-only)."""

        planned = self._plan(paths, from_ids, to_id, include_paths, fill_missing_ids)
        files = cast(list[FileIdsPlan], planned["files"])
        capacity = self._service._recovery_capacity(
            cast(Path, planned["backup_root"]),
            planned_file_count=len(files),
            planned_bytes=sum(plan.size_bytes for plan in files),
            reserve=False,
        )
        from beatneat.automation.serialization import jsonable

        return {
            "confirmation_id": planned["confirmation_id"],
            "preview_id": planned["confirmation_id"],
            "files": [plan.document() for plan in files],
            "file_count": len(files),
            "from_musicbrainz_ids": planned["from"],
            "to_musicbrainz_id": planned["to"],
            "refused": planned["refused"],
            "refused_count": len(planned["refused"]),
            # 0.8.x (unreleased; over_long_paths): files renamed to fit, files skipped.
            **fit_summary([plan.document() for plan in files], planned["refused"]),
            "skipped": planned["skipped"],
            "skipped_count": len(planned["skipped"]),
            # 0.7.99: the per-file same-name check.
            "identity_check": planned["identity_check"],
            **(
                {"musicbrainz_lookup_problems": planned["lookup_problems"]}
                if planned["lookup_problems"]
                else {}
            ),
            "distinct_act_count": sum(
                1 for item in planned["skipped"] if item["reason"] == "distinct_act_same_name"
            ),
            "identity_unknown_count": sum(
                1 for item in planned["skipped"] if item["reason"] == "identity_unknown"
            ),
            "include_paths": planned["included"],
            # 0.8.0: the same-name split's fill.
            "fill_missing_ids": planned["fill_missing_ids"],
            "filled_count": sum(
                1 for plan in files if any(not change["from"] for change in plan.changes)
            ),
            **({"split_note": SPLIT_OFFER_NOTE} if planned["fill_missing_ids"] else {}),
            "fields_written": ["musicbrainz"],
            "path_changes": [],
            "recovery_capacity": jsonable(capacity),
            "undo": {"available": True, "note": UNDO_NOTE},
            "media_changed": False,
        }

    def execute(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path],
        from_ids: Sequence[str],
        to_id: str,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        include_paths: Sequence[Path] = (),
        fill_missing_ids: bool = False,
    ) -> dict[str, Any]:
        """Re-plan, refuse on change, write the identifiers, isolating a failing file."""

        planned = self._plan(paths, from_ids, to_id, include_paths, fill_missing_ids)
        if planned["confirmation_id"] is None:
            raise ValueError("Nothing to rewrite; no file was written.")
        if confirmation_id != planned["confirmation_id"]:
            raise ValueError(
                "The files or their identifiers changed since the preview; nothing was written. "
                "Preview again."
            )
        files = cast(list[FileIdsPlan], planned["files"])
        settings = cast(UserSettings, planned["settings"])
        backup_root = cast(Path, planned["backup_root"])
        self._service._require_recovery_capacity(
            self._service._recovery_capacity(
                backup_root,
                planned_file_count=len(files),
                planned_bytes=sum(plan.size_bytes for plan in files),
            )
        )
        try:
            outcome = self._writer().write_isolating(
                files,
                backup_root,
                settings,
                progress,
                **chunked_write(self._service, "agent-file-ids", is_cancelled),
            )
        except (MetadataMutationError, BulkMetadataMutationError) as exc:
            outcome = WriteOutcome(stop=stop_document(exc, recovery_required=False))
        written = outcome.written
        unwritten = len(outcome.failed_files) + len(outcome.not_written)
        bulk_id = written.get("bulk_operation_id")
        file_ids = list(written["file_operation_ids"])
        undo_id = bulk_id if isinstance(bulk_id, str) and bulk_id else (file_ids or [None])[0]
        status = "failed" if not written["files"] else "partial" if unwritten else "completed"
        return {
            "operation_id": uuid4().hex,
            "status": status,
            "message": None if outcome.stop is None else outcome.stop.get("message"),
            "files": written["files"],
            "file_count": len(written["files"]),
            "file_operation_ids": file_ids,
            "bulk_operation_id": bulk_id,
            **chunk_fields(outcome),
            **outcome.failure_details(),
            "refused": planned["refused"],
            # 0.8.x (unreleased, migration 0086): Activity's row of the files left out.
            "activity_operation_id": record_left_out(
                self._service.session_factory,
                tool="Plex artist ID rewrite",
                items=[*planned["refused"], *outcome.failed_files],
            ),
            # 0.8.x (unreleased): Plex indexes the files renamed to fit.
            "plex_sync": sync_renamed(self._service, written),
            "skipped_count": len(planned["skipped"]),
            "from_musicbrainz_ids": planned["from"],
            "to_musicbrainz_id": planned["to"],
            "backup_retained": settings.backup_strategy == "full_file",
            "undo": {
                "available": bool(written["files"]) and settings.backup_strategy == "full_file",
                "operation": "plex.artists.agent_mismatch.file_ids.undo",
                "operation_id": undo_id,
                "kind": "bulk" if bulk_id else "single" if file_ids else None,
                "note": UNDO_NOTE,
            },
            "plex_note": (
                (
                    "Plex reads the changed files at its next scan; the next check for an "
                    "agent mismatch reads the corrected ids."
                )
                + (" " + SPLIT_OFFER_NOTE if planned["fill_missing_ids"] else "")
            ),
        }

    def _writer(self) -> IsolatedMetadataWriter:
        def record(
            session: Session, plan: FileIdsPlan, batch_id: str, decision_id: str, candidate_id: str
        ) -> None:
            record_release_ids_decision(
                session,
                path=plan.path,
                values=plan.values,
                batch_id=batch_id,
                decision_id=decision_id,
                candidate_id=candidate_id,
            )

        return IsolatedMetadataWriter(
            self._service,
            candidate_prefix=RELEASE_IDS_CANDIDATE_PREFIX,
            record_decision=record,
            move_scope=no_move_scope,
        )

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Undo a repair: every chunk of a chunked run, newest first (0.8.23: one
        action, one Undo), else the one write ``operation_id`` names."""

        run = undo_run(self._service, operation_id, self._undo_chunk)
        return run if run is not None else self._undo_chunk(operation_id)

    def _undo_chunk(self, operation_id: str) -> dict[str, Any]:
        """Restore one rewrite's files from their verified backups."""

        from beatneat.automation.release_id_operations import ReleaseIdOperations

        # Our run already walks the chunks. Restore just this receipt.
        document = ReleaseIdOperations(self._service)._undo_chunk(operation_id)
        return {**document, "operation": "plex.artists.agent_mismatch.file_ids.undo"}


def identifier_write_plan(
    path: Path,
    record_id: int,
    integrity: tuple[str | None, str | None],
    *,
    stat: os.stat_result,
    identifiers: MusicBrainzIdentifiers,
    replaced: Mapping[str, tuple[str, ...]],
    roots: Sequence[Any],
    settings: UserSettings,
    session_factory: SessionFactory,
) -> FileIdsPlan | dict[str, Any]:
    """One file's identifier write: the file's own values with ``replaced`` MusicBrainz id
    fields, refused when the file changed while it was read, cannot be written back exactly or
    sits outside a Library root (0.7.98 part B; shared since 0.7.99 with the joint-credit id
    rewrite, ``automation/joint_credit_ids``)."""

    def refuse(reason: str, message: str) -> dict[str, Any]:
        return {"path": str(path), "reason": reason, "message": message}

    inspection = inspect_media(path)
    if inspection.status == "error":
        return refuse("unreadable", inspection.error_message or "The tags could not be read.")
    try:
        now = path.stat()
    except OSError:
        return refuse("unavailable", "The file is not available.")
    if (
        now.st_mtime_ns != stat.st_mtime_ns
        or now.st_size != stat.st_size
        or read_musicbrainz_identifiers(path) != identifiers
    ):
        return refuse("changing", "The file changed while it was read; try again.")
    metadata = inspection.metadata
    artist = "; ".join(metadata.artists) or None
    if not metadata.title or not artist:
        return refuse(
            "missing_title_or_artist", "An identifier write needs the file's title and artist."
        )
    library_root = containing_mutation_root(path, roots, settings)
    if library_root is None:
        return refuse(
            "outside_library_root", "The file must belong to an available saved library root."
        )
    if metadata.date is not None and not 4 <= len(metadata.date) <= 10:
        return refuse("not_writable", "The file's date cannot be recorded exactly.")
    try:
        values = ManagedID3Values(
            title=metadata.title,
            keep_artist_list_version=keep_artist_list_version(path, settings),
            artist=artist,
            album_artist=metadata.album_artist,
            album=metadata.album,
            track_number=metadata.track_number,
            track_total=metadata.track_total,
            disc_number=metadata.disc_number,
            disc_total=metadata.disc_total,
            date=metadata.date,
            # 0.8.21, ruling (dm): never a junk genre.
            **genre_write_fields(
                GenrePolicy.from_settings(settings),
                metadata,
                several_format=settings.genre_multi_value_format,
            ),
            # Not managed (None): the composer, producer and publisher frames stay as they
            # are, byte for byte.
            composer=None,
            producer=None,
            publisher=None,
            musicbrainz=MusicBrainzTags(**replaced),
        )
    except (TypeError, ValueError) as exc:
        return refuse(
            "not_writable",
            f"A current value cannot be written back exactly ({exc}); fix it in Review.",
        )
    refusal = write_refusal(
        path,
        integrity_state=integrity[0],
        integrity_findings=integrity[1],
        values=values,
        rehearse=settings.rehearse_tag_writes,
    )
    if refusal is not None:
        return refusal.document(path)
    relative = with_visible_filename(PureWindowsPath(*path.relative_to(library_root).parts))
    if library_root.joinpath(*relative.parts) != path:
        return refuse(
            "hidden_name",
            "The file's name starts with '.'; rename it before rewriting its identifiers.",
        )
    # 0.8.x (unreleased): a path too long to keep is renamed to fit or skipped
    # (over_long_paths); an unsafe one is refused, this file only.
    try:
        relative = kept_write_target(
            path, library_root, values, settings, session_factory=session_factory
        ).relative
    except KeptPathRefused as kept_refusal:
        return kept_refusal.document(path)
    backup_root = settings_backup_root(settings)
    if backup_root is not None:
        path_refusal = planned_path_refusal(
            path,
            target=library_root.joinpath(*relative.parts),
            backup_root=backup_root,
            max_path=settings_max_path(settings),
        )
        if path_refusal is not None:
            return path_refusal.document(path)
    changes = tuple(
        {"field": field, "from": list(identifiers.value(field)), "to": list(values_)}
        for field, values_ in replaced.items()
    )
    return FileIdsPlan(
        record_id=record_id,
        path=path,
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        library_root=library_root,
        values=values,
        target_relative=relative,
        changes=changes,
    )


def identifiers_after(
    identifiers: MusicBrainzIdentifiers, wrong: set[str], right: str
) -> MusicBrainzIdentifiers:
    """What a file carries after the rewrite (for checks and tests)."""

    replaced = {
        field: ids
        for field in _FIELDS
        if (ids := _replaced(identifiers.value(field), wrong, right)) is not None
    }
    if not replaced:
        return identifiers
    return MusicBrainzTags(**replaced).applied_to(identifiers)


__all__ = [
    "MAX_FILES",
    "FileIdsPlan",
    "PlexAgentFileIdsOperations",
    "identifier_write_plan",
    "identifiers_after",
]
