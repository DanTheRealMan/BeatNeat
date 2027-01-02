"""``library.split_album.*``: an album that is one long file becomes its songs (0.9.13).

``find`` lists the long FLAC and WAV files that have a cue sheet. ``preview`` shows every song as it
would be written and keeps exactly that for one confirmation; what doesn't fit is said with its
reason. ``execute`` writes all songs or none (``application/split_album_writer``). ``undo`` takes
the songs back to recovery and, when the big file was moved away, brings that back first.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text

from beatneat.application.companion_files import CompanionFileError, folder_paths, path_present
from beatneat.application.companion_removal import CompanionRemoval, recycle_orphan
from beatneat.application.duplicate_recycle import RecoverableFileRemovalService
from beatneat.application.failure_detail import without_codes
from beatneat.application.format_conversion_transactions import (
    ORIGINAL_BACK,
    UNDOABLE,
    FormatConversionTransactions,
    what_it_says,
)
from beatneat.application.metadata_mutation import MetadataMutationError, capture_file_identity
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.recovery_reservation import BatchReservation
from beatneat.application.removal_playlists import PlaylistRemovalPlan, preview_playlist_removal
from beatneat.application.sound_estimate import free_bytes, no_room_now
from beatneat.application.split_album import (
    ENCODINGS,
    NO_SHEET,
    ReadAlbum,
    Sheet,
    decode_sheet,
    read_album,
    read_text_album,
    sheets_for,
)
from beatneat.application.split_album_find import find_albums, long_files, long_files_left_out
from beatneat.application.split_album_plan import (
    TAKEN,
    SongWish,
    SplitPlan,
    folder_problem,
    plan_songs,
)
from beatneat.application.split_album_writer import (
    CHANGED,
    AlbumSplitter,
    AlbumToSplit,
    SongToWrite,
    undo_split,
)
from beatneat.audio.album_split import SPLIT_SUFFIXES, AlbumAudio, read_album_audio
from beatneat.audio.format_conversion_tags import ConversionTags, read_conversion_tags
from beatneat.automation.format_conversion_operations import (
    _PREVIEW_TTL,
    FormatConversionOperations,
    _document,
)
from beatneat.config import UserSettings
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import SessionFactory
from beatneat.db.format_conversion_repository import active_runs, split_runs
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_facts import PlexFactIdentity, PlexFactsStore
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.split_album_requests import SplitAlbumFindRequest, SplitAlbumPreviewRequest

SPLIT_FIND: Final = "library.split_album.find"
SPLIT_PREVIEW: Final = "library.split_album.preview"
SPLIT_EXECUTE: Final = "library.split_album.execute"
SPLIT_UNDO: Final = "library.split_album.undo"

USED: Final = "This confirmation is too old, or it was used already. Look at the album again."
CHANGED_SETTINGS: Final = "The Library folders or the recovery folder changed."
NO_RECOVERY: Final = "Choose a recovery folder in Settings first. Undo needs it."
NOT_IN_LIBRARY: Final = "Choose a FLAC or WAV file inside an available Library folder."
NOT_READ_YET: Final = "The Library doesn't have this file as it is now. Scan its folder first."
GONE: Final = "The big file isn't at its place any more."
IN_A_PLAYLIST: Final = "The big file is in a playlist, so it stays."
NOT_LOOKED_EVERYWHERE: Final = "BeatNeat couldn't look for playlists in every Library folder."
SONGS_CHANGED: Final = "Not every new song is there as BeatNeat wrote it."
SONG_IN_A_PLAYLIST: Final = "A playlist plays this song, so it stays."
STILL_WRITES: Final = "The split is still running. Wait for its end, or stop it first."
TAKEN_BACK: Final = "The songs were taken back when BeatNeat ended. Look at the album again."
NO_SPLIT: Final = "Choose a split of an album."
_IS_BACK: Final = frozenset({"UNDONE", "FAILED"})
type _Progress = Callable[[int, int, str], None]
type _Stopped = Callable[[], bool]
_IS_SPLIT: Final = "json_extract(plan_document, '$.kind') = 'split_album'"


class BoundSong(BaseModel):
    model_config = ConfigDict(frozen=True)

    number: int
    start: int
    end: int
    fields: dict[str, tuple[str, ...]]
    target: Path


class BoundFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: Path
    size_bytes: int
    modified_time_ns: int
    sha256: str


class BoundSplit(BaseModel):
    """What one confirmation writes, and nothing else."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["split_album"] = "split_album"
    preview_nonce: str = Field(default_factory=lambda: uuid4().hex)
    source: Path
    size_bytes: int
    modified_time_ns: int
    audio: tuple[int, int, int, int, str | None]
    songs: tuple[BoundSong, ...]
    folder: Path
    new_bytes: int
    recovery_root: Path
    cover_max_dimension: int
    compression_level: int
    move_original: bool = False
    # The cue sheet beside the big file: it goes along when that is moved.
    sheet: BoundFile | None = None


