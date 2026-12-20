"""Publish only completely verified conversion stages and retain exact originals for Undo."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from mutagen import MutagenError

from beatneat import platform_paths
from beatneat.application import exact_files, navidrome_moves
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import (
    CompanionFileError,
    folder_paths,
    path_present,
    require_album_destination_roles,
    same_stem_media,
)
from beatneat.application.filename_rename import (
    FilenameRenameError,
    _publish_without_replace,
    _remove_verified_source,
)
from beatneat.application.format_conversion_preview import ConversionPreviewItem
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    _copy_from_stable_handle,
    _fsync_file,
    capture_file_identity,
    checked_source_status,
)
from beatneat.application.mutation_plan import CompanionMove, PathIdentity
from beatneat.application.playlist_file_transactions import (
    PlaylistSwap,
    PlaylistUpdateBatch,
    discard_prepared_playlist_swaps,
    prepare_playlist_swaps,
    require_prepared_playlist_swap,
    settle_review_playlist_swaps,
)
from beatneat.application.playlist_file_updates import require_playlist_roots
from beatneat.audio.decoded_audio import DecodeUnavailableError
from beatneat.audio.fingerprint import FingerprintGenerationError
from beatneat.audio.format_conversion_codec import ConversionEncoding, conversion_encoding
from beatneat.audio.format_conversion_verification import (
    ConversionAudioVerification,
    ConversionVerificationError,
)
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.lossless_codec import LosslessCodecError
from beatneat.audio.wavpack_media import wavpack_path_change_refusal
from beatneat.db.audio_leveling_repository import AudioLevelingStore
from beatneat.db.engine import SessionFactory
from beatneat.db.format_conversion_repository import (
    FORMAT_CONVERSION_SPEC,
    FormatConversionPlaylistStore,
)
from beatneat.db.plex_repair_journal import (
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.format_conversion import (
    ConversionAudioPlan,
    ConversionOptions,
    ConversionSourceAudio,
)
from beatneat.domain.path_limits import bounded_operation_name

RECOVERY_NAMESPACE = "format-conversion-recovery"
_ALBUM_COMPENSATION = "leveling_album_compensation"
_CHECK_ERRORS = (
    OSError,
    ValueError,
    MetadataMutationError,
    FilenameRenameError,
    CompanionFileError,
    LosslessCodecError,
    DecodeUnavailableError,
    ConversionVerificationError,
    FingerprintGenerationError,
    ID3WriteError,
    MutagenError,
)


class ConversionCodec(Protocol):
    def probe(self, source: Path) -> ConversionSourceAudio: ...
    def encode(self, recipe: ConversionEncoding, *, input_path: Path) -> None: ...
    def verify(
        self, source: Path, stage: Path, recipe: ConversionEncoding
    ) -> ConversionAudioVerification: ...


@dataclass(frozen=True, slots=True)
class _Paths:
    source: Path
    target: Path
    recovery_root: Path
    backup: Path
    stage: Path
    retire_source: bool

    @property
    def replaced_in_place(self) -> bool:
        return self.retire_source and self.source == self.target

    @classmethod
    def build(
        cls, source: Path, target: Path, *, root: Path, entry: str, retire_source: bool
    ) -> _Paths:
        return cls(
            source=source,
            target=target,
            recovery_root=root,
            backup=root / RECOVERY_NAMESPACE / entry / f"original{source.suffix}",
            stage=target.parent / f".convert-{entry}" / f".audio{target.suffix}",
            retire_source=retire_source,
        )

    @classmethod
    def from_entry(cls, entry: JournalEntry) -> _Paths:
        root = platform_paths.managed_path(Path(entry.started["recovery_root"]))
        source, target = Path(entry.scope), Path(entry.started["target"])
        return cls.build(
            source,
            target,
            root=root,
            entry=entry.entry_id,
            retire_source=entry.started["retire_source"] is True,
        )


type TagWriter = Callable[[Path, Path, ConversionAudioPlan], None]


@dataclass(frozen=True, slots=True)
class StageAudioProof:
    """The method and decoded audio digest for one exact stage."""

    method: str
    output_pcm_sha256: str
    output_true_peak_dbtp: float | None = None


type StageVerifier = Callable[[], StageAudioProof]
type StagePreparation = Callable[[Path, Path], StageVerifier]


@dataclass(frozen=True, slots=True)
class ConversionWork:
    operation_id: str
    paths: _Paths
    original: PathIdentity
    audio: ConversionAudioPlan | None
    companions: tuple[CompanionMove, ...]


@dataclass(frozen=True, slots=True)
class ConversionStage:
    work: ConversionWork
    proof: dict[str, Any] | None
    error: str | None = None


class FormatConversionTransactions:
    """Serial publication and Undo using the source and destination bound at preview."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory
        self.journal = RepairJournal(session_factory, FORMAT_CONVERSION_SPEC)
        self.album_store = AudioLevelingStore(session_factory)
        self.playlists = FormatConversionPlaylistStore(session_factory, self.journal)

    def execute(
        self,
        item: ConversionPreviewItem,
        *,
        options: ConversionOptions,
        recovery_root: Path,
        run_id: str,
        codec: ConversionCodec,
        apply_tags: TagWriter,
        operation_id: str | None = None,
    ) -> JournalEntry:
        work = self.begin(
            item,
            recovery_root=recovery_root,
            run_id=run_id,
            operation_id=operation_id,
        )
        if isinstance(work, JournalEntry):
            return work
        return self.publish(self.stage(work, options=options, codec=codec, apply_tags=apply_tags))

    def begin(
        self,
        item: ConversionPreviewItem,
        *,
        recovery_root: Path,
        run_id: str,
        operation_id: str | None = None,
        companions: tuple[CompanionMove, ...] = (),
        playlist_bound: bool = False,
    ) -> ConversionWork | JournalEntry:
        """Record exact conversion intent on the coordinator's journal writer."""
        if item.audio is None:
            raise ValueError("Only ready files from the confirmed preview can be converted.")
        return self._begin_write(
            item,
            recovery_root,
            run_id,
            operation_id,
            companions,
            playlist_bound=playlist_bound,
        )

    def begin_leveling(
        self,
        original: PathIdentity,
        destination: Path,
        *,
        recovery_root: Path,
        run_id: str,
        operation_id: str,
    ) -> ConversionWork | JournalEntry:
        """Bind a confirmed leveling file to the same exact-recovery transaction."""
        item = ConversionPreviewItem(
            original.path,
            destination,
            "ready",
            source_identity=original,
            retire_source=True,
            same_path_replacement=destination == original.path,
        )
        return self._begin_write(
            item, recovery_root, run_id, operation_id, (), write_kind="audio_leveling"
        )

    def _begin_write(
        self,
        item: ConversionPreviewItem,
        recovery_root: Path,
        run_id: str,
        operation_id: str | None,
        companions: tuple[CompanionMove, ...],
        *,
        write_kind: str | None = None,
        playlist_bound: bool = False,
    ) -> ConversionWork | JournalEntry:
        original = item.source_identity
        if (
            item.status != "ready"
            or item.target is None
            or original is None
            or original.path != item.source
        ):
            raise ValueError("Only ready files from the confirmed preview can be converted.")
        operation_id = operation_id or uuid4().hex
        validate_hex_id(operation_id, "Conversion id")
        paths = _Paths.build(
            item.source,
            item.target,
            root=recovery_root,
            entry=operation_id,
            retire_source=item.retire_source,
        )
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(
            self._sessions,
            (
                paths.source,
                paths.target,
                paths.stage,
                paths.backup,
                *(p for move in companions for p in (move.source.path, move.target_path)),
            ),
        )
        if (
            not recovery_root.is_absolute()
            or ".." in recovery_root.parts
            or paths.replaced_in_place != item.same_path_replacement
            or (paths.source == paths.target and not paths.replaced_in_place)
        ):
            raise ValueError(
                "The confirmed conversion has an invalid destination or recovery path."
            )
        for path in (paths.source, paths.target, paths.stage, paths.backup):
            _assert_no_reparse_components(path)
        previous = self.journal.entry(operation_id)
        if previous is not None:
            if previous.run_id != run_id or previous.scope != str(item.source):
                raise ValueError("That conversion already belongs to another run or track.")
            return previous
        with navidrome_moves.move_intent(
            self._sessions,
            (paths.target,) if paths.retire_source and not paths.replaced_in_place else (),
        ):
            self.journal.append(
                NewJournalEvent(
                    operation_id,
                    "STARTED",
                    run_id,
                    str(item.source),
                    (
                        "Confirmed audio leveling started."
                        if write_kind == "audio_leveling"
                        else "Confirmed format conversion started."
                    ),
                    {
                        "target": str(paths.target),
                        "recovery_root": str(recovery_root),
                        "backup": str(paths.backup),
                        "retire_source": item.retire_source,
                        "enter_library": item.enter_library,
                        "source_bytes": _bytes(original),
                        **({"write_kind": write_kind} if write_kind else {}),
                        **({"playlist_bound": True} if playlist_bound else {}),
                    },
                )
            )
        return ConversionWork(operation_id, paths, original, item.audio, companions)

    def stage(
        self,
        work: ConversionWork,
        *,
        options: ConversionOptions,
        codec: ConversionCodec,
        apply_tags: TagWriter,
    ) -> ConversionStage:
        """Encode and verify a conversion using the common staged write path."""

        def prepare(backup: Path, stage: Path) -> StageVerifier:
            recipe = conversion_encoding(
                backup,
                stage,
                codec.probe(backup),
                options,
                source_sha256=work.original.sha256_hex,
            )
            if recipe.plan != work.audio:
                raise ValueError("The source's audio format or conversion settings changed.")
            codec.encode(recipe, input_path=backup)
            apply_tags(backup, stage, recipe.plan)

            def verify() -> StageAudioProof:
                result = codec.verify(backup, stage, recipe)
                return StageAudioProof(result.method, result.output_pcm_sha256)

            return verify

        return self.stage_prepared(work, prepare)

    def stage_prepared(self, work: ConversionWork, prepare: StagePreparation) -> ConversionStage:
        """Prepare from the exact backup and verify against stable staged bytes."""
        paths, original = work.paths, work.original
        folder_stat = None
        try:
            _require_current(original)
            if (refusal := wavpack_path_change_refusal(paths.source)) is not None:
                raise ValueError(refusal)
            self._require_open_target(paths)
            paths.backup.parent.mkdir(parents=True, exist_ok=False)
            _copy_exact(paths.source, paths.backup, _bytes(original))
            paths.stage.parent.parent.mkdir(parents=True, exist_ok=True)
            _assert_no_reparse_components(paths.stage)
            paths.stage.parent.mkdir(mode=0o700)
            folder_stat = paths.stage.parent.lstat()
            verify = prepare(paths.backup, paths.stage)
            _fsync_file(paths.stage)
            before_verification = capture_file_identity(paths.stage)
            verified = verify()
            if not _matches_bytes(paths.backup, _bytes(original)):
                raise ValueError("The recovery copy changed while the conversion was staged.")
            attributes = _require_current(before_verification)
            companion_proofs = _stage_companions(paths, work.companions)
            proof: dict[str, Any] = {
                **_bytes(before_verification),
                "modified_time_ns": before_verification.modified_time_ns,
                "device": attributes.st_dev,
                "inode": attributes.st_ino,
                "verification": verified.method,
                "output_pcm_sha256": verified.output_pcm_sha256,
                "companions": companion_proofs,
            }
            if verified.output_true_peak_dbtp is not None:
                proof["output_true_peak_dbtp"] = verified.output_true_peak_dbtp
            return ConversionStage(work, proof)
        except _CHECK_ERRORS as error:
            for index in range(len(work.companions)):
                _clean_partial_stage(_companion_stage(paths, index), folder_stat)
            _clean_partial_stage(paths.stage, folder_stat)
            return ConversionStage(work, None, str(error))

    def retag_prepared(self, stage: ConversionStage, prepare: StagePreparation) -> ConversionStage:
        """Bind separately verified metadata to an owned audio stage before publication."""
        proof = stage.proof
        paths = stage.work.paths
        if proof is None or stage.error:
            return stage
        current_stage = paths.stage
        tagged_stage = current_stage.with_name(f"leveling-tags{current_stage.suffix}")
        folder_stat = None
        try:
            _assert_no_reparse_components(current_stage)
            folder_stat = current_stage.parent.lstat()
            if not _owns(current_stage, proof):
                raise ValueError("The verified audio stage changed before writing its tags.")
            old_identity = capture_file_identity(current_stage)
            verify = prepare(current_stage, tagged_stage)
            _fsync_file(tagged_stage)
            tagged_identity = capture_file_identity(tagged_stage)
            verification = verify()
            stage_stat = _require_current(tagged_identity)
            old_stat = _require_current(old_identity)
            if not _owns(current_stage, proof):
                raise ValueError("The verified audio stage changed before finishing its tags.")
            _remove_verified_source(
                current_stage, old_identity, old_stat, operation_id=stage.work.operation_id
            )
            _publish_without_replace(tagged_stage, current_stage)
            complete = {
                **proof,
                **_bytes(tagged_identity),
                "modified_time_ns": tagged_identity.modified_time_ns,
                "device": stage_stat.st_dev,
                "inode": stage_stat.st_ino,
                "output_pcm_sha256": verification.output_pcm_sha256,
            }
            if not _owns(current_stage, complete):
                raise ValueError("The completed audio and tag stage could not be verified.")
            return ConversionStage(stage.work, complete)
        except _CHECK_ERRORS as error:
            _clean_partial_stage(tagged_stage, folder_stat)
            return ConversionStage(stage.work, proof, str(error))

    def discard_prepared(self, stage: ConversionStage, reason: str) -> JournalEntry:
        """Settle one prepared sibling when its verified batch cannot be published."""
        operation_id = stage.work.operation_id
        if event := self._stage_event(stage, "The file was held before publication."):
            self.journal.append(event)
        return self._settle_forward(self._entry(operation_id), reason=reason)

    def publish(
        self, stage: ConversionStage, *, playlist_batch: PlaylistUpdateBatch | None = None
    ) -> JournalEntry:
        """Publish one verified stage in preview order and record each checkpoint serially."""
        paths = stage.work.paths
        original = stage.work.original
        operation_id = stage.work.operation_id
        proof = stage.proof
        if proof is None or stage.error:
            return self.discard_prepared(stage, stage.error or "Conversion staging failed.")
        swaps: tuple[PlaylistSwap, ...] = ()
        event = self._stage_event(stage, "The staged audio passed full verification.")
        try:
            if self._entry(operation_id).started.get("playlist_bound") is True:
                if event is None:
                    swaps = self.playlists.swaps(self._entry(operation_id))
                else:
                    if playlist_batch is None or not playlist_batch.affects(paths.source):
                        raise ValueError("The conversion is missing its confirmed playlist.")
                    edits = playlist_batch.member(paths.source)
                    require_playlist_roots(
                        edits,
                        self._sessions,
                        require_resolved_removals=True,
                    )
                    swaps = prepare_playlist_swaps(
                        edits,
                        {paths.source: paths.target},
                        paths.backup.parent,
                        operation_id,
                        undo=False,
                    )
                    self.playlists.append(
                        event,
                        swaps,
                        target=paths.target,
                        recovery_root=paths.recovery_root,
                    )
            elif event is not None:
                self.journal.append(event)
            self._require_open_target(paths)
            _require_companion_destinations(paths, stage.work.companions)
            if not _owns(paths.stage, proof):
                raise ValueError("The verified conversion stage changed before publication.")
            source_stat = _require_current(original)
            if (refusal := wavpack_path_change_refusal(paths.source)) is not None:
                raise ValueError(refusal)
            for swap in swaps:
                require_prepared_playlist_swap(swap)
            if paths.retire_source:
                # The song's only other full copy is looked at once more, right before this.
                with exact_files.hold(
                    paths.backup, (original.size_bytes, original.sha256_hex)
                ) as backup:
                    _remove_verified_source(
                        paths.source, original, source_stat, operation_id=operation_id, keep=backup
                    )
            _publish_without_replace(paths.stage, paths.target)
            identity = _owned_identity(paths.target, proof)
            if identity is None:
                raise ValueError("The published conversion could not be verified.")
            _publish_companions(paths, proof)
            _settle_conversion_playlists(swaps, operation_id, commit=True)
            self._add(
                operation_id,
                "COMMITTED",
                "The verified conversion is ready.",
                proof,
                verified_file=_published_snapshot(identity, proof),
            )
        except _CHECK_ERRORS as error:
            entry = self._entry(operation_id)
            if event is not None and entry.state == "STARTED":
                discard_prepared_playlist_swaps(swaps, operation_id)
                self.journal.append(event)
                entry = self._entry(operation_id)
            return self._settle_forward(entry, reason=str(error))
        discard_prepared_playlist_swaps(swaps, operation_id)
        _remove_empty_stage_folder(paths.stage)
        return self._entry(operation_id)

    def register_leveling_album(
        self,
        album_id: str,
        operation_ids: tuple[str, ...],
        *,
        stages: Sequence[ConversionStage] = (),
    ) -> None:
        """Persist exactly which verified leveling receipts must publish together."""
        validate_hex_id(album_id, "Leveling album id")
        if not 2 <= len(operation_ids) <= 256 or len(set(operation_ids)) != len(operation_ids):
            raise ValueError("A leveling album requires two to 256 distinct receipts.")
        previous = self.album_store.album_batch(album_id)
        if previous is not None:
            if previous.operation_ids != operation_ids:
                raise ValueError("That leveling album already binds different receipts.")
            return
        entries = self._leveling_album_entries(operation_ids)
        if any(entry.state not in {"STARTED", "STAGED"} for entry in entries):
            raise ValueError("A leveling album must be registered before its first publication.")
        if stages:
            if tuple(stage.work.operation_id for stage in stages) != operation_ids:
                raise ValueError("The leveling stages do not match their exact receipts.")
            events = []
            for stage in stages:
                if stage.error or not stage.proof or not _owns(stage.work.paths.stage, stage.proof):
                    raise ValueError("A verified leveling stage could not be bound to the album.")
                event = self._stage_event(stage, "The verified leveling stage is ready to publish.")
                if event is not None:
                    events.append(event)
            # If the process stops after this append and before registering the batch, none
            # of the stages has been published. Ordinary recovery can safely discard them.
            self.journal.append_many(events)
        self.album_store.register_album(album_id, entries[0].run_id, operation_ids)

    def settle_leveling_album(
        self, album_id: str, *, abort: bool = False
    ) -> tuple[JournalEntry, ...]:
        """Keep complete albums and restore exact originals from interrupted partial writes."""
        validate_hex_id(album_id, "Leveling album id")
        batch = self.album_store.album_batch(album_id)
        if batch is None:
            raise ValueError("Unknown leveling album.")
        entries = self._leveling_album_entries(batch.operation_ids, run_id=batch.run_id)
        if batch.state in {"complete", "aborted"}:
            return entries
        state = batch.state
        if state == "pending" and abort:
            self.album_store.advance_album(album_id, prior="pending", state="aborting")
            state = "aborting"
        entries = tuple(
            self._settle_forward(entry, reason="Audio leveling was held for the interrupted album.")
            if entry.state in {"STARTED", "STAGED"}
            else entry
            for entry in entries
        )
        if state == "pending" and all(entry.state == "COMMITTED" for entry in entries):
            self.album_store.advance_album(album_id, prior="pending", state="complete")
            return entries
        if state == "pending":
            self.album_store.advance_album(album_id, prior="pending", state="aborting")
        restored = tuple(
            reversed(
                [self._compensate_leveling_entry(album_id, entry) for entry in reversed(entries)]
            )
        )
        if all(entry.state in {"FAILED", "RECOVERY_REQUIRED", "UNDONE"} for entry in restored):
            self.album_store.advance_album(album_id, prior="aborting", state="aborted")
        return restored

    def undo(
        self,
        operation_id: str,
        *,
        check_capacity: Callable[[Path, int, int], None] | None = None,
    ) -> JournalEntry:
        """Recover the output before removing it and restore the original without clobbering."""
        entry = self._entry(operation_id)
        if entry.state == "UNDONE":
            return entry
        if entry.state not in {"COMMITTED", "UNDO_FAILED"}:
            raise ValueError("This conversion is unavailable for Undo.")
        if entry.outcome.get(_ALBUM_COMPENSATION) is not None:
            raise ValueError("This write still needs its interrupted album recovery.")
        paths = _Paths.from_entry(entry)
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(self._sessions, (paths.source, paths.target, paths.backup))
        saved_output = paths.backup.with_name(f"converted{paths.target.suffix}")
        if check_capacity is not None and not path_present(saved_output):
            companion_sizes = [int(item["size"]) for item in entry.outcome.get("companions", ())]
            check_capacity(
                paths.recovery_root,
                1 + len(companion_sizes),
                int(entry.outcome["size"]) + sum(companion_sizes),
            )
        event = NewJournalEvent(
            operation_id,
            "UNDO_STARTED",
            entry.run_id,
            entry.scope,
            "Undo of the conversion started.",
            entry.outcome,
        )
        with navidrome_moves.move_intent(
            self._sessions,
            (paths.source,) if paths.retire_source and not paths.replaced_in_place else (),
        ):
            if entry.started.get("playlist_bound") is True:
                forward = self.playlists.swaps(entry)
                edits = tuple(swap.edit for swap in forward)
                try:
                    require_playlist_roots(
                        edits,
                        self._sessions,
                        require_resolved_removals=True,
                        exclude_conversion_id=operation_id,
                    )
                    swaps = self.playlists.swaps(entry, undo=True, required=False)
                    if not swaps:
                        discard_prepared_playlist_swaps(forward, operation_id)
                        swaps = prepare_playlist_swaps(
                            edits,
                            {},
                            paths.backup.parent,
                            operation_id,
                            undo=True,
                        )
                    self.playlists.append(
                        event,
                        swaps,
                        target=paths.target,
                        recovery_root=paths.recovery_root,
                    )
                except _CHECK_ERRORS as error:
                    raise ValueError(f"Conversion playlist Undo refused. {error}") from error
            else:
                self.journal.append(event)
        return self._settle_undo(self._entry(operation_id))

    def recover_pending(self) -> int:
        album_receipts: set[str] = set()
        for batch in self.album_store.pending_albums():
            album_receipts.update(batch.operation_ids)
            # 0.8.67: judged when every drive the album names is there, as each entry below.
            if availability.drives_answer(
                [(entry.started, entry.outcome) for entry in map(self._entry, batch.operation_ids)]
            ):
                self.settle_leveling_album(batch.album_id)
        entries = self.journal.head_entries(("STARTED", "STAGED", "UNDO_STARTED"))
        examined = len(album_receipts)
        for entry in entries:
            if entry.entry_id in album_receipts or not availability.drives_answer(
                entry.started, entry.outcome
            ):
                continue
            if entry.state == "UNDO_STARTED":
                if entry.outcome.get(_ALBUM_COMPENSATION) is None:
                    self._settle_undo(entry)
            else:
                self._settle_forward(entry, reason="The conversion was interrupted.")
            examined += 1
        return examined

    def _leveling_album_entries(
        self, operation_ids: tuple[str, ...], *, run_id: str | None = None
    ) -> tuple[JournalEntry, ...]:
        entries = tuple(self._entry(identifier) for identifier in operation_ids)
        expected_run = run_id or entries[0].run_id
        claimed: set[Path] = set()
        for entry in entries:
            if entry.run_id != expected_run or entry.started.get("write_kind") != "audio_leveling":
                raise ValueError("A leveling album requires receipts from the same leveling run.")
            paths = _Paths.from_entry(entry)
            locations = {paths.source, paths.target}
            if not paths.retire_source or not claimed.isdisjoint(locations):
                raise ValueError("The leveling album contains overlapping or unsupported paths.")
            claimed.update(locations)
        return entries

    def _stage_event(self, stage: ConversionStage, message: str) -> NewJournalEvent | None:
        work = stage.work
        entry = self._entry(work.operation_id)
        if _Paths.from_entry(entry) != work.paths or entry.started["source_bytes"] != _bytes(
            work.original
        ):
            raise ValueError("The staged write does not match its exact receipt.")
        if entry.state == "STARTED":
            if stage.proof is None:
                return None
            return NewJournalEvent(
                entry.entry_id, "STAGED", entry.run_id, entry.scope, message, stage.proof
            )
        if entry.state != "STAGED" or stage.proof is None or entry.outcome != stage.proof:
            raise ValueError("The staged proof changed after it was recorded.")
        return None

    def _compensate_leveling_entry(self, album_id: str, entry: JournalEntry) -> JournalEntry:
        owner = entry.outcome.get(_ALBUM_COMPENSATION)
        if entry.state == "COMMITTED" or (entry.state == "UNDO_FAILED" and owner == album_id):
            self._add(
                entry.entry_id,
                "UNDO_STARTED",
                "Recovering the original from an interrupted audio leveling album.",
                {**entry.outcome, _ALBUM_COMPENSATION: album_id},
            )
            entry = self._entry(entry.entry_id)
        if entry.state != "UNDO_STARTED":
            return entry
        if entry.outcome.get(_ALBUM_COMPENSATION) == album_id:
            return self._settle_leveling_compensation(entry)
        return self._settle_undo(entry)

    def _settle_leveling_compensation(self, entry: JournalEntry) -> JournalEntry:
        paths = _Paths.from_entry(entry)
        proof, original = entry.outcome, entry.started["source_bytes"]
        try:
            if proof.get("companions") or not paths.retire_source:
                raise ValueError("This receipt does not support automated album recovery.")
            if not _matches_bytes(paths.backup, original):
                raise ValueError("The verified original recovery copy is unavailable.")
            target_is_output = _owns(paths.target, proof)
            source_is_original = _matches_bytes(paths.source, original)
            if path_present(paths.source) and not (
                source_is_original or (paths.replaced_in_place and target_is_output)
            ):
                raise ValueError("The original path is occupied by another file.")
            if path_present(paths.target) and not (
                target_is_output or (paths.replaced_in_place and source_is_original)
            ):
                raise ValueError("The generated audio path is occupied by another file.")
            if target_is_output:
                attributes = checked_source_status(paths.target)
                identity = capture_file_identity(paths.target)
                if (attributes.st_dev, attributes.st_ino) != (
                    proof["device"],
                    proof["inode"],
                ) or _bytes(identity) != {"size": proof["size"], "sha256": proof["sha256"]}:
                    raise ValueError("The generated audio changed before album recovery.")
                _remove_verified_source(
                    paths.target, identity, attributes, operation_id=entry.entry_id
                )
            restored = (
                _matching_identity(paths.source, original)
                if path_present(paths.source)
                else _restore(paths.backup, paths.source, original)
            )
            if restored is None:
                raise ValueError("The recovered original could not be verified.")
            self._add(
                entry.entry_id,
                "UNDONE",
                "Restored the original from the album.",
                proof,
                verified_file=restored,
            )
        except _CHECK_ERRORS as error:
            self._add(
                entry.entry_id,
                "UNDO_FAILED",
                f"The interrupted album needs recovery. {error}",
                proof,
            )
        return self._entry(entry.entry_id)

    def _settle_forward(self, entry: JournalEntry, *, reason: str) -> JournalEntry:
        paths = _Paths.from_entry(entry)
        source_bytes = entry.started["source_bytes"]
        swaps: tuple[PlaylistSwap, ...] = ()
        try:
            if entry.state == "STAGED":
                swaps = self.playlists.swaps(entry, required=False)
            if entry.state == "STAGED" and (
                identity := _owned_identity(paths.target, entry.outcome)
            ):
                if not _matches_bytes(paths.backup, source_bytes):
                    raise ValueError("The exact original recovery copy could not be verified.")
                if (
                    paths.retire_source
                    and not paths.replaced_in_place
                    and path_present(paths.source)
                ):
                    raise ValueError("A file appeared at the original's path.")
                if entry.started.get("playlist_bound") is True and not swaps:
                    raise ValueError("The conversion lacks its exact playlist publication proof.")
                _publish_companions(paths, entry.outcome)
                _settle_conversion_playlists(swaps, entry.entry_id, commit=True)
                _clean_verified_stage(paths.stage, entry.outcome, entry.entry_id)
                self._add(
                    entry.entry_id,
                    "COMMITTED",
                    "Recovered the verified conversion.",
                    entry.outcome,
                    verified_file=_published_snapshot(identity, entry.outcome),
                )
                discard_prepared_playlist_swaps(swaps, entry.entry_id)
                return self._entry(entry.entry_id)
            if entry.state == "STAGED":
                if paths.retire_source and not path_present(paths.source):
                    _restore(paths.backup, paths.source, source_bytes)
                if paths.retire_source and not _matches_bytes(paths.source, source_bytes):
                    raise ValueError(
                        f'Another file is at "{paths.source}" now, and it stays. '
                        + (
                            f'The original is at "{paths.backup}".'
                            if _matches_bytes(paths.backup, source_bytes)
                            else "The copy of the original could not be verified."
                        )
                    )
                if (
                    not paths.replaced_in_place
                    and not path_present(paths.stage)
                    and path_present(paths.target)
                ):
                    raise ValueError("The output's ownership could not be verified.")
                for index, companion in enumerate(entry.outcome.get("companions", ())):
                    target = Path(companion["target"])
                    if _owns(target, companion):
                        raise ValueError("A published companion needs recovery with its track.")
                    _clean_verified_stage(_companion_stage(paths, index), companion, entry.entry_id)
                _clean_verified_stage(paths.stage, entry.outcome, entry.entry_id)
            elif path_present(paths.stage.parent):
                raise ValueError("The interrupted stage has no verified file identity.")
            _settle_conversion_playlists(swaps, entry.entry_id, commit=False)
            self._add(entry.entry_id, "FAILED", reason)
            discard_prepared_playlist_swaps(swaps, entry.entry_id)
        except _CHECK_ERRORS as error:
            self._add(
                entry.entry_id,
                "RECOVERY_REQUIRED",
                f"The conversion needs recovery. {error}",
                entry.outcome,
            )
        return self._entry(entry.entry_id)

    def _settle_undo(self, entry: JournalEntry) -> JournalEntry:
        paths = _Paths.from_entry(entry)
        proof = entry.outcome
        original = entry.started["source_bytes"]
        saved_output = paths.backup.with_name(f"converted{paths.target.suffix}")
        try:
            swaps = self.playlists.swaps(entry, undo=True)
            if not _matches_bytes(paths.backup, original):
                raise ValueError("The verified original recovery copy is unavailable.")
            target_is_output = _owns(paths.target, proof)
            restored = None
            if (
                paths.retire_source
                and path_present(paths.source)
                and not (paths.replaced_in_place and target_is_output)
                and (restored := _matching_identity(paths.source, original)) is None
            ):
                raise ValueError("The original path is occupied by another file.")
            _prepare_companion_undo(paths, proof)
            if target_is_output:
                for swap in swaps:
                    require_prepared_playlist_swap(swap)
                attributes = checked_source_status(paths.target)
                identity = capture_file_identity(paths.target)
                if not _owns(paths.target, proof):
                    raise ValueError("The converted file changed before Undo.")
                if not path_present(saved_output):
                    _copy_exact(paths.target, saved_output, proof)
                elif not _matches_bytes(saved_output, proof):
                    raise ValueError("The Undo recovery file does not match the converted file.")
                _remove_verified_source(
                    paths.target, identity, attributes, operation_id=entry.entry_id
                )
            elif not _matches_bytes(saved_output, proof) or (
                path_present(paths.target)
                and not (paths.replaced_in_place and _matches_bytes(paths.target, original))
            ):
                raise ValueError("The converted file is missing or changed.")
            if paths.retire_source and not path_present(paths.source):
                restored = _restore(paths.backup, paths.source, original)
            _retire_companions(paths, proof, entry.entry_id)
            _settle_conversion_playlists(swaps, entry.entry_id, commit=True)
            self._add(
                entry.entry_id,
                "UNDONE",
                "The conversion was undone.",
                proof,
                verified_file=restored,
            )
            discard_prepared_playlist_swaps(swaps, entry.entry_id)
        except _CHECK_ERRORS as error:
            self._add(entry.entry_id, "UNDO_FAILED", f"Undo could not finish. {error}", proof)
        return self._entry(entry.entry_id)

    @staticmethod
    def _require_open_target(paths: _Paths) -> None:
        _assert_no_reparse_components(paths.target)
        if not paths.replaced_in_place and path_present(paths.target):
            raise ValueError("The conversion destination already exists.")

    def _entry(self, operation_id: str) -> JournalEntry:
        validate_hex_id(operation_id, "Conversion id")
        entry = self.journal.entry(operation_id)
        if entry is None:
            raise ValueError("Unknown format conversion.")
        return entry

    def _add(
        self,
        operation_id: str,
        state: str,
        message: str,
        details: dict[str, Any] | None = None,
        *,
        verified_file: PathIdentity | None = None,
    ) -> None:
        entry = self._entry(operation_id)
        event = NewJournalEvent(operation_id, state, entry.run_id, entry.scope, message, details)
        if verified_file is None or entry.started.get("enter_library") is not True:
            self.journal.append(event)
            return

        self.journal.append(
            event,
            project=lambda session: InventoryRepository(session).project_verified_scan_identity(
                path=verified_file.path,
                size_bytes=verified_file.size_bytes,
                modified_time_ns=verified_file.modified_time_ns,
            ),
        )


