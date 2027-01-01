"""Find silence and other songs at the start and end of songs, read-only (0.9.1).

The job behind ``audio.trim.find`` and the Tools page **Trim song starts and ends**. It writes no
audio file: it keeps what it measured (``audio_trim_scans``) and at most one proposal per file
(``audio_trim_findings``), which the trim tool may then be asked to preview.

1. **Stored facts.** :mod:`beatneat.application.audio_trim_copies` lines each song up with the
   library's other copies by their fingerprints. No file is read.
2. **A quick look at both edges** of every file (:mod:`beatneat.application.audio_trim_reads`):
   how much silence, whether the file starts or stops in the middle of sound, and pauses near the
   edges. A file that has not changed since is not read again.
3. **The exact measurement**, only for files with something at an edge: one complete decode that
   counts the samples, and for a possible radio recording the comparison with its other copy, or
   with the music after a pause when there is no copy.
4. **The judgement** (``domain/trim_plan``), from what is kept: changing a setting judges again
   and reads no file.

Files are worked a folder at a time, so an album's tracks are judged together (an album that plays
on from track to track is left alone) and songs that differ from their copies in the same way show.
Nothing is proposed for a song until its whole album has been looked at. What was read is kept at
the end of each folder, and at least every 30 seconds while files are read: a run that stops, or a
program that is killed, loses no more than that, and the next run goes on from there. Reads run in
worker processes, as many as the other audio checks use. A look at a few songs loads their folders
and their possible copies only.

A file, a name or a kept record that breaks the work on one song is that song's own result
(``problems``): the others go on, and what was found for it before still stands. Only what the
decoder finds in a file is kept; a read that failed for another reason is tried again by the next
run, and ``again`` reads files that were read before.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy.exc import DataError, IntegrityError

from beatneat.application.audio_trim_copies import (
    FEW_FILES,
    ChosenCopy,
    Song,
    choose_copy,
    line_up_songs,
    load_songs,
    recording_ids,
    recording_seconds,
    same_version,
    song_groups,
    unread_files,
)
from beatneat.application.audio_trim_reads import (
    SCAN_VERSION,
    EdgeJob,
    ExactJob,
    FileSnapshot,
    ReadAnswer,
    documents_fit,
    kept_edge,
    kept_evidence,
    kept_quiet,
    read_exactly,
    read_file_edges,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.parallel_work import ordered_map
from beatneat.audio.tempo_signal import analysis_available
from beatneat.db.audio_trim_repository import (
    AudioTrimRepository,
    FileKey,
    NewFinding,
    StoredScan,
)
from beatneat.domain.duplicate_copies import loose_title_key
from beatneat.domain.trim_evidence import (
    CONFIDENCE_LABELS,
    HELD_TEXT,
    LENGTH_MATCH_SECONDS,
    MAXIMUM_EXCESS_SECONDS,
    MINIMUM_EXTRA_SECONDS,
    SAME_SHIFT_FILES,
    AlbumJoins,
    HeldReason,
    RecordingFacts,
    RecordingVerdict,
    TrackEdges,
    album_joins,
    judge_recording,
    movement_of_a_work,
    names_live,
    names_medley,
    names_pause,
    recorders_shift,
    same_shift,
)
from beatneat.domain.trim_plan import (
    FileEdges,
    SilenceChoices,
    SilenceFacts,
    TrimPlan,
    plan_trim,
    silence_worth_reading,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

# The formats the trim tool can cut. A finding in any other could not be carried out.
TRIM_SUFFIXES: Final = (".mp3", ".flac", ".wav", ".aif", ".aiff")
_FOLDER_FILES: Final = 64
_LARGEST_BATCH: Final = 256
_ALBUM_FILES: Final = 80
# A larger folder is a heap of files: it witnesses nothing.
_WITNESS_FILES: Final = 2_000
# The quick look finds the end by a seek, which can be a little off: a silence that is nearly
# long enough is measured.
_NEARLY_SECONDS: Final = 0.3

_UNREAD: Final = "The last scan could not read this file."
# What was read is kept at the end of a folder, and at least this often.
_SAVE_EVERY_SECONDS: Final = 30.0
# A run names this many of the songs it could not read or check.
_PROBLEMS_NAMED: Final = 50
_LOGGER = logging.getLogger(__name__)
# What one odd song can raise while it is judged, and what the database can refuse about it.
_ODD: Final = (ArithmeticError, AttributeError, LookupError, TypeError, ValueError)
_REFUSED: Final = (DataError, IntegrityError, OverflowError, UnicodeError)

type Progress = Callable[[int, int, str], None]
type _Cancelled = Callable[[], bool]


class FinderUnavailable(ValueError):
    """The finder cannot go on here; the message says what to do."""


@dataclass(frozen=True, slots=True)
class FindOptions:
    """What one run uses: the decoder, how many files are read at once, the three settings and
    the number of worker processes for the fingerprints (0: automatic)."""

    ffmpeg: str
    processes: int
    choices: SilenceChoices = field(default_factory=SilenceChoices)
    worker_processes: int = 0


@dataclass(slots=True)
class _Tally:
    total: int = 0
    # A quick read counts as reached for cancellation, but the file may still
    # need an exact measurement before it counts as finished on screen.
    done: int = 0
    pending: int = 0
    read: int = 0
    reused: int = 0
    unreadable: int = 0
    # Of the unreadable ones: those the last scan could not read.
    scan: int = 0
    # Files that are not what the Library knows, and files that could not be reached: by path, as
    # one can go away between its two reads.
    changed: set[str] = field(default_factory=set)
    away: set[str] = field(default_factory=set)
    not_supported: int = 0
    exact: int = 0
    new: int = 0
    dismissed: int = 0
    held: Counter[HeldReason] = field(default_factory=Counter)
    confidences: Counter[str] = field(default_factory=Counter)
    reasons: Counter[str] = field(default_factory=Counter)
    # The songs that could not be read or checked, by path, and how many could not be checked.
    problems: dict[str, str] = field(default_factory=dict)
    not_checked: set[str] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class _File:
    """A file of the run with what the stored facts say about it."""

    song: Song
    chosen: ChosenCopy | None
    recording_seconds: float | None


class TrimFinder:
    """One run over a fixed list of files."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        options: FindOptions,
        *,
        after_read: Callable[[str], None] = lambda _path: None,
        may_write: Callable[[], bool] = lambda: True,
    ) -> None:
        self._sessions = session_factory
        self._options = options
        self._after_read = after_read
        self._may_write = may_write
        self._tally = _Tally()
        self._again = False
        self._saved_at = time.monotonic()
        self._cancelled: _Cancelled = lambda: False
        self._report: Progress = lambda _done, _total, _message: None
        self._songs: dict[int, Song] = {}
        self._by_key: dict[str, Song] = {}
        self._folders: dict[str, list[Song]] = {}
        # Recordings that wait for the rest of a large folder, which can speak for them.
        self._waiting: list[tuple[_File, StoredScan, AlbumJoins]] = []

    def run(
        self,
        track_ids: Iterable[int],
        *,
        again: bool = False,
        is_cancelled: _Cancelled | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        if is_cancelled is not None:
            self._cancelled = is_cancelled
        if progress is not None:
            self._report = progress
        self._again = again
        wanted = frozenset(track_ids)
        with self._sessions() as session:
            songs = load_songs(session, wanted)
            unread = unread_files(session, wanted)
        self._songs = {song.track_id: song for song in songs}
        self._by_key = {song.key: song for song in songs}
        scope = [song for song in songs if song.track_id in wanted]
        files = [song for song in scope if _can_be_cut(song)]
        for song in songs:
            if _can_be_cut(song):
                self._folders.setdefault(song.folder, []).append(song)
        self._tally = _Tally(
            total=len(scope) + len(unread),
            not_supported=len(scope) - len(files),
            unreadable=len(unread),
            scan=len(unread),
            problems=dict.fromkeys(unread[:_PROBLEMS_NAMED], _UNREAD),
        )
        self._tally.done = self._tally.not_supported + len(unread)
        self._say("Comparing the stored fingerprints")
        radio = analysis_available()
        chosen, lengths = self._copies(songs, files) if radio else ({}, {})
        batches = list(_by_folder(files))
        for number, batch in enumerate(batches, start=1):
            if self._cancelled():
                break
            folder = batch[-1].folder
            more = number < len(batches) and batches[number][0].folder == folder
            self._work(
                [
                    _File(song, chosen.get(song.track_id), lengths.get(song.track_id))
                    for song in batch
                ],
                goes_on=folder if more else None,
            )
        return _summary(self._tally, radio=radio, cancelled=self._cancelled())

    def _say(self, message: str) -> None:
        tally = self._tally
        self._report(tally.done - tally.pending, tally.total, message)

    # -- one odd song ------------------------------------------------------------------------

    def _unreadable(self, song: Song) -> None:
        self._tally.unreadable += 1
        self._problem(song, "The sound of this file could not be read.")

    def _failed(self, song: Song, *, copy: bool = False) -> None:
        """A passing problem: nothing is said about the file, and the next run reads it."""

        self._tally.unreadable += 1
        self._problem(
            song,
            "The other copy it is compared with could not be read this time."
            if copy
            else "This file could not be read this time.",
        )

    def _odd(self, song: Song, error: Exception) -> None:
        """This song could not be checked; the others go on."""

        if song.key in self._tally.not_checked:
            return
        self._tally.not_checked.add(song.key)
        self._problem(song, "This song could not be checked. Its details or records are damaged.")
        _LOGGER.warning("Track %s could not be checked: %s.", song.track_id, type(error).__name__)

    def _waits(self, song: Song) -> None:
        """Its album is not known in full, so nothing is said about this song yet."""

        if self._cancelled() or song.key in self._tally.not_checked:
            return
        self._tally.not_checked.add(song.key)
        self._problem(
            song, "Another song of its album could not be read this time, so nothing was decided."
        )

    def _problem(self, song: Song, message: str) -> None:
        if len(self._tally.problems) < _PROBLEMS_NAMED:
            self._tally.problems.setdefault(song.path, message)

    # -- stored facts ------------------------------------------------------------------------

    def _copies(
        self, songs: Sequence[Song], files: Sequence[Song]
    ) -> tuple[dict[int, ChosenCopy], dict[int, float]]:
        """Each file's other copy, where one disagrees at an edge, and its recording's length."""

        if not files or self._cancelled():
            return {}, {}
        wanted = frozenset(song.track_id for song in files)
        with self._sessions() as session:
            few = [song.track_id for song in songs] if len(wanted) <= FEW_FILES else None
            recordings = recording_ids(session, few)
            known = recording_seconds(
                session, {recordings[track] for track in wanted if track in recordings}
            )
        lengths = {
            track: known[recordings[track]]
            for track in wanted
            if track in recordings and recordings[track] in known
        }
        groups = song_groups(songs, recordings)
        everything = len(wanted) == len(songs)
        if not everything:
            places = {index for index, song in enumerate(songs) if song.track_id in wanted}
            groups = [group for group in groups if places.intersection(group)]
        lined_up = line_up_songs(
            self._sessions,
            songs,
            groups,
            wanted=None if everything else wanted,
            processes=self._options.worker_processes,
            is_cancelled=self._cancelled,
            progress=lambda done, total: self._say(
                f"Comparing the stored fingerprints ({done:,} of {total:,} parts)"
            ),
        )
        chosen: dict[int, ChosenCopy] = {}
        for song in files:
            pause_for_gui()
            found = choose_copy(
                song, lined_up.get(song.track_id, ()), self._songs, lengths.get(song.track_id)
            )
            if found is not None:
                chosen[song.track_id] = found
        return chosen, lengths

    # -- one batch: whole folders ------------------------------------------------------------

    def _work(self, batch: Sequence[_File], *, goes_on: str | None) -> None:
        """Look at these files and judge them. ``goes_on``: the folder the next files are in."""

        scans = self._quick_looks([item.song for item in batch], counted=True)
        albums: dict[str, AlbumJoins | None] = {}
        asked: dict[int, ExactJob] = {}
        for item in batch:
            scan = scans.get(item.song.key)
            if scan is None or scan.state != "read":
                continue
            try:
                job = self._exact_job(item, scan)
                place = _album_key(item.song)
                if job is not None and place not in albums:
                    albums[place] = self._album(item.song, scans)
            except FinderUnavailable:
                raise
            except _ODD as error:
                self._odd(item.song, error)
                continue
            if job is not None:
                asked[item.song.track_id] = job
        jobs = {
            track: job
            for track, job in asked.items()
            if (scans[self._songs[track].key].exact or {}).get("asked") != job.asked()
        }
        self._tally.pending = len(jobs)
        measured = self._measure(jobs, scans)
        waited = [one for one in self._waiting if one[0].song.folder != goes_on]
        self._waiting = [one for one in self._waiting if one[0].song.folder == goes_on]
        shifts = self._shifts(
            {item.song.folder for item in batch if item.song.track_id in asked}
            | {item.song.folder for item, _scan, _album in waited},
            scans | measured,
        )
        judged: list[FileKey] = []
        findings: list[NewFinding] = []

        def judge(item: _File, scan: StoredScan, album: AlbumJoins | None) -> None:
            """What this song's exact measurement says, if there is one."""

            finding: NewFinding | None = None
            if album is not None and scan.exact is not None:
                witnesses = _witnesses(item.song, shifts.get(item.song.folder, {}))
                if item.song.folder == goes_on and _alone(scan.exact, witnesses):
                    self._waiting.append((item, scan, album))
                    return
                try:
                    finding = self._judge(item, scan.key, scan.exact, album, witnesses)
                except _ODD as error:
                    self._odd(item.song, error)
                    return
            judged.append(scan.key)
            if finding is not None:
                findings.append(finding)

        for waiting in waited:
            judge(*waiting)
        for item in batch:
            track, key = item.song.track_id, item.song.key
            scan = measured.get(key) or scans.get(key)
            if (
                scan is None
                or (track in jobs and key not in measured)
                or key in self._tally.not_checked
            ):
                # Changed, cancelled, never read or odd: what was found before still stands.
                continue
            if track not in asked or scan.state != "read" or scan.exact is None:
                judge(item, scan, None)
            elif (album := albums[_album_key(item.song)]) is None:
                self._waits(item.song)
            else:
                judge(item, scan, album)
        self._save((), judged, findings)
        if not self._cancelled():
            self._say(batch[-1].song.path)

    def _quick_looks(self, files: Sequence[Song], *, counted: bool) -> dict[str, StoredScan]:
        """The quick look at each file, from the store or read now. ``counted``: these are files
        of the run, not their album's other tracks."""

        tally = self._tally
        scans = {} if counted and self._again else self._kept(files)
        left = [song for song in files if song.key not in scans]
        if counted:
            tally.reused += len(scans)
            tally.done += len(scans)
            tally.pending += sum(scan.state == "read" for scan in scans.values())
            for song in files:
                if song.key in scans and scans[song.key].state == "unreadable":
                    self._unreadable(song)
            if scans and not left:
                self._say(files[-1].path)
        if not left or self._cancelled():
            return scans
        read: list[StoredScan] = []
        jobs = [EdgeJob(_snapshot(song), song.seconds) for song in left]
        answers = self._read(read_file_edges, left, jobs)
        for number, (song, (outcome, document)) in enumerate(answers, start=1):
            if counted:
                tally.done += 1
                tally.pending += outcome == "read"
                self._gone(song, outcome)
                tally.read += outcome in ("read", "unreadable")
                if outcome == "unreadable":
                    self._unreadable(song)
                elif outcome == "failed":
                    self._failed(song)
                self._say(song.path)
            if outcome != "changed" and outcome != "away":
                scan = StoredScan(_key(song), outcome, {} if outcome == "failed" else document)
                read.append(scan)
                if outcome != "failed":
                    scans[song.key] = scan
            self._keep(read, left[number:])
        self._save(read, (), ())
        return scans

    def _gone(self, song: Song, outcome: str) -> None:
        if outcome == "changed":
            self._tally.changed.add(song.key)
        elif outcome == "away":
            self._tally.away.add(song.key)

    def _keep(self, read: list[StoredScan], left: Sequence[Song]) -> None:
        """Save what was read at the end of each folder, and at least every 30 seconds, so that
        a kill costs little. ``left``: the files that are read after this one."""

        folder = self._by_key[read[-1].key.normalized_path].folder if read else ""
        if read and (
            not left
            or left[0].folder != folder
            or time.monotonic() - self._saved_at >= _SAVE_EVERY_SECONDS
        ):
            self._save(read, (), ())
            read.clear()

    def _kept(self, files: Iterable[Song]) -> dict[str, StoredScan]:
        """The stored measurements of these files that can still be read."""

        with self._sessions() as session:
            kept = AudioTrimRepository(session).scans(map(_key, files), version=SCAN_VERSION)
        return {
            key: scan
            for key, scan in kept.items()
            if scan.state != "read" or documents_fit(scan.edges, scan.exact)
        }

    def _shifts(
        self, folders: Iterable[str], known: Mapping[str, StoredScan]
    ) -> dict[str, dict[str, float]]:
        """By how much each song of a folder is shifted against its own copy, for those that are:
        by folder and the song's title."""

        found: dict[str, dict[str, float]] = {}
        for folder in folders:
            songs = self._folders.get(folder, [])
            if len(songs) > _WITNESS_FILES:
                continue
            kept = self._kept(song for song in songs if song.key not in known)
            for song in songs:
                scan = known.get(song.key) or kept.get(song.key)
                exact = None if scan is None or scan.state != "read" else scan.exact
                if exact is None or exact["asked"][0] != "copy":
                    continue
                evidence = kept_evidence(exact.get("edges"))
                shift = None if evidence is None else recorders_shift(*evidence)
                if shift is not None:
                    found.setdefault(folder, {})[_title(song)] = shift
        return found

    def _read[J](
        self,
        function: Callable[..., ReadAnswer],
        files: Sequence[Song],
        jobs: Sequence[J],
    ) -> Iterator[tuple[Song, ReadAnswer]]:
        processes = self._options.processes
        with closing(
            ordered_map(
                partial(function, ffmpeg=self._options.ffmpeg),
                jobs,
                processes=processes,
                shared_reads=True,
                window=processes,
                minimum_items=2,
                chunk_size=1,
                pause=pause_for_gui,
                should_stop=self._cancelled,
                on_worker_loss=lambda _job, _reason: ("failed", {}),
            )
        ) as results:
            for song, result in zip(files, results, strict=False):
                self._after_read(song.path)
                yield song, result

    def _exact_job(self, item: _File, scan: StoredScan) -> ExactJob | None:
        """The exact measurement this file calls for, if any."""

        file = _snapshot(item.song)
        start, end = kept_edge(scan.edges, "start"), kept_edge(scan.edges, "end")
        chosen = item.chosen
        copy = None if chosen is None else self._songs.get(chosen.track_id or 0)
        if (
            chosen is not None
            and copy is not None
            and (
                (
                    start.abrupt
                    and chosen.extra_start >= MINIMUM_EXTRA_SECONDS
                    and not chosen.other_copy_start
                )
                or (
                    end.abrupt
                    and chosen.extra_end >= MINIMUM_EXTRA_SECONDS
                    and not chosen.other_copy_end
                )
            )
        ):
            return ExactJob(
                file,
                _snapshot(copy),
                chosen.extra_start,
                chosen.extra_end,
            )
        if chosen is None:
            # With other copies at hand, they have already said that nothing is too much.
            pauses = (
                start.pauses if start.abrupt else (),
                end.pauses if end.abrupt else (),
            )
            if any(pauses) and _may_be_recorded(item, both_cut=start.abrupt and end.abrupt):
                return ExactJob(file, pauses_start=pauses[0], pauses_end=pauses[1])
        choices = self._options.choices
        nearly = SilenceChoices(
            max(0.5, choices.least_seconds - _NEARLY_SECONDS),
            choices.keep_seconds,
            choices.level_db,
        )
        if silence_worth_reading(start.quiet, end.quiet, nearly, SilenceFacts()):
            return ExactJob(file)
        return None

    def _album(self, song: Song, scans: Mapping[str, StoredScan]) -> AlbumJoins | None:
        """Whether the album of ``song`` plays on from track to track, or None while one of its
        tracks has not been looked at. The other tracks are looked at too when the run does not
        cover them."""

        if not song.album or not isinstance(song.track_number, int):
            return AlbumJoins()
        place = _album_key(song)
        tracks = [
            other
            for other in self._folders.get(song.folder, ())
            if isinstance(other.track_number, int) and _album_key(other) == place
        ]
        if not 2 <= len(tracks) <= _ALBUM_FILES:
            return AlbumJoins()
        known = dict(scans)
        missing = [other for other in tracks if other.key not in known]
        if missing:
            known.update(self._quick_looks(missing, counted=False))
        if any(other.key not in known for other in tracks):
            return None
        return album_joins(
            TrackEdges(
                other.key,
                other.disc_number or 1,
                other.track_number or 0,
                kept_edge(known[other.key].edges, "start").edge_db,
                kept_edge(known[other.key].edges, "end").edge_db,
            )
            for other in tracks
            if known[other.key].state == "read"
        )

    def _measure(
        self, jobs: Mapping[int, ExactJob], scans: Mapping[str, StoredScan]
    ) -> dict[str, StoredScan]:
        if not jobs or self._cancelled():
            return {}
        files = [self._songs[track] for track in jobs]
        measured: dict[str, StoredScan] = {}
        read: list[StoredScan] = []
        answers = self._read(read_exactly, files, list(jobs.values()))
        for number, (song, (outcome, document)) in enumerate(answers, start=1):
            self._say(f"Measuring {song.name}")
            self._tally.pending -= 1
            self._gone(song, outcome)
            if outcome == "failed":
                self._failed(song, copy=document.get("why") == "copy")
                # Listed as not read; what was found for it before still stands.
                read.append(StoredScan(_key(song), "failed", {}))
            elif outcome in ("read", "unreadable"):
                scan = scans[song.key]
                self._tally.exact += 1
                if outcome == "unreadable":
                    self._unreadable(song)
                    scan = StoredScan(scan.key, "unreadable", scan.edges)
                else:
                    scan = StoredScan(scan.key, "read", scan.edges, document)
                measured[song.key] = scan
                read.append(scan)
            self._keep(read, files[number:])
        self._save(read, (), ())
        return measured

    # -- the judgement -----------------------------------------------------------------------

    def _judge(
        self,
        item: _File,
        key: FileKey,
        exact: Mapping[str, Any],
        album: AlbumJoins,
        witnesses: Sequence[float],
    ) -> NewFinding | None:
        song = item.song
        rate, total = int(exact["sample_rate"]), int(exact["total_samples"])
        evidence = kept_evidence(exact.get("edges"))
        with_copy = exact["asked"][0] == "copy"
        chosen = item.chosen
        copy = self._songs.get(chosen.track_id or 0) if with_copy and chosen is not None else None
        verdict: RecordingVerdict | None = None
        if evidence is not None and (copy is not None or not with_copy):
            facts = replace(
                _facts(item, copy, exact, album, total / rate),
                same_shift=_seconded(recorders_shift(*evidence), witnesses),
            )
            verdict = judge_recording(*evidence, facts)
        plan = plan_trim(
            FileEdges(rate, total, kept_quiet(exact.get("start")), kept_quiet(exact.get("end"))),
            self._options.choices,
            SilenceFacts(
                named_pause=names_pause(song.title, song.name),
                movement=movement_of_a_work(song.title, song.genre),
                continuous_album=album.continuous,
            ),
            recording=verdict,
            evidence=evidence,
        )
        if plan is None:
            return None
        if not isinstance(plan, TrimPlan):
            self._tally.held[plan] += 1
            return None
        return self._finding(item, key, plan, copy, rate, total, str(exact["identity"]))

    def _finding(
        self,
        item: _File,
        key: FileKey,
        plan: TrimPlan,
        copy: Song | None,
        rate: int,
        total: int,
        identity: str,
    ) -> NewFinding:
        evidence: dict[str, Any] = {"reasons": list(plan.reasons)}
        for name, seconds in (
            ("overlap_start_seconds", plan.overlap_start_seconds),
            ("overlap_end_seconds", plan.overlap_end_seconds),
        ):
            if seconds:
                evidence[name] = seconds
        if item.recording_seconds is not None:
            evidence["recording_seconds"] = round(item.recording_seconds, 1)
        names: set[str] = {
            name for name in (plan.start_reason, plan.end_reason) if name is not None
        }
        if plan.offer == "compare":
            names.add("compare")
        else:
            copy = None
        self._tally.confidences[plan.confidence] += 1
        self._tally.reasons.update(names)
        return NewFinding(
            key,
            item.song.path,
            rate,
            total,
            plan.keep_from,
            plan.keep_to,
            plan.start_reason,
            plan.end_reason,
            plan.confidence,
            plan.offer,
            identity,
            None if copy is None else copy.path,
            None if copy is None else copy.key,
            evidence,
        )

    def _save(
        self,
        scans: Iterable[StoredScan],
        judged: Sequence[FileKey],
        findings: Sequence[NewFinding],
    ) -> None:
        kept = list(scans)
        self._saved_at = time.monotonic()
        if not kept and not judged:
            return
        if not self._may_write():
            raise FinderUnavailable(
                "The inventory writer became unavailable. Start again to go on where it stopped."
            )
        try:
            self._write(kept, judged, findings)
        except _REFUSED:
            # One row the database refuses: keep the others, a file at a time.
            files = dict.fromkeys((*(scan.key for scan in kept), *judged))
            for key in files:
                try:
                    self._write(
                        [scan for scan in kept if scan.key == key],
                        [one for one in judged if one == key],
                        [finding for finding in findings if finding.key == key],
                    )
                except _REFUSED as error:
                    self._odd(self._by_key[key.normalized_path], error)

    def _write(
        self,
        scans: Sequence[StoredScan],
        judged: Sequence[FileKey],
        findings: Sequence[NewFinding],
    ) -> None:
        new = dismissed = 0
        with self._sessions.begin() as session:
            repository = AudioTrimRepository(session)
            repository.save_scans(scans, version=SCAN_VERSION)
            if judged:
                new, dismissed = repository.save_findings(judged, findings)
        self._tally.new += new
        self._tally.dismissed += dismissed


def _title(song: Song) -> str:
    return loose_title_key(song.title) or song.key


def _witnesses(song: Song, shifts: Mapping[str, float]) -> list[float]:
    """The shifts of the other songs of the folder; another file of this song witnesses
    nothing."""

    own = _title(song)
    return [shift for title, shift in shifts.items() if title != own]


def _seconded(shift: float | None, witnesses: Sequence[float]) -> int:
    """How many of these were cut late, or early, by about as much."""

    return 0 if shift is None else sum(same_shift(shift, one) for one in witnesses)


def _alone(exact: Mapping[str, Any], witnesses: Sequence[float]) -> bool:
    """A recording against its copy whose neighbours do not speak for it yet."""

    evidence = kept_evidence(exact.get("edges")) if exact["asked"][0] == "copy" else None
    shift = None if evidence is None else recorders_shift(*evidence)
    return shift is not None and _seconded(shift, witnesses) < SAME_SHIFT_FILES


def _facts(
    item: _File,
    copy: Song | None,
    exact: Mapping[str, Any],
    album: AlbumJoins,
    seconds: float,
) -> RecordingFacts:
    song, chosen = item.song, item.chosen
    copy_seconds = exact.get("copy_seconds")
    return RecordingFacts(
        file_seconds=seconds,
        recording_seconds=item.recording_seconds,
        copy_seconds=float(copy_seconds) if isinstance(copy_seconds, int | float) else None,
        has_copy=copy is not None,
        clean_copies=chosen.agreeing if chosen is not None and copy is not None else 0,
        other_copy_start=chosen is not None and chosen.other_copy_start,
        other_copy_end=chosen is not None and chosen.other_copy_end,
        joined_start=song.key in album.starts,
        joined_end=song.key in album.ends,
        continuous_album=album.continuous,
        live=names_live(song.title, song.album) or "live" in song.versions,
        medley=names_medley(song.title, song.album, song.name),
        other_version=copy is not None and not same_version(song, copy),
        bit_rate_kbps=round(song.bit_rate / 1000) if song.bit_rate else None,
    )


def _may_be_recorded(item: _File, *, both_cut: bool) -> bool:
    """Without another copy: cut at both ends, or longer than its recording. A file as long as
    its recording is not looked at."""

    if not analysis_available():
        return False
    if item.recording_seconds is None or item.song.seconds is None:
        return both_cut
    excess = item.song.seconds - item.recording_seconds
    if abs(excess) <= LENGTH_MATCH_SECONDS:
        return False
    return both_cut or LENGTH_MATCH_SECONDS < excess <= MAXIMUM_EXCESS_SECONDS


def _can_be_cut(song: Song) -> bool:
    return song.key.lower().endswith(TRIM_SUFFIXES)


def _key(song: Song) -> FileKey:
    return FileKey(song.key, song.size_bytes, song.modified_time_ns)


def _snapshot(song: Song) -> FileSnapshot:
    return FileSnapshot(song.path, song.size_bytes, song.modified_time_ns)


def _album_key(song: Song) -> str:
    return f"{song.folder}\0{(song.album or '').casefold()}"


def _by_folder(files: Sequence[Song]) -> Iterator[list[Song]]:
    """Batches that keep a folder's files together (a very large folder is divided)."""

    batch: list[Song] = []
    for song in sorted(files, key=lambda one: (one.folder, one.key)):
        new_folder = bool(batch) and batch[-1].folder != song.folder
        if (new_folder and len(batch) >= _FOLDER_FILES) or len(batch) >= _LARGEST_BATCH:
            yield batch
            batch = []
        batch.append(song)
    if batch:
        yield batch


def _unread(tally: _Tally, *, cancelled: bool) -> dict[str, int]:
    """0.9.10: the files of the scope that got no answer, by reason. With any of them, a look that
    found nothing doesn't mean that nothing is there."""

    counts = {
        "unreadable": tally.unreadable - tally.scan,
        "scan": tally.scan,
        "unreachable": len(tally.away),
        "changed": len(tally.changed - tally.away),
        "not_checked": len(tally.not_checked),
        "not_reached": max(0, tally.total - tally.done) if cancelled else 0,
    }
    return {reason: count for reason, count in counts.items() if count > 0}


def _summary(tally: _Tally, *, radio: bool, cancelled: bool) -> dict[str, Any]:
    held = [(reason, count) for reason, count in tally.held.items() if reason != "unclear"]
    result: dict[str, Any] = {
        "scope_count": tally.total,
        "read": tally.read,
        "reused": tally.reused,
        "measured_exactly": tally.exact,
        "unreadable": tally.unreadable,
        "not_checked": len(tally.not_checked),
        "problems": [
            {"path": path, "message": message} for path, message in tally.problems.items()
        ],
        "changed_or_unavailable": len(tally.changed | tally.away),
        "unreachable": len(tally.away),
        "not_supported": tally.not_supported,
        "unread": _unread(tally, cancelled=cancelled),
        "found": tally.new,
        "still_dismissed": tally.dismissed,
        "by_reason": dict(tally.reasons),
        "by_confidence": {
            name: tally.confidences[name] for name in CONFIDENCE_LABELS if tally.confidences[name]
        },
        "left_alone": [
            {"reason": reason, "count": count, "text": HELD_TEXT[reason]}
            for reason, count in sorted(held, key=lambda item: (-item[1], item[0]))
        ],
        "radio_check": "done" if radio else "needs_addon",
        "cancelled": cancelled,
        "media_changed": False,
    }
    if not radio:
        result["radio_check_message"] = (
            "Only silence was looked for. Finding other songs needs the audio-analysis add-on."
        )
    return result


__all__ = ["TRIM_SUFFIXES", "FindOptions", "FinderUnavailable", "TrimFinder"]