class SplitAlbumOperations:
    def __init__(self, service: Any) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.conversions = FormatConversionOperations(service)

    # -- find -------------------------------------------------------------------------------------

    def find(
        self, request: SplitAlbumFindRequest, *, progress: _Progress, is_cancelled: _Stopped
    ) -> dict[str, Any]:
        folder = request.folder
        if folder is not None:
            self._library_folder(folder, self.service._settings())
        with self.sessions() as session:
            files, left_out = long_files(session, folder), long_files_left_out(session, folder)
        return find_albums(
            files,
            left_out=left_out,
            is_split=self._splits(),
            is_cancelled=is_cancelled,
            progress=progress,
        )

    def _splits(self, source: Path | None = None) -> dict[str, str]:
        """The files that were split, each with the newest split that can still be undone."""

        journal = FormatConversionTransactions(self.sessions).journal
        found: dict[str, str] = {}
        for path, run_id in split_runs(self.sessions, source):
            if any(entry.state in UNDOABLE for entry in journal.run_entries(run_id)):
                found[normalize_path(path)] = run_id
        return found

    # -- preview ----------------------------------------------------------------------------------

    def preview(self, request: SplitAlbumPreviewRequest) -> dict[str, Any]:
        """What would be written. ``reason`` says why nothing can be, and then there is no
        ``confirmation_id``."""

        settings = self.service._settings()
        source = request.path
        root = self._library_folder(source.parent, settings)
        if source.suffix.casefold() not in SPLIT_SUFFIXES or ".." in source.parts:
            raise ValueError(NOT_IN_LIBRARY)
        folder = request.folder or source.parent
        target_root = root if request.folder is None else self._library_folder(folder, settings)
        shown = _empty(request, folder)
        shown["split_run_id"] = split = self._splits(source).get(normalize_path(source))
        transactions = FormatConversionTransactions(self.sessions)
        entries = transactions.split_entries(split, split) if split else ()
        shown["split_songs"] = [
            str(entry.started["target"]) for entry in entries if entry.state in UNDOABLE
        ]
        if shown["split_songs"]:
            shown["plex_playlist_songs"] = plex_playlist_songs(
                self.sessions, self.service.paths.cache_dir, settings, shown["split_songs"]
            )
        try:
            status = source.stat()
            audio = read_album_audio(source)
        except (OSError, ValueError) as error:
            return {**shown, "reason": without_codes(error)}
        shown.update(
            size_bytes=status.st_size,
            seconds=audio.seconds,
            sample_rate=audio.sample_rate,
            bits_per_sample=audio.bits_per_sample,
            channels=audio.channels,
        )
        try:
            sheets = sheets_for(source, folder_paths(source.parent))
        except (CompanionFileError, OSError, ValueError) as error:
            return {**shown, "reason": without_codes(error)}
        shown["sheets"] = [_sheet(sheet) for sheet in sheets]
        if not sheets:
            return {**shown, "reason": NO_SHEET}
        sheet = next(
            (it for it in sheets if request.sheet is None or it.key == request.sheet), None
        )
        if sheet is None:
            raise ValueError("Choose one of the listed cue sheets.")
        shown["sheet"] = _sheet(sheet)
        big = read_conversion_tags(source, ConversionTarget.FLAC)
        shown["cover"] = big.cover is not None
        try:
            if sheet.kind == "table_inside":
                read = read_album(sheet, source, audio, separate_intro=request.separate_intro)
            else:
                decoded = decode_sheet(sheet.data, _clues(source, big), request.encoding)
                shown["encoding"] = {"name": decoded.encoding, "sure": decoded.sure}
                read = read_text_album(
                    sheet, source, audio, decoded, separate_intro=request.separate_intro
                )
        except ValueError as error:
            return {**shown, "reason": str(error)}
        plan = plan_songs(
            big,
            read.album,
            audio,
            source=source,
            source_bytes=status.st_size,
            folder=folder,
            library_root=target_root,
            settings=settings,
            sessions=self.sessions,
            album=request.album.model_dump(),
            wishes={
                song.number: SongWish(song.title, song.artist, song.file_name)
                for song in request.songs
            },
        )
        shown.update(_shown_plan(plan, read, audio))
        shown["free_bytes"] = free_bytes(folder)
        recovery = self.conversions._recovery_root(settings)
        moved, refused = self._may_move(source, sheet, status, settings, recovery)
        wants = request.move_original
        shown["move_original"] = {
            "chosen": wants and refused is None,
            "possible": refused is None,
            "reason": refused,
        }
        if recovery is None:
            return {**shown, "reason": NO_RECOVERY}
        if (problem := folder_problem(folder)) is not None:
            return {**shown, "reason": problem}
        if plan.problem is not None:
            # A finished split can only be undone. Even when every conflict is its own
            # verified output, return here without issuing another confirmation.
            if (
                entries
                and len(entries) == len(plan.songs)
                and all(song.problem == TAKEN for song in plan.songs)
                and [str(song.target) for song in plan.songs] == shown["split_songs"]
            ):
                for song, entry in zip(shown["songs"], entries, strict=True):
                    try:
                        if transactions.split_is_whole((entry,)):
                            song["problem"] = None
                    except (MetadataMutationError, OSError):
                        continue  # An unreadable file is still in the way.
            for song in shown["songs"]:
                if song["problem"]:
                    shown["reason"] = f"Song {song['number']}: {song['problem']}"
                    break
            return shown
        if (reason := self._refusal(plan, folder, settings)) is not None:
            return {**shown, "reason": reason}
        moves = wants and refused is None
        binding = BoundSplit(
            source=source,
            size_bytes=status.st_size,
            modified_time_ns=status.st_mtime_ns,
            audio=_audio_document(audio),
            songs=tuple(
                BoundSong(
                    number=song.number,
                    start=song.start,
                    end=song.end,
                    fields=dict(song.fields),
                    target=song.target,
                )
                for song in plan.songs
            ),
            folder=folder,
            new_bytes=plan.new_bytes,
            recovery_root=recovery,
            cover_max_dimension=settings.conversion_cover_max_dimension,
            compression_level=settings.flac_compression_level,
            move_original=moves,
            sheet=moved if moves else None,
        )
        return {**shown, "confirmation_id": self.conversions._retain(binding)}

    def _library_folder(self, folder: Path, settings: UserSettings) -> Path:
        """The Library folder that this one is in, or ``ValueError``."""

        roots = self.conversions._roots(settings)
        root = next((root for root in roots if folder.is_relative_to(root)), None)
        recovery = self.conversions._recovery_root(settings)
        if (
            root is None
            or not folder.is_absolute()
            or ".." in folder.parts
            or (recovery is not None and folder.is_relative_to(recovery))
        ):
            raise ValueError(NOT_IN_LIBRARY)
        return root

    def _refusal(self, plan: SplitPlan, folder: Path, settings: UserSettings) -> str | None:
        tools = self.service._lossless_codec(settings.ffmpeg_executable).availability()
        if tools.ffmpeg is None:
            return "Set the FFmpeg program in Settings first. BeatNeat needs it to write the songs."
        return no_room_now([(folder, plan.new_bytes)], free_bytes)

    def _may_move(
        self,
        source: Path,
        sheet: Sheet,
        status: Any,
        settings: UserSettings,
        recovery: Path | None,
    ) -> tuple[BoundFile | None, str | None]:
        """Whether the big file and its sheet can go to recovery later, or why they stay."""

        if recovery is None:
            return None, NO_RECOVERY
        with self.sessions() as session:
            row = InventoryRepository(session).get_by_path(source)
        if row is None or (row.size_bytes, row.modified_time_ns) != (
            status.st_size,
            status.st_mtime_ns,
        ):
            return None, NOT_READ_YET
        try:
            if (reason := self._in_a_playlist(source)) is not None:
                return None, reason
        except ValueError as error:
            return None, without_codes(error)
        beside = None
        if sheet.path is not None:
            try:
                known = capture_file_identity(sheet.path)
            except (MetadataMutationError, OSError) as error:
                return None, without_codes(error)
            beside = BoundFile(
                path=known.path,
                size_bytes=known.size_bytes,
                modified_time_ns=known.modified_time_ns,
                sha256=known.sha256_hex,
            )
        sizes = [status.st_size, *([beside.size_bytes] if beside is not None else [])]
        room = self.conversions._capacity(recovery, len(sizes), sum(sizes), reserve=False)
        return beside, None if room.allowed else room.message

    def _in_a_playlist(self, source: Path) -> str | None:
        plan = self._playlists_of([source])
        if plan.edits or any(problem.needs_choice for problem in plan.problems):
            return IN_A_PLAYLIST
        return NOT_LOOKED_EVERYWHERE if plan.problems else None

    def _playlists_of(self, songs: Sequence[Path]) -> PlaylistRemovalPlan:
        """The playlists that play these files. They are only read, so the setting that lets
        BeatNeat change playlists doesn't matter here."""

        return preview_playlist_removal(
            self.sessions,
            {str(song): "managed_recovery" for song in songs},
            enabled=True,
            choice=None,
        )

    def _in_playlists(self, songs: Sequence[Path]) -> frozenset[str]:
        """Those of these files that a playlist plays, as :func:`normalize_path` writes them."""

        if not songs:
            return frozenset()
        plan = self._playlists_of(songs)
        if any(problem.needs_choice for problem in plan.problems):
            # A playlist that can't be read or changed names one of them. Which one?
            if len(songs) == 1:
                return frozenset({normalize_path(songs[0])})
            return frozenset().union(*(self._in_playlists([song]) for song in songs))
        found = (edit.source_key(entry) for edit in plan.edits for entry in edit.entries)
        return frozenset(key for key in found if key is not None)

    # -- write ------------------------------------------------------------------------------------

    def arguments_for_submit(self, confirmation: str) -> dict[str, object]:
        """What the run is started with. A used or old confirmation is refused before it."""

        row = self._plan(confirmation)
        if row is None or row[1] is not None or row[2] < _cutoff():
            raise ValueError(USED)
        binding = _verified(row[0], confirmation)
        return {"confirmation_id": confirmation, "path": str(binding.source)}

    def execute(self, confirmation: str, controls: Any) -> dict[str, Any]:
        """``library.split_album.execute``: write the songs that were confirmed, all or none."""

        run_id = str(controls.run_id)
        binding, owner = self._claim(confirmation, run_id, controls)
        transactions = FormatConversionTransactions(self.sessions)
        if owner == run_id:
            entries = self._write(binding, transactions, run_id, controls)
        else:
            # The program ended after the songs got their places. Only the rest is done now.
            entries = transactions.split_entries(owner, owner)
        committed = [entry for entry in entries if entry.state == "COMMITTED"]
        whole = len(committed) == len(binding.songs)
        stopped = not whole and controls.should_stop()
        if not whole and not stopped:
            raise ValueError(_why_not(entries))
        original: dict[str, Any] = {"state": "stays", "message": None}
        if whole:
            self._register(committed)
            if binding.move_original:
                original = self._move_original(binding, owner)
        return {
            "path": str(binding.source),
            "folder": str(binding.folder),
            "items": [_result(entry) for entry in entries],
            "completed_count": len(committed),
            "total": len(binding.songs),
            "stopped": stopped,
            "original": original,
            "split_run_id": owner if whole else None,
        }

    def _write(
        self,
        binding: BoundSplit,
        transactions: FormatConversionTransactions,
        run_id: str,
        controls: Any,
    ) -> Sequence[JournalEntry]:
        settings = self.service._settings()
        if self.conversions._recovery_root(settings) != binding.recovery_root:
            raise ValueError(f"{CHANGED_SETTINGS} Look at the album again.")
        for folder in {binding.source.parent, binding.folder}:
            self._library_folder(folder, settings)
        full = no_room_now([(binding.folder, binding.new_bytes)], free_bytes)
        if full is not None:
            raise ValueError(full)
        audio = read_album_audio(binding.source)
        if _audio_document(audio) != binding.audio:
            raise ValueError(CHANGED)
        codec = self.service._lossless_codec(settings.ffmpeg_executable)
        ffmpeg = codec.availability().ffmpeg
        if ffmpeg is None:
            raise ValueError("Set the FFmpeg program in Settings first.")
        splitter = AlbumSplitter(
            transactions,
            codec,
            ffmpeg=str(ffmpeg),
            compression_level=binding.compression_level,
            cover_max_dimension=binding.cover_max_dimension or None,
            should_stop=controls.should_stop,
            progress=lambda done, total, path: controls.position_progress(done, total, str(path)),
        )
        album = AlbumToSplit(
            binding.source,
            binding.size_bytes,
            binding.modified_time_ns,
            audio,
            tuple(
                SongToWrite(song.number, song.start, song.end, song.fields, song.target)
                for song in binding.songs
            ),
        )
        return splitter.split(album, recovery_root=binding.recovery_root, run_id=run_id)

    def _register(self, entries: Sequence[JournalEntry]) -> None:
        """The Library reads the new songs, and only those."""

        new = [
            Path(entry.started["target"])
            for entry in entries
            if not self.conversions._in_library(entry)
        ]
        if new:
            self.service.scan(selected_files=new, after_write=True)

    def _move_original(self, binding: BoundSplit, owner: str) -> dict[str, Any]:
        """Move the big file, then its sheet, to recovery. The songs are all there by now, so
        whatever is in the way of this only leaves the big file where it is."""

        settings, source = self.service._settings(), binding.source
        if not path_present(source):
            if not self._moved_by(owner, source):
                return {"state": "gone", "message": GONE}
            # The run before this one did it. It may have ended before the sheet went, too.
            return self._sheet_to_recovery(binding, owner)
        try:
            if (reason := self._in_a_playlist(source)) is not None:
                return {"state": "stays", "message": reason}
            transactions = FormatConversionTransactions(self.sessions)
            songs = transactions.split_entries(owner, owner)
            # Hours can lie between the songs and this step when BeatNeat ended in between.
            if not transactions.split_is_whole(songs):
                return {"state": "stays", "message": SONGS_CHANGED}
            entry = songs[0]
            expected = PathIdentity(
                source,
                binding.size_bytes,
                binding.modified_time_ns,
                str(entry.started["source_bytes"]["sha256"]),
            )
            with BatchReservation() as room:
                return self._to_recovery(binding, owner, expected, settings, room)
        except (CompanionFileError, MetadataMutationError, OSError, ValueError) as error:
            return {"state": "stays", "message": without_codes(error)}

    def _to_recovery(
        self,
        binding: BoundSplit,
        owner: str,
        expected: PathIdentity,
        settings: UserSettings,
        room: BatchReservation,
    ) -> dict[str, Any]:
        service, source, sheet = self.service, binding.source, binding.sheet
        sizes = [expected.size_bytes, *([sheet.size_bytes] if sheet is not None else [])]
        service._require_recovery_capacity(
            service._batch_capacity(room, binding.recovery_root, files=len(sizes), size=sum(sizes))
        )
        store = DuplicateRecoveryEventStore(self.sessions)
        completed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        with service._plex_playlists().scope([source], operation_kind=SPLIT_EXECUTE) as carry:
            service._delete_library_file(
                source,
                expected_source=expected,
                service=RecoverableFileRemovalService(self.sessions),
                event_store=store,
                recovery_directory=binding.recovery_root,
                expected_destination="managed_recovery",
                completed=completed,
                failed=failed,
                playlist_carry=carry,
                context={"library_delete_run_id": owner, "selection_id": owner},
                room=room,
            )
        if not completed:
            message = failed[0]["message"] if failed else "The big file could not be moved."
            return {"state": "stays", "message": message}
        found = self._sheet_to_recovery(binding, owner)
        if sheet is not None:
            room.kept(1, sheet.size_bytes)
        if settings.plex_enabled and settings.plex_sync_mode != "prepare":
            found["plex_rescan"] = service._plex_folder_rescan().run(
                [source], kind="removed", origin=SPLIT_EXECUTE
            )
        return found

    def _moved_by(self, owner: str, source: Path) -> bool:
        """Whether this split moved the big file to recovery."""

        return any(
            isinstance(details := event.payload.get("details"), Mapping)
            and details.get("library_delete_run_id") == owner
            for event in DuplicateRecoveryEventStore(self.sessions).completed_for_source(
                transaction_kind="library_delete", source_path=source
            )
        )

    def _sheet_to_recovery(self, binding: BoundSplit, owner: str) -> dict[str, Any]:
        """The big file is in recovery. Its sheet follows, unless it did already."""

        sheet = binding.sheet
        if sheet is None or not path_present(sheet.path):
            return {"state": "moved", "message": None}
        identity = PathIdentity(sheet.path, sheet.size_bytes, sheet.modified_time_ns, sheet.sha256)
        artifact = recycle_orphan(
            CompanionRemoval(identity, (binding.source,), managed_recovery=True),
            backup_root=binding.recovery_root,
            journal=DuplicateRecoveryEventStore(self.sessions),
            run_id=owner,
        )
        problem = artifact.get("message")
        return {
            "state": "moved",
            "message": None if problem is None else f"The cue sheet stays: {problem}",
        }

    def continue_problem(self, confirmation: str) -> str | None:
        """Why a split that was interrupted can't go on; None when it can."""

        row = self._plan(confirmation)
        if row is None or row[1] is None:
            return None  # the run says it itself
        binding, owner = _verified(row[0], confirmation), str(row[1])
        entries = FormatConversionTransactions(self.sessions).split_entries(owner, owner)
        whole = [entry for entry in entries if entry.state == "COMMITTED"]
        return None if len(whole) == len(binding.songs) else TAKEN_BACK

    # -- Undo -------------------------------------------------------------------------------------

    def undo(self, run_id: str, *, progress: _Progress, is_cancelled: _Stopped) -> dict[str, Any]:
        """``library.split_album.undo``: the songs go to recovery, the big file is as it was."""

        transactions = FormatConversionTransactions(self.sessions)
        owner = self._owner(run_id, transactions)
        if active_runs(self.sessions, {owner, run_id}):
            raise ValueError(STILL_WRITES)
        entries = [
            entry for entry in transactions.split_entries(owner, owner) if entry.state in UNDOABLE
        ]
        transactions.require_drives(
            (),
            sorted(
                {
                    place
                    for entry in entries
                    for place in (
                        Path(entry.started["recovery_root"]),
                        Path(entry.scope).parent,
                        Path(entry.started["target"]).parent,
                    )
                }
            ),
        )
        places = [
            Path(entry.started["target"])
            for entry in entries
            if entry.state in {"COMMITTED", "UNDO_FAILED"}  # else an Undo of it began already
        ]
        played = self._in_playlists([place for place in places if path_present(place)])
        still_away = self._bring_back(owner)
        items: list[dict[str, Any]] = []

        def back(entry: JournalEntry) -> None:
            if is_cancelled():
                return
            if normalize_path(Path(entry.started["target"])) in played:
                items.append(_song(entry, SONG_IN_A_PLAYLIST))
            else:
                items.append(self._put_back(transactions, entry))
            progress(len(items), len(entries), items[-1]["path"])

        undo_split(transactions, entries, back)
        done = sum(item["state"] in _IS_BACK for item in items)
        return {
            "items": items,
            "undone_count": done,
            "waiting_count": len(entries) - len(items),
            "failed_count": len(items) - done,
            "completed_count": len(items),
            "total": len(entries),
            "stopped": len(items) < len(entries),
            "still_in_recovery": still_away,
        }

    def _owner(self, run_id: str, transactions: FormatConversionTransactions) -> str:
        """The run whose journal entries these songs are: a run that went on names its first one."""

        if transactions.split_entries(run_id, run_id):
            return run_id
        run = self.service.get_operation_run(run_id, items_limit=0)
        if run.get("operation") != SPLIT_EXECUTE:
            raise ValueError(NO_SPLIT)
        row = self._plan(str((run.get("arguments") or {}).get("confirmation_id")))
        return run_id if row is None or row[1] is None else str(row[1])

    def _bring_back(self, owner: str) -> list[dict[str, str]]:
        """Put the big file and its sheet back, when this split moved them away. Gives what can't
        go back now, with its reason. The Undo of each song looks itself whether the big file is
        there, so none is taken away without it."""

        plan = self.service.preview_recovery_restore(run_ids=[owner], retry_refused=True)
        away = [*plan["refused"]]
        if plan["confirmation_id"] is not None:
            result = self.service.execute_recovery_restore(
                confirmation_id=plan["confirmation_id"], run_ids=[owner], retry_refused=True
            )
            away.extend(result.get("failed") or ())
        elif plan["next_step"]:
            raise ValueError(str(plan["next_step"]))
        return [{"path": str(it["path"]), "message": without_codes(it["message"])} for it in away]

    def _put_back(
        self, transactions: FormatConversionTransactions, entry: JournalEntry
    ) -> dict[str, Any]:
        """Undo one song. What stands in the way of one doesn't stop the others."""

        try:
            now = transactions.undo(
                entry.entry_id,
                check_capacity=lambda root, count, size: self.service._require_recovery_capacity(
                    self.conversions._capacity(root, count, size)
                ),
            )
            message = ORIGINAL_BACK if now.state == "FAILED" else what_it_says(now)
        except (MetadataMutationError, OSError, ValueError) as error:
            now = transactions.journal.entry(entry.entry_id) or entry
            message = without_codes(error)
        return _song(now, message)

    # -- the confirmation -------------------------------------------------------------------------

    def _claim(self, confirmation: str, run_id: str, controls: Any) -> tuple[BoundSplit, str]:
        """What was confirmed, and the run that took it first. It is that one's for good."""

        with self.sessions.begin() as session:
            # The plan kind is fixed. The claim, confirmation and cutoff are bound.
            taken = session.execute(
                text(
                    "UPDATE format_conversion_plans SET claimed_run = :run "  # nosec B608
                    f"WHERE confirmation_id = :id AND {_IS_SPLIT} AND claimed_run IS NULL "
                    "AND created_at >= :cutoff RETURNING plan_document"
                ),
                {"id": confirmation, "run": run_id, "cutoff": _cutoff()},
            ).scalar_one_or_none()
        if taken is not None:
            return _verified(taken, confirmation), run_id
        row = self._plan(confirmation)
        if (
            row is None
            or row[1] is None
            or getattr(controls, "resumed_from", None) is None
            or active_runs(self.sessions, {str(row[1])})
        ):
            raise ValueError(USED)
        if (problem := self.continue_problem(confirmation)) is not None:
            raise ValueError(problem)
        return _verified(row[0], confirmation), str(row[1])

    def _plan(self, confirmation: str) -> Any:
        with self.sessions() as session:
            return session.execute(
                text(
                    "SELECT plan_document, claimed_run, created_at "  # nosec B608
                    f"FROM format_conversion_plans WHERE confirmation_id = :id AND {_IS_SPLIT}"
                ),
                {"id": confirmation},
            ).first()