def _settle_conversion_playlists(
    swaps: tuple[PlaylistSwap, ...], operation_id: str, *, commit: bool
) -> None:
    if not settle_review_playlist_swaps(swaps, operation_id, commit=commit):
        raise CompanionFileError("The exact conversion playlist update needs recovery.")


def _companion_stage(paths: _Paths, index: int) -> Path:
    return paths.stage.parent / f".companion-{index}"


def _require_companion_destinations(paths: _Paths, moves: tuple[CompanionMove, ...]) -> None:
    images = tuple(move for move in moves if move.shared_folder)
    if images:
        require_album_destination_roles(images, paths.target.parent)
    for move in moves:
        target = move.target_path
        if (
            not move.copy
            or target.parent != paths.target.parent
            or target == paths.target
            or move.source.path.parent != paths.source.parent
            or (
                not move.shared_folder
                and (
                    target.suffix.casefold() != ".lrc"
                    or target != paths.target.with_suffix(move.source.path.suffix)
                )
            )
        ):
            raise ValueError("The confirmed companion destination is invalid.")
        _assert_no_reparse_components(target)
        if path_present(target):
            raise ValueError("A companion destination appeared after preview.")
        if not move.shared_folder and same_stem_media(folder_paths(target.parent), paths.target):
            raise ValueError("Another track uses the planned lyrics filename.")
        _require_current(move.source)


