"""Write the songs of one confirmed sound plan (0.9.11).

The songs are made side by side and put into place one by one. The songs of an album are all made
before the first of them takes its place, because each may need the sound of the one beside it. An
album whose songs share one gain is written as a whole or not at all. Every step is the
conversion journal's: the checked new file and the verified copy of the original exist before the
original leaves its place. A copy leaves the original where it is, and takes its cue sheet along
with the last of the songs that the sheet names.
"""

from __future__ import annotations

import hashlib
import math
import os
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from beatneat.application.cue_copies import CueCopy, CuePlan
from beatneat.application.failure_detail import without_codes
from beatneat.application.format_conversion_transactions import (
    INTERRUPTED,
    ConversionStage,
    ConversionWork,
    FormatConversionTransactions,
    StageAudioProof,
    StageVerifier,
    can_undo,
    was_interrupted,
    what_it_says,
)
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.playlist_file_transactions import PlaylistSwap, PlaylistUpdateBatch
from beatneat.application.sound_choice import AlbumPlace, contexts
from beatneat.application.sound_new_file import (
    STOPPED,
    AlbumLoudness,
    SongMaker,
    copy_as_it_is,
    sha256_of,
    too_loud,
)
from beatneat.application.sound_rows import SoundWork, measured_values
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.domain.sound_chain import StepKind
from beatneat.domain.sound_plan import ALONE, Context, SongPlan, SoundProof

_ALBUM_HELD: Final = "“{file}” can't be written, and the songs of this album go together."
_NOTHING_CHANGED: Final = "FAILED"


@dataclass(slots=True)
class Song:
    """One song of the write, from the plan to its place."""

    index: int
    key: str
    work: SoundWork
    context: Context = ALONE
    before: JournalEntry | None = None  # what an earlier part of this run did with it
    begun: ConversionWork | None = None
    stage: ConversionStage | None = None
    plan: SongPlan | None = None
    proof: SoundProof | None = None
    refused: str = ""
    said: tuple[str, ...] = ()  # what the answer says besides, such as chapter marks that went

    @property
    def source(self) -> Path:
        return self.work.item.source

    @property
    def error(self) -> str:
        return self.refused or (self.stage.error or "" if self.stage is not None else "")

    @property
    def is_made(self) -> bool:
        return not self.error and self.stage is not None and self.stage.proof is not None


@dataclass(slots=True)
class Unit:
    """The songs that are made before the first of them takes its place.

    ``shares``: a file that is too loud makes all of them quieter. ``together``: they are
    written as a whole or not at all, and get the loudness of the album."""

    songs: list[Song]
    together: bool = False
    shares: bool = False


@dataclass(slots=True)
class Earlier:
    """What was done with the songs before this part of the run. ``owner``: the run whose journal
    entries they are. What a stopped program left in the middle is settled first; only a song
    that was taken back for that reason is written again, under an entry of its own."""

    transaction: FormatConversionTransactions
    owner: str
    _last: dict[str, JournalEntry] = field(default_factory=dict)
    _entries: tuple[JournalEntry, ...] = ()
    _ids: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self._entries = self.transaction.journal.run_entries(self.owner)
        self._ids = {entry.entry_id for entry in self._entries}
        for name, entry in last_entries(self._entries).items():
            self._last[name] = self.transaction.settle_before_going_on(entry)
        self.transaction.clear_hidden(self._entries)

    def playlist_steps(self) -> Iterator[PlaylistSwap]:
        """Every playlist file that this write changed, and that an Undo or a start put back."""

        for entry in self._entries:
            for undo in (False, True):
                yield from self.transaction.playlists.swaps(entry, undo=undo, required=False)

    def result(self, source: Path) -> JournalEntry | None:
        entry = self._last.get(same_name(source))
        return None if is_left(entry) else entry

    def as_it_is(self, work: SoundWork) -> SoundWork:
        """The song as it is now: one that was put back from its copy has the same bytes and
        another time."""

        entry = self._last.get(same_name(work.item.source))
        now = None if entry is None else self.transaction.original_identity(entry)
        if now is None:
            return work
        return replace(work, item=replace(work.item, source_identity=now))

    def committed(self) -> list[JournalEntry]:
        return [entry for entry in self._last.values() if entry.state == "COMMITTED"]

    def new_id(self, run_id: str, index: int) -> str:
        found = _entry_id(run_id, index)
        while found in self._ids:
            found = _entry_id(found, index)
        self._ids.add(found)
        return found