def plex_playlist_songs(
    sessions: SessionFactory, cache: Path | None, settings: UserSettings, songs: Sequence[str]
) -> int | None:
    """Count songs, once each, in a published local snapshot. Unknown is not zero."""

    from beatneat.automation.duplicate_plex_refresh import configuration_key

    if not songs or cache is None or (configuration := configuration_key(settings)) is None:
        return None
    paths = {normalize_path(song) for song in songs}
    model = InventoryRecordModel
    with sessions() as session:
        rows = session.execute(
            select(model.id, model.normalized_path, model.size_bytes, model.modified_time_ns).where(
                model.normalized_path.in_(paths), model.status != "unavailable"
            )
        )
        identities = [PlexFactIdentity(*row) for row in rows]
    facts = PlexFactsStore(cache).facts(configuration, identities)
    known = sum(fact.playlist_count > 0 for fact in facts.values())
    return known if known or len(facts) == len(paths) else None


def _cutoff() -> int:
    """A confirmation made before this moment is too old."""

    return int((datetime.now(UTC) - _PREVIEW_TTL).timestamp())


def _verified(document: str, confirmation: str) -> BoundSplit:
    if hashlib.sha256(document.encode()).hexdigest() != confirmation:
        raise ValueError(USED)
    return BoundSplit.model_validate_json(document)