def _stage_companions(paths: _Paths, moves: tuple[CompanionMove, ...]) -> list[dict[str, Any]]:
    _require_companion_destinations(paths, moves)
    proofs: list[dict[str, Any]] = []
    for index, move in enumerate(moves):
        stage = _companion_stage(paths, index)
        exact = _bytes(move.source)
        _copy_exact(move.source.path, stage, exact)
        attributes = checked_source_status(stage)
        proofs.append(
            {
                **exact,
                "target": str(move.target_path),
                "device": attributes.st_dev,
                "inode": attributes.st_ino,
            }
        )
    return proofs


def _publish_companions(paths: _Paths, proof: dict[str, Any]) -> None:
    for index, companion in enumerate(proof.get("companions", ())):
        target = Path(companion["target"])
        staged = _companion_stage(paths, index)
        if _owns(target, companion):
            continue
        if path_present(target) or not _owns(staged, companion):
            raise ValueError("A reviewed companion could not be published without replacement.")
        _publish_without_replace(staged, target)
        if not _owns(target, companion):
            raise ValueError("The published companion did not verify.")


def _prepare_companion_undo(paths: _Paths, proof: dict[str, Any]) -> None:
    for index, companion in enumerate(proof.get("companions", ())):
        target = Path(companion["target"])
        saved = paths.backup.with_name(f"converted-companion-{index}{target.suffix}")
        if path_present(target) and not _owns(target, companion):
            raise ValueError("A converted companion changed after publication.")
        if not path_present(saved):
            if not _owns(target, companion):
                raise ValueError("A converted companion could not be recovered for Undo.")
            _copy_exact(target, saved, companion)
        if not _matches_bytes(saved, companion):
            raise ValueError("The converted companion recovery copy did not verify.")


