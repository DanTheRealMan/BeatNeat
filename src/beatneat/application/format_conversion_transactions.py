"""Publish only completely verified conversion stages and retain exact originals for Undo."""

from __future__ import annotations

import os
import re
import struct
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from functools import cached_property, partial
from hashlib import sha256
from itertools import count
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final, Protocol
from uuid import uuid4

from mutagen import MutagenError
from sqlalchemy.orm import Session

from beatneat import platform_paths
from beatneat.application import exact_files, navidrome_moves
from beatneat.application import recovery_availability as availability
from beatneat.application.audio_origins import conversion_mark, flac_stream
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
from beatneat.application.filesystem_safety import (
    remove_verified_file_by_handle,
    visibility_at,
)
from beatneat.application.format_conversion_preview import ConversionPreviewItem
from beatneat.application.interrupted_stage import set_aside_interrupted_stage
from beatneat.application.kept_playlists import settle_or_keep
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
    PlaylistSwaps,
    PlaylistUpdateBatch,
    clear_undo_copies,
    discard_prepared_playlist_swaps,
    discard_settled_copies,
    leave_changed_playlists,
    playlists_still_prepared,
    prepare_playlist_swaps,
    prepare_undo_again,
    require_own_lines_stage,
    require_prepared_playlist_swap,
)
from beatneat.application.playlist_file_updates import require_playlist_roots
from beatneat.application.playlist_turns import PlaylistTurnTimeout, playlist_turn
from beatneat.application.playlists_left import PLAYLISTS_LEFT, playlists_left_sentences
from beatneat.application.recovery_retirement import PRIVATE_FOLDER
from beatneat.application.write_space import drive_full, space_status
from beatneat.audio.album_split import JOINED_SAMPLES
from beatneat.audio.decoded_audio import DecodeUnavailableError
from beatneat.audio.fingerprint import FingerprintGenerationError
from beatneat.audio.format_conversion_codec import ConversionEncoding, conversion_encoding
from beatneat.audio.format_conversion_verification import (
    ConversionAudioVerification,
    ConversionVerificationError,
)
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.lossless_codec import LosslessCodecError
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.wavpack_media import wavpack_path_change_refusal
from beatneat.audio.whole_tags import joined_file
from beatneat.db.audio_leveling_repository import AudioLevelingStore
from beatneat.db.engine import SessionFactory
from beatneat.db.format_conversion_repository import (
    FORMAT_CONVERSION_SPEC,
    FormatConversionPlaylistStore,
    active_runs,
    discard_failed_undo_copies,
    forget_undo_copies,
    has_twin,
    held_entries,
    journals_at_work,
    newest_entries,
    note_undo_copies,
    noted_undo_copies,
    planned_playlists,
)
from beatneat.db.identification_carry import PRIOR_EVIDENCE
from beatneat.db.inventory_path_history import found_since, places_since
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON
from beatneat.db.newer_song_changes import newer_song_change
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
    conversion_error,
)
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.domain.sound_chain import ENHANCED_STAYS_AWAY, may_replace
from beatneat.domain.sound_plan import SoundRecord
from beatneat.domain.work_folders import work_folder_id
from beatneat.filesystem import work_folder_notes

if TYPE_CHECKING:
    from beatneat.application.recovery_memo import RecoveryMemo

RECOVERY_NAMESPACE = "format-conversion-recovery"
_STAGE_FOLDER: Final = ".convert-"
_COMPANION: Final = ".companion-"
_ALBUM_COMPENSATION = "leveling_album_compensation"
# Why recovery closes a conversion that never got into place. Its original is there.
INTERRUPTED: Final = "The conversion was interrupted."
ORIGINAL_BACK: Final = "The original is at its place."
# 0.9.10: it ended before its new file was checked. Nothing was put in place, so nobody looked
# whether the original is still there.
UNTOUCHED: Final = "BeatNeat did not change the original."
_UNDONE: Final = "The conversion was undone."
# 0.9.9: what the row of an entry that is not settled says of its song, in the entry's outcome.
# Neither file is at its place: BeatNeat puts the original back (True), or the person took the
# file away, and only an Undo does (``_TAKEN``).
SONG_AWAY: Final = "song_away"
_TAKEN: Final = "taken"
# The new version is there, at its place or renamed since. Nothing waits for a recovery.
NEW_STAYS: Final = "new_version_stays"
# Where it was then, when that was not its place.
_NOW_AT: Final = "new_version_now_at"
# Undo found the place of the new version empty. BeatNeat had not taken it away.
_MISSED: Final = "new_version_missed"
# 0.9.10: an Undo that is done found the new version under another name in its folder.
_LEFT_AT: Final = "new_version_left_at"
# The recovery folder was there and had no whole copy of the original.
ORIGINAL_GONE: Final = "original_gone"
# A file or the recovery folder could not be read when the row was written. The next start looks
# again.
UNREAD: Final = "unread"
_NEVER: Final = "never"
# 0.9.10: another program changed the song while it was converted. Its hidden files go now.
_CHANGED_MEANWHILE: Final = "song_changed_meanwhile"
_SAID: Final = (
    SONG_AWAY,
    NEW_STAYS,
    _NOW_AT,
    _MISSED,
    _LEFT_AT,
    ORIGINAL_GONE,
    UNREAD,
    _CHANGED_MEANWHILE,
)
_ELSEWHERE: Final = "The new version was not at its place, so it may be there under another name."
# The steps that a stopped program or a drive that went away leaves. Each start looks at them.
_WAITING: Final = ("STARTED", "STAGED", "UNDO_STARTED")
# 0.9.9: what an earlier start could not settle. Before, no later start looked at it again.
_HELD: Final = ("RECOVERY_REQUIRED", "UNDO_FAILED")
# 0.9.9: the results that Undo takes: a converted file, and one that stopped in the middle.
UNDOABLE: Final = ("COMMITTED", "STAGED", "UNDO_STARTED", *_HELD)
# 0.9.11, in the start entry of a copy that the Sound workshop makes: the original stays where it
# is, so BeatNeat makes no copy of it.
_ORIGINAL_STAYS: Final = "original_stays"
# In the proof of such a copy: the original's audio without its tags. It tells that a file is still
# that song when its tags were changed since.
_ORIGINAL_SOUND: Final = "original_sound"
# In the Undo of a copy that took over a correction since: the entry of that update.
FOLLOWED: Final = "followed"
# 0.9.13, in the start entry of a song that is cut out of an album in one file: which album of the
# run it belongs to, how many songs that has, and which one it is.
SPLIT: Final = "split"
_SPLIT_STOPPED: Final = (
    "The album was not split, because all its songs belong together. The big file is as it was."
)
_NO_COPY: Final = "BeatNeat made no copy of the original, because it was to stay at its place."
# 0.9.11: two writes want the same song at the same time. The first one makes it.
SOMEONE_ELSE: Final = (
    "Another write is working on this song right now. Wait for its end, then check the song again."
)
# A program that stops leaves something in a hidden place only for the songs that it did last.
_LAST_EVENTS: Final = 48
_LAST_SONGS: Final = 32
_ENDED: Final = frozenset({"COMMITTED", "FAILED", "UNDONE"})
_PLAYLIST_COPY: Final = re.compile(r"\..*?\.?([0-9a-f]{32})\.playlist-(?:next|prior)\..+")
_DRIVE_AWAY: Final = (
    "A drive with files of this conversion doesn't answer. Connect it, then try again."
)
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
# What a value that no format foresees can lead to while a song's new file is made. Only that song
# stops for it, and Python's own words for it say nothing to a person.
_ODD_VALUES = (struct.error, ArithmeticError, LookupError, MemoryError)
_ODD_SONG: Final = "Something in this song can't be written, so the song stays as it is."


class _AsItStands(ValueError):
    """0.9.9: a file that is not BeatNeat's to touch has the place, the new version is somewhere
    else, no copy of the original is there, or the song's folder is gone. The sentences of
    :class:`_Now` say which."""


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
    # 0.9.11: the original stays and has no copy in recovery (a copy of the Sound workshop).
    original_stays: bool = False

    @property
    def replaced_in_place(self) -> bool:
        return self.retire_source and self.source == self.target

    @property
    def read_from(self) -> Path:
        """The file that the new one is made of: the original's verified copy, or the original
        itself when it stays."""

        return self.source if self.original_stays else self.backup

    @classmethod
    def build(
        cls,
        source: Path,
        target: Path,
        *,
        root: Path,
        entry: str,
        retire_source: bool,
        original_stays: bool = False,
    ) -> _Paths:
        return cls(
            source=source,
            target=target,
            recovery_root=root,
            backup=root / RECOVERY_NAMESPACE / entry / f"original{source.suffix}",
            stage=target.parent / f"{_STAGE_FOLDER}{entry}" / f".audio{target.suffix}",
            retire_source=retire_source,
            original_stays=original_stays,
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
            original_stays=entry.started.get(_ORIGINAL_STAYS) is True,
        )


type TagWriter = Callable[[Path, Path, ConversionAudioPlan], None]


@dataclass(frozen=True, slots=True)
class StageAudioProof:
    """The method and decoded audio digest for one exact stage."""

    method: str
    output_pcm_sha256: str
    output_true_peak_dbtp: float | None = None
    # 0.9.9: the lossy source's codec, bitrate and sample rate. The journal keeps them, so the
    # duplicate ranking counts the new file as its source for good (``audio_origins``).
    made_from: dict[str, Any] | None = None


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


def leveling_result_text(method: object) -> str:
    """Name the check recorded in the proof, including older Activity entries."""
    return {
        "identical_pcm": "Verified the playback tags.",
        "verified_mp3_frame_gain": "Verified the MP3 volume change.",
        "verified_aac_global_gain": "Verified the AAC volume change.",
        JOINED_SAMPLES: "The song holds exactly its part of the big file.",
    }.get(str(method), "Verified the new audio level.")


@dataclass(slots=True)
class _KeptOpen:
    """0.9.13: an original that stays open for many entries, with what one read of it showed."""

    file: exact_files.Held
    sound: str | None = None
    sound_read: bool = False


