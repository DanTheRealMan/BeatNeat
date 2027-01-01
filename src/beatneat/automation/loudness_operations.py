"""Read-only ReplayGain inspection and separately confirmed metadata writes."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from mutagen import MutagenError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from beatneat.application.batch_reads import ordered_reads
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_source_identity,
    checked_source_status,
)
from beatneat.application.mutation_plan import SourceIdentity, keep_artist_list_version
from beatneat.application.parallel_work import file_read_processes
from beatneat.application.path_readiness import settings_max_path
from beatneat.application.write_readiness import record_integrity, write_refusal
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values
from beatneat.audio.loudness import (
    LoudnessMeasurement,
    combine_loudness,
    measure_loudness,
    remember_loudness,
    reused_loudness,
)
from beatneat.audio.loudness_tags import read_loudness_tags, replaygain_write_format
from beatneat.audio.media import inspect_media, is_library_media_path
from beatneat.audio.quality_analysis import AnalysisCancelled, resolve_ffmpeg
from beatneat.automation.isolated_writes import (
    IsolatedMetadataWriter,
    RoundFailed,
    no_move_scope,
)
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.repositories import RootRecord, RootRepository, normalize_path
from beatneat.domain.duplicate_albums import AlbumTrack, album_unit_key, whole_album_units
from beatneat.domain.identification import LOUDNESS_TAGS_PROVIDER, transaction_label
from beatneat.domain.loudness import (
    ALBUM_GAIN,
    ALBUM_MEMBERSHIP,
    ALBUM_PEAK,
    ALBUM_TAGS,
    TRACK_TAGS,
    LoudnessTags,
    gain_text,
    valid_tag,
)
from beatneat.domain.placeholder_tags import album_folder
from beatneat.filesystem.discovery import scanned_entries
from beatneat.media_reads import read_slot

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_PATHS: Final = 256
DEFAULT_LIMIT: Final = 100
_CANDIDATE_PREFIX: Final = f"{LOUDNESS_TAGS_PROVIDER}:"
_UNAVAILABLE: Final = ("missing", "unavailable", "error")
_UNREADABLE: Final = (OSError, MetadataMutationError, MutagenError, ID3WriteError, ValueError)
type _GroupKey = tuple[str, tuple[str, str]]
type _Tags = dict[str, tuple[str, ...]]
type _Progress = Callable[[int, int, str], None]


@dataclass(slots=True)
class _AuditItem:
    record: InventoryRecordModel
    tags: _Tags = field(default_factory=dict)
    findings: list[str] = field(default_factory=list)
    readable: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "path": self.record.path,
            "tags": {name: list(values) for name, values in self.tags.items()},
            "findings": list(self.findings),
        }


@dataclass(frozen=True, slots=True)
class _Selection:
    records: tuple[InventoryRecordModel, ...]
    groups: dict[_GroupKey, list[InventoryRecordModel]]
    folder_paths: dict[str, frozenset[str]]
    roots: tuple[RootRecord, ...]
    next_offset: int | None


@dataclass(frozen=True, slots=True)
class _MeasuredFile:
    identity: SourceIdentity
    root: Path
    measurement: LoudnessMeasurement
    tags: _Tags


@dataclass(frozen=True, slots=True)
class _Write:
    record: InventoryRecordModel
    measured: _MeasuredFile
    before: _Tags
    values: ManagedID3Values
    album_directory: frozenset[str] | None = None

    @property
    def path(self) -> Path:
        return self.measured.identity.path

    @property
    def size_bytes(self) -> int:
        return self.measured.identity.size_bytes

    @property
    def modified_time_ns(self) -> int:
        return self.measured.identity.modified_time_ns

    @property
    def library_root(self) -> Path:
        return self.measured.root

    @property
    def target_relative(self) -> PureWindowsPath:
        return PureWindowsPath(*self.path.relative_to(self.library_root).parts)

    def document(self) -> dict[str, Any]:
        tags = self.values.loudness_tags
        if tags is None:
            raise ValueError("The confirmed file is missing its planned ReplayGain values.")
        return {
            "path": str(self.path),
            "before": {name: list(values) for name, values in self.before.items()},
            "after": tags.document(),
            "sha256": self.measured.identity.sha256_hex,
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
        }


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _album_directory(path: Path | str) -> Path:
    return Path(album_folder(path))


def _album_track(record: InventoryRecordModel) -> AlbumTrack:
    return AlbumTrack(
        record.path,
        record.album,
        record.album_artist,
        record.artist,
        record.track_number,
        record.track_total,
        record.disc_number,
        record.disc_total,
        folder=normalize_path(_album_directory(record.path)),
    )


def _group_key(record: InventoryRecordModel) -> _GroupKey | None:
    key = album_unit_key(_album_track(record))
    if key is None:
        return None
    return normalize_path(_album_directory(record.path)), key


def _membership(group: Sequence[InventoryRecordModel]) -> str:
    return _digest(sorted(row.normalized_path for row in group))


def _directory_files(folder: Path, *, hidden_folders: bool) -> dict[str, Path]:
    """The files of the album folder and its direct disc subfolders that a scan counts.

    What the scan leaves out (a linked file, a folder named like a song) can never get into the
    Library, so it must not hold an album. Writing a file still refuses a path through a link or
    a junction (``checked_source_status``)."""
    found: dict[str, Path] = {}
    discs: list[Path] = []

    def read(directory: Path, *, top: bool) -> None:
        for path, is_folder in scanned_entries(directory, include_hidden_folders=hidden_folders):
            if not is_folder:
                found[normalize_path(path)] = path
                if len(found) > MAX_PATHS:
                    raise ValueError(f"Album checks allow up to {MAX_PATHS} files.")
            elif top and _album_directory(path / "track") == folder:
                discs.append(path)

    read(folder, top=True)
    for disc in discs:
        read(disc, top=False)
    return found


def _directory_media(folder: Path, *, hidden_folders: bool) -> frozenset[str]:
    return frozenset(_directory_files(folder, hidden_folders=hidden_folders))


def _complete_album(group: Sequence[InventoryRecordModel]) -> bool:
    """Use the existing whole-album planner and require each declared disc to be present."""
    if any(
        number is not None and not 1 <= number <= MAX_PATHS
        for row in group
        for number in (row.track_number, row.track_total, row.disc_number, row.disc_total)
    ):
        return False
    units = whole_album_units((_album_track(row) for row in group), min_tracks=2)
    if len(units) != 1 or units[0].track_count != len(group):
        return False
    last_disc = max(max(row.disc_number or 1, row.disc_total or 1) for row in group)
    return len(units[0].discs) == last_disc


def _read_tags(row: InventoryRecordModel) -> _AuditItem:
    item = _AuditItem(row)
    path = Path(row.path)
    try:
        status = checked_source_status(path)
        if (status.st_size, status.st_mtime_ns) != (row.size_bytes, row.modified_time_ns):
            raise ValueError("Changed since the Library scan. Scan the folder again.")
        item.tags = read_loudness_tags(path)
        final = checked_source_status(path)
        if (status.st_size, status.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
            raise ValueError("Changed while reading tags. Scan the folder again.")
    except _UNREADABLE as exc:
        item.findings.append(f"Tags could not be read safely. {str(exc)[:180]}")
        return item
    item.readable = True
    if any(name not in item.tags for name in TRACK_TAGS):
        item.findings.append("Missing track gain or peak")
    if any(
        len(values) != 1 or not valid_tag(name, values[0]) for name, values in item.tags.items()
    ):
        item.findings.append("ReplayGain has duplicate or invalid tag values")
    return item


def _album_audit(group: Sequence[InventoryRecordModel], items: dict[str, _AuditItem]) -> None:
    peers = [items[row.normalized_path] for row in group if row.normalized_path in items]
    signatures = {
        tuple(item.tags.get(name) for name in (ALBUM_GAIN, ALBUM_PEAK))
        for item in peers
        if item.readable
    }
    inconsistent = len(signatures) > 1
    membership = (_membership(group),)
    for item in peers:
        if not item.readable:
            continue
        if any(name not in item.tags for name in (ALBUM_GAIN, ALBUM_PEAK)):
            item.findings.append("Missing album gain or peak")
        if inconsistent:
            item.findings.append("Album gain or peak differs among its tracks")
        previous = item.tags.get(ALBUM_MEMBERSHIP)
        if previous is not None and previous != membership:
            item.findings.append("Album membership has changed")


def _decision(
    session: Session, plan: _Write, batch_id: str, decision_id: str, candidate_id: str
) -> None:
    record = session.get(InventoryRecordModel, plan.record.id)
    if (
        record is None
        or record.path != str(plan.path)
        or record.status in _UNAVAILABLE
        or record.inspected_at != plan.record.inspected_at
        or record.size_bytes != plan.size_bytes
        or record.modified_time_ns != plan.modified_time_ns
    ):
        raise ValueError("The Library track changed since the loudness preview.")
    if plan.values.title is None or plan.values.artist is None or plan.values.loudness_tags is None:
        raise ValueError("The loudness write needs track identity and exact ReplayGain values.")
    session.add(
        ReviewDecisionModel(
            id=decision_id,
            batch_id=batch_id,
            inventory_record_id=record.id,
            candidate_id=candidate_id,
            path=record.path,
            decision="approved",
            provider=LOUDNESS_TAGS_PROVIDER,
            proposed_title=plan.values.title,
            proposed_artist=plan.values.artist,
            keep_current_filename=True,
            confidence_score=1.0,
            decided_at=datetime.now(UTC),
            origin="manual",
        )
    )
    session.flush()


class LoudnessOperations:
    """Use exact source identities, the existing metadata journal and the existing Undo service."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _selection(
        self, paths: Sequence[Path] | None, limit: int = DEFAULT_LIMIT, offset: int = 0
    ) -> _Selection:
        if not 1 <= limit <= MAX_PATHS or offset < 0:
            raise ValueError(f"A loudness audit page holds 1-{MAX_PATHS} files.")
        if paths is not None and not 1 <= len(paths) <= MAX_PATHS:
            raise ValueError(f"Choose 1-{MAX_PATHS} Library files.")
        model = InventoryRecordModel
        current = select(model).where(model.status.not_in(_UNAVAILABLE))
        current = current.order_by(model.normalized_path)
        keys = sorted({normalize_path(path.expanduser().absolute()) for path in paths or ()})
        groups: dict[_GroupKey, list[InventoryRecordModel]] = {}
        folder_paths: dict[str, frozenset[str]] = {}
        with self._service.session_factory() as session:
            if paths is None:
                # 0.9.10: your library (``db/inventory_scope``).
                library = current.where(*library_files(session))
                rows = list(session.scalars(library.offset(offset).limit(limit + 1)))
                next_offset = offset + limit if len(rows) > limit else None
                rows = rows[:limit]
            else:
                rows = list(session.scalars(current.where(model.normalized_path.in_(keys))))
                next_offset = None
                if len(rows) != len(keys):
                    raise ValueError(
                        "Choose current files from the Library and scan missing files."
                    )
            rows = [row for row in rows if is_library_media_path(Path(row.path))]
            chosen = {key for row in rows if (key := _group_key(row)) is not None}
            for folder in sorted({key[0] for key in chosen}):
                prefix = folder.rstrip("\\/") + os.sep
                upper = prefix[:-1] + chr(ord(prefix[-1]) + 1)
                relative = func.substr(model.normalized_path, len(prefix) + 1)
                first_separator = func.instr(relative, os.sep)
                query = current.where(
                    model.normalized_path >= prefix,
                    model.normalized_path < upper,
                    func.instr(func.substr(relative, first_separator + 1), os.sep) == 0,
                ).execution_options(yield_per=MAX_PATHS + 1)
                members: list[InventoryRecordModel] = []
                with session.scalars(query) as found:
                    for member in found:
                        if (
                            is_library_media_path(Path(member.path))
                            and normalize_path(_album_directory(member.path)) == folder
                        ):
                            members.append(member)
                            if len(members) > MAX_PATHS:
                                break
                if len(members) > MAX_PATHS:
                    continue
                folder_paths[folder] = frozenset(member.normalized_path for member in members)
                for member in members:
                    match = _group_key(member)
                    if match is not None and match in chosen:
                        groups.setdefault(match, []).append(member)
            roots = tuple(RootRepository(session).list_roots())
        return _Selection(tuple(rows), groups, folder_paths, roots, next_offset)

    @staticmethod
    def _audit_items(
        selection: _Selection,
        *,
        is_cancelled: Callable[[], bool] | None,
        workers: int,
        progress: _Progress | None = None,
    ) -> dict[str, _AuditItem]:
        scope = {record.normalized_path: record for record in selection.records}
        for group in selection.groups.values():
            scope.update((record.normalized_path, record) for record in group)
        items: dict[str, _AuditItem] = {}
        ordered = [scope[key] for key in sorted(scope)]
        with closing(ordered_reads(_read_tags, ordered, workers=workers)) as reader:
            for index, item in enumerate(reader, 1):
                if is_cancelled is not None and is_cancelled():
                    break
                key = _group_key(item.record)
                if key is not None and key[0] not in selection.folder_paths:
                    item.findings.append("Too many files in this folder to check album membership")
                items[item.record.normalized_path] = item
                if progress is not None:
                    progress(index, len(scope), item.record.path)
        for group in selection.groups.values():
            _album_audit(group, items)
        return items

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        is_cancelled: Callable[[], bool] | None = None,
        progress: _Progress | None = None,
    ) -> dict[str, Any]:
        selection = self._selection(paths, limit, offset)
        items = self._audit_items(
            selection,
            is_cancelled=is_cancelled,
            workers=file_read_processes(self._service._settings()),
            progress=progress,
        )
        return {
            "items": [
                items[row.normalized_path].document()
                for row in selection.records
                if row.normalized_path in items
            ],
            "next_offset": selection.next_offset,
            "media_changed": False,
        }

    @read_slot()
    def _measure(
        self,
        record: InventoryRecordModel,
        settings: UserSettings,
        roots: Sequence[RootRecord],
        backup: Path,
        ffmpeg: str,
        is_cancelled: Callable[[], bool] | None,
    ) -> _MeasuredFile:
        path = Path(record.path)
        if replaygain_write_format(path) is None:
            raise ValueError("The file format does not support ReplayGain tag writes.")
        library_root = containing_mutation_root(path, roots, settings)
        if library_root is None:
            raise ValueError("The track must be inside an available saved Library folder.")
        # 0.8.63: an outdated saved verdict is judged again in memory (record_integrity).
        integrity_state, integrity_findings = record_integrity(record)
        refusal = write_refusal(
            path,
            integrity_state=integrity_state,
            integrity_findings=integrity_findings,
            target=path,
            backup_root=backup,
            max_path=settings_max_path(settings),
            content_mismatch_files=settings.content_mismatch_files,
        )
        if refusal is not None:
            raise ValueError(refusal.message)
        identity = capture_source_identity(path)
        if (identity.size_bytes, identity.modified_time_ns) != (
            record.size_bytes,
            record.modified_time_ns,
        ):
            raise ValueError("Changed since the Library scan. Scan the folder again.")
        inspection = inspect_media(path)
        metadata = inspection.to_record()
        if inspection.status == "error" or any(
            metadata[name] != getattr(record, name)
            for name in (
                "title",
                "artist",
                "album",
                "album_artist",
                "track_number",
                "track_total",
                "disc_number",
                "disc_total",
            )
        ):
            raise ValueError(
                "The file's track or album tags changed since scanning. Scan it again."
            )
        tags = read_loudness_tags(path)
        true_peak = settings.loudness_tags_true_peak
        measurement = reused_loudness(identity.sha256_hex, ffmpeg, true_peak)
        if measurement is None:
            measurement = measure_loudness(
                path, ffmpeg=ffmpeg, true_peak=true_peak, is_cancelled=is_cancelled
            )
        if capture_source_identity(path) != identity:
            raise ValueError("Changed while measuring loudness. Scan the folder again.")
        remember_loudness(identity.sha256_hex, ffmpeg, true_peak, measurement)
        return _MeasuredFile(identity, library_root, measurement, tags)

    @staticmethod
    def _album_candidates(
        selection: _Selection,
        audited: dict[str, _AuditItem],
        settings: UserSettings,
    ) -> tuple[dict[_GroupKey, frozenset[str]], list[dict[str, Any]]]:
        wanted = {row.normalized_path for row in selection.records}
        albums: dict[_GroupKey, frozenset[str]] = {}
        held: list[dict[str, Any]] = []
        for key, group in selection.groups.items():
            if {row.normalized_path for row in group} - wanted:
                reason = "Select every track in the album to write its album gain."
            elif not _complete_album(group):
                reason = "Album gain requires a complete set of distinct track positions."
            elif any(not audited[row.normalized_path].readable for row in group):
                reason = "Every album track must be readable and writable."
            elif settings.loudness_tags_write_mode == "missing" and any(
                name in audited[row.normalized_path].tags for row in group for name in ALBUM_TAGS
            ):
                reason = (
                    "Existing album tags are kept. Recompute replaces them for the whole album."
                )
            else:
                try:
                    live = _directory_media(
                        _album_directory(group[0].path),
                        hidden_folders=settings.scan_hidden_folders,
                    )
                except (OSError, ValueError):
                    reason = "The album folder could not be checked."
                else:
                    if live == selection.folder_paths[key[0]]:
                        albums[key] = live
                        continue
                    reason = "The album folder changed since scanning. Scan it again."
            held.append({"paths": [row.path for row in group], "reason": reason})
        return albums, held

    def _plan(
        self,
        paths: Sequence[Path],
        settings: UserSettings,
        is_cancelled: Callable[[], bool] | None,
        progress: _Progress | None,
    ) -> tuple[dict[str, Any], list[list[_Write]], Path | None]:
        selection = self._selection(paths)
        workers = file_read_processes(settings)
        audited = self._audit_items(selection, is_cancelled=is_cancelled, workers=workers)
        before = {
            "audit": [
                audited[row.normalized_path].document()
                for row in selection.records
                if row.normalized_path in audited
            ],
            "confirmation_id": None,
            "executable": False,
            "items": [],
            "media_changed": False,
        }
        if is_cancelled is not None and is_cancelled():
            return before, [], None
        if not settings.loudness_tags_enabled:
            return (
                {**before, "message": "Enable loudness tag writes in Settings to preview changes."},
                [],
                None,
            )
        ffmpeg = resolve_ffmpeg(settings.ffmpeg_executable)
        if ffmpeg is None:
            return (
                {**before, "message": "Configure FFmpeg in Settings before measuring loudness."},
                [],
                None,
            )
        backup = self._service._backup_root()
        album_candidates, held = (
            self._album_candidates(selection, audited, settings)
            if settings.loudness_tags_album
            else ({}, [])
        )
        recalculate = settings.loudness_tags_write_mode == "recompute"

        def measure(record: InventoryRecordModel) -> _MeasuredFile | str | None:
            item = audited[record.normalized_path]
            if not item.readable:
                return item.findings[0]
            if (
                not recalculate
                and _group_key(record) not in album_candidates
                and all(name in item.tags for name in TRACK_TAGS)
            ):
                return None
            if is_cancelled is not None and is_cancelled():
                return None
            try:
                result = self._measure(
                    record, settings, selection.roots, backup, ffmpeg, is_cancelled
                )
            except AnalysisCancelled:
                return None
            except _UNREADABLE as exc:
                return str(exc)[:250]
            if result.tags != item.tags:
                return "ReplayGain tags changed while planning. Preview the album again."
            return result

        measured: dict[str, _MeasuredFile] = {}
        skipped: list[dict[str, str]] = []
        with closing(ordered_reads(measure, selection.records, workers=workers)) as reader:
            for index, (record, outcome) in enumerate(
                zip(selection.records, reader, strict=True), 1
            ):
                if is_cancelled is not None and is_cancelled():
                    return before, [], None
                if isinstance(outcome, str):
                    skipped.append({"path": record.path, "reason": outcome})
                elif outcome is not None:
                    measured[record.normalized_path] = outcome
                if progress is not None:
                    progress(index, len(selection.records), record.path)

        target = settings.loudness_tags_reference_lufs
        albums: dict[_GroupKey, dict[str, str]] = {}
        for album_key in album_candidates:
            group = selection.groups[album_key]
            files = [measured.get(row.normalized_path) for row in group]
            measurements = [file.measurement for file in files if file is not None]
            combined = combine_loudness(measurements)
            if len(measurements) == len(group) and combined.blocks:
                albums[album_key] = {
                    ALBUM_GAIN: gain_text(target, combined.integrated_lufs),
                    ALBUM_PEAK: f"{combined.peak:.6f}",
                    ALBUM_MEMBERSHIP: _membership(group),
                }
            else:
                held.append(
                    {
                        "paths": [row.path for row in group],
                        "reason": "Every album track must be measurable and writable.",
                    }
                )
        units: dict[str | _GroupKey, list[_Write]] = {}
        for record in selection.records:
            key = record.normalized_path
            file = measured.get(key)
            if file is None:
                continue
            group_key = _group_key(record)
            album = albums.get(group_key) if group_key is not None else None
            changes: dict[str, str] = {}
            current = file.tags
            if file.measurement.blocks:
                track = LoudnessTags.measured(
                    file.measurement.integrated_lufs, file.measurement.peak, reference_lufs=target
                )
                changes.update(
                    (name, value)
                    for name, value in track.items
                    if (recalculate and current.get(name) != (value,)) or name not in current
                )
            else:
                skipped.append(
                    {"path": record.path, "reason": "No track loudness above the EBU R128 gate."}
                )
            if group_key is not None and album is not None:
                changes.update(album)
            if not changes:
                continue
            values = ManagedID3Values(
                title=transaction_label(record.title, file.identity.path.name),
                artist=transaction_label(record.artist, "Uncredited"),
                album_artist=None,
                album=None,
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                date=None,
                genre=None,
                loudness_tags=LoudnessTags.from_document(changes),
                keep_artist_list_version=keep_artist_list_version(file.identity.path, settings),
            )
            units.setdefault(
                group_key if group_key is not None and album is not None else key, []
            ).append(
                _Write(
                    record,
                    file,
                    current,
                    values,
                    album_candidates.get(group_key)
                    if album is not None and group_key is not None
                    else None,
                )
            )
        planned = [
            unit
            for unit in units.values()
            if any(
                any(
                    plan.before.get(name) != (value,)
                    for name, value in plan.document()["after"].items()
                )
                for plan in unit
            )
        ]
        confirmation = (
            _digest(
                {
                    "version": 1,
                    "paths": [row.normalized_path for row in selection.records],
                    "units": [[plan.document() for plan in unit] for unit in planned],
                    "roots": [[str(plan.library_root) for plan in unit] for unit in planned],
                    "inventory": [
                        [(plan.record.id, str(plan.record.inspected_at)) for plan in unit]
                        for unit in planned
                    ],
                    "album_directories": [
                        sorted(unit[0].album_directory or ()) for unit in planned
                    ],
                    "backup": str(backup),
                    "backup_strategy": settings.backup_strategy,
                    "reference_lufs": settings.loudness_tags_reference_lufs,
                    "album": settings.loudness_tags_album,
                    "true_peak": settings.loudness_tags_true_peak,
                    "write_mode": settings.loudness_tags_write_mode,
                    **(
                        {"keep_artist_list_version": True}
                        if any(
                            plan.values.keep_artist_list_version
                            for unit in planned
                            for plan in unit
                        )
                        else {}
                    ),
                    "ffmpeg": ffmpeg,
                }
            )
            if planned
            else None
        )
        return (
            {
                **before,
                "items": [plan.document() for unit in planned for plan in unit],
                "skipped": skipped,
                "album_holds": held,
                "backup_bytes": sum(plan.size_bytes for unit in planned for plan in unit),
                "confirmation_id": confirmation,
                "executable": confirmation is not None,
            },
            planned,
            backup,
        )

    def preview(
        self,
        paths: Sequence[Path],
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: _Progress | None = None,
    ) -> dict[str, Any]:
        document, _units, _backup = self._plan(
            paths, self._service._settings(), is_cancelled, progress
        )
        return document

    def execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: _Progress | None = None,
    ) -> dict[str, Any]:
        settings = self._service._settings()
        if not settings.loudness_tags_enabled:
            raise ValueError("Loudness tag writes are disabled in Settings.")
        document, units, backup = self._plan(paths, settings, is_cancelled, None)
        if is_cancelled is not None and is_cancelled():
            return {"items": [], "units": [], "written_files": 0, "media_changed": False}
        if backup is None or not units or document["confirmation_id"] != confirmation_id:
            raise ValueError("The confirmation does not match the current loudness preview.")
        total = sum(len(unit) for unit in units)
        self._service._require_recovery_capacity(
            self._service._recovery_capacity(
                backup, planned_file_count=total, planned_bytes=document["backup_bytes"]
            )
        )
        writer = IsolatedMetadataWriter(
            self._service,
            candidate_prefix=_CANDIDATE_PREFIX,
            record_decision=_decision,
            move_scope=no_move_scope,
        )
        receipts: list[dict[str, Any]] = []
        planned = {str(file.path) for unit in units for file in unit}
        items: list[dict[str, Any]] = [
            {"path": row["path"], "status": "unchanged"}
            for row in document["audit"]
            if row["path"] not in planned
        ]
        done = 0
        for unit in units:
            if is_cancelled is not None and is_cancelled():
                break
            identities = {normalize_path(plan.path): plan.measured.identity for plan in unit}
            try:
                expected = unit[0].album_directory
                if (
                    expected is not None
                    and _directory_media(
                        _album_directory(unit[0].path),
                        hidden_folders=settings.scan_hidden_folders,
                    )
                    != expected
                ):
                    raise ValueError("The album folder changed after confirmation.")
                result = writer.write(
                    unit,
                    backup,
                    settings,
                    None,
                    baseline=identities,
                    require_complete=True,
                )
            except RoundFailed as error:
                if error.recovery_required:
                    raise
                items.extend(
                    {"path": str(plan.path), "status": "failed", "message": str(error)[:250]}
                    for plan in unit
                )
            except (OSError, ValueError) as error:
                items.extend(
                    {"path": str(plan.path), "status": "failed", "message": str(error)[:250]}
                    for plan in unit
                )
            else:
                receipts.append(result)
                items.extend({**entry, "status": "written"} for entry in result["files"])
            done += len(unit)
            if progress is not None:
                progress(done, total, str(unit[-1].path))

        written_files = sum(len(result["files"]) for result in receipts)
        return {
            "items": items,
            "units": receipts,
            "written_files": written_files,
            "backup_retained": bool(written_files) and settings.backup_strategy == "full_file",
            "media_changed": bool(written_files),
        }