def _retire_companions(paths: _Paths, proof: dict[str, Any], operation_id: str) -> None:
    for index, companion in enumerate(proof.get("companions", ())):
        target = Path(companion["target"])
        saved = paths.backup.with_name(f"converted-companion-{index}{target.suffix}")
        if not _matches_bytes(saved, companion):
            raise ValueError("The converted companion recovery copy changed.")
        if path_present(target):
            attributes = checked_source_status(target)
            identity = capture_file_identity(target)
            if not _owns(target, companion):
                raise ValueError("A converted companion changed during Undo.")
            _remove_verified_source(target, identity, attributes, operation_id=operation_id)


def _bytes(identity: PathIdentity) -> dict[str, int | str]:
    return {"size": identity.size_bytes, "sha256": identity.sha256_hex}


def _matches_bytes(path: Path, expected: dict[str, Any]) -> bool:
    return _matching_identity(path, expected) is not None


def _matching_identity(path: Path, expected: dict[str, Any]) -> PathIdentity | None:
    if not path_present(path):
        return None
    identity = capture_file_identity(path)
    size, digest = expected["size"], expected["sha256"]
    if (
        type(size) is int
        and isinstance(digest, str)
        and (identity.size_bytes, identity.sha256_hex) == (size, digest)
    ):
        return identity
    return None