class FormatConversionTransactions:
    """Serial publication and Undo using the source and destination bound at preview."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory
        self._directory_lock = Lock()
        self._created: dict[Path, list[int]] = {}
        self.journal = RepairJournal(session_factory, FORMAT_CONVERSION_SPEC)
        self.album_store = AudioLevelingStore(session_factory)
        self.playlists = FormatConversionPlaylistStore(session_factory, self.journal)
        self._claims: dict[str, str] = {}
        # Only a refused original is eligible for comparison. A changed stage or copy is
        # a different failure and must keep its own recovery advice.
        self.changed_sources: dict[str, PathIdentity] = {}
        self.changed_outputs: dict[str, PathIdentity] = {}
        self._kept_open: _KeptOpen | None = None

    @contextmanager
    def holding(
        self, original: Path, data: exact_files.Content | None = None
    ) -> Iterator[exact_files.Held]:
        """0.9.13: keep one original open while many entries need it: the songs that are cut out of
        it, or their Undo. It is read once. After that a look tells whether it is still that file;
        a drive that can't tell is read again (``exact_files.Held.check``)."""

        with exact_files.hold(original, data) as held:
            self._kept_open = _KeptOpen(held)
            try:
                yield held
            finally:
                self._kept_open = None

    def _is_kept_open(self, path: Path, data: exact_files.Content) -> bool:
        """Whether this is the original that is held, and it is unchanged."""

        kept = self._kept_open
        if kept is None or kept.file.path != path or kept.file.data != data:
            return False
        kept.file.check()
        return True

    def _original_sound(self, path: Path) -> str | None:
        kept = self._kept_open
        if kept is None or kept.file.path != path:
            return _sound_of(path)
        if not kept.sound_read:
            kept.sound, kept.sound_read = _sound_of(path), True
        return kept.sound

    def _require_original(self, work: ConversionWork) -> os.stat_result:
        original = work.original
        try:
            if self._is_kept_open(original.path, (original.size_bytes, original.sha256_hex)):
                return checked_source_status(original.path)
            return _require_current(work.original)
        except (_ChangedIdentity, exact_files.Changed):
            with self._directory_lock:
                self.changed_sources[work.operation_id] = work.original
            raise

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
        sound: SoundRecord | None = None,
        enhanced_may_replace: bool = False,
    ) -> ConversionWork | JournalEntry:
        """Record exact conversion intent on the coordinator's journal writer.

        0.9.11: ``sound`` is what the Sound workshop does for this file, also for a copy that is
        made byte for byte. ``enhanced_may_replace``: the setting allows a file with added sound to
        take its original's place, and the person chose it for this song."""
        as_it_is = sound is not None and not item.retire_source
        if item.audio is None and not as_it_is:
            raise ValueError("Only ready files from the confirmed preview can be converted.")
        more: dict[str, Any] = {}
        if sound is not None:
            if item.retire_source and not may_replace(
                sound.mark, enhanced_may_replace=enhanced_may_replace
            ):
                raise ValueError(ENHANCED_STAYS_AWAY)
            more["sound"] = sound.document()
            if not item.retire_source:
                more[_ORIGINAL_STAYS] = True
        if playlist_bound:
            more["playlist_bound"] = True
        return self._begin_write(item, recovery_root, run_id, operation_id, companions, more=more)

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
            item,
            recovery_root,
            run_id,
            operation_id,
            (),
            message="Confirmed audio leveling started.",
            more={"write_kind": "audio_leveling"},
        )

    def begin_copy_tags(
        self,
        copy: PathIdentity,
        *,
        copy_tags: Mapping[str, Any],
        recovery_root: Path,
        run_id: str,
        operation_id: str,
    ) -> ConversionWork | JournalEntry:
        """0.9.11: bind a copy of the Sound workshop to itself, so that it takes over what was
        corrected in its original (``application.sound_copies``): the same place, a verified copy of
        what it was, and an Undo. ``copy_tags`` goes into the journal as it is."""

        item = ConversionPreviewItem(
            copy.path,
            copy.path,
            "ready",
            enter_library=self._library_has(copy.path),
            source_identity=copy,
            retire_source=True,
            same_path_replacement=True,
        )
        return self._begin_write(
            item,
            recovery_root,
            run_id,
            operation_id,
            (),
            message="Confirmed copy update started.",
            more={"copy_tags": dict(copy_tags)},
        )

    def begin_split(
        self,
        original: PathIdentity,
        target: Path,
        *,
        part: Mapping[str, Any],
        recovery_root: Path,
        run_id: str,
        operation_id: str,
    ) -> ConversionWork | JournalEntry:
        """0.9.13: bind one new song to the album in one file that it is cut out of. The big file
        stays. ``part``: the album's id in this run, its number of songs, and this song's number."""

        return self._begin_write(
            ConversionPreviewItem(original.path, target, "ready", source_identity=original),
            recovery_root,
            run_id,
            operation_id,
            (),
            message="Confirmed split of an album in one file started.",
            more={SPLIT: dict(part), _ORIGINAL_STAYS: True},
        )

    def _begin_write(
        self,
        item: ConversionPreviewItem,
        recovery_root: Path,
        run_id: str,
        operation_id: str | None,
        companions: tuple[CompanionMove, ...],
        *,
        message: str = "Confirmed format conversion started.",
        more: Mapping[str, Any],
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
            original_stays=more.get(_ORIGINAL_STAYS) is True,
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
                    message,
                    {
                        "target": str(paths.target),
                        "recovery_root": str(recovery_root),
                        "backup": str(paths.backup),
                        "retire_source": item.retire_source,
                        "enter_library": item.enter_library,
                        "source_bytes": _source_bytes(original),
                        PRIOR_EVIDENCE: self._evidence(item.source, original),
                        **more,
                    },
                )
            )
        if self._is_begun_elsewhere(operation_id):
            self._add(operation_id, "FAILED", SOMEONE_ELSE)
            return self._entry(operation_id)
        return ConversionWork(operation_id, paths, original, item.audio, companions)

    def _is_begun_elsewhere(self, operation_id: str) -> bool:
        """0.9.11: whether another write that works now began this song before, to replace it or to
        make the same file. Each write notes its start before it looks, so one of two that begin at
        the same moment sees the other."""

        mine = self._entry(operation_id)
        others = journals_at_work(self._sessions, self._claims) - {mine.run_id}
        if not others:
            return False
        return any(
            other.state in {"STARTED", "STAGED"}
            and other.sequence < mine.sequence
            and (
                other.started["retire_source"] is True
                or mine.started["retire_source"] is True
                or other.started["target"] == mine.started["target"]
            )
            for other in self.journal.scope_entries([mine.scope], runs=others)
        )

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
            audio = codec.probe(backup)
            recipe = conversion_encoding(
                backup,
                stage,
                audio,
                options,
                source_sha256=work.original.sha256_hex,
                headroom_db=0.0 if work.audio is None else work.audio.headroom_db,
            )
            if recipe.plan != work.audio:
                raise ValueError("The source's audio format or conversion settings changed.")
            codec.encode(recipe, input_path=backup)
            apply_tags(backup, stage, recipe.plan)

            def verify() -> StageAudioProof:
                result = codec.verify(backup, stage, recipe)
                return StageAudioProof(
                    result.method,
                    result.output_pcm_sha256,
                    made_from=None if audio.lossless else conversion_mark(backup),
                )

            return verify

        return self.stage_prepared(work, prepare)

    def _make_destination(self, paths: _Paths) -> list[list[int]]:
        """Share proof across sibling workers so any Undo order can remove the last empty folder."""
        folder = paths.target.parent
        if paths.retire_source or folder == paths.source.parent:
            return []
        with self._directory_lock:
            missing: list[Path] = []
            for place in paths.target.parents:
                if place.exists():
                    break
                missing.append(place)
            for place in reversed(missing):
                _assert_no_reparse_components(place)
                try:
                    place.mkdir()
                except FileExistsError:
                    continue  # somebody else created it
                if identity := _directory_identity(place):
                    self._created[place] = identity
            proof = []
            for place in paths.target.parents:
                expected = self._created.get(place)
                if not expected or expected != _directory_identity(place):
                    break
                proof.append(expected)
            return proof

    def stage_prepared(self, work: ConversionWork, prepare: StagePreparation) -> ConversionStage:
        """Prepare from the exact backup and verify against stable staged bytes.

        0.9.11: a copy of the Sound workshop is made of the original itself, which stays. It has to
        be the same file before and after, byte for byte."""
        paths, original = work.paths, work.original
        folder_stat = None
        saving = False
        try:
            self._require_original(work)
            if (refusal := wavpack_path_change_refusal(paths.source)) is not None:
                raise ValueError(refusal)
            self._require_open_target(paths)
            if not paths.original_stays:
                saving = True
                paths.backup.parent.mkdir(parents=True, exist_ok=False)
                _copy_exact(paths.source, paths.backup, _bytes(original))
                saving = False
            created = self._make_destination(paths)
            _assert_no_reparse_components(paths.stage)
            paths.stage.parent.mkdir(mode=0o700)
            folder_stat = paths.stage.parent.lstat()
            verify = prepare(paths.read_from, paths.stage)
            _fsync_file(paths.stage)
            before_verification = capture_file_identity(paths.stage)
            verified = verify()
            # Identical decoded samples alone don't prove a tag edit. Bind the payload
            # comparison to these two exact files before publication, also for recovery.
            payload = None
            if (
                not paths.original_stays
                and work.audio is None
                and paths.replaced_in_place
                and verified.method == "identical_pcm"
            ):
                with suppress(*_CHECK_ERRORS):
                    original_audio = media_audio_payload_digest(paths.backup)
                    if original_audio == media_audio_payload_digest(paths.stage):
                        payload = original_audio.hex()
            sound = self._original_sound(paths.source) if paths.original_stays else None
            if paths.original_stays:
                self._require_original(work)
            elif not _matches_bytes(paths.backup, _bytes(original)):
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
                **({"created_folders": created} if created else {}),
            }
            if sound is not None:
                proof[_ORIGINAL_SOUND] = sound
            if verified.output_true_peak_dbtp is not None:
                proof["output_true_peak_dbtp"] = verified.output_true_peak_dbtp
            if payload:
                proof["audio_payload_sha256"] = payload
            if verified.made_from is not None:
                proof["made_from"] = verified.made_from
            if paths.target.suffix.casefold() == ".flac" and (stream := flac_stream(paths.stage)):
                # What the file says of its own audio: it stays when another program edits its
                # tags or moves it.
                proof["stream_md5"], proof["stream_seconds"] = stream
            return ConversionStage(work, proof)
        except (*_CHECK_ERRORS, *_ODD_VALUES) as error:
            for index in range(len(work.companions)):
                _clean_partial_stage(_companion_stage(paths, index), folder_stat)
            _clean_partial_stage(paths.stage, folder_stat)
            if drive_full(error):
                # Encoded output can be larger or smaller than the original.
                message = (
                    space_status(paths.recovery_root, original.size_bytes, backup=True)
                    if saving
                    else space_status(paths.target.parent)
                )
                return ConversionStage(work, None, message)
            return ConversionStage(work, None, _stage_error(error))

    def retag_prepared(self, stage: ConversionStage, prepare: StagePreparation) -> ConversionStage:
        """Bind separately verified metadata to an owned audio stage before publication."""
        proof = stage.proof
        paths = stage.work.paths
        if proof is None or stage.error:
            return stage
        current_stage = paths.stage
        tagged_stage = _tagged_stage(paths)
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
            if paths.original_stays:
                self._require_original(stage.work)  # the new file may be made of it once more
            if (payload := proof.get("audio_payload_sha256")) and media_audio_payload_digest(
                tagged_stage
            ).hex() != payload:
                raise ValueError("The verified audio stage changed before finishing its tags.")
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
        except (*_CHECK_ERRORS, *_ODD_VALUES) as error:
            _clean_partial_stage(tagged_stage, folder_stat)
            if drive_full(error):
                return ConversionStage(
                    stage.work, proof, space_status(paths.target.parent, proof["size"])
                )
            return ConversionStage(stage.work, proof, _stage_error(error))

    def with_ready_file(self, stage: ConversionStage, target: Path, data: bytes) -> ConversionStage:
        """0.9.11: a file of ready bytes that takes its place right after this song and leaves with
        its Undo: a cue sheet with the names of the new files. The caller gives it to the last of
        the songs that it names, right before that one is published. Refuses when the file can't be
        written; the song itself is as it was then."""

        proof, paths = stage.proof, stage.work.paths
        if proof is None or stage.error:
            raise ValueError(stage.error or "Only a song that was checked can take a file along.")
        if target.parent != paths.target.parent or target in {paths.target, paths.source}:
            raise ValueError("A file goes along only beside its new song.")
        _assert_no_reparse_components(target)
        if path_present(target):
            raise ValueError(f'A file is at "{target}" already.')
        along = [*proof["companions"]]
        staged = _companion_stage(paths, len(along))
        folder_stat = paths.stage.parent.lstat()
        try:
            _assert_no_reparse_components(staged)
            with staged.open("xb") as stream:
                stream.write(data)
            _fsync_file(staged)
            found = {"size": len(data), "sha256": sha256(data).hexdigest()}
            if not _matches_bytes(staged, found):
                raise ValueError(f'"{target.name}" could not be written.')
            attributes = checked_source_status(staged)
        except _CHECK_ERRORS:
            _clean_partial_stage(staged, folder_stat)
            raise
        written = {
            **found,
            "target": str(target),
            "device": attributes.st_dev,
            "inode": attributes.st_ino,
        }
        return replace(stage, proof={**proof, "companions": [*along, written]})

    def discard_prepared(
        self, stage: ConversionStage, reason: str, *, interrupted: bool = False
    ) -> JournalEntry:
        """Settle one prepared sibling when its verified batch cannot be published."""
        operation_id = stage.work.operation_id
        if event := self._stage_event(stage, "The file was held before publication."):
            self.journal.append(event)
        return self._settle_forward(
            self._entry(operation_id),
            reason=reason,
            settlement="interrupted" if interrupted else "failed",
        )

    def publish(
        self, stage: ConversionStage, *, playlist_batch: PlaylistUpdateBatch | None = None
    ) -> JournalEntry:
        """Publish one verified stage in preview order and record each checkpoint serially."""
        source = stage.work.paths.source
        try:
            with playlist_turn(playlist_batch is not None and playlist_batch.affects(source)):
                return self._publish(stage, playlist_batch)
        except PlaylistTurnTimeout as error:
            return self.discard_prepared(stage, conversion_error(error))

    def publish_split(self, stages: Sequence[ConversionStage]) -> tuple[JournalEntry, ...]:
        """0.9.13: give all songs of one album their places, or none of them.

        The caller has proven that they are the big file when they are joined. Each proof is noted
        before the first song gets its place, so a start after a stop knows every one of them."""

        first = self._entry(stages[0].work.operation_id)
        album = str(first.started[SPLIT]["album"])
        if any(stage.error or not stage.proof for stage in stages):
            raise ValueError("Only an album whose songs were all checked can be split.")
        events = [self._stage_event(stage, "The song passed its checks.") for stage in stages]
        self.journal.append_many([event for event in events if event is not None])
        for stage in stages:
            try:
                self._publish(stage, None, settles=False)
            except _CHECK_ERRORS as error:
                reason = f"{conversion_error(error)} {_SPLIT_STOPPED}"
                return self.settle_split(first.run_id, album, reason=reason)
        return self.split_entries(first.run_id, album)

    def split_entries(self, run_id: str, album: str) -> tuple[JournalEntry, ...]:
        """The songs of one album that this run splits, in the order they began."""

        return tuple(
            entry
            for entry in self.journal.run_entries(run_id)
            if (part := entry.started.get(SPLIT)) is not None and part.get("album") == album
        )

    def split_is_whole(self, entries: Sequence[JournalEntry]) -> bool:
        """Whether every one of these songs is at its place now, byte for byte as it was written."""

        return bool(entries) and all(
            entry.state == "COMMITTED" and _owns(_Paths.from_entry(entry).target, _proof(entry))
            for entry in entries
        )

    def settle_split(
        self,
        run_id: str,
        album: str,
        *,
        reason: str = f"{INTERRUPTED} {_SPLIT_STOPPED}",
        settlement: str = "interrupted",
    ) -> tuple[JournalEntry, ...]:
        """0.9.13: an album is split as a whole or not at all. When every song got its place, it is
        done. Else the songs that did go back to recovery, and only then the others are closed: as
        long as one of them is open, the next start knows that the album waits."""

        entries = [
            self.settle(entry)
            if entry.state == "STAGED"
            and _owned_identity(_Paths.from_entry(entry).target, _proof(entry)) is not None
            else entry
            for entry in self.split_entries(run_id, album)
        ]
        had_its_place = {"COMMITTED", "UNDO_STARTED", "UNDO_FAILED", "UNDONE"}
        songs = int(entries[0].started[SPLIT]["songs"]) if entries else 0
        if len(entries) != songs or any(entry.state not in had_its_place for entry in entries):
            for entry in reversed(entries):
                if entry.state in had_its_place - {"UNDONE"}:
                    # A song that somebody changed since stays, and its row says so.
                    with suppress(*_CHECK_ERRORS):
                        self.undo(entry.entry_id)
            for entry in entries:
                if entry.state in {"STARTED", "STAGED"}:
                    self._settle_forward(entry, reason=reason, settlement=settlement)
        return self.split_entries(run_id, album)

    def _settle_open_splits(self, open_entries: Iterable[JournalEntry]) -> set[str]:
        """The albums whose split stopped in the middle. Gives the songs that were decided here."""

        waiting = {
            (entry.run_id, str(part["album"]))
            for entry in open_entries
            if entry.state in {"STARTED", "STAGED"}
            and (part := entry.started.get(SPLIT)) is not None
        }
        decided: set[str] = set()
        for run_id, album in sorted(waiting):
            songs = self.split_entries(run_id, album)
            decided.update(entry.entry_id for entry in songs)
            if availability.drives_answer([(it.started, it.outcome) for it in songs]):
                self.settle_split(run_id, album)
        return decided

    def _publish(
        self,
        stage: ConversionStage,
        playlist_batch: PlaylistUpdateBatch | None,
        *,
        settles: bool = True,
    ) -> JournalEntry:
        """``settles`` False: a song that can't get its place is left to the caller."""

        paths = stage.work.paths
        original = stage.work.original
        operation_id = stage.work.operation_id
        proof = stage.proof
        if proof is None or stage.error:
            return self.discard_prepared(stage, stage.error or "Conversion staging failed.")
        swaps = PlaylistSwaps()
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
            source_stat = self._require_original(stage.work)
            visibility = visibility_at(paths.source)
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
            exact_files.keep_visibility(paths.target, visibility)
            identity = _owned_identity(paths.target, proof)
            if identity is None:
                raise ValueError("The published conversion could not be verified.")
            _publish_companions(paths, proof)
            self._settle_playlists(swaps, operation_id, paths, commit=True)
            # 0.9.10: first, or a stop right after the end is written leaves the folder for good.
            _remove_empty_stage_folder(paths.stage)
            self._add(
                operation_id,
                "COMMITTED",
                "The verified conversion is ready."
                if stage.work.audio is not None
                else leveling_result_text(proof.get("verification")),
                proof,
                verified_file=_published_snapshot(identity, proof),
            )
        except _CHECK_ERRORS as error:
            entry = self._entry(operation_id)
            if event is not None and entry.state == "STARTED":
                discard_prepared_playlist_swaps(swaps, operation_id)
                self.journal.append(event)
                entry = self._entry(operation_id)
            if not settles:
                raise
            return self._settle_forward(entry, reason=conversion_error(error))
        discard_prepared_playlist_swaps(swaps, operation_id)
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
        if state == "pending" and any(entry.state in _WAITING for entry in entries):
            return entries  # a drive doesn't answer: the album waits for it as a whole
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
        if entry.outcome.get(_ALBUM_COMPENSATION) is not None:
            raise ValueError("This write still needs its interrupted album recovery.")
        if entry.state in {"STAGED", "RECOVERY_REQUIRED", "UNDO_STARTED"}:
            entry = self._settle_for_undo(entry)
            if entry.state in {"FAILED", "UNDONE"}:
                return entry  # the original is at its place
        if entry.state not in {"COMMITTED", "UNDO_FAILED"}:
            raise ValueError("This conversion is unavailable for Undo.")
        if not availability.drives_answer(entry.started, entry.outcome, again=True):
            raise ValueError(_DRIVE_AWAY)
        paths = _Paths.from_entry(entry)
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(self._sessions, (paths.source, paths.target, paths.backup))
        entry = self._as_followed(entry)
        entry = _with_the_file_there(entry)
        now = self._now(entry, undo=True)
        # 0.9.10: the new version isn't lost when BeatNeat itself converted, removed or renamed it
        # since. With one name for both, an original that is back leaves no place for it.
        back = paths.replaced_in_place and now.old == "original"
        newer = (
            newer_song_change(self._sessions, (paths.target,), entry.started_at)
            if not back and (now.missed or now.moved is not None)
            else ""
        )
        if now.moved is not None or now.unsure is not None or now.last_one:
            if now.unsure is not None and not availability.drives_answer(
                [str(now.unsure)], again=True
            ):
                raise ValueError(_DRIVE_AWAY)
            if entry.state == "UNDO_FAILED":
                self._leave(entry)  # its row says how it was at the last try
            raise ValueError(newer or f"Undo changed nothing. {now.sentences(puts_back=False)}")
        if newer:
            raise ValueError(newer)
        saved_output = paths.backup.with_name(f"converted{paths.target.suffix}")
        if (
            check_capacity is not None
            and path_present(paths.target)
            and not path_present(saved_output)
        ):
            companion_sizes = [int(item["size"]) for item in entry.outcome.get("companions", ())]
            check_capacity(
                paths.recovery_root,
                1 + len(companion_sizes),
                int(entry.outcome["size"]) + sum(companion_sizes),
            )
        with navidrome_moves.move_intent(
            self._sessions,
            (paths.source,) if paths.retire_source and not paths.replaced_in_place else (),
        ):
            try:
                self._begin_undo(entry, paths, missed=now.missed)
            except _CHECK_ERRORS as error:
                if entry.started.get("playlist_bound") is not True:
                    raise
                raise ValueError(f"Conversion playlist Undo refused. {error}") from error
        return self._settle_undo(self._entry(operation_id))

    def _as_followed(self, entry: JournalEntry) -> JournalEntry:
        """0.9.11: a copy that took over a later correction of its original has other bytes than
        its first write left. BeatNeat wrote those too (``begin_copy_tags``), so the Undo of the
        copy takes that file as the new version. A copy that somebody else changed stays."""

        paths = _Paths.from_entry(entry)
        if not paths.original_stays:
            return entry
        updates = [
            update
            for update in self.journal.scope_entries([str(paths.target)])
            if update.state in {"COMMITTED", "UNDONE"}
            and (said := update.started.get("copy_tags")) is not None
            and said.get("made_by") == entry.entry_id
        ]
        if not updates:
            return entry
        last = max(updates, key=lambda update: update.last_sequence)
        wrote = _proof(last) if last.state == "COMMITTED" else last.started["source_bytes"]
        try:
            if not path_present(paths.target) or _owns(paths.target, _proof(entry)):
                return entry
            there = _matching_identity(paths.target, wrote)
            status = checked_source_status(paths.target)
        except _CHECK_ERRORS:
            return entry
        if there is None:
            return entry
        follows = {
            **_bytes(there),
            "modified_time_ns": there.modified_time_ns,
            "device": status.st_dev,
            "inode": status.st_ino,
            FOLLOWED: last.entry_id,
        }
        return replace(entry, outcome={**entry.outcome, **follows})

    def _begin_undo(self, entry: JournalEntry, paths: _Paths, *, missed: bool) -> None:
        """Note that an Undo starts, with what it prepared for the playlists."""

        event = NewJournalEvent(
            entry.entry_id,
            "UNDO_STARTED",
            entry.run_id,
            entry.scope,
            "Undo of the split started."
            if SPLIT in entry.started
            else "Undo of the conversion started.",
            {**_proof(entry), **({_MISSED: True} if missed else {})},
        )
        if entry.started.get("playlist_bound") is not True:
            self.journal.append(event)
            return
        swaps = self._undo_playlists(entry, paths)
        self.playlists.append(event, swaps, target=paths.target, recovery_root=paths.recovery_root)

    def _undo_playlists(self, entry: JournalEntry, paths: _Paths) -> PlaylistSwaps:
        """What an Undo writes in each playlist, prepared as they are now. 0.9.10: one that
        something else changed since stays as it is. One that BeatNeat changed since gets only
        this song's lines back."""

        forward = self.playlists.swaps(entry)
        free = partial(
            require_playlist_roots,
            forward.edits,
            self._sessions,
            require_resolved_removals=True,
            exclude_conversion_id=entry.entry_id,
        )
        try:
            free()
        except MetadataMutationError:
            if not self._settle_changed_meanwhile(entry.entry_id):
                raise
            free()
        discard_prepared_playlist_swaps(forward, entry.entry_id)
        note_undo_copies(self._sessions, entry.entry_id)
        return prepare_undo_again(
            forward.edits,
            self.playlists.swaps(entry, undo=True, required=False),
            paths.backup.parent,
            entry.entry_id,
            shared_lines=partial(self.playlists.require_newest, entry.entry_id),
            own_lines=(paths.target, paths.source),
        )

    def _settle_changed_meanwhile(self, exclude: str) -> bool:
        """0.9.10: a conversion whose song another program saved meanwhile, as 0.9.9 left it, holds
        its playlists for nothing. It ends now, as with the next start. False: there was none."""

        found = [
            entry
            for entry in held_entries(self._sessions, self.journal, 5_000)
            if entry.entry_id != exclude
            and entry.state == "RECOVERY_REQUIRED"
            and entry.outcome.get(_ALBUM_COMPENSATION) is None
            and availability.drives_answer(entry.started, entry.outcome)
            and self._now(entry).changed_meanwhile
        ]
        return any([self.settle(entry).state == "FAILED" for entry in found])

    def _clear_unrecorded_copies(self) -> None:
        """0.9.10: an Undo stopped after it had prepared its playlists and before its journal said
        so. Nothing else had changed yet. Its copies go; a file that it did not write stays."""

        for operation_id in noted_undo_copies(self._sessions):
            entry = self.journal.entry(operation_id)
            if entry is None or not availability.drives_answer(entry.started, entry.outcome):
                continue
            with suppress(*_CHECK_ERRORS):
                paths = _Paths.from_entry(entry)
                clear_undo_copies(
                    self.playlists.swaps(entry).edits,
                    self.playlists.swaps(entry, undo=True, required=False),
                    paths.backup.parent,
                    operation_id,
                    shared_lines=partial(self.playlists.require_newest, operation_id),
                    own_lines=(paths.target, paths.source),
                )
                with self._sessions.begin() as session:
                    forget_undo_copies(session, operation_id)

    def recover_pending(self, memo: RecoveryMemo | None = None) -> int:
        last = self.journal.entries(newest_entries(self._sessions, _LAST_EVENTS))
        examined = self._recover_pending(memo)
        self.clear_hidden(last, of_others=True)
        return examined

    def clear_hidden(self, entries: Iterable[JournalEntry], *, of_others: bool = False) -> None:
        """0.9.11: what a stopped write or Undo left in hidden places, and no entry waits for:
        the empty folder of a new file that has its place, and copies of a playlist that were
        prepared and not noted yet, or not taken away yet. Each copy has the id of its song's
        entry in its name. Only the folders and playlists of the last songs are looked at.
        ``of_others``: also copies of other songs beside these playlists. Only a start takes them
        away: later, an Undo that prepares its copies right now can own them."""

        last = sorted(entries, key=lambda entry: entry.last_sequence)[-_LAST_SONGS:]
        for entry in last:
            with suppress(*_CHECK_ERRORS):
                if entry.state in _ENDED and availability.drives_answer(entry.started):
                    _remove_empty_stage_folder(_Paths.from_entry(entry).stage)
        bound = [entry for entry in last if entry.started.get("playlist_bound") is True]
        own = {entry.entry_id for entry in last}
        # A prepared Undo still has its own check. If that check refused a copy
        # (or could not read it), a matching filename cannot authorize moving it.
        waiting = set(noted_undo_copies(self._sessions))
        folders = {
            path.parent
            for run_id in {entry.run_id for entry in bound}
            for path in planned_playlists(self._sessions, run_id)
        }
        for folder in sorted(folders):
            if not availability.drives_answer(folders=(folder,)):
                continue
            with suppress(*_CHECK_ERRORS):
                for path in sorted(folder.iterdir()):
                    named = _PLAYLIST_COPY.fullmatch(path.name)
                    if named and named[1] not in waiting and (of_others or named[1] in own):
                        with suppress(*_CHECK_ERRORS):
                            self._clear_playlist_copy(path, named[1])

    def settle_left_folder(self, folder: Path) -> bool:
        """0.9.12: the hidden folder of a conversion that ended long ago, or that went along when
        its album moved. What BeatNeat made in there goes to the recovery folder and nothing is
        deleted; a file of somebody else keeps all of it (ValueError). True as well while the
        conversion is open: its own entry says what waits. False: no entry has this id."""

        entry = self.journal.entry(work_folder_id(folder.name) or "")
        if entry is None or folder.name != f"{_STAGE_FOLDER}{entry.entry_id}":
            return False
        if entry.state in _ENDED:
            paths = _Paths.from_entry(entry)
            place = replace(paths, stage=folder / paths.stage.name)
            _set_unfinished_aside(place, entry.entry_id, self._sessions)
        return True

    def _clear_playlist_copy(self, path: Path, operation_id: str) -> None:
        entry = self.journal.entry(operation_id)
        if entry is None or entry.state not in _ENDED:
            return
        for undo in (False, True):
            discard_prepared_playlist_swaps(
                self.playlists.swaps(entry, undo=undo, required=False), operation_id
            )
        if path_present(path):  # it was not noted: nobody knows if it is whole
            _set_aside(_Paths.from_entry(entry), path, operation_id)

    def _recover_pending(self, memo: RecoveryMemo | None) -> int:
        album_receipts: set[str] = set()
        for batch in self.album_store.pending_albums():
            album_receipts.update(batch.operation_ids)
            # 0.8.67: judged when every drive the album names is there, as each entry below.
            if availability.drives_answer(
                [(entry.started, entry.outcome) for entry in map(self._entry, batch.operation_ids)]
            ):
                self.settle_leveling_album(batch.album_id)
        examined = len(album_receipts)
        self._clear_unrecorded_copies()
        still_open: set[str] = set()
        heads = self.journal.head_entries((*_WAITING, *_HELD))
        # 0.9.13: before the single songs, or a split would end with some songs of an album.
        split = self._settle_open_splits(heads)
        examined += len(split)
        for entry in heads:
            if entry.entry_id in split:
                still_open.add(entry.entry_id)
                continue
            waits = (
                entry.entry_id in album_receipts
                or entry.outcome.get(_ALBUM_COMPENSATION) is not None
                or not availability.drives_answer(entry.started, entry.outcome)
            )
            if not waits and entry.state in _HELD and self._stays(entry, memo):
                continue
            still_open.add(entry.entry_id)
            if not waits:
                self.settle(entry)
                examined += 1
        discard_failed_undo_copies(self._sessions, still_open)
        return examined

    def settle_before_going_on(self, entry: JournalEntry) -> JournalEntry:
        """0.9.10: what a run that goes on does with a file that the one before it left: what each
        start does. A failed Undo that changed nothing isn't asked again, and a song that the
        person took away stays away."""

        self.require_drives((entry,))
        if entry.state in _HELD and self._stays(entry, None):
            return self._entry(entry.entry_id)
        settled = self.settle(entry)
        if settled.state in _WAITING:  # the drive went away meanwhile
            raise ValueError(_DRIVE_AWAY)
        return settled

    @staticmethod
    def is_in_the_middle(entry: JournalEntry) -> bool:
        """0.9.10: whether :meth:`settle` still decides if the file is converted or taken back."""

        return entry.state in _WAITING

    @staticmethod
    def require_drives(entries: Iterable[JournalEntry], places: Iterable[Path] = ()) -> None:
        """0.9.10: refuse while a drive of the files that wait to be settled, or of ``places``,
        doesn't answer."""

        wanted: list[object] = [
            (entry.started, entry.outcome) for entry in entries if entry.state in _WAITING
        ]
        wanted += places
        if wanted and not availability.drives_answer(wanted, again=True):
            raise ValueError(_DRIVE_AWAY)

    def settle(self, entry: JournalEntry, *, for_undo: bool = False) -> JournalEntry:
        """One conversion as its files stand: what a stopped program or a drive that went away left
        in the middle is finished or taken back. Each start does it, and a run that goes on. While
        a drive doesn't answer, the entry stays as it is."""

        if entry.state not in (*_WAITING, *_HELD) or not availability.drives_answer(
            entry.started, entry.outcome, again=True
        ):
            return entry
        if entry.state in {"UNDO_STARTED", "UNDO_FAILED"}:
            return self._settle_undo(entry)
        return self._settle_forward(
            entry,
            reason=ORIGINAL_BACK
            if for_undo and entry.started["retire_source"] is True
            else UNTOUCHED
            if for_undo
            else INTERRUPTED,
            settlement="cancelled" if for_undo else "interrupted",
        )

    def _settle_for_undo(self, entry: JournalEntry) -> JournalEntry:
        """The person asks for the original of a conversion that is not finished: settle it first.
        What still can't be settled says where the original is."""

        if active_runs(self._sessions, (entry.run_id,)):
            raise ValueError("This conversion is still running. Undo it when it has finished.")
        # 0.9.10: with a reason of its own, so that Continue leaves this file as it is now.
        settled = self.settle(entry, for_undo=True)
        if settled.state in {"STAGED", "RECOVERY_REQUIRED", "UNDO_STARTED"}:
            raise ValueError(what_it_says(settled))
        return settled

    def _stays(self, entry: JournalEntry, memo: RecoveryMemo | None) -> bool:
        """0.9.9: whether an entry that an earlier start could not settle is left as it is: another
        file has the place, or only the person can know why the song is gone. Its row then says
        where the original is."""

        name = ("format_conversion", entry.entry_id)
        if memo is not None:
            try:
                if memo.unchanged(*name, memo.fingerprint(self._judged(entry))):
                    return True
            except _CHECK_ERRORS:
                return True  # a file can't be read now: the next start looks again
        now = self._now(entry)
        if "unread" in (now.new, now.old) or now.unsure is not None:
            return True
        left = self._left_alone(entry, now)
        if left is None:
            return False
        if left and not self._leave(entry, puts_back=left != _TAKEN):
            return True
        if memo is not None:
            with suppress(*_CHECK_ERRORS):
                judged = self._judged(self._entry(entry.entry_id))
                memo.remember(*name, memo.fingerprint(judged))
        return True

    def _left_alone(self, entry: JournalEntry, now: _Now) -> str | None:
        """Whether BeatNeat leaves this entry alone: None when it can settle it, "" when its row is
        right (a refused Undo whose song is there), else how its row has to be written again."""

        paths = now.paths
        if not now.proof:
            return None
        if (now.new == "new" and not now.undo) or now.changed_meanwhile:
            return None
        if entry.outcome.get(_CHANGED_MEANWHILE) is True:
            return None
        if now.stays:
            wrong = any(entry.outcome.get(said) for said in (SONG_AWAY, _NOW_AT, UNREAD))
            back = entry.outcome.get(ORIGINAL_GONE) and now.backup == "original"
            return "again" if wrong or back or now.moved or not now.undo else ""
        if now.new == "other":
            free = paths.retire_source and not now.old and not now.undo and now.stage == "new"
            return None if free else "again"
        if not paths.retire_source or now.old == "original":
            return None
        if now.old:
            return "again"
        # Neither file is there. BeatNeat puts the song back only when it took it away itself: the
        # new file still waits in its hidden folder, or the Undo left a trace.
        if now.undo:
            its_own = (
                entry.outcome.get(SONG_AWAY) is True
                or now.hidden == "original"
                # The row of 0.9.8 doesn't say who took it. Later ones do, or that it was there.
                or (
                    not (entry.outcome.get(NEW_STAYS) or entry.outcome.get(SONG_AWAY))
                    and self._library_has(paths.target)
                )
            )
        else:
            its_own = now.stage == "new"
        return None if its_own else _TAKEN

    def _now(self, entry: JournalEntry, *, undo: bool | None = None) -> _Now:
        return _Now(
            entry, partial(self._new_place, entry), partial(self._old_place, entry), undo=undo
        )

    def _old_places(self, entry: JournalEntry) -> list[Path]:
        """0.9.9: where an original that its conversion kept can be: at its place, and where a
        rename of BeatNeat took it. Any file there can be another song."""

        paths = _Paths.from_entry(entry)
        with self._sessions() as session:
            renamed = places_since(session, paths.source, entry.started_at)
        return [place for place in (paths.source, *renamed) if place != paths.target]

    def _old_place(self, entry: JournalEntry) -> tuple[Path | None, Path | None]:
        """0.9.9: where the original is that its conversion kept: a file that holds the bytes that
        the conversion began with, or their sound with other tags. The second path is a file that
        can't be read now: only a later look can tell."""

        backup, original = _Paths.from_entry(entry).backup, entry.started["source_bytes"]
        noted = entry.outcome.get(_ORIGINAL_SOUND)
        with suppress(*_CHECK_ERRORS):
            if self._is_kept_open(Path(entry.scope), (original["size"], original["sha256"])):
                return Path(entry.scope), None
        unsure = None
        for place in self._old_places(entry):
            try:
                if path_present(place):
                    if _matches_bytes(place, original) or _same_sound(
                        place, backup, original, noted
                    ):
                        return place, None
                    continue
                away = not availability.drives_answer([str(place)], again=True)
            except _CHECK_ERRORS:
                away = True
            if away:
                unsure = unsure or place
        return None, unsure

    def _places(self, entry: JournalEntry) -> dict[Path, bool]:
        """0.9.9: the files that may be the new version when it left its place: those that BeatNeat
        renamed from there (True), and those of its size that the Library found since the
        conversion. Any of them can be another song."""

        proof, paths = _proof(entry), _Paths.from_entry(entry)
        if not proof:
            return {}
        with self._sessions() as session:
            renamed = places_since(session, paths.target, entry.started_at)
            found = found_since(session, int(proof["size"]), entry.started_at)
        places = dict.fromkeys(renamed, True)
        for place in found:
            places.setdefault(place, False)
        places.pop(paths.source, None)
        return places

    def _has_twin(self, entry: JournalEntry) -> bool:
        if _proof(entry)["sha256"] == entry.started["source_bytes"]["sha256"]:
            return True  # 0.9.11: a copy that was made byte for byte, so its original is one
        with self._sessions() as session:
            return has_twin(session, entry.entry_id, str(_proof(entry)["sha256"]))

    def _new_place(self, entry: JournalEntry) -> tuple[Path | None, Path | None]:
        """0.9.9: where the new version is when it left its place: a file that holds the bytes that
        BeatNeat wrote, read now. If another conversion wrote them as well, only the file itself
        counts: a copy may be the other one's. The second path is a file that BeatNeat renamed and
        that can't be read now: only a later look can tell."""

        proof, unsure = _proof(entry), None
        for place, renamed in self._places(entry).items():
            try:
                if path_present(place):
                    if (
                        place.lstat().st_size == proof["size"]
                        and _matches_bytes(place, proof)
                        and (_is_the_file(place, proof) or not self._has_twin(entry))
                    ):
                        return place, None
                    continue
                away = not availability.drives_answer([str(place)], again=True)
            except _CHECK_ERRORS:
                away = True
            if away and renamed:
                unsure = unsure or place
        return None, unsure

    def _beside(self, entry: JournalEntry, paths: _Paths, proof: dict[str, Any]) -> Path | None:
        """0.9.10: another program renamed the new version and the Library has not seen it yet:
        the file of its folder that holds the bytes that BeatNeat wrote, read now."""

        with suppress(OSError):
            for place in sorted(paths.target.parent.iterdir()):
                with suppress(*_CHECK_ERRORS):
                    if (
                        place not in {paths.target, paths.source}
                        and not place.name.startswith(".")
                        and place.lstat().st_size == proof["size"]
                        and _matches_bytes(place, proof)
                        and (_is_the_file(place, proof) or not self._has_twin(entry))
                    ):
                        return place
        return None

    def _judged(self, entry: JournalEntry) -> tuple[SimpleNamespace]:
        """What decides about an entry, as the memo of the recovery reads it: no file is read."""

        paths = _Paths.from_entry(entry)
        # As in _Now._elsewhere, a file still at its own name cannot have moved.
        # The target itself is always part of the fingerprint.
        places = {} if _same_file(paths.target, _proof(entry)) else self._places(entry)
        may_be = any(path_present(p) and p.lstat().st_size == _proof(entry)["size"] for p in places)
        return (
            SimpleNamespace(
                sequence=(entry.last_sequence, may_be and self._has_twin(entry), "copy"),
                event_type=entry.state,
                payload={
                    "source_path": str(paths.source),
                    "target_path": str(paths.target),
                    "stage_path": str(paths.stage),
                    "backup_path": str(paths.backup),
                    "restore_path": str(_staged_original(paths, entry.entry_id)),
                    "new_path": [str(place) for place in places],
                    "old_path": []
                    if paths.retire_source
                    else [str(place) for place in self._old_places(entry)],
                },
            ),
        )

    def _library_has(self, path: Path) -> bool:
        """Whether the Library still lists a file here. A Rename, a removal and an Undo that
        finished take its row away; a scan that misses the file only marks it."""

        with self._sessions() as session:
            row = InventoryRepository(session).get_by_path(path)
        return row is not None and (
            row.status != "unavailable" or row.error_message == MISSING_FROM_SCAN_REASON
        )

    def original_identity(self, entry: JournalEntry) -> PathIdentity | None:
        """The original at its place, when it holds exactly the bytes its conversion began with."""

        try:
            return _matching_identity(Path(entry.scope), entry.started["source_bytes"])
        except _CHECK_ERRORS:
            return None  # the conversion looks at the file again, and says what is wrong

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
        if _Paths.from_entry(entry) != work.paths or entry.started["source_bytes"] != _source_bytes(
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
            if (now := self._now(entry)).moved is not None or now.unsure is not None:
                raise _AsItStands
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
                if not source_is_original:
                    _stage_original(paths, entry.entry_id, original)
                _remove_verified_source(
                    paths.target, identity, attributes, operation_id=entry.entry_id
                )
            restored = (
                _matching_identity(paths.source, original)
                if path_present(paths.source)
                else _restore(paths, entry.entry_id, original)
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
            _discard_staged_original(paths, entry.entry_id, original, proof)
            self._leave(entry, error)
        return self._entry(entry.entry_id)

    def _leave(
        self, entry: JournalEntry, error: Exception | None = None, *, puts_back: bool = True
    ) -> bool:
        """What can't be settled now. While a drive doesn't answer, a missing file proves nothing:
        the entry stays open for the next start. Otherwise its row says why, what is really there
        now, and what to do. Each start looks at it again (:meth:`recover_pending`); False when it
        has to, because not every file could be read."""

        if not availability.drives_answer(entry.started, entry.outcome, again=True):
            return False
        now, details = self._now(entry), _proof(entry)
        if now.unsure is not None:
            return False
        puts_back = puts_back and (now.undo or now.stage == "new")
        where = now.sentences(puts_back=puts_back)
        if entry.outcome.get(_ALBUM_COMPENSATION) is not None:
            what = "The interrupted album needs recovery."
        elif now.undo:
            what = "Undo changed nothing." if now.stays else "Undo could not finish."
        elif now.new == "copy":
            # Report the copy without adopting its new file identity.
            what = ""
        else:
            what = f"The {now.change} needs recovery."
        if entry.outcome.get(_ALBUM_COMPENSATION) is None:
            if now.undo and now.away:
                details[SONG_AWAY] = True if puts_back else _TAKEN
            if now.stays and (now.undo or now.new == "copy" or now.changed or now.moved):
                details[NEW_STAYS] = True
            if now.moved is not None:
                details[_NOW_AT] = str(now.moved)
            elif not now.new and now.seen:
                details[_MISSED] = True
            if now.gone:
                details[ORIGINAL_GONE] = True
            if now.unread:
                details[UNREAD] = True
        state = "UNDO_FAILED" if now.undo else "RECOVERY_REQUIRED"
        if now.undo and now.changed and "modified_time_ns" in details:
            # Keep the checked output separate from the original, even for an in-place write.
            # A legacy or incomplete receipt still has its ordinary recovery advice.
            with suppress(KeyError, TypeError, ValueError):
                self.changed_outputs[entry.entry_id] = PathIdentity(
                    now.paths.target,
                    details["size"],
                    details["modified_time_ns"],
                    details["sha256"],
                )
        why = conversion_error(error) if error else ""
        message = " ".join(f"{what} {why} {where}".split())[:4096]
        head = self._entry(entry.entry_id)
        same = head.message == message or (
            bool(what) and error is None and head.message.endswith(" ".join(where.split()))
        )
        if not same or (head.state, head.outcome) != (state, details):
            self._add(entry.entry_id, state, message, details)
        return not now.unread

    def _go_on(self, entry: JournalEntry, state: str, paths: _Paths, swaps: PlaylistSwaps) -> None:
        """An entry that an earlier start left is settled now: its files are. The journal goes on
        from the step where it stopped, with the same playlist files."""

        if entry.state not in _HELD:
            return
        event = NewJournalEvent(
            entry.entry_id, state, entry.run_id, entry.scope, "BeatNeat went on.", _proof(entry)
        )
        if entry.started.get("playlist_bound") is True:
            self.playlists.append(
                event, swaps, target=paths.target, recovery_root=paths.recovery_root
            )
        else:
            self.journal.append(event)

    def _look_again(self, entry: JournalEntry) -> None:
        """Before a missing file counts as gone: Windows says so of a drive that went away, too."""

        if not availability.drives_answer(entry.started, entry.outcome, again=True):
            raise ValueError(_DRIVE_AWAY)

    def _settle_forward(
        self, entry: JournalEntry, *, reason: str, settlement: str = "failed"
    ) -> JournalEntry:
        paths, proof = _Paths.from_entry(entry), _proof(entry)
        source_bytes = entry.started["source_bytes"]
        swaps = PlaylistSwaps()
        identity, original_there, now = None, False, self._now(entry)
        restored: PathIdentity | None = None
        # What is at the song's place now, or that nothing is, is the person's choice then.
        changed = entry.outcome.get(_CHANGED_MEANWHILE) is True
        try:
            if proof:
                swaps = self.playlists.swaps(entry, required=False)
                identity = _owned_identity(paths.target, proof)
                changed = identity is None and (changed or now.changed_meanwhile)
                moved = now.moved is not None or now.unsure is not None
                if identity is None and not changed and moved:
                    raise _AsItStands
                if identity is None and not changed:
                    original_there = _matches_bytes(paths.source, source_bytes)
                    if not original_there and now.only_the_new_one:
                        self._look_again(entry)
                        _publish_without_replace(paths.stage, paths.target)
                        identity = _owned_identity(paths.target, proof)
            if proof and identity is not None:
                # The checked new file is at its place: that is the end, whatever else is there.
                done, said = self._now(entry).finished()
                if entry.started.get("playlist_bound") is True and not swaps:
                    raise ValueError("The conversion lacks its exact playlist publication proof.")
                _publish_companions(paths, proof)
                self._settle_playlists(swaps, entry.entry_id, paths, commit=True)
                _clean_verified_stage(paths.stage, proof, entry.entry_id)
                _discard_staged_original(paths, entry.entry_id, source_bytes, proof)
                self._go_on(entry, "STAGED", paths, swaps)
                self._add(
                    entry.entry_id,
                    "COMMITTED",
                    done,
                    {**proof, **said},
                    verified_file=_published_snapshot(identity, proof),
                )
                discard_prepared_playlist_swaps(swaps, entry.entry_id)
                return self._entry(entry.entry_id)
            if proof:
                if not paths.replaced_in_place and path_present(paths.target) and now.stays:
                    raise _AsItStands  # the new version was changed since: it is the song now
                there, published = path_present(paths.source), not path_present(paths.stage)
                if there and not paths.retire_source:
                    there = now.kept[0] is not None  # another song can be there
                if changed:
                    settlement = "changed"
                    reason = now.not_done()
                    if entry.outcome.get(_CHANGED_MEANWHILE) is not True:
                        # The next start goes on with this, also when the new file is gone by then.
                        said = {**proof, _CHANGED_MEANWHILE: True}
                        self._add(entry.entry_id, "RECOVERY_REQUIRED", reason, said)
                elif published and (not there or path_present(paths.stage.parent)):
                    settlement = "missing"
                    reason = f"{reason} {_ELSEWHERE}"
                if changed:
                    pass
                elif there:
                    if paths.retire_source and not original_there:
                        raise _AsItStands
                elif not now.whole and (paths.retire_source or not published):
                    raise _AsItStands  # the only whole file there is stays where it is
                elif paths.retire_source:
                    restored = _restore(paths, entry.entry_id, source_bytes)
                for index, companion in enumerate(proof.get("companions", ())):
                    target = Path(companion["target"])
                    if _owns(target, companion):
                        raise ValueError("A published companion needs recovery with its track.")
                    _clean_verified_stage(_companion_stage(paths, index), companion, entry.entry_id)
                _clean_verified_stage(paths.stage, proof, entry.entry_id)
                _discard_staged_original(
                    paths, entry.entry_id, source_bytes, proof, stays_out=changed
                )
            else:
                _set_unfinished_aside(paths, entry.entry_id, self._sessions)
                if settlement == "cancelled":
                    reason = UNTOUCHED
            if not changed:  # else the new file never had its name, so no playlist was touched
                self._settle_playlists(swaps, entry.entry_id, paths, commit=False)
            self._look_again(entry)
            # The playlists are as they were. 0.9.10: their copies go first, so that a stop here
            # leaves none.
            discard_prepared_playlist_swaps(swaps, entry.entry_id)
            deleted = now.deleted()
            self._add(
                entry.entry_id,
                "FAILED",
                f"{reason}{deleted}",
                {"settlement": now.kept_source_problem or settlement},
                verified_file=restored,
            )
        except _CHECK_ERRORS as error:
            self._leave(entry, error)
        return self._entry(entry.entry_id)

    def _settle_undo(self, entry: JournalEntry) -> JournalEntry:
        paths = _Paths.from_entry(entry)
        proof = _proof(entry)
        original = entry.started["source_bytes"]
        saved_output = paths.backup.with_name(f"converted{paths.target.suffix}")
        prepared, anew = PlaylistSwaps(), False
        try:
            prepared = self.playlists.swaps(entry, undo=True)
            if entry.state == "UNDO_FAILED" and not playlists_still_prepared(prepared):
                # 0.9.10: a failed Undo doesn't hold its playlists, so they may have changed since.
                prepared, anew = self._undo_playlists(entry, paths), True
            swaps = leave_changed_playlists(prepared)
            target_is_output = _owns(paths.target, proof)
            restored = None
            if (
                paths.retire_source
                and path_present(paths.source)
                and not (paths.replaced_in_place and target_is_output)
                and (restored := _matching_identity(paths.source, original)) is None
            ):
                raise _AsItStands
            # 0.9.9: when the person deleted the new file, nothing stands in the original's place.
            gone, now = not path_present(paths.target), self._now(entry)
            if now.moved is not None or now.unsure is not None or now.last_one:
                raise _AsItStands
            left_over: dict[str, Any] = {}
            if now.missed:
                beside = self._beside(entry, paths, proof)
                left_over = {_MISSED: True, **({_LEFT_AT: str(beside)} if beside else {})}
            undone = "The split was undone." if SPLIT in entry.started else _UNDONE
            done = " ".join(filter(None, (undone, _left_over_words(left_over))))
            if not (gone or target_is_output or (paths.replaced_in_place and restored)):
                raise _AsItStands
            # The new file only goes while the copy in recovery is whole. Once it is gone, that copy
            # isn't needed when the original is back, stays out, or waits hidden beside its place.
            finished = (gone or paths.replaced_in_place) and (restored or not paths.retire_source)
            staged = _staged_original(paths, entry.entry_id)
            if paths.original_stays:
                # The original is there: ``last_one`` has just looked. The recovery folder takes the
                # new file, and it was not needed before.
                paths.backup.parent.mkdir(parents=True, exist_ok=True)
            elif not (
                finished
                or (gone and _matches_bytes(staged, original))
                or _matches_bytes(paths.backup, original)
            ):
                raise ValueError("The verified original recovery copy is unavailable.")
            _prepare_companion_undo(paths, proof)
            visibility = visibility_at(paths.target) if target_is_output else 0
            if target_is_output:
                for swap in leave_changed_playlists(swaps):
                    require_prepared_playlist_swap(swap)
                attributes = checked_source_status(paths.target)
                identity = capture_file_identity(paths.target)
                if not _owns(paths.target, proof):
                    raise ValueError("The converted file changed before Undo.")
                _save_new_file(paths.target, saved_output, proof)
                if paths.retire_source and restored is None:
                    _stage_original(paths, entry.entry_id, original)
                    if not paths.replaced_in_place and path_present(paths.source):
                        raise _AsItStands  # it came while the original was copied: the song stays
                _remove_verified_source(
                    paths.target, identity, attributes, operation_id=entry.entry_id
                )
            if paths.retire_source and restored is None:
                # A file that another program wrote there meanwhile is never replaced.
                restored = _restore(paths, entry.entry_id, original)
                exact_files.keep_visibility(paths.source, visibility)
            _retire_companions(paths, proof, entry.entry_id)
            swaps = leave_changed_playlists(swaps)
            for swap in swaps:
                require_own_lines_stage(
                    swap,
                    (paths.target, paths.source),
                    paths.backup.parent,
                    partial(self.playlists.require_newest, entry.entry_id),
                )
            if anew:  # recorded before the first of them changes
                self._go_on(entry, "UNDO_STARTED", paths, prepared)
            self._settle_playlists(swaps, entry.entry_id, paths, commit=True)
            _discard_staged_original(paths, entry.entry_id, original, proof)
            self._look_again(entry)
            if not anew:
                self._go_on(entry, "UNDO_STARTED", paths, prepared)
            left = [each.record() for each in swaps.named]
            left_said = playlists_left_sentences(swaps.named)
            self._add(
                entry.entry_id,
                "UNDONE",
                " ".join(part for part in (f"{done}{now.deleted()}", left_said) if part),
                {**proof, **left_over, **({PLAYLISTS_LEFT: left} if left else {})},
                verified_file=restored,
                removed_output=identity
                if target_is_output and not paths.replaced_in_place
                else None,
            )
            discard_prepared_playlist_swaps(prepared, entry.entry_id)
            _remove_created_folders(paths, proof)
        except _CHECK_ERRORS as error:
            _discard_staged_original(paths, entry.entry_id, original, proof)
            self._leave(entry, error)
            left_as = self._entry(entry.entry_id)
            if left_as.state == "UNDO_FAILED" and (
                anew
                or left_as.outcome.get(NEW_STAYS) is True
                or left_as.outcome.get(SONG_AWAY) == _TAKEN
            ):
                discard_settled_copies(prepared, entry.entry_id)
        return self._entry(entry.entry_id)

    def _settle_playlists(
        self, swaps: tuple[PlaylistSwap, ...], operation_id: str, paths: _Paths, *, commit: bool
    ) -> None:
        if swaps and not settle_or_keep(
            self._sessions, swaps, operation_id, backups=paths.backup.parent, commit=commit
        ):
            raise CompanionFileError("The exact conversion playlist update needs recovery.")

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
        removed_output: PathIdentity | None = None,
    ) -> None:
        entry = self._entry(operation_id)
        event = NewJournalEvent(operation_id, state, entry.run_id, entry.scope, message, details)
        if (verified_file is None and removed_output is None) or entry.started.get(
            "enter_library"
        ) is not True:
            self.journal.append(event)
            return

        def project(session: Session) -> None:
            inventory = InventoryRepository(session)
            # Retire only the snapshot we just verified and removed. A missed output,
            # a replay, or a new occupant of this path conveys no such authority.
            if removed_output is not None and not path_present(removed_output.path):
                row = inventory.get_by_path(removed_output.path)
                if row and (row.size_bytes, row.modified_time_ns) == (
                    removed_output.size_bytes,
                    removed_output.modified_time_ns,
                ):
                    inventory.mark_source_unavailable(
                        path=removed_output.path, reason="format_conversion_undone"
                    )
            if verified_file is None:
                return
            in_place = _Paths.from_entry(entry).replaced_in_place
            proof = details or {}
            tags = (
                in_place
                and entry.started.get("write_kind") == "audio_leveling"
                and proof.get("verification") == "identical_pcm"
                and proof.get("audio_payload_sha256")
            )
            if state in {"UNDONE", "FAILED"}:
                # The original is back, proven by its checksum.
                inventory.project_restored_file(
                    path=verified_file.path,
                    size_bytes=verified_file.size_bytes,
                    modified_time_ns=verified_file.modified_time_ns,
                    evidence=entry.started.get(PRIOR_EVIDENCE),
                    converted_output=(entry.outcome["size"], entry.outcome["modified_time_ns"])
                    if state == "UNDONE"
                    and in_place
                    and "modified_time_ns" in entry.outcome
                    and "size" in entry.outcome
                    else None,
                    tag_hashes=(proof["sha256"], verified_file.sha256_hex) if tags else None,
                )
                return
            inventory.project_verified_scan_identity(
                path=verified_file.path,
                size_bytes=verified_file.size_bytes,
                modified_time_ns=verified_file.modified_time_ns,
                in_place_before=entry.started.get(PRIOR_EVIDENCE) if in_place else None,
                tag_hashes=(entry.started["source_bytes"]["sha256"], verified_file.sha256_hex)
                if tags
                else None,
            )

        self.journal.append(event, project=project)

    def _evidence(self, path: Path, original: PathIdentity) -> dict[str, object]:
        with self._sessions() as session:
            known = InventoryRepository(session).identification_evidence(path)
        if (known.get("size_bytes"), known.get("modified_time_ns")) != (
            original.size_bytes,
            original.modified_time_ns,
        ):
            return {}
        return known


def _companion_stage(paths: _Paths, index: int) -> Path:
    return paths.stage.parent / f"{_COMPANION}{index}"


def _tagged_stage(paths: _Paths) -> Path:
    return paths.stage.with_name(f"leveling-tags{paths.stage.suffix}")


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
        if path_present(target):
            if not _owns(target, companion):
                raise ValueError("A converted companion changed after publication.")
            _save_new_file(target, saved, companion)
        elif path_present(saved) and not _matches_bytes(saved, companion):
            raise ValueError("The converted companion recovery copy did not verify.")
        # 0.9.9: neither file is there when it was deleted since. It was a copy, and its original
        # stayed.


def _save_new_file(path: Path, saved: Path, proof: dict[str, Any]) -> None:
    """The checked copy of a new file in the recovery folder, before an Undo takes that file away.

    0.9.11: an Undo that ended in the middle of this copy left a part of it. The part gets a name of
    its own there and nothing is deleted. Before, it refused every later Undo."""

    if path_present(saved) and not _matches_bytes(saved, proof):
        names = (saved.with_name(f"unfinished-{number}-{saved.name}") for number in count(1))
        _publish_without_replace(saved, next(name for name in names if not path_present(name)))
    if not path_present(saved):
        _copy_exact(path, saved, proof)


def _retire_companions(paths: _Paths, proof: dict[str, Any], operation_id: str) -> None:
    for index, companion in enumerate(proof.get("companions", ())):
        target = Path(companion["target"])
        saved = paths.backup.with_name(f"converted-companion-{index}{target.suffix}")
        if not path_present(saved) and not path_present(target):
            continue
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


def _source_bytes(identity: PathIdentity) -> dict[str, int | str]:
    """The original in a start entry. 0.9.11: with its time, so that a later look at the Library
    tells whether it was changed since, without reading it."""

    return {**_bytes(identity), "modified_time_ns": identity.modified_time_ns}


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


class _ChangedIdentity(ValueError):
    """The file at a checked path no longer has its recorded identity."""


def _require_current(expected: PathIdentity) -> os.stat_result:
    before = checked_source_status(expected.path)
    if capture_file_identity(expected.path) != expected or not os.path.samestat(
        before, expected.path.lstat()
    ):
        raise _ChangedIdentity("The file changed after its exact identity was checked.")
    return before


def _copy_exact(source: Path, destination: Path, expected: dict[str, Any]) -> None:
    _assert_no_reparse_components(source)
    _assert_no_reparse_components(destination)
    _copy_from_stable_handle(source, destination)
    if not _matches_bytes(destination, expected):
        raise ValueError("A recovery copy failed exact byte verification.")


def _staged_original(paths: _Paths, operation_id: str) -> Path:
    """The hidden copy of the original on its way back. 0.9.9: it has this conversion's id in its
    name, so that the next start finds what a stopped program left of it. Before, it stayed in the
    music folder for good."""

    target = paths.source
    return target.with_name(
        bounded_operation_name(
            stem=target.stem, token=operation_id, marker="conversion-restore", parent=target.parent
        )
    )


def _stage_original(paths: _Paths, operation_id: str, expected: dict[str, Any]) -> Path:
    """The original's exact copy beside its place. An Undo makes it before the new file goes: the
    original is often larger, and on a full disk the song would have no file at all."""

    stage = _staged_original(paths, operation_id)
    if path_present(stage):
        if _matches_bytes(stage, expected):
            _give_date(stage, paths.backup)
            return stage
        _set_aside(paths, stage, operation_id)
    if not _matches_bytes(paths.backup, expected):
        raise ValueError("The original recovery copy no longer verifies.")
    if not path_present(stage.parent):
        raise _AsItStands  # 0.9.10: the song's folder is gone, and the row says so
    _copy_exact(paths.backup, stage, expected)
    return stage


def _give_date(stage: Path, backup: Path) -> None:
    """The original's date for a copy that was whole when the program stopped, but had none yet.
    The song comes back either way."""

    with suppress(OSError):
        kept = backup.stat()
        if stage.stat().st_mtime_ns != kept.st_mtime_ns:
            os.utime(stage, ns=(kept.st_atime_ns, kept.st_mtime_ns))


def _discard_staged_original(
    paths: _Paths,
    operation_id: str,
    expected: dict[str, Any],
    proof: dict[str, Any],
    *,
    stays_out: bool = False,
) -> None:
    """The hidden copy of the original goes away again when the song is at its place: the new file
    after an Undo that changed nothing, or the original. Otherwise it stays for the next try.
    ``stays_out``: there is none, and the original waits whole in the recovery folder."""

    with suppress(*_CHECK_ERRORS):
        stage = _staged_original(paths, operation_id)
        if path_present(stage) and (
            _owns(paths.target, proof)
            or _matches_bytes(paths.source, expected)
            or (stays_out and _matches_bytes(paths.backup, expected))
        ):
            attributes = checked_source_status(stage)
            identity = _matching_identity(stage, expected)
            if identity is not None:
                _remove_verified_source(stage, identity, attributes, operation_id=operation_id)


def _restore(paths: _Paths, operation_id: str, expected: dict[str, Any]) -> PathIdentity:
    """The original back at its place, from its verified copy."""

    target = paths.source
    stage = _stage_original(paths, operation_id, expected)
    if path_present(target):
        raise _AsItStands
    _publish_without_replace(stage, target)
    identity = _matching_identity(target, expected)
    if identity is None:
        raise ValueError("The restored original did not verify.")
    return identity


def _proof(entry: JournalEntry) -> dict[str, Any]:
    """What the journal knows of the new file; empty before it was checked."""

    return {key: value for key, value in entry.outcome.items() if key not in _SAID}


def _with_the_file_there(entry: JournalEntry) -> JournalEntry:
    """0.9.10: when a later change of the new file was undone, its place has the same bytes in
    another file. That is still the version that this change wrote, and the Undo that the person
    asks for takes it: it copies it to recovery before it goes."""

    outcome = _same_version(Path(entry.started["target"]), entry.outcome)
    if companions := outcome.get("companions"):
        there = [_same_version(Path(companion["target"]), companion) for companion in companions]
        outcome = {**outcome, "companions": there}
    return replace(entry, outcome=outcome)


def _same_version(path: Path, proof: dict[str, Any]) -> dict[str, Any]:
    with suppress(*_CHECK_ERRORS):
        if "sha256" in proof and not _same_file(path, proof) and _matches_bytes(path, proof):
            there = path.lstat()
            return {
                **proof,
                "device": there.st_dev,
                "inode": there.st_ino,
                "modified_time_ns": there.st_mtime_ns,
            }
    return proof


def _sound_of(path: Path) -> str | None:
    """The audio of a song without its tags; None for a format whose tags BeatNeat can't tell from
    its audio."""

    try:
        return media_audio_payload_digest(path).hex()
    except OSError:
        raise
    except _CHECK_ERRORS:
        return None


def _same_sound(path: Path, copy: Path, original: dict[str, Any], noted: object = None) -> bool:
    """Whether a file has exactly the audio of the original and only its tags differ. The whole copy
    in recovery tells that, or what the journal ``noted`` of an original without a copy. A program
    can write another song into the same file, so the file's number alone proves nothing."""

    if not isinstance(noted, str):
        try:
            if not _matches_bytes(copy, original):
                return False
            noted = _sound_of(copy)
        except _CHECK_ERRORS:
            return False
    return noted is not None and _sound_of(path) == noted


def _same_file(path: Path, proof: dict[str, Any]) -> bool:
    """Whether the file that BeatNeat wrote is still at its place, whatever it holds now."""

    try:
        found = path.lstat()
    except OSError:
        return False
    return (found.st_dev, found.st_ino) == (proof.get("device"), proof.get("inode"))


def _is_the_file(path: Path, proof: dict[str, Any]) -> bool:
    """Whether this is the very file that BeatNeat wrote, under another name. Linux gives the
    number of a deleted file to the next one at once, so the file's time has to be right too."""

    written = proof.get("modified_time_ns")
    return _same_file(path, proof) and written in {None, path.lstat().st_mtime_ns}


class _Now:
    """0.9.9: what is really there now, and the sentences about it.

    Each place and each copy is looked at when it is asked for, and only once. It holds nothing
    (""), the "new" file that BeatNeat wrote, the "original", a "copy" of the new file that BeatNeat
    did not write, an "other" file, or a file that is "unread": another program or its drive keeps
    it from being read. ``find`` looks for a new version that left its place
    (``FormatConversionTransactions._new_place``), and ``find_original`` for an original that the
    conversion kept (``_old_place``)."""

    def __init__(
        self,
        entry: JournalEntry,
        find: Callable[[], tuple[Path | None, Path | None]],
        find_original: Callable[[], tuple[Path | None, Path | None]],
        *,
        undo: bool | None = None,
    ) -> None:
        self.paths, self.proof = _Paths.from_entry(entry), _proof(entry)
        self.undo = entry.state in {"UNDO_STARTED", "UNDO_FAILED"} if undo is None else undo
        self._id, self._original, self._find = entry.entry_id, entry.started["source_bytes"], find
        self._find_original = find_original
        leveled = entry.started.get("write_kind") == "audio_leveling"
        self.change = "leveling" if leveled else "conversion"
        # An earlier look found the new version at its place, or missed it there.
        self.seen = any(entry.outcome.get(said) is True for said in (NEW_STAYS, _MISSED))

    def _at(self, path: Path) -> str:
        try:
            if not path_present(path):
                return ""
            found = _bytes(capture_file_identity(path))
        except _CHECK_ERRORS:
            return "unread"
        new = all(found[key] == self.proof.get(key) for key in found)
        if new and _same_file(path, self.proof):
            return "new"
        same = all(found[key] == self._original.get(key) for key in found)
        # 0.9.11: a copy that was made byte for byte has the content of both.
        if same and not (new and self.paths.original_stays and path != self.paths.source):
            return "original"
        return "copy" if new else "other"

    @cached_property
    def new(self) -> str:
        return self._at(self.paths.target)

    @cached_property
    def old(self) -> str:
        if self.paths.replaced_in_place:
            return self.new
        found = self._at(self.paths.source)
        # An original that the conversion left where it was is the person's: only it matters here.
        return found if self.paths.retire_source or found == "original" else ""

    @property
    def moved(self) -> Path | None:
        """Where the new version is now when it is not at its place. None while BeatNeat itself took
        it away or did not put it there yet, and when nobody knows."""

        return self._elsewhere[0]

    @property
    def unsure(self) -> Path | None:
        """A file that may be the new version, or the original that Undo would leave alone. It can't
        be read now, so nothing is done yet, and nothing is said of what it is."""

        return self._elsewhere[1] or (self.kept[1] if self.last_one else None)

    @cached_property
    def _elsewhere(self) -> tuple[Path | None, Path | None]:
        if _same_file(self.paths.target, self.proof) or self.new not in {"", "other"}:
            return None, None
        if self.undo:
            its_own = self.hidden == "original" or (self.old == "original" and self._saved)
        else:
            its_own = self.stage == "new"
        return (None, None) if its_own else self._find()

    @cached_property
    def missed(self) -> bool:
        """Undo: the new version is not at its place, and BeatNeat didn't take it away."""

        return (
            self.undo
            and not _same_file(self.paths.target, self.proof)
            and self.new in {"", "original"}
            and self.hidden != "original"
            and (self.seen or not self._saved)
        )

    @cached_property
    def _saved(self) -> bool:
        """Whether an Undo made its whole copy of the new file, which it does before it takes that
        file away. A part of one proves nothing."""

        return self._at(self._saved_at) == "copy"

    @property
    def _saved_at(self) -> Path:
        return self.paths.backup.with_name(f"converted{self.paths.target.suffix}")

    @cached_property
    def last_one(self) -> bool:
        """Undo of a conversion that kept the original would take the song out of the Library: the
        person deleted that original since, another song is there now, or nobody can read it."""

        if not self.undo or self.paths.retire_source or self.new != "new":
            return False
        return self.kept[0] is None

    @cached_property
    def kept(self) -> tuple[Path | None, Path | None]:
        """Where the original is that the conversion kept, and a file that can't be read now and may
        be it. No path at all: only other files are there, or none."""

        return (self.paths.source, None) if self.old == "original" else self._find_original()

    @cached_property
    def kept_source_problem(self) -> str | None:
        """A missing or replaced original prevents an automatic retry."""
        if self.paths.retire_source:
            return None
        if not path_present(self.paths.source):
            return "missing"
        if self.old == "original" or self.kept != (None, None):
            return None
        return "replaced"

    def deleted(self) -> str:
        if self.kept_source_problem == "missing":
            where = self.kept[0] if self._never_copied else None
            other = self._copies() if where is None else f'The original is now "{where}".'
            return f' Nothing is at "{self.paths.source}" now. {other}'
        if self.kept_source_problem == "replaced":
            return f" {self._not_the_original()} {self._copies()}"
        return ""

    @property
    def _never_copied(self) -> bool:
        """0.9.11: no copy of the original was ever made, because it was to stay."""

        return self.backup == _NEVER

    @cached_property
    def missing_folder(self) -> Path | None:
        """The recovery folder of this conversion, or the one above it, when it is not there."""

        root, folder = self.paths.recovery_root, self.paths.backup.parent
        places = (root, root / RECOVERY_NAMESPACE, folder)
        return next((place for place in places if not path_present(place)), None)

    @cached_property
    def backup(self) -> str:
        """What the recovery folder has. Without that folder nobody knows: "no folder". 0.9.11:
        "never" for an original that was to stay, so that no copy was made."""

        if self.paths.original_stays:
            return _NEVER
        try:
            if self.missing_folder is not None:
                return "no folder"
            next(self.paths.backup.parent.iterdir(), None)
        except OSError:
            return "unread"
        return self._at(self.paths.backup)

    @property
    def whole(self) -> bool:
        """Whether a whole copy of the original is there."""

        return "original" in (self.backup, self.hidden)

    @property
    def gone(self) -> bool:
        """The recovery folder can be read, and its copy of the original is gone or damaged."""

        return self.backup not in {"original", "unread", "no folder", _NEVER}

    @property
    def only_the_new_one(self) -> bool:
        """The one rule for a conversion that ends with its new file alone: the recovery folder can
        be read and has no whole copy, nothing is at the new file's place, the checked new file
        waits in its hidden folder, and the original is gone: its place is empty, or the conversion
        kept it and another file is there. The same for an original that never had a copy."""

        return (
            (self.gone or self._never_copied)
            and self.hidden not in {"original", "unread"}
            and not path_present(self.paths.target)
            and self.stage == "new"
            and (
                not path_present(self.paths.source)
                or (not self.paths.retire_source and self.kept == (None, None))
            )
        )

    def finished(self) -> tuple[str, dict[str, Any]]:
        """What the end of a conversion says whose new file is at its place."""

        said, details = f"Recovered the verified {self.change}.", dict[str, Any]()
        old = "" if self.paths.replaced_in_place else self.old
        if self.gone:
            details[ORIGINAL_GONE] = True
            said = f"The new version is at its place. {self._copies()}"
            if old != "original":
                said = f"{said[:-1]}, so Undo can't bring it back."
        elif self._never_copied:
            said = f"{said}{self.deleted()}"
        elif self.backup != "original":
            details[UNREAD] = True
            was = (
                f'the recovery folder "{self.missing_folder}" was not there'
                if self.backup == "no folder"
                else f'the copy of the original at "{self.paths.backup}" could not be read'
            )
            said = f"{said} When BeatNeat looked, {was}. Undo needs it."
        if old and self.paths.retire_source:
            said = f"{said} {self._at_the_old_place()}"
        return said, details

    @cached_property
    def hidden(self) -> str:
        return self._at(_staged_original(self.paths, self._id))

    @cached_property
    def stage(self) -> str:
        return self._at(self.paths.stage)

    @cached_property
    def changed(self) -> bool:
        """The new version was changed since. While BeatNeat has the song in its own hands it is a
        file of another program instead: an Undo has its hidden copy of the original then, and a
        conversion its hidden new file."""

        if self.new != "other":
            return False
        busy = self.hidden == "original" if self.undo else self.stage == "new"
        return _same_file(self.paths.target, self.proof) or not busy

    @property
    def changed_meanwhile(self) -> bool:
        """0.9.10: another program saved or replaced the song while the conversion ran: the checked
        new file still waits in its hidden folder. That file stays, so nothing is converted, and
        nothing waits for a recovery. Only while the copy of the original is whole: else the new
        file can be the last version of the song, and it stays."""

        return (
            not self.undo
            and self.paths.retire_source
            and self.stage == "new"
            and self.old == "other"
            and self.backup == "original"
        )

    def not_done(self) -> str:
        return (
            f'The file at "{self.paths.source}" was changed or replaced after the {self.change} '
            f"began. BeatNeat left it as it is, and the {self.change} was not done. "
            f"{self._copies(waits=False)}"
        )

    @property
    def stays(self) -> bool:
        """The new version is there: at its place, changed or not, or renamed since."""

        if self.new == "unread":
            return _same_file(self.paths.target, self.proof)
        return self.new in {"new", "copy"} or self.changed or self.moved is not None

    @property
    def away(self) -> bool:
        """Neither file is at its place. Undo of a conversion that kept the original where it was
        puts nothing back, so there it doesn't matter."""

        if not self.paths.retire_source and (self.undo or path_present(self.paths.source)):
            return False
        return not (self.stays or self.new == "unread" or self.old in {"original", "unread"})

    @property
    def unread(self) -> bool:
        return "unread" in (self.new, self.old, self.backup) or self.backup == "no folder"

    def sentences(self, *, puts_back: bool) -> str:
        """Which file is where, with full paths, and what to do. ``puts_back``: whether the next
        start puts the song back by itself. A copy is never advised to a path that has a file."""

        said = [self._at_its_place()]
        if self.away and not puts_back and not self.new and not self.old:
            said.append("The new version may be there under another name.")
        if self.old != "original" and not (self._never_copied and self.kept != (None, None)):
            said.append(self._copies())
        if self.unsure is not None:
            said.append(f'The file at "{self.unsure}" could not be read now.')
        said.append(self._advice(puts_back=puts_back))
        return " ".join(sentence for sentence in said if sentence)

    def _at_the_old_place(self) -> str:
        source = f'"{self.paths.source}"'
        if self.old == "original":
            return f"The original is at its place, {source}."
        if self.old == "unread":
            return f"The file at {source} could not be read now."
        if self.new or (self.undo and self.hidden == "original"):
            return f"Another file is at {source} now, and it stays."
        return self._not_the_original()

    def _at_its_place(self) -> str:
        target = f'"{self.paths.target}"'
        said = []
        if self.moved is not None:
            said.append(f'The new version is now "{self.moved}".')
            if self.new:
                said.append(f"Another file is at {target} now, and it stays.")
        elif self.new == "new":
            said.append(f"The new version is at its place, {target}.")
            if self.last_one and self.unsure is None:
                said.append(
                    self._not_the_original()
                    if path_present(self.paths.source)
                    else f'The original is no longer at its place, "{self.paths.source}", so the '
                    "new version may be the last one in the Library."
                )
        elif self.new == "copy":
            said.append(
                f"The file at {target} has the content of the new version, but it is not the file "
                f"that the {self.change} wrote. It stays."
            )
        elif self.new == "unread":
            said.append(
                f"The new version is at its place, {target}, but it could not be read now."
                if self.stays
                else f"The file at {target} could not be read now."
            )
        elif self.changed:
            said.append(f"The song at {target} was changed since the {self.change}, so it stays.")
        elif self.new == "other" and (self.undo or not self.paths.replaced_in_place):
            said.append(f"Another file is at {target} now, and it stays.")
        elif self.new == "other":
            said.append(self._not_the_original())
        if self.old == "original" or (self.old and not self.paths.replaced_in_place):
            said.append(self._at_the_old_place())
        elif not self.new and not self.old and self.moved is None:
            said.append(
                "Neither file is at its place now."
                if path_present(self.paths.source.parent)
                else f'The folder "{self.paths.source.parent}" is not there now.'
            )
        return " ".join(said)

    def _not_the_original(self) -> str:
        """Nobody can know whether the person changed the song or another file took its place."""

        return (
            f'The file at "{self.paths.source}" is not the original, or it was changed since. '
            "It stays."
        )

    def _copies(self, *, waits: bool = True) -> str:
        backup, hidden = self.paths.backup, _staged_original(self.paths, self._id)
        if self._never_copied:
            if self.stage == "new" and not self.undo:
                return f'{_NO_COPY} The new version was checked and is at "{self.paths.stage}".'
            if self.undo and self._saved:
                return f'{_NO_COPY} The new version is in recovery at "{self._saved_at}".'
            return _NO_COPY
        if self.backup == "original":
            said = f'The original is in recovery at "{backup}".'
            if waits and self.away and self.hidden == "original":
                said += f' Its hidden copy "{hidden}" waits for the next try.'
            return said
        state = "could not be read now" if self.backup == "unread" else "is gone or damaged"
        said = (
            f'The recovery folder "{self.missing_folder}" is not there now.'
            if self.backup == "no folder"
            else f'The copy of the original at "{backup}" {state}.'
        )
        if not self.away:
            return said
        if self.hidden == "original":
            return f'{said} A whole copy is at "{hidden}".'
        if self.stage == "new":
            return f'{said} The new version was checked and is at "{self.paths.stage}".'
        if self._saved:
            return f'{said} A copy of the new version is at "{self._saved_at}".'
        return said

    def _advice(self, *, puts_back: bool) -> str:
        later = "Choose Undo again later." if self.undo else "Each start of BeatNeat looks again."
        if "unread" in (self.new, self.old) or self.unsure is not None:
            return f"Another program may use it. {later}"
        folder = "When that folder is back,"
        if self.last_one:
            other = path_present(self.paths.source)
            if other and self.backup == "unread":
                return later
            if other and self.backup == "no folder":
                return f"{folder} choose Undo again."
            if self.backup != "original":
                return ""
            if other:
                return "To use the original, copy it to another name or folder."
            return (
                f'To undo the {self.change}, copy it to "{self.paths.source}" first. '
                "Then choose Undo again."
            )
        if self.stays:
            if self.old == "original" or (self.moved is not None and (self.old or self.new)):
                return ""
            if self.backup == "no folder" and self.new in {"", "new"}:
                return f"{folder} choose Undo again."
            if not self.whole:
                return ""
            if self.new != "new":
                return "To use it, copy it to another name or folder."
            if self.old and not self.paths.replaced_in_place:
                return "Move that file to another place. Then choose Undo again."
            return ""
        if not self.away:
            return ""
        its_place = self.paths.source if self.whole else self.paths.target
        if self.new or self.old:
            if not self.whole:
                return ""
            if self._not_the_original() in self._at_its_place():
                return "To use the original, copy it to another name or folder."
            who = "Undo, or the next start of BeatNeat," if puts_back else "Undo"
            return f"Move that file to another place. {who} then puts the original back."
        if not path_present(its_place.parent):
            return "When the folder is back, Undo puts the song back."
        if self.backup == "no folder" and not self.whole:
            who = "Undo, or the next start of BeatNeat," if puts_back else "Undo"
            then = f"{folder} {who} puts the original back."
            if self.stage != "new":
                return then
            return f'{then} You can also copy the new version to "{its_place}" yourself.'
        if not self.whole and self.stage != "new":
            if self.backup == "unread":
                return later
            return f'You can copy it to "{its_place}" yourself.' if self._saved else ""
        who = "Each start of BeatNeat tries to put it back." if puts_back else "Undo puts it back."
        return f'{who} You can also copy it to "{its_place}" yourself.'


def waits_for_a_person(sessions: SessionFactory, *, limit: int) -> tuple[JournalEntry, ...]:
    """0.9.10: the entries that each start looks at and leaves, as their files are not the ones that
    BeatNeat left. A new version that is there waits for nothing, nor does a refused Undo."""

    return tuple(
        entry
        for entry in held_entries(sessions, RepairJournal(sessions, FORMAT_CONVERSION_SPEC), limit)
        if (
            not entry.outcome.get(NEW_STAYS)
            if entry.state == "RECOVERY_REQUIRED"
            else entry.outcome.get(SONG_AWAY)
        )
    )


def what_it_says(entry: JournalEntry) -> str:
    """The sentence of an entry's row. One that waits has only its last step in the journal."""

    if entry.state not in _WAITING:
        return conversion_error(entry.message)
    if entry.state == "STARTED" or entry.started.get(_ORIGINAL_STAYS) is True:
        return f'Not finished. BeatNeat did not change the original, "{entry.scope}".'
    return (
        "Not finished: BeatNeat stopped, or a drive doesn't answer. The original is at "
        f'"{entry.started.get("backup", "")}". Connect the drive, then choose Undo or start '
        "BeatNeat again."
    )


def can_undo(entry: JournalEntry) -> bool:
    """0.9.11: whether Undo can take this entry: also not once the copy of the original left the
    recovery folder. While its drive doesn't answer, nobody knows, and Undo then says so."""

    if entry.state not in UNDOABLE:
        return False
    paths = _Paths.from_entry(entry)
    if paths.original_stays or entry.state != "COMMITTED":
        return True
    return not availability.drives_answer([str(paths.backup)]) or path_present(paths.backup)


def _left_over_words(outcome: dict[str, Any]) -> str:
    if place := outcome.get(_LEFT_AT):
        return f'The new version was not at its place. It is now "{place}" and stays there.'
    return _ELSEWHERE if outcome.get(_MISSED) else ""


def new_file_left(entry: JournalEntry) -> dict[str, Any]:
    """0.9.10: what the answer of a finished Undo adds when the new file was not at its place. The
    original is back, so the song can be there twice."""

    if entry.state != "UNDONE" or entry.outcome.get(_MISSED) is not True:
        return {}
    place = entry.outcome.get(_LEFT_AT)
    return {
        "new_file_missed": True,
        "new_file": place,
        "new_file_note": _left_over_words(entry.outcome),
    }


def taken_back(entry: JournalEntry) -> str:
    """What an Undo answers for a conversion that was never finished. The original is at its place
    only when BeatNeat saw it there. Else the person can have edited or deleted it, so the row says
    what is known."""

    return entry.message


def _set_unfinished_aside(
    paths: _Paths, operation_id: str, sessions: SessionFactory | None = None
) -> None:
    """0.9.9: take away what a stopped program was still making.

    The journal has only the start, so nothing was put in place and the original was never touched.
    The hidden folder has this conversion's own id in its name. Its files are not checked, so they
    go to the recovery folder (``application/interrupted_stage``) and are not deleted. On Linux and
    macOS, a file that BeatNeat was taking away waits in a private folder of its own there.
    Anything that can't go keeps the conversion open. A file that BeatNeat doesn't write there
    keeps all of them where they are."""

    folder = paths.stage.parent
    if not path_present(folder):
        return
    private: list[Path] = [folder]
    files: list[Path] = []
    for held in private:
        try:
            _assert_no_reparse_components(held)
        except MetadataMutationError as error:
            raise ValueError(f'"{held}" · {error}') from error
        for path in sorted(held.iterdir()):
            (private if _is_private(path) else files).append(path)
    for path in files:
        if not _is_unfinished(paths, path):
            raise ValueError(
                f'BeatNeat did not write "{path}", so it moved nothing there. Move it to another '
                "place. The next start of BeatNeat then goes on."
            )
    moved: list[tuple[str, str]] = []
    try:
        for path in files:
            destination = _set_aside(paths, path, operation_id)
            moved.append((path.name, destination))
    finally:
        if moved and sessions is not None:
            from beatneat.application.tool_run_activity import record_places
            from beatneat.ui import messages_pages as words

            record_places(
                sessions,
                tool="Recovery",
                title=words.RECOVERY_ASIDE(),
                summary=words.RECOVERY_DESTINATION(),
                entries=moved,
            )
    for path in reversed(private):
        path.rmdir()


def _is_private(path: Path) -> bool:
    """A folder in which BeatNeat holds a file while it takes it away (``recovery_retirement``)."""

    name = path.name.removeprefix(PRIVATE_FOLDER)
    return name != path.name and re.fullmatch("[0-9a-f]{32}", name) is not None and path.is_dir()


def _is_unfinished(paths: _Paths, path: Path) -> bool:
    """Whether a conversion, a leveling or the Sound workshop writes a file of this name in its
    hidden folder."""

    if path.name.startswith(_COMPANION):
        return path.name.removeprefix(_COMPANION).isdecimal() and path.is_file()
    made = (paths.stage, _tagged_stage(paths))
    return path.name in {file.name for file in (*made, *map(joined_file, made))} and path.is_file()


class RecoveryFolderUnavailable(ValueError):
    """A file could not be verified and put aside in recovery."""


def _set_aside(paths: _Paths, unfinished: Path, operation_id: str) -> str:
    """Move an unfinished file of this conversion to the recovery folder."""

    first, place = unfinished.name == paths.stage.name, unfinished.parent
    while _is_private(place):
        place = place.parent
    moved = set_aside_interrupted_stage(
        staged=unfinished,
        backup_root=paths.recovery_root,
        # Each one has a folder and a receipt of its own there.
        operation_id=operation_id
        if first
        else sha256(f"{operation_id}:{unfinished.name}".encode()).hexdigest()[:32],
        manifest_id=operation_id,
        source=paths.source,
        # A start that ended here wrote the receipt before the file went to its private folder.
        made_at=place / unfinished.name,
        reason="The conversion stopped while this file was made.",
        remove=remove_verified_file_by_handle,
    )
    if moved is None:
        raise RecoveryFolderUnavailable(
            "An unfinished file could not be moved to the recovery folder."
        )
    return moved.recovery_path


def was_interrupted(entry: JournalEntry) -> bool:
    """Whether a conversion was taken back only because its program stopped: it can run again."""

    if entry.state != "FAILED":
        return False
    if "settlement" in entry.outcome:
        code = entry.outcome["settlement"]
        return isinstance(code, str) and code == "interrupted"
    # Only receipts written before the settlement code used the sentence.
    return entry.message == INTERRUPTED


def _directory_identity(path: Path) -> list[int]:
    info = path.lstat()
    if not info.st_ino:
        return []
    return [info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", 0)]


def _remove_created_folders(paths: _Paths, proof: dict[str, Any]) -> None:
    # The receipt contains identities only. Never take a path from the cleanup evidence.
    created = proof.get("created_folders")
    if paths.retire_source or not isinstance(created, list):
        return
    for folder, expected in zip(paths.target.parents, created, strict=False):
        if folder == folder.parent or folder in paths.source.parents or not expected:
            break
        try:
            _assert_no_reparse_components(folder)
            if expected != _directory_identity(folder):
                break
            folder.rmdir()  # fails closed when anything remains
        except _CHECK_ERRORS:
            break


def _remove_empty_stage_folder(stage: Path) -> None:
    with suppress(OSError, MetadataMutationError):
        _assert_no_reparse_components(stage.parent)
        try:
            stage.parent.rmdir()
        except FileNotFoundError:
            return
        except OSError:
            # 0.9.12: another program looks into it right now, or something is still in there.
            work_folder_notes.found(stage.parent)


def _stage_error(error: BaseException) -> str:
    return conversion_error(error) if isinstance(error, _CHECK_ERRORS) else _ODD_SONG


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