def _audio_document(audio: AlbumAudio) -> tuple[int, int, int, int, str | None]:
    return (
        audio.sample_rate,
        audio.channels,
        audio.bits_per_sample,
        audio.total_samples,
        audio.md5,
    )


def _clues(source: Path, big: ConversionTags) -> list[str]:
    """Names that show the true letters of a sheet: the file's, its folders' and its tags'."""

    tags = [value for values in big.fields.values() for value in values]
    return [source.stem, source.parent.name, source.parent.parent.name, *tags]


def _empty(request: SplitAlbumPreviewRequest, folder: Path) -> dict[str, Any]:
    return {
        "confirmation_id": None,
        "reason": None,
        "path": str(request.path),
        "folder": str(folder),
        "size_bytes": None,
        "seconds": None,
        "sample_rate": None,
        "bits_per_sample": None,
        "channels": None,
        "cover": False,
        "sheet": None,
        "sheets": [],
        "encoding": None,
        "encodings": list(ENCODINGS),
        "intro_seconds": 0.0,
        "separate_intro": False,
        "gaps": False,
        "named_in_sheet": None,
        "album": {},
        "differences": [],
        "left_behind": [],
        "songs": [],
        "new_bytes": None,
        "free_bytes": None,
        "move_original": {"chosen": False, "possible": False, "reason": None},
        "split_run_id": None,
        "split_songs": [],
        "plex_playlist_songs": None,
    }


