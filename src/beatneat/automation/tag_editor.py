"""Exact tag-edit previews and atomic actions shared by the editor and CSV import."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application import move_warnings
from beatneat.application.backup_policy import tag_backup_note
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationExecutor,
    BulkMutationAuthorization,
    BulkMutationMember,
    BulkMutationPlan,
)
from beatneat.application.failure_detail import detail_of
from beatneat.application.field_policies import junk_check, policies_of, refusal_message
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.filesystem_safety import wait_for_tag_access
from beatneat.application.letter_repair import NO_REPAIR, LetterRepair, plan_letter_repair
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.local_lyrics import LyricComparison, plan_lyric_import
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    capture_source_identity,
    checked_source_status,
    song_access_issue,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    bind_wav_riff_info,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    keep_artist_list_version,
    serialize_mutation_manifest,
)
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.recovery_limit import format_bytes, recovery_volume_label
from beatneat.application.review_tag_history import finish_tag_writes
from beatneat.application.write_readiness import (
    apply_write_refusal,
    manifest_path_refusal,
)
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values
from beatneat.audio.loudness_tags import read_loudness_tags
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.audio.tag_editor import read_custom_tags, read_editable_tags, validate_tag_patch
from beatneat.audio.tag_preservation import id3v1_trailer
from beatneat.audio.user_frames import read_user_frames
from beatneat.automation.move_after_tags import unread_move_preview
from beatneat.config import UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import (
    InventoryRecord,
    InventoryRepository,
    ProviderCacheRepository,
    RootRecord,
    RootRepository,
)
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.field_policies import Evidence, decide
from beatneat.domain.garbled_letters import LetterBatchRequest
from beatneat.domain.identification import TAG_EDITOR_WRITE_PROVIDER
from beatneat.domain.tag_editor import (
    MAX_ACTIONS,
    SetTag,
    TagAction,
    TagChange,
    TagField,
    TagPatch,
    TagValue,
    custom_tag_name,
    plan_tag_changes,
)
from beatneat.domain.tag_names import (
    DEFAULT_FILE_PATTERN,
    MAX_NAME_PATTERN,
    NameMatch,
    TagNameNoMatch,
    TagNamePattern,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

TAG_INSPECT: Final = "library.tags.inspect"
TAG_PREVIEW: Final = "library.tags.preview"
TAG_NAMES_PREVIEW: Final = "library.tags.names.preview"
TAG_APPLY: Final = "library.tags.apply"
MAX_TAG_BATCH: Final = 256
_PREVIEWS: Final = "tag-editor-previews"
_EXPIRES: Final = timedelta(minutes=20)
_STALE: Final = "Open a new tag preview before applying changes."
_EMPTY_VALUES = ManagedID3Values(None, None, None, None, None, None, None, None, None, None)

type PreviewSource = Literal[
    "editor", "import", "names", "letters", "local_lyrics", "track_list", "album_details"
]
# 0.9.8: a pasted track list and Copy album details are hand edits too: one refused song refuses
# the whole preview, as in the tag editor (never a partly written album).
_WHOLE_SELECTION: Final[frozenset[str]] = frozenset({"editor", "track_list", "album_details"})


class TagEditRefusal(ValueError):
    """A track's edit is refused; ``fields`` names the tags the reason is about (when known)."""

    def __init__(self, message: str, *, fields: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.fields = tuple(fields)


def refusal_row(row: dict[str, object], error: BaseException) -> dict[str, object]:
    """A refused track's row: its reason and, when the reason is about tags, their names."""

    fields = getattr(error, "fields", ())
    return {**row, "reason": str(error), **({"fields": list(fields)} if fields else {})}


class TagTrackReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    inventory_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    path: str = Field(min_length=1, max_length=32767, strict=True)


class TagInspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tracks: tuple[TagTrackReference, ...] = Field(min_length=1, max_length=MAX_TAG_BATCH)


class TagEditTrack(TagTrackReference):
    actions: tuple[TagAction, ...] = Field(min_length=1, max_length=MAX_ACTIONS)


class TagBatchRequest(BaseModel):
    navidrome_write_now: bool = Field(default=False, strict=True)
    model_config = ConfigDict(extra="forbid", frozen=True)

    tracks: tuple[TagEditTrack, ...] = Field(min_length=1, max_length=MAX_TAG_BATCH)


class TagNamePatterns(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    file_pattern: str = Field(
        default=DEFAULT_FILE_PATTERN, min_length=1, max_length=MAX_NAME_PATTERN
    )
    folder_pattern: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_PATTERN)

    def compile(self) -> TagNamePattern:
        return TagNamePattern.compile(self.file_pattern, self.folder_pattern)


class TagNamesPreviewRequest(TagNamePatterns):
    navidrome_write_now: bool = Field(default=False, strict=True)
    tracks: tuple[TagTrackReference, ...] = Field(min_length=1, max_length=MAX_TAG_BATCH)
    match_only: bool = Field(default=False, strict=True)


class TagApplyRequest(BaseModel):
    navidrome_write_now: bool = Field(default=False, strict=True)
    model_config = ConfigDict(extra="forbid", frozen=True)

    confirmation_id: str = Field(pattern=r"^[a-f0-9]{64}$")


class _SavedTrack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    inventory_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    manifest: str
    names_root: str | None = None


class _LyricFile(BaseModel):
    """Bind the exact selected sibling, including its file identity, to one preview."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str = Field(strict=True, min_length=1, max_length=32767)
    digest: str = Field(strict=True, pattern=r"^[a-f0-9]{64}$")

    @classmethod
    def reviewed(cls, comparison: LyricComparison) -> _LyricFile:
        if not comparison.ready or comparison.direction != "import" or comparison.existing is None:
            raise ValueError(_STALE)
        evidence = json.dumps(
            [comparison.owner.sha256_hex, comparison.existing.document()],
            sort_keys=True,
            separators=(",", ":"),
        )
        return cls(path=str(comparison.path), digest=hashlib.sha256(evidence.encode()).hexdigest())

    def require_current(self, manifest: MutationManifest) -> None:
        current = plan_lyric_import(manifest.source, Path(self.path))
        expected = TagPatch.from_mapping({"lyrics": (current.words.text,)})
        if self != self.reviewed(current) or manifest.managed_values.tag_patch != expected:
            raise ValueError("The song or selected lyrics file changed. " + _STALE)


class _SavedPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    origin: PreviewSource
    history: bool | None = None
    nonce: str = Field(pattern=r"^[a-f0-9]{32}$")
    selection_count: int = Field(strict=True, ge=1, le=MAX_TAG_BATCH)
    tracks: tuple[_SavedTrack, ...] = Field(min_length=1, max_length=MAX_TAG_BATCH)
    names_overwrite: bool | None = Field(default=None, strict=True)
    accepted_unread_moves: tuple[str, ...] | None = None
    letters: tuple[LetterRepair, ...] | None = None
    lyric_file: _LyricFile | None = None

    def confirmation_id(self) -> str:
        return hashlib.sha256(self.model_dump_json(exclude_none=True).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class _Write:
    inventory_id: int
    manifest: MutationManifest
    names_root: Path | None = None

    @property
    def authorization(self) -> MutationAuthorization:
        return MutationAuthorization(
            self.manifest.manifest_id,
            True,
            False,
            f"{TAG_EDITOR_WRITE_PROVIDER}:{self.manifest.decision_id}",
        )


class TagEditorOperations:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.sessions = service.session_factory

    def inspect_tracks(self, tracks: Sequence[TagTrackReference]) -> dict[str, Any]:
        """Read dedicated workflow tags for exact selected Library paths."""
        ids = [track.inventory_id for track in tracks]
        if not 1 <= len(ids) <= MAX_TAG_BATCH or len(ids) != len(set(ids)):
            raise ValueError("Choose between 1 and 256 distinct Library tracks.")
        with self.sessions() as session:
            records = InventoryRepository(session).get_by_ids(ids)
            roots = RootRepository(session).list_roots()
        settings = self.service._settings()
        items: list[dict[str, object]] = []
        refusals: list[dict[str, object]] = []
        for track in tracks:
            row = {"inventory_id": track.inventory_id, "path": track.path}
            try:
                record = _require_record(records.get(track.inventory_id), track.path)
                if containing_mutation_root(record.path, roots, settings) is None:
                    raise ValueError("The track is outside the available Library folders.")
                source = checked_source_status(record.path)
                if (source.st_size, source.st_mtime_ns) != (
                    record.size_bytes,
                    record.modified_time_ns,
                ):
                    raise ValueError("The track changed since scanning.")
                musicbrainz = read_musicbrainz_identifiers(record.path)
                loudness = read_loudness_tags(record.path, include_r128=True)
                user_data = read_user_frames(record.path)
                custom_fields = read_custom_tags(record.path)
                current = checked_source_status(record.path)
                if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) != (
                    source.st_dev,
                    source.st_ino,
                    source.st_size,
                    source.st_mtime_ns,
                ):
                    raise ValueError("The track changed while reading its tags.")
            except (OSError, ValueError, ID3WriteError, MetadataMutationError) as exc:
                refusals.append({**row, "reason": str(exc)})
                continue
            items.append(
                {
                    **row,
                    "musicbrainz": {} if musicbrainz is None else musicbrainz.document(),
                    "loudness": {name: list(values) for name, values in loudness.items()},
                    "artwork_count": record.artwork_count,
                    "custom_fields": {name: list(values) for name, values in custom_fields.items()},
                    "ratings_and_plays": []
                    if user_data is None
                    else [
                        {"rating": frame.rating, "play_count": frame.play_count}
                        for frame in user_data.frames
                    ],
                }
            )
        return {"items": items, "refusals": refusals}

    def preview_tracks(
        self,
        tracks: Sequence[TagEditTrack],
        *,
        source: PreviewSource,
        navidrome_write_now: bool = False,
    ) -> dict[str, Any]:
        return self._preview(tracks, source=source, navidrome_write_now=navidrome_write_now)

    def preview_lyric_import(
        self, track: TagTrackReference, selected: Path, *, navidrome_write_now: bool = False
    ) -> dict[str, Any]:
        """Only an explicitly chosen, empty-field import may use this confirmation."""
        settings = self._settings("local_lyrics", 1)
        with self.sessions() as session:
            records = InventoryRepository(session).get_by_ids([track.inventory_id])
            record = _require_record(records.get(track.inventory_id), track.path)
            _root(record, RootRepository(session).list_roots(), settings)
        checked_source_status(record.path)
        owner = capture_source_identity(record.path)
        if (owner.size_bytes, owner.modified_time_ns) != (
            record.size_bytes,
            record.modified_time_ns,
        ):
            raise ValueError("The track changed since scanning. Rescan it before editing tags.")
        comparison = plan_lyric_import(owner, selected)
        details = {
            "lyric_file": str(comparison.path),
            "lyrics": comparison.words.text,
            "existing_lyrics": [choice.words.text for choice in comparison.tags.choices],
        }
        if not comparison.ready:
            return {"status": "refused", "reason": comparison.reason, "write_count": 0, **details}
        edit = TagEditTrack(
            inventory_id=track.inventory_id,
            path=track.path,
            actions=(SetTag(field="lyrics", value=comparison.words.text),),
        )
        result = self._preview(
            [edit],
            source="local_lyrics",
            lyric_file=_LyricFile.reviewed(comparison),
            navidrome_write_now=navidrome_write_now,
        )
        return {
            **result,
            **details,
            "backup_bytes": owner.size_bytes if result["write_count"] else 0,
        }

    def preview_names(self, request: TagNamesPreviewRequest) -> dict[str, Any]:
        return self._preview(
            request.tracks,
            source="names",
            pattern=request.compile(),
            match_only=request.match_only,
            navidrome_write_now=request.navidrome_write_now,
        )

    def preview_letters(self, request: LetterBatchRequest) -> dict[str, Any]:
        """One transaction for the proven rows of the selected Review proposals."""
        songs = request.songs
        settings = self._settings("letters", len(songs))
        ids = [song.inventory_id for song in songs]
        if len(set(ids)) != len(ids):
            raise ValueError("Choose each song only once.")
        tracks: list[TagEditTrack] = []
        proofs: dict[int, LetterRepair] = {}
        refused: list[dict[str, object]] = []
        unchanged: list[dict[str, object]] = []
        with self.sessions() as session:
            records = InventoryRepository(session).get_by_ids(ids)
            for song in songs:
                try:
                    record = _require_record(records.get(song.inventory_id), song.path)
                    repair = plan_letter_repair(
                        session, record, song.candidate_id, settings, keep=song.keep
                    )
                except ValueError as exc:
                    rows = unchanged if str(exc) == NO_REPAIR else refused
                    rows.append(
                        {"inventory_id": song.inventory_id, "path": song.path, "reason": str(exc)}
                    )
                    continue
                proofs[record.id] = repair
                tracks.append(
                    TagEditTrack(
                        inventory_id=record.id,
                        path=song.path,
                        actions=tuple(
                            SetTag(field=c.field, value=c.after[0]) for c in repair.changes
                        ),
                    )
                )
        preview: dict[str, Any] = (
            self._preview(tracks, source="letters", letters=proofs)
            if tracks
            else {
                "status": "refused" if refused else "no_changes",
                "write_count": 0,
                "items": [],
                "refusals": [],
                "unchanged": [],
            }
        )
        preview["selection_count"] = len(songs)
        preview["refusals"].extend(refused)
        preview["unchanged"].extend(unchanged)
        return preview

    def _preview(
        self,
        tracks: Sequence[TagTrackReference],
        *,
        source: PreviewSource,
        pattern: TagNamePattern | None = None,
        letters: Mapping[int, LetterRepair] | None = None,
        navidrome_write_now: bool = False,
        match_only: bool = False,
        lyric_file: _LyricFile | None = None,
    ) -> dict[str, Any]:
        if (source == "letters") != (letters is not None):
            raise ValueError(_STALE)
        if (source == "local_lyrics") != (lyric_file is not None) or (
            lyric_file is not None and (len(tracks) != 1 or pattern is not None or match_only)
        ):
            raise ValueError(_STALE)
        settings = self._settings(source, len(tracks))
        ids = [track.inventory_id for track in tracks]
        if len(set(ids)) != len(ids):
            raise ValueError("Choose each track only once before previewing edits.")
        with self.sessions() as session:
            records = InventoryRepository(session).get_by_ids(ids)
            roots = RootRepository(session).list_roots()
        writes: list[_Write] = []
        items: list[dict[str, object]] = []
        refused: list[dict[str, object]] = []
        unchanged: list[dict[str, object]] = []
        unmatched: list[dict[str, object]] = []
        for track in tracks:
            row: dict[str, object] = {"inventory_id": track.inventory_id, "path": track.path}
            try:
                record = _require_record(records.get(track.inventory_id), track.path)
                if match_only and pattern is not None:
                    items.append(
                        {
                            **row,
                            **pattern.match(record.path, _name_root(record.path, roots)).document(),
                        }
                    )
                    continue
                actions = track.actions if isinstance(track, TagEditTrack) else ()
                write, changes, matched = self._prepare(
                    record,
                    pattern if pattern is not None else actions,
                    roots,
                    settings,
                    letter_run_id=letters[record.id].run_id if letters is not None else None,
                )
                if letters is not None:
                    expected = letters[record.id].changes
                    if len(changes) != len(expected) or any(
                        actual.field != wanted.field
                        or actual.after != wanted.after
                        or not _same_name(actual.before, wanted.before)
                        for actual, wanted in zip(changes, expected, strict=True)
                    ):
                        raise ValueError(
                            "The tag must contain just the one name the saved research can repair."
                        )
                    if record.path.suffix.casefold() in {".mp3", ".mp2"} and id3v1_trailer(
                        record.path, strict=True
                    ):
                        row["id3v1_unchanged"] = True
                if matched is not None:
                    row.update(matched.document())
            except TagNameNoMatch as exc:
                unmatched.append(refusal_row(row, exc))
                continue
            except (OSError, ValueError, ID3WriteError, MetadataMutationError) as exc:
                refusal = refusal_row(row, exc)
                if letters is not None and (issue := _letter_access_issue(Path(track.path), exc)):
                    refusal["reason"] = issue
                refused.append(refusal)
                continue
            if write is None:
                unchanged.append(row)
                continue
            if lyric_file is not None:
                lyric_file.require_current(write.manifest)
            writes.append(write)
            items.append(
                {
                    **row,
                    "backup_path": str(write.manifest.backup_path),
                    "changes": [change.document() for change in changes],
                }
            )

        preview = {
            "selection_count": len(tracks),
            "write_count": len(writes),
            "items": items,
            "refusals": refused,
            "unchanged": unchanged,
            **({"unmatched": unmatched} if pattern is not None else {}),
        }
        if match_only:
            return {"status": "matched", **preview}
        if refused and (source in _WHOLE_SELECTION or not writes):
            return {"status": "refused", **preview}
        if not writes:
            return {"status": "no_changes", **preview}
        capacity = self._capacity(writes, settings, reserve=False)  # 0.8.64: a preview
        paths = [write.manifest.source.path for write in writes]
        unread = self.service.unread_navidrome_tag_changes([w.manifest for w in writes])
        if not isinstance(navidrome_write_now, bool) or (navidrome_write_now and not unread):
            raise ValueError("Preview again without Write now.")
        preview.update(unread_move_preview(unread, len(paths), navidrome_write_now))
        preview.update(
            move_warnings.preview_tags(
                move_warnings.emby(settings), move_warnings.edited_songs(items)
            )
        )
        saved = _SavedPreview(
            history=settings.backup_strategy == "database_history",
            letters=tuple(letters[w.inventory_id] for w in writes) if letters is not None else None,
            lyric_file=lyric_file,
            accepted_unread_moves=tuple(sorted(map(str, unread))) if navidrome_write_now else None,
            origin=source,
            nonce=uuid4().hex,
            selection_count=len(tracks),
            tracks=tuple(
                _SavedTrack(
                    inventory_id=write.inventory_id,
                    manifest=serialize_mutation_manifest(write.manifest),
                    names_root=str(write.names_root) if write.names_root is not None else None,
                )
                for write in writes
            ),
            names_overwrite=settings.tag_names_allow_overwrite if pattern is not None else None,
        )
        now = datetime.now(UTC)
        expires = now + _EXPIRES
        token = saved.confirmation_id()
        if letters is not None:
            manifest = writes[0].manifest
            total = sum(w.manifest.source.size_bytes for w in writes)
            size = format_bytes(total)
            drive = recovery_volume_label(manifest.backup_path)
            for row, write in zip(items, writes, strict=True):
                repair = letters[write.inventory_id]
                facts = dict(
                    recording_id=repair.recording_id,
                    release_id=repair.release_id,
                    candidate_id=repair.candidate_id,
                )
                if len(writes) == 1:
                    preview.update(facts)
                row.update(facts)
                row["backup_bytes"] = write.manifest.source.size_bytes
            if any(row.get("id3v1_unchanged") for row in items):
                preview["id3v1_note"] = (
                    "Older ID3v1 tags stay as they are. Some players may still show "
                    "the garbled name."
                )
            preview.update(
                proof="The saved research for this song writes the name this way.",
                provider="MusicBrainz",
                backup_bytes=total,
                backup_drive=drive,
                backup_size=size,
                backup_note=tag_backup_note(
                    total, manifest.backup_path.parent.parent, retained=not saved.history
                ),
            )
        with self.sessions.begin() as session:
            ProviderCacheRepository(session).upsert(
                provider=_PREVIEWS,
                key=token,
                payload=saved.model_dump(mode="json", exclude_none=True),
                retrieved_at=now,
                expires_at=expires,
            )
        return {
            "status": "ready",
            **preview,
            "confirmation_id": token,
            "expires_at": expires.isoformat(),
            "recovery_capacity": capacity,
        }

    def execute(
        self,
        confirmation_id: str,
        *,
        source: PreviewSource | None = None,
        navidrome_write_now: bool = False,
        selected_rows: tuple[int, ...] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        if re.fullmatch(r"[a-f0-9]{64}", confirmation_id) is None:
            raise ValueError(_STALE)
        with self.sessions() as session:
            evidence = ProviderCacheRepository(session).get(provider=_PREVIEWS, key=confirmation_id)
            if evidence is None or evidence.expires_at is None:
                raise ValueError(_STALE)
            try:
                saved = _SavedPreview.model_validate(evidence.payload)
                if (
                    saved.confirmation_id() != confirmation_id
                    or (saved.accepted_unread_moves is not None) is not navidrome_write_now
                    or (source is not None and saved.origin != source)
                    or (saved.origin == "letters") != (source == "letters")
                    or (saved.origin == "letters") != (saved.letters is not None)
                    or (saved.letters is not None and len(saved.letters) != len(saved.tracks))
                    or (saved.letters is None and selected_rows is not None)
                    or (saved.origin == "local_lyrics") != (saved.lyric_file is not None)
                    or (
                        saved.lyric_file is not None
                        and (source != "local_lyrics" or saved.selection_count != 1)
                    )
                    or len(saved.tracks) > saved.selection_count
                    or (saved.origin == "names") != (saved.names_overwrite is not None)
                    or any(
                        (saved.origin == "names") != (track.names_root is not None)
                        for track in saved.tracks
                    )
                ):
                    raise ValueError(_STALE)
                writes = tuple(
                    _Write(
                        track.inventory_id,
                        deserialize_mutation_manifest(track.manifest),
                        Path(track.names_root) if track.names_root is not None else None,
                    )
                    for track in saved.tracks
                )
            except (ValidationError, ValueError) as exc:
                raise ValueError(_STALE) from exc
            if _already_confirmed(session, writes):
                raise ValueError("This preview was already confirmed. " + _STALE)
            records = InventoryRepository(session).get_by_ids(
                [write.inventory_id for write in writes]
            )
            roots = RootRepository(session).list_roots()
        if saved.origin != "import":
            return self._apply_saved(
                saved,
                writes,
                records,
                roots,
                evidence.expires_at,
                selected_rows=selected_rows,
                progress=progress,
            )
        # 0.8.58: a spreadsheet import ends here; its summary says what imported and what did
        # not, and Activity records it, whether the write finished or not.
        from beatneat.automation.tag_import import finish_import

        try:
            result = self._apply_saved(saved, writes, records, roots, evidence.expires_at)
        except Exception as exc:
            finish_import(self.sessions, confirmation_id, written=False, reason=str(exc))
            raise
        summary = finish_import(self.sessions, confirmation_id, written=True)
        if summary is not None:
            result["import_summary"] = summary
            result["activity_operation_id"] = summary.get("activity_operation_id")
        return result

    def _apply_saved(
        self,
        saved: _SavedPreview,
        writes: tuple[_Write, ...],
        records: Mapping[int, InventoryRecord],
        roots: Sequence[RootRecord],
        expires_at: datetime,
        *,
        selected_rows: tuple[int, ...] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        settings = self._settings(saved.origin, saved.selection_count)
        if saved.history is not None and saved.history != (
            settings.backup_strategy == "database_history"
        ):
            raise ValueError(_STALE)
        _require_name_overwrite(saved.names_overwrite, settings)
        proofs: tuple[tuple[_Write, LetterRepair], ...] = ()
        if saved.letters is not None:
            proofs = tuple(zip(writes, saved.letters, strict=True))
            writes = _selected_letters(proofs, selected_rows, records, roots, settings)
        elif any(w.manifest.managed_values.letter_run_id is not None for w in writes):
            raise ValueError(_STALE)
        for write in writes:
            manifest = write.manifest
            record = _require_record(records.get(write.inventory_id), str(manifest.source.path))
            _require_context(manifest, record, roots, settings, names_root=write.names_root)
            try:
                checked_source_status(record.path)
                patch = manifest.managed_values.tag_patch
                if patch is None:
                    raise ValueError(_STALE)
                current = _read_patch_tags(record.path, patch)
                _require_current_source(manifest, record)
            except (OSError, ID3WriteError, MetadataMutationError) as exc:
                if proofs and (issue := _letter_access_issue(record.path, exc)):
                    raise LetterRepairChanged(write.inventory_id, issue) from exc
                raise
            _require_write_ready(manifest, current, patch, settings)
        paths = self.service.unread_navidrome_tag_changes([w.manifest for w in writes])
        accepted = saved.accepted_unread_moves
        if accepted is not None and tuple(sorted(map(str, paths))) != accepted:
            raise ValueError(_STALE)
        self.service.require_moves_read_by_navidrome(paths, write_now=accepted is not None)
        self._capacity(writes, settings)
        if len(writes) == 1:
            write = writes[0]
            self._bind(writes, settings, expires_at, proofs=proofs, lyric_file=saved.lyric_file)
            if progress:
                progress(0, 1, "Repairing garbled letters")
            receipt = MetadataMutationExecutor(
                event_store=FileTransactionEventStore(self.sessions)
            ).apply(manifest=write.manifest, authorization=write.authorization)
            FileProjectionService(session_factory=self.sessions).project(receipt.operation_id)
            if progress:
                progress(1, 1, "Garbled letters repaired")
            finish_tag_writes(self.sessions, [receipt], history=bool(saved.history))
            return _result(receipt.operation_id, [receipt.backup_path], "review.undo")
        plan = BulkMutationPlan.build(
            [
                BulkMutationMember(write.manifest, write.authorization.review_candidate_id)
                for write in writes
            ]
        )
        self._bind(writes, settings, expires_at, proofs=proofs)
        if progress:
            progress(0, len(writes), "Repairing garbled letters")
        bulk_receipt = BulkMetadataMutationExecutor(
            event_store=BulkFileTransactionEventStore(self.sessions),
            file_event_store=FileTransactionEventStore(self.sessions),
            project=FileProjectionService(session_factory=self.sessions).project,
            progress=progress,
        ).apply(
            plan=plan,
            authorization=BulkMutationAuthorization(
                plan_id=plan.plan_id,
                apply_authorized=True,
                manifest_ids=tuple(write.manifest.manifest_id for write in writes),
                source_removal_manifest_ids=(),
            ),
        )
        finish_tag_writes(self.sessions, bulk_receipt.member_receipts, history=bool(saved.history))
        return _result(
            bulk_receipt.operation_id,
            [row.backup_path for row in bulk_receipt.member_receipts],
            "review.bulk_undo",
        )

    def _prepare(
        self,
        record: InventoryRecord,
        edit: Sequence[TagAction] | TagNamePattern,
        roots: Sequence[RootRecord],
        settings: UserSettings,
        *,
        letter_run_id: str | None = None,
    ) -> tuple[_Write | None, tuple[TagChange, ...], NameMatch | None]:
        root = _root(record, roots, settings)
        matched = (
            edit.match(record.path, _name_root(record.path, roots))
            if isinstance(edit, TagNamePattern)
            else None
        )
        backup = settings_backup_root(settings)
        if backup is None:
            raise ValueError("Choose a recovery folder in Settings before editing tags.")
        if letter_run_id is not None:
            checked_source_status(record.path)
            wait_for_tag_access(record.path, replacing=False)
        identity = capture_source_identity(record.path)
        if (identity.size_bytes, identity.modified_time_ns) != (
            record.size_bytes,
            record.modified_time_ns,
        ):
            raise ValueError("The track changed since scanning. Rescan it before editing tags.")
        actions: Sequence[TagAction]
        if matched is not None:
            # Names fill standard fields only (domain.tag_names), never a custom one.
            current = read_editable_tags(record.path)
            actions = matched.actions(current, overwrite=settings.tag_names_allow_overwrite)
            if not actions:
                return None, (), matched
        else:
            actions = cast(Sequence[TagAction], edit)
        custom = tuple(action.field for action in actions if custom_tag_name(action.field))
        _require_custom_allowed(settings, custom)
        if matched is None:
            current = read_editable_tags(record.path, custom_fields=custom)
        for action in actions:
            if custom_tag_name(action.field) is None and action.field not in current:
                name = action.field.replace("_", " ").capitalize()
                raise TagEditRefusal(
                    f"{name} is unavailable for this file format.", fields=(action.field,)
                )
        changes = plan_tag_changes(current, actions)
        if not changes:
            return None, (), matched
        patch = _patch_for_changes(changes, current)
        manifest = build_mutation_manifest(
            decision_id=str(uuid4()),
            source=identity,
            managed_values=bind_wav_riff_info(
                replace(
                    _EMPTY_VALUES,
                    title=_journal_label(record.title, "Untitled track"),
                    artist=_journal_label(record.artist, "Unknown artist"),
                    tag_patch=patch,
                    letter_run_id=letter_run_id,
                ),
                record.path,
                settings,
            ),
            library_root=root,
            target_relative_path=PureWindowsPath(*record.path.relative_to(root).parts),
            backup_root=backup,
        )
        _require_write_ready(manifest, current, patch, settings)
        _require_current_source(manifest, record)
        return (
            _Write(record.id, manifest, matched.root if matched is not None else None),
            changes,
            matched,
        )

    def _settings(self, source: PreviewSource, count: int) -> UserSettings:
        if not self.service.derived_writes_allowed():
            raise ValueError("Tag editing needs the Library writer to save its preview or apply.")
        settings = self.service._settings()
        if source == "letters":
            if not settings.review_garbled_letters:
                raise ValueError(
                    "Fix garbled letters is off. Turn it on in Settings > Tags and names."
                )
            if not 1 <= count <= MAX_TAG_BATCH:
                raise ValueError("Choose between 1 and 256 songs in Review.")
            return settings
        if source == "local_lyrics":
            if not settings.local_lyrics_enabled:
                raise ValueError("Enable local lyrics in Settings to copy lyrics.")
        elif source != "import" and not settings.tag_editor_enabled:
            raise ValueError("The tag editor is off. Enable Tag editor in Settings.")
        limit = settings.tag_editor_batch_size if source != "import" else MAX_TAG_BATCH
        if count < 1:
            raise ValueError("Choose at least one track to edit.")
        if limit is not None and count > limit:
            raise ValueError(f"Narrow the selection to between 1 and {limit:,} tracks.")
        return settings

    def _capacity(
        self, writes: Sequence[_Write], settings: UserSettings, *, reserve: bool = True
    ) -> dict[str, Any]:
        backup = settings_backup_root(settings)
        if backup is None:
            raise ValueError("Choose a recovery folder in Settings before editing tags.")
        capacity = self.service._recovery_capacity(
            backup,
            planned_file_count=len(writes),
            planned_bytes=sum(write.manifest.source.size_bytes for write in writes),
            reserve=reserve,
        )
        self.service._require_recovery_capacity(capacity)
        return asdict(capacity)

    def _bind(
        self,
        writes: Sequence[_Write],
        settings: UserSettings,
        expires_at: datetime,
        *,
        proofs: tuple[tuple[_Write, LetterRepair], ...] = (),
        release_approval: str | None = None,
        conductor_only_manual: bool = False,
        lyric_file: _LyricFile | None = None,
    ) -> None:
        if proofs and release_approval is not None:
            raise ValueError("A letter repair and a release fill need separate confirmations.")
        with self.sessions.begin() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            if expires_at.astimezone(UTC) <= datetime.now(UTC):
                raise ValueError(_STALE)
            if UserSettingsRepository(session).load() != settings:
                raise ValueError("Settings changed after the tag preview. " + _STALE)
            # Even two simultaneous confirmations of disjoint subsets spend one preview.
            original = tuple(write for write, _ in proofs) if proofs else writes
            if _already_confirmed(session, original):
                raise ValueError("This preview was already confirmed. " + _STALE)
            records = InventoryRepository(session).get_by_ids(
                [write.inventory_id for write in original]
            )
            roots = RootRepository(session).list_roots()
            for source, proof in proofs:
                path = source.manifest.source.path
                try:
                    record = _require_record(records.get(source.inventory_id), str(path))
                    _require_context(source.manifest, record, roots, settings)
                    if proof != plan_letter_repair(
                        session, record, proof.candidate_id, settings, keep=proof.keep
                    ):
                        raise ValueError("The saved research changed.")
                except ValueError as exc:
                    raise LetterRepairChanged(source.inventory_id, f"{path.name} — {exc}") from exc
            batch = str(uuid4()) if len(writes) > 1 else writes[0].manifest.decision_id
            for write in writes:
                manifest = write.manifest
                record = _require_record(records.get(write.inventory_id), str(manifest.source.path))
                _require_context(manifest, record, roots, settings, names_root=write.names_root)
                patch = manifest.managed_values.tag_patch
                if patch is not None and patch.release_fill:
                    from beatneat.application.release_fill import (
                        decisions,
                        require_no_pending_approval,
                    )

                    require_no_pending_approval(record)
                    current = decisions(session, records).get(write.inventory_id)
                    if len(writes) != 1 or not current or current.id != release_approval:
                        raise ValueError("The approved release changed. Preview again.")
                    additions = dict(patch.fields)
                    if {"song_artists", "conductor", "orchestra", "soloists"} & set(additions):
                        from beatneat.application.release_fill import plan as plan_fill

                        checked = plan_fill(
                            session, settings, record, current, only_manual=conductor_only_manual
                        )
                        if "song_artists" in additions and (
                            not settings.fill_missing_song_artists
                            or checked.patch != patch
                            or not checked.song_artists
                            or checked.song_artists != manifest.managed_values.song_artists
                        ):
                            raise ValueError("The approved artist credit changed. Preview again.")
                        if "conductor" in additions and (
                            not settings.fill_missing_conductor
                            or checked.patch != patch
                            or checked.conductor_write is None
                            or checked.conductor_write != manifest.managed_values.conductor
                        ):
                            raise ValueError("The conductor credit changed. Preview again.")
                        for role in ("orchestra", "soloists"):
                            if role in additions and (
                                not getattr(settings, f"fill_missing_{role}")
                                or checked.patch != patch
                                or getattr(checked, f"{role}_write") is None
                                or getattr(checked, f"{role}_write")
                                != getattr(manifest.managed_values, role)
                            ):
                                raise ValueError("The recording credits changed. Preview again.")
                elif release_approval is not None:
                    raise ValueError(_STALE)
                if lyric_file is not None:
                    lyric_file.require_current(manifest)
                session.add(
                    ReviewDecisionModel(
                        id=manifest.decision_id,
                        batch_id=batch,
                        inventory_record_id=record.id,
                        candidate_id=write.authorization.review_candidate_id,
                        path=str(manifest.source.path),
                        decision="approved",
                        provider=TAG_EDITOR_WRITE_PROVIDER,
                        provider_recording_id=manifest.manifest_id,
                        proposed_title=manifest.managed_values.title,
                        proposed_artist=manifest.managed_values.artist,
                        keep_current_filename=True,
                        confidence_score=1.0,
                        decided_at=datetime.now(UTC),
                        origin="manual",
                    )
                )
            session.flush()
            repository = ReviewExecutionSnapshotRepository(session)
            for write in writes:
                repository.bind(write.manifest, write.authorization)


class LetterRepairChanged(ValueError):
    """No write has started. Refresh the affected proposal and require confirmation again."""

    def __init__(self, inventory_id: int, reason: str) -> None:
        self.inventory_id = inventory_id
        super().__init__(f"{reason} Check the letters again.")

    def document(self) -> dict[str, object]:
        return {
            "error": "letter_repair_changed",
            "inventory_id": self.inventory_id,
            "message": str(self),
        }


def _same_name(actual: TagValue, expected: TagValue) -> bool:
    """Ignore padding and empty entries as the scan does. Never drop another name.

    The source identity still binds every byte. A scan that trimmed the last byte
    of a misread à needs that exact nonbreaking space in the file to prove it.
    """
    names = [value for value in actual if value.strip()]
    return (
        len(names) == 1
        and len(expected) == 1
        and names[0].strip() == expected[0].strip()
        and names[0].lstrip().startswith(expected[0])
    )


def _letter_access_issue(path: Path, error: Exception) -> str | None:
    issue = song_access_issue(path, detail_of(error) or {})
    return f"{path.name} {issue}." if issue else None


def _selected_letters(
    proofs: tuple[tuple[_Write, LetterRepair], ...],
    selected_rows: tuple[int, ...] | None,
    records: Mapping[int, InventoryRecord],
    roots: Sequence[RootRecord],
    settings: UserSettings,
) -> tuple[_Write, ...]:
    """Narrow a verified patch only by omission. Never accept new text or a different source."""
    count = sum(len(proof.changes) for _, proof in proofs)
    rows = selected_rows if selected_rows is not None else tuple(range(1, count + 1))
    chosen = set(rows)
    if (
        not chosen
        or len(chosen) != len(rows)
        or any(type(row) is not int or not 1 <= row <= count for row in rows)
    ):
        raise ValueError("Choose each change once from the preview.")
    result = []
    offset = 0
    for write, proof in proofs:
        manifest = write.manifest
        path = manifest.source.path
        patch = manifest.managed_values.tag_patch
        if manifest.managed_values.letter_run_id != proof.run_id or patch != TagPatch.from_mapping(
            {c.field: c.after for c in proof.changes}
        ):
            raise ValueError(_STALE)
        try:
            record = _require_record(records.get(write.inventory_id), str(path))
            _require_context(manifest, record, roots, settings)
            checked_source_status(path)
            wait_for_tag_access(path, replacing=True)
            _require_current_source(manifest, record)
            current = _read_patch_tags(path, patch)
            if any(not _same_name(current.get(c.field, ()), c.before) for c in proof.changes):
                raise ValueError("The tags changed.")
        except (OSError, ValueError, ID3WriteError, MetadataMutationError) as exc:
            reason = _letter_access_issue(path, exc) or f"{path.name} — {exc}"
            raise LetterRepairChanged(write.inventory_id, reason) from exc
        fields = {
            change.field: change.after
            for number, change in enumerate(proof.changes, start=offset + 1)
            if number in chosen
        }
        offset += len(proof.changes)
        if not fields:
            continue
        if (
            "album_artist" in fields
            and "album" not in fields
            and any(c.field == "album" for c in proof.changes)
        ):
            raise ValueError(f"{path.name} — Album artist needs the repaired album title.")
        if len(fields) != len(proof.changes):
            narrowed = build_mutation_manifest(
                decision_id=manifest.decision_id,
                source=manifest.source,
                managed_values=replace(
                    manifest.managed_values, tag_patch=TagPatch.from_mapping(fields)
                ),
                library_root=manifest.library_root,
                target_relative_path=manifest.target_relative_path,
                backup_root=manifest.backup_path.parent.parent,
            )
            write = replace(write, manifest=narrowed)
        result.append(write)
    return tuple(result)


def _already_confirmed(session: Session, writes: Sequence[_Write]) -> bool:
    return (
        session.scalar(
            select(ReviewDecisionModel.id)
            .where(ReviewDecisionModel.id.in_([write.manifest.decision_id for write in writes]))
            .limit(1)
        )
        is not None
    )


def _journal_label(label: str | None, fallback: str) -> str:
    return (label or "").strip()[:4096].strip() or fallback


def _result(operation_id: str, backups: Sequence[Path], undo_operation: str) -> dict[str, Any]:
    return {
        "status": "written",
        "written": len(backups),
        "operation_id": operation_id,
        "backup_paths": [str(path) for path in backups],
        "undo_operation": undo_operation,
    }


def _patch_for_changes(changes: Sequence[TagChange], current: dict[str, TagValue]) -> TagPatch:
    values = {change.field: change.after for change in changes}
    positions: tuple[tuple[TagField, TagField], ...] = (
        ("track_number", "track_total"),
        ("disc_number", "disc_total"),
    )
    for number, total in positions:
        if number in values or total in values:
            values.setdefault(number, current[number])
            values.setdefault(total, current[total])
    return TagPatch.from_mapping(values)


def _require_record(record: InventoryRecord | None, path: str) -> InventoryRecord:
    if record is None or record.status in {"unavailable", "error"} or str(record.path) != path:
        raise ValueError("Choose an available scanned track with its exact Library ID and path.")
    return record


def _root(record: InventoryRecord, roots: Sequence[RootRecord], settings: UserSettings) -> Path:
    root = containing_mutation_root(record.path, roots, settings)
    if root is None:
        raise ValueError("The track is outside the available Library folders.")
    return root


def _name_root(path: Path, roots: Sequence[RootRecord]) -> Path:
    """Folder patterns use the nearest saved Library scan root."""

    available = (root.path.absolute() for root in roots if root.available)
    containing = (root for root in available if path.is_relative_to(root))
    root = max(containing, key=lambda folder: len(folder.parts), default=None)
    if root is None:
        raise TagNameNoMatch("The track is outside the available Library folders.")
    return root


def _require_name_overwrite(expected: bool | None, settings: UserSettings) -> None:
    if expected is None:
        return
    if not settings.tag_editor_enabled:
        raise ValueError("The tag editor is off. Enable it and open a new tag preview.")
    if settings.tag_names_allow_overwrite != expected:
        raise ValueError("The overwrite setting changed after the tag preview. " + _STALE)


def _require_context(
    manifest: MutationManifest,
    record: InventoryRecord,
    roots: Sequence[RootRecord],
    settings: UserSettings,
    *,
    names_root: Path | None = None,
) -> None:
    if manifest.managed_values.keep_artist_list_version != keep_artist_list_version(
        record.path, settings
    ):
        raise ValueError("The separate artist setting changed. " + _STALE)
    if names_root is not None:
        try:
            current_names_root = _name_root(record.path, roots)
        except TagNameNoMatch:
            current_names_root = None
        if current_names_root != names_root:
            raise ValueError("The file's Library root changed. " + _STALE)
    if (
        containing_mutation_root(record.path, roots, settings) != manifest.library_root
        or settings_backup_root(settings) != manifest.backup_path.parent.parent
        or (record.size_bytes, record.modified_time_ns)
        != (
            manifest.source.size_bytes,
            manifest.source.modified_time_ns,
        )
    ):
        raise ValueError("The file or its Library or recovery location changed. " + _STALE)


def _require_current_source(manifest: MutationManifest, record: InventoryRecord) -> None:
    if capture_source_identity(record.path) != manifest.source:
        raise ValueError("The file changed while preparing or confirming its edit. " + _STALE)


def _read_patch_tags(path: Path, patch: TagPatch) -> dict[str, TagValue]:
    custom = tuple(field for field, _values in patch.fields if custom_tag_name(field))
    return read_editable_tags(path, custom_fields=custom)


def _require_custom_allowed(settings: UserSettings, fields: Sequence[str]) -> None:
    allowed = {name.casefold() for name in settings.tag_editor_custom_fields}
    for field in fields:
        name = custom_tag_name(field)
        if name is not None and name.casefold() not in allowed:
            raise TagEditRefusal(
                f"The custom field {name} is not listed in Custom fields BeatNeat can write.",
                fields=(field,),
            )


def _require_write_ready(
    manifest: MutationManifest,
    current: dict[str, TagValue],
    patch: TagPatch,
    settings: UserSettings,
) -> None:
    validate_tag_patch(patch)
    _require_custom_allowed(settings, tuple(field for field, _values in patch.fields))
    before = {
        field: "; ".join(values) or None
        for field, values in current.items()
        if custom_tag_name(field) is None
    }
    after: dict[str, str | None] = {
        field: _policy_text(current.get(field, ()), values)
        for field, values in patch.fields
        if custom_tag_name(field) is None
    }
    decision = decide(
        policies_of(settings),
        before,
        after,
        Evidence(recording_score=1.0, release_score=1.0),
        differs=lambda old, new: old != new,
        is_junk_genre=junk_check(settings),
        companions=False,
    )
    if decision.kept or decision.hold:
        raise TagEditRefusal(
            refusal_message(decision), fields=tuple(item.name for item in decision.kept)
        )
    special = {"bpm": settings.field_policy_bpm, "initial_key": settings.field_policy_initial_key}
    for field, values in patch.fields:
        if field in special and values != current.get(field, ()):
            policy = special[field]
            if policy == "never_change" or (
                policy == "fill_if_empty" and (before[field] or "").strip()
            ):
                raise TagEditRefusal(
                    f"{field.replace('_', ' ').capitalize()} is kept by your field policy.",
                    fields=(field,),
                )
    refusal = manifest_path_refusal(manifest, max_path=settings_max_path(settings))
    if refusal is None:
        refusal = apply_write_refusal(
            manifest.source.path,
            manifest.managed_values,
            content_mismatch_files=settings.content_mismatch_files,
        )
    if refusal:
        raise ValueError(refusal.message)


def _policy_text(before: TagValue, after: TagValue) -> str | None:
    old = "; ".join(before)
    new = "; ".join(after)
    return json.dumps(after) if before != after and old == new else (new or None)