@dataclass(slots=True)
class SoundWriteRun:
    """One run of ``library.sound.execute``."""

    transaction: FormatConversionTransactions
    maker: SongMaker
    recovery_root: Path
    earlier: Earlier
    run_id: str
    playlists: PlaylistUpdateBatch
    workers: int
    should_stop: Callable[[], bool]
    # Why the next songs don't fit on their drives. They are left as they are, with that reason.
    no_room: Callable[[Sequence[Song]], str | None]
    # Told of every song that has its place, before the next one.
    written: Callable[[JournalEntry], None]
    progress: Callable[[int, Path], None]
    # The songs that may lose their original to a file with added sound: allowed and chosen.
    enhanced: frozenset[str] = frozenset()
    cues: CuePlan = field(default_factory=CuePlan)
    results: list[dict[str, Any]] = field(default_factory=list)
    # The cue sheets that could not go along after all, and why.
    left_behind: list[str] = field(default_factory=list)
    _in_place: set[str] = field(default_factory=set)
    _sheets: dict[str, list[CueCopy]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for cue in self.cues.copies:
            for source in cue.songs:
                self._sheets.setdefault(same_name(source), []).append(cue)

    def write(self, songs: Sequence[Song]) -> list[dict[str, Any]]:
        """Write the songs in their order. A stop ends it between two places, and what was made
        ahead is taken away: those songs are still to be written."""

        for song in songs:
            if song.before is not None and song.before.state == "COMMITTED":
                self._in_place.add(same_name(song.source))
        with ThreadPoolExecutor(self.workers, thread_name_prefix="sound-write") as pool:
            for units in _at_once(units_of(songs), self.workers):
                if self.should_stop():
                    break
                self._write(units, pool)
        return self.results

    def _write(self, units: Sequence[Unit], pool: ThreadPoolExecutor) -> None:
        songs = [song for unit in units for song in unit.songs]
        try:
            for unit in units:
                self._settle_album(unit)
            fresh = [song for song in songs if song.before is None and not song.refused]
            full = self.no_room(fresh)
            if full is not None:
                for song in fresh:
                    song.refused = full
            for song in songs:
                self._begin(song)
            open_songs = [(song, unit) for unit in units for song in unit.songs if song.begun]
            made = _all(pool, lambda pair: self._make(*pair), open_songs)
            for (song, _unit), stage in zip(open_songs, made, strict=True):
                song.stage = stage
            for unit in units:
                self._finish_together(unit, pool)
            for unit in units:
                self._place(unit)
        except Exception as error:
            for song in songs:
                try:
                    self._put_away(song, INTERRUPTED)
                except Exception as other:  # the next start takes it away
                    error.add_note(f"{song.source}: {other}")
            raise

    # -- make -----------------------------------------------------------------------------------

    def _settle_album(self, unit: Unit) -> None:
        """An album that goes together and stopped in the middle: its songs that were written go
        back, and it is made again as a whole. When a song of it was refused, it stays as it was."""

        befores = [song.before for song in unit.songs if song.before is not None]
        states = {entry.state for entry in befores}
        whole = len(befores) == len(unit.songs) and states == {"COMMITTED"}
        if not unit.together or not befores or whole:
            return
        bad = next((e for e in befores if e.state != "COMMITTED"), None)
        for song in unit.songs:
            if song.before is None or song.before.state != "COMMITTED":
                continue
            back = self._undone(song.before)
            song.before = back
            if back.state == "COMMITTED":
                bad = back
        if bad is not None:
            reason = _ALBUM_HELD.format(file=Path(bad.scope).name)
            for song in unit.songs:
                song.refused = "" if song.before is not None else reason
            return
        for song in unit.songs:
            song.before = None

    def _begin(self, song: Song) -> None:
        if song.before is not None or song.refused:
            return
        work = self.earlier.as_it_is(song.work)
        song.work, song.plan = work, work.plan
        try:
            begun = self.transaction.begin(
                replace(work.item, status="ready"),
                recovery_root=self.recovery_root,
                run_id=self.earlier.owner,
                operation_id=self.earlier.new_id(self.run_id, song.index),
                companions=(*work.item.lyrics_copies, *work.album_copies),
                playlist_bound=self.playlists.affects(song.source),
                sound=self.maker.record(work),
                enhanced_may_replace=song.key in self.enhanced,
            )
        except (MetadataMutationError, OSError, ValueError) as error:
            song.refused = without_codes(error)
            return
        if isinstance(begun, JournalEntry):  # another write began it first
            song.refused = begun.message
        else:
            song.begun = begun

    def _make(self, song: Song, unit: Unit) -> ConversionStage:
        """The new file with everything but the loudness of its album."""

        begun = song.begun
        if begun is None:
            raise ValueError("The song was not begun.")

        def prepare(original: Path, stage: Path) -> StageVerifier:
            plan = song.plan
            if plan is None:
                digest = copy_as_it_is(original, stage)
                return lambda: _same_file(stage, digest)
            if unit.shares:
                song.proof = proof = self.maker.make(original, stage, plan, song.context)
                if unit.together or proof.too_loud(plan):
                    made = sha256_of(stage)
                    return lambda: _still(stage, made, proof)
            else:
                song.proof = proof = self.maker.make_alone(original, stage, plan, song.context)
            song.said = self.maker.tag(original, stage, plan, proof)
            return self._recheck(stage, proof)

        return self.transaction.stage_prepared(begun, prepare)

    def _finish_together(self, unit: Unit, pool: ThreadPoolExecutor) -> None:
        """The second try of the songs that share a gain, and the loudness of a whole album."""

        if not unit.shares:
            return
        made = [song for song in unit.songs if song.is_made and song.proof is not None]
        if unit.together and len(made) != len(unit.songs):
            return
        over = max(
            (song.proof.over_db(song.plan) for song in made if song.proof and song.plan),
            default=0.0,
        )
        if over > 0:
            for song in made:
                song.plan = song.plan.quieter(over) if song.plan is not None else None
            self._again(made, pool, lambda song: self._quieter(song, unit))
        if not unit.together or any(song.error for song in made):
            return
        proofs = [song.proof for song in made if song.proof is not None]
        targets = [song.work.item.target for song in made if song.work.item.target is not None]
        album = AlbumLoudness.of(proofs, targets)
        self._again(made, pool, lambda song: self._with_album(song, album))

    def _again(
        self,
        songs: Sequence[Song],
        pool: ThreadPoolExecutor,
        prepare: Callable[[Song], Callable[[Path, Path], StageVerifier]],
    ) -> None:
        def once_more(song: Song) -> ConversionStage:
            if song.stage is None:
                raise ValueError("The song was not made.")
            return self.transaction.retag_prepared(song.stage, prepare(song))

        for song, stage in zip(songs, _all(pool, once_more, songs), strict=True):
            song.stage = stage

    def _quieter(self, song: Song, unit: Unit) -> Callable[[Path, Path], StageVerifier]:
        def prepare(_first: Path, stage: Path) -> StageVerifier:
            plan, original = song.plan, _original(song)
            if plan is None:
                raise ValueError("The song has no plan.")
            song.proof = proof = self.maker.make(original, stage, plan, song.context)
            if proof.too_loud(plan):
                raise ValueError(too_loud(plan))
            if unit.together:
                made = sha256_of(stage)
                return lambda: _still(stage, made, proof)
            song.said = self.maker.tag(original, stage, plan, proof)
            return self._recheck(stage, proof)

        return prepare

    def _with_album(
        self, song: Song, album: AlbumLoudness | None
    ) -> Callable[[Path, Path], StageVerifier]:
        def prepare(first: Path, stage: Path) -> StageVerifier:
            plan, proof = song.plan, song.proof
            if plan is None or proof is None:
                raise ValueError("The song was not made.")
            copy_as_it_is(first, stage)
            song.said = self.maker.tag(_original(song), stage, plan, proof, album)
            return self._recheck(stage, proof)

        return prepare

    def _recheck(self, stage: Path, proof: SoundProof) -> StageVerifier:
        def verify() -> StageAudioProof:
            self.maker.recheck(stage, proof)
            return _proof_of(proof)

        return verify

    # -- put into place -------------------------------------------------------------------------

    def _place(self, unit: Unit) -> None:
        if not unit.together:
            for song in unit.songs:
                self._place_alone(song)
            return
        fresh = [song for song in unit.songs if song.before is None]
        bad = next((song for song in fresh if not song.is_made), None)
        if any(song.error == STOPPED for song in fresh):
            for song in fresh:
                if song.error and song.error != STOPPED:
                    self._put_away(song, song.error)
                else:
                    self._put_away(song, INTERRUPTED, paused=True)
        elif bad is not None:
            reason = _ALBUM_HELD.format(file=bad.source.name)
            for song in unit.songs:
                why = song.error or reason
                self._told(song, song.before or self._put_away(song, why), why)
        else:
            self._place_together(unit.songs)

    def _place_alone(self, song: Song) -> None:
        if song.before is not None:
            self._told(song, song.before)
        elif song.error == STOPPED:
            self._put_away(song, INTERRUPTED, paused=True)
        elif song.stage is None:
            self._told(song, None, song.error)
        else:
            stage, song.stage = song.stage, None
            self._told(song, self._took_place(song, stage))

    def _place_together(self, songs: Sequence[Song]) -> None:
        """All songs of the album, or none: a song that can't take its place takes the others
        back."""

        placed: list[JournalEntry] = []
        for song in songs:
            if song.stage is None:
                if song.before is not None:
                    placed.append(song.before)
                continue
            stage, song.stage = song.stage, None
            placed.append(self._took_place(song, stage))
            if placed[-1].state != "COMMITTED":
                break
        if len(placed) == len(songs) and all(entry.state == "COMMITTED" for entry in placed):
            for song, entry in zip(songs, placed, strict=True):
                self._told(song, entry)
            return
        reason = _ALBUM_HELD.format(file=Path(placed[-1].scope).name)
        for index in reversed(range(len(placed))):
            if placed[index].state == "COMMITTED":
                placed[index] = self._undone(placed[index])
        for index, song in enumerate(songs):
            ended = placed[index] if index < len(placed) else self._put_away(song, reason)
            self._told(song, ended, reason)

    def _undone(self, entry: JournalEntry) -> JournalEntry:
        try:
            back = self.transaction.undo(entry.entry_id)
        except ValueError:
            return entry  # the new file stays, and its row says so
        if back.state != "COMMITTED":
            self._in_place.discard(same_name(back.scope))
        self.playlists.committed(self.transaction.playlists.swaps(back, undo=True, required=False))
        self.written(back)
        return back

    def _took_place(self, song: Song, stage: ConversionStage) -> JournalEntry:
        for cue in self._due_sheets(song.source):
            try:
                stage = self.transaction.with_ready_file(stage, cue.target, cue.data)
            except (MetadataMutationError, OSError, ValueError) as error:
                self.left_behind.append(f"{cue.sheet.name} stays behind. {error}")
        entry = self.transaction.publish(stage, playlist_batch=self.playlists)
        if entry.state == "COMMITTED":
            self._in_place.add(same_name(song.source))
            self.playlists.committed(self.transaction.playlists.swaps(entry))
            self.written(entry)
        return entry

    def _due_sheets(self, source: Path) -> Iterator[CueCopy]:
        """The cue sheets that go along with this song: it is the last one that they name, and the
        others have their place."""

        for cue in self._sheets.get(same_name(source), ()):
            others = {same_name(song) for song in cue.songs} - {same_name(source)}
            if others <= self._in_place:
                yield cue

    def _put_away(self, song: Song, reason: str, *, paused: bool = False) -> JournalEntry | None:
        """Take away what was made for a song that is not written now."""

        stage, begun = song.stage, song.begun
        song.stage = song.begun = None
        if stage is None:
            stage = None if begun is None else ConversionStage(begun, None)
        if stage is None:
            return None
        if stage.error:
            stage = replace(stage, error=None)
        return self.transaction.discard_prepared(stage, reason, interrupted=paused)

    def _told(self, song: Song, entry: JournalEntry | None, reason: str = "") -> None:
        result = result_of(entry, song.work, reason)
        if result["state"] == "COMMITTED" and song.proof is not None:
            reduction = 0.0
            if song.work.plan and song.plan:
                reduction = song.work.plan.headroom_db - song.plan.headroom_db
            result["measured"] = measured_values(song.proof, reduction)
            if song.said:
                result["notes"] = list(song.said)
        self.results.append(result)
        self.progress(len(self.results), song.source)


def result_of(entry: JournalEntry | None, work: SoundWork, reason: str = "") -> dict[str, Any]:
    """One song of the answer. Only COMMITTED is done; the message says what the others are."""

    item = work.item
    if entry is None:
        return {
            "operation_id": None,
            "path": str(item.source),
            "target": None if item.target is None else str(item.target),
            "state": _NOTHING_CHANGED,
            "message": reason,
            "can_undo": False,
        }
    message = what_it_says(entry)
    return {
        "operation_id": entry.entry_id,
        "path": entry.scope,
        "target": str(entry.started["target"]),
        "state": entry.state,
        "message": message if entry.state != "UNDONE" or not reason else reason,
        "can_undo": can_undo(entry),
    }


def as_they_are(
    results: Sequence[dict[str, Any]], entries: Iterable[JournalEntry]
) -> list[dict[str, Any]]:
    """The songs of an answer by their entries now: somebody can have undone one since."""

    now = {entry.entry_id: entry for entry in entries}
    return [
        {
            **one,
            "state": entry.state,
            "message": what_it_says(entry),
            "can_undo": can_undo(entry),
        }
        if (entry := now.get(one["operation_id"])) is not None and entry.state != one["state"]
        else one
        for one in results
    ]


def last_entries(entries: Iterable[JournalEntry]) -> dict[str, JournalEntry]:
    """By song, the newest of the entries of one write."""

    return {same_name(entry.scope): entry for entry in entries}


def is_left(entry: JournalEntry | None) -> bool:
    """Whether a song is still to be written: nothing was done with it, or a stopped program left
    it in the middle and it was taken back."""

    return entry is None or was_interrupted(entry)


def still_to_write(songs: Sequence[Song]) -> list[Song]:
    """The songs that a run which goes on writes: those that are left, and all songs of an album
    that goes together and is not whole."""

    left: list[Song] = []
    for unit in units_of(songs):
        fresh = [song for song in unit.songs if song.before is None]
        whole = unit.together and all(
            song.before is None or song.before.state == "COMMITTED" for song in unit.songs
        )
        left += unit.songs if fresh and whole else fresh
    return left


def units_of(songs: Sequence[Song]) -> Iterator[Unit]:
    """The songs of one album are one unit, at the place of the first of them."""

    for found in _by_album(songs):
        together = found[0].work.together and found[0].work.album is not None
        own_gains = any(
            song.work.plan is not None and song.work.plan.does(StepKind.LOUDNESS) for song in found
        )
        shares = together or (
            len(found) > 1 and not own_gains and any(_shares(song.work.plan) for song in found)
        )
        yield Unit(found, together, shares)


def with_contexts(songs: Sequence[Song]) -> None:
    """Say what plays before and after each song of an album."""

    for members in _by_album(songs):
        plans = {song.key: song.work.plan for song in members if song.work.plan is not None}
        numbered = [song for song in members if song.key in plans]
        numbers = Counter((song.work.disc, song.work.number) for song in numbered)
        places = [
            AlbumPlace(song.key, path, song.work.disc, song.work.number, True)
            for song in numbered
            if song.work.number is not None
            and numbers[song.work.disc, song.work.number] == 1
            and (path := _original_of(song)) is not None
        ]
        around = contexts(places, plans) if len(places) > 1 else {}
        for song in members:
            song.context = around.get(song.key, ALONE)


def _original_of(song: Song) -> Path | None:
    """Where the song's own sound is: in the recovery folder once it was replaced."""

    entry = song.before
    if entry is None or entry.state != "COMMITTED" or entry.started["retire_source"] is not True:
        return song.source
    backup = Path(entry.started["backup"])
    return backup if backup.is_file() else None


def _by_album(songs: Sequence[Song]) -> list[list[Song]]:
    found: dict[str, list[Song]] = {}
    for song in songs:
        found.setdefault(song.work.album or f"alone {song.key}", []).append(song)
    return list(found.values())


def _shares(plan: SongPlan | None) -> bool:
    """Whether a second try of this song is one for its whole album: a limiter or the headroom of
    a plain conversion, but not a gain of its own."""

    return (
        plan is not None and plan.peak_limit_dbtp is not None and not plan.does(StepKind.LOUDNESS)
    )


def _at_once(units: Iterator[Unit], workers: int) -> Iterator[list[Unit]]:
    """Enough songs to keep every worker busy; an album is never split."""

    some: list[Unit] = []
    for unit in units:
        some.append(unit)
        if sum(len(one.songs) for one in some) >= workers:
            yield some
            some = []
    if some:
        yield some


def _all[A, B](pool: ThreadPoolExecutor, work: Callable[[A], B], items: Sequence[A]) -> list[B]:
    """Every answer. When one fails, the others are finished before that is told."""

    futures = [pool.submit(work, item) for item in items]
    wait(futures)
    return [future.result() for future in futures]


def _original(song: Song) -> Path:
    """Where the write reads the song: its verified copy, or the song itself when it stays."""

    if song.begun is None:
        raise ValueError("The song was not begun.")
    return song.begun.paths.read_from


def _same_file(stage: Path, digest: str) -> StageAudioProof:
    """A copy as it is: the proof is that of the whole file, not only of its samples."""

    if sha256_of(stage) != digest:
        raise ValueError("The copy changed before it was finished.")
    return StageAudioProof("identical_file", digest)


def _still(stage: Path, made: str, proof: SoundProof) -> StageAudioProof:
    if sha256_of(stage) != made:
        raise ValueError("The new file changed before it was finished.")
    return _proof_of(proof)


def _proof_of(proof: SoundProof) -> StageAudioProof:
    peak = proof.measure.true_peak_dbtp
    return StageAudioProof(
        proof.method, proof.output_pcm_sha256, peak if math.isfinite(peak) else None
    )


def same_name(path: Path | str) -> str:
    return os.path.normcase(str(path))


def _entry_id(run_id: str, index: int) -> str:
    return hashlib.sha256(f"{run_id}:{index}".encode("ascii")).hexdigest()[:32]


__all__ = [
    "Earlier",
    "Song",
    "SoundWriteRun",
    "Unit",
    "is_left",
    "last_entries",
    "result_of",
    "same_name",
    "still_to_write",
    "units_of",
    "with_contexts",
]