def _owns(path: Path, proof: dict[str, Any]) -> bool:
    return _owned_identity(path, proof) is not None


def _owned_identity(path: Path, proof: dict[str, Any]) -> PathIdentity | None:
    if not path_present(path):
        return None
    attributes = checked_source_status(path)
    if (attributes.st_dev, attributes.st_ino) != (proof["device"], proof["inode"]):
        return None
    identity = _matching_identity(path, proof)
    if identity is not None and os.path.samestat(attributes, path.lstat()):
        return identity
    return None


def _published_snapshot(identity: PathIdentity, proof: dict[str, Any]) -> PathIdentity:
    # Rename keeps the verified stage's modification time. A touch after promotion may
    # leave bytes and ownership the same, so preserve the journaled stat for the next scan.
    modified = proof.get("modified_time_ns")
    if type(modified) is int and modified >= 0:
        return replace(identity, modified_time_ns=modified)
    return identity


def _require_current(expected: PathIdentity) -> os.stat_result:
    before = checked_source_status(expected.path)
    if capture_file_identity(expected.path) != expected or not os.path.samestat(
        before, expected.path.lstat()
    ):
        raise ValueError("The file changed after its exact identity was checked.")
    return before


def _copy_exact(source: Path, destination: Path, expected: dict[str, Any]) -> None:
    _assert_no_reparse_components(source)
    _assert_no_reparse_components(destination)
    _copy_from_stable_handle(source, destination)
    if not _matches_bytes(destination, expected):
        raise ValueError("A recovery copy failed exact byte verification.")