def _sheet(sheet: Sheet) -> dict[str, Any]:
    return {"key": sheet.key, "kind": sheet.kind, "name": sheet.name}


def _shown_plan(plan: SplitPlan, read: ReadAlbum, audio: AlbumAudio) -> dict[str, Any]:
    last_note = plan.last_song_note(audio.sample_rate)
    return {
        "named_in_sheet": read.named,
        "intro_seconds": read.album.intro_samples / audio.sample_rate,
        "separate_intro": read.album.songs[0].number == 0,
        "gaps": read.album.gaps,
        "album": dict(plan.album),
        "differences": [asdict(difference) for difference in plan.differences],
        "left_behind": list(plan.left_behind),
        "songs": [
            {
                "number": song.number,
                "title": song.title,
                "artist": song.artist,
                "file_name": song.target.name,
                "target": str(song.target),
                "start_seconds": song.start / audio.sample_rate,
                "seconds": (song.end - song.start) / audio.sample_rate,
                "title_proposed": song.title_proposed,
                "after_pause": song.after_pause,
                "note": last_note if song is plan.songs[-1] else None,
                "problem": song.problem,
            }
            for song in plan.songs
        ],
        "new_bytes": plan.new_bytes,
    }


def _result(entry: JournalEntry) -> dict[str, Any]:
    document = _document(entry)
    part: Mapping[str, Any] = entry.started["split"]
    return {
        "operation_id": entry.entry_id,
        "number": part["number"],
        "path": entry.started["target"],
        "state": entry.state,
        "message": document["message"],
        "size_bytes": document["size_bytes"],
    }


def _song(entry: JournalEntry, message: str) -> dict[str, Any]:
    """What an Undo did with one song."""

    return {
        "operation_id": entry.entry_id,
        "path": entry.started["target"],
        "state": entry.state,
        "message": message,
    }


def _why_not(entries: Sequence[JournalEntry]) -> str:
    """Why no album came of it. A song that stays all the same is named."""

    failed = next((entry for entry in reversed(entries) if entry.state == "FAILED"), None)
    message = failed.message if failed is not None else CHANGED
    stay = [
        Path(entry.started["target"]).name
        for entry in entries
        if entry.state in {"COMMITTED", "UNDO_FAILED"}
    ]
    if stay:
        message += f" “{stay[0]}” could not be taken back, so it stays."
    return message


__all__ = [
    "SPLIT_EXECUTE",
    "SPLIT_FIND",
    "SPLIT_PREVIEW",
    "SPLIT_UNDO",
    "BoundSplit",
    "SplitAlbumOperations",
]