def _restore(backup: Path, target: Path, expected: dict[str, Any]) -> PathIdentity:
    if not _matches_bytes(backup, expected):
        raise ValueError("The original recovery copy no longer verifies.")
    stage = target.with_name(
        bounded_operation_name(
            stem=target.stem, token=uuid4().hex, marker="conversion-restore", parent=target.parent
        )
    )
    _copy_exact(backup, stage, expected)
    _publish_without_replace(stage, target)
    identity = _matching_identity(target, expected)
    if identity is None:
        raise ValueError("The restored original did not verify.")
    return identity


def _remove_empty_stage_folder(stage: Path) -> None:
    with suppress(OSError, MetadataMutationError):
        _assert_no_reparse_components(stage.parent)
        stage.parent.rmdir()


def _clean_partial_stage(stage: Path, folder_stat: os.stat_result | None) -> None:
    if folder_stat is None:
        return
    with suppress(OSError, MetadataMutationError):
        _assert_no_reparse_components(stage)
        if os.path.samestat(folder_stat, stage.parent.lstat()):
            stage.unlink(missing_ok=True)
    _remove_empty_stage_folder(stage)


def _clean_verified_stage(stage: Path, proof: dict[str, Any], operation_id: str) -> None:
    if path_present(stage):
        attributes = checked_source_status(stage)
        identity = capture_file_identity(stage)
        if not _owns(stage, proof):
            raise ValueError("The staged file changed after verification.")
        _remove_verified_source(stage, identity, attributes, operation_id=operation_id)
    _remove_empty_stage_folder(stage)
