"""Look at songs for the Sound workshop and plan what each one needs. Nothing is written.

The songs come folder by folder, so that an album is planned as a whole: one gain, one headroom,
and every song knows what plays before and after it. A folder is saved when all of it is planned;
a stop in the middle loses only the folders that were open.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from itertools import groupby
from pathlib import Path
from typing import Any, Final

from mutagen import MutagenError

from beatneat.application.apply_failure_text import SOURCE_MISSING
from beatneat.application.audio_trim import FolderNotes
from beatneat.application.cue_sheets import CueSheetPlan
from beatneat.application.failure_detail import without_codes
from beatneat.application.format_conversion_preview import (
    SAME_TARGET,
    ConversionCandidate,
    ConversionLocation,
    ConversionPlacement,
    ConversionPreviewItem,
    changed_since,
    place_song,
    plan_companions,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_file_identity,
    checked_source_status,
)
from beatneat.application.mutation_plan import CompanionMove, PathIdentity
from beatneat.application.sound_choice import (
    AlbumPlace,
    PlannedSong,
    SongToPlan,
    before_loudness,
    can_do_something,
    changes_the_level,
    combined,
    contexts,
    early_steps,
    hears_the_song_beside,
    lufs_of,
    new_format,
    own_format,
    plan_songs,
)
from beatneat.application.sound_followers import cue_sheets_of
from beatneat.application.sound_readings import (
    READING,
    Reading,
    ReadSilence,
    SongFacts,
    cut_chapters,
    cut_of,
    plays_on,
    times_that_would_move,
)
from beatneat.application.sound_rows import (
    WORK,
    WRITTEN,
    SoundStatus,
    SoundWork,
    after_of,
    before_of,
    notes_of,
    step_rows,
)
from beatneat.audio.chapters import lose_frames, read_chapters
from beatneat.audio.format_conversion_tags import read_conversion_tags
from beatneat.audio.lossless_codec import LosslessCodecError
from beatneat.audio.whole_tags import places_inside
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.audio_leveling import LevelingMode
from beatneat.domain.chapters import CUT_UNREADABLE, UNREADABLE, cut_texts
from beatneat.domain.format_conversion import (
    ConversionAudioPlan,
    ConversionPlanningError,
    ConversionTarget,
    plan_saved_audio,
)
from beatneat.domain.sound_chain import (
    ENHANCED_STAYS_AWAY,
    ChannelsStep,
    CutStep,
    LoudnessStep,
    RangeStep,
    SaveStep,
    SoundChain,
    SoundMark,
    SoundStep,
    StepKind,
    may_replace,
)
from beatneat.domain.sound_plan import (
    ALONE,
    LOST_MIX,
    NO_NAMES,
    Context,
    SampleRange,
    SongPlan,
    SoundAbilities,
    SoundCancelled,
    SoundEngine,
    SoundEngineError,
    SoundMeasure,
    lost_in_mix,
)
from beatneat.domain.trim_evidence import TrackEdges

# Songs that are looked at before their folders are saved. A folder is never split.
_AT_ONCE: Final = 48
_ONE_FORMAT: Final = frozenset({".flac", ".mp3", ".opus", ".ogg", ".wav", ".aiff"})
NAME_TAKEN: Final = (
    "The new file would have the name of the song itself. Choose another folder, another format, "
    "or let it replace the song."
)
# The page has these sentences in every language (``ui/sound_words.said_by_service``).
SONG_GONE: Final = (
    "The file isn't there now. Turn on its drive or share, or scan its folder if you moved the "
    "file."
)

type AlbumKey = tuple[str, tuple[str, str]]


def too_many_channels(chain: SoundChain, can: SoundAbilities, channels: int | None) -> bool:
    """Whether a song has more channels than an older ffmpeg takes for “Lift quiet parts”, unless
    it says which loudspeakers they belong to. That is only known when the song is read.

    Fewer channels are made before that step, so only those of the new file count."""

    nearer, fewer = chain.find(RangeStep), chain.find(ChannelsStep)
    if channels is None or nearer is None:
        return False
    return can.needs_names([nearer], min(channels, fewer.channels) if fewer else channels, ())


@dataclass(frozen=True, slots=True)
class CheckSong:
    """A song of the scope with what the Library knows. ``key`` is its normalized path."""

    candidate: ConversionCandidate
    key: str
    folder: str
    facts: SongFacts = field(default_factory=SongFacts)
    artist: str | None = None
    album: str | None = None
    album_key: AlbumKey | None = None
    album_id: str | None = None

    @property
    def path(self) -> Path:
        return self.candidate.path


# Says why these songs are not one whole album; None when they are.
type WholeAlbum = Callable[[AlbumKey, AbstractSet[str]], str | None]


@dataclass(frozen=True, slots=True)
class CheckChoice:
    """The chain with everything from Settings that decides what comes out."""

    chain: SoundChain
    placement: ConversionPlacement
    recovery_root: Path | None
    export_roots: tuple[Path, ...] = ()
    intake_folders: tuple[str, ...] = ()
    max_path: int | None = None
    flac_level: int = 8
    lossy_source_bits: int = 16
    enhanced_may_replace: bool = False

    @property
    def one_gain(self) -> bool:
        """Whether an album gets one gain, by its loudness as a whole."""

        loudness = self.chain.find(LoudnessStep)
        return loudness is not None and loudness.mode is not LevelingMode.TRACK

    @property
    def album_as_one(self) -> bool:
        """Whether what one song of an album needs is done to all of them."""

        return self.chain.find(LoudnessStep) is None or self.one_gain

    def suffix(self, source: Path) -> str:
        save = self.chain.find(SaveStep)
        return source.suffix.casefold() if save is None else save.target.suffix

    def surely_has_it(self, source: Path) -> bool:
        """A song that only the format is asked of and that has it already, by its name."""

        save = self.chain.find(SaveStep)
        return (
            save is not None
            and self.chain.kinds == (StepKind.SAVE,)
            and self.placement.location is ConversionLocation.BESIDE
            and not (save.sample_rate_cap_hz or save.sample_bits_cap or save.raise_rate_to_hz)
            and save.target.suffix in _ONE_FORMAT
            and source.suffix.casefold() == save.target.suffix
        )


@dataclass(slots=True)
class _Looked:
    """What is known of one song so far. ``status`` is set once it is decided."""

    song: CheckSong
    item: ConversionPreviewItem
    status: SoundStatus | None = None
    reason: str = ""
    why: str = ""  # "changed" and "unreadable" are counted apart
    reading: Reading | None = None
    audio: ConversionAudioPlan | None = None
    new_format: bool = False
    plan_song: SongToPlan | None = None
    planned: PlannedSong | None = None
    finished: SoundMeasure | None = None
    missed: float | None = None
    notes: list[str] = field(default_factory=list)
    album_copies: tuple[CompanionMove, ...] = ()

    def out(self, status: SoundStatus, reason: str, why: str = "") -> _Looked:
        self.status, self.reason, self.why = status, reason, why
        return self

    @property
    def plan(self) -> SongPlan | None:
        return None if self.planned is None else self.planned.plan

    @property
    def is_written(self) -> bool:
        return self.status in WRITTEN

    @property
    def name_taken(self) -> bool:
        """Whether the new file would have the place of the song, and may not replace it."""

        item = self.item
        return item.target == self.song.path and not item.same_path_replacement


@dataclass(slots=True)
class Claims:
    """The targets that earlier songs of the check have, and what a run that goes on had."""

    targets: set[str] = field(default_factory=set)
    folders: dict[Path, set[Path]] = field(default_factory=dict)


type Document = dict[str, Any]
type SaveSongs = Callable[[Sequence[tuple[str, Document]]], None]


class SoundCheck:
    """One check. ``run`` may go on where an earlier one stopped."""

    def __init__(
        self,
        engine: SoundEngine,
        read_silence: ReadSilence,
        choice: CheckChoice,
        *,
        whole_album: WholeAlbum,
        workers: int = 1,
        should_stop: Callable[[], bool] = lambda: False,
        said: Callable[[Path], None] = lambda _path: None,
    ) -> None:
        self._engine = engine
        self._read_silence = read_silence
        self._choice = choice
        self._chain = choice.chain
        self._whole_album = whole_album
        self._workers = workers
        self._should_stop = should_stop
        self._said = said

    def run(
        self,
        songs: Sequence[CheckSong],
        save: SaveSongs,
        *,
        earlier: Callable[[Sequence[str]], Mapping[str, Reading]] = lambda _keys: {},
        claims: Claims | None = None,
    ) -> bool:
        """Check ``songs`` (sorted by folder). False when it was stopped before the last one."""

        claims = claims or Claims()
        with ThreadPoolExecutor(self._workers, thread_name_prefix="sound-check") as pool:
            for some in _by_folder(songs, max(_AT_ONCE, 4 * self._workers)):
                if self._should_stop():
                    return False
                try:
                    found = self._folders(some, earlier([song.key for song in some]), claims, pool)
                except SoundCancelled:
                    return False
                if self._should_stop():
                    return False
                save(found)
                pause_for_gui()
        return True

    # -- the steps of one group of folders ------------------------------------------------------

    def _folders(
        self,
        songs: Sequence[CheckSong],
        earlier: Mapping[str, Reading],
        claims: Claims,
        pool: ThreadPoolExecutor,
    ) -> list[tuple[str, Document]]:
        looked: list[_Looked] = []
        for one in pool.map(lambda song: self._look(song, earlier.get(song.key)), songs):
            looked.append(one)
            if one.status is not None or not self._works_through(one):
                self._said(one.song.path)
        albums = _albums(looked)
        for album in albums:
            self._early(album)
        self._measure_after(looked, albums, pool)
        for album in albums:
            self._plan(album)
        self._finished(looked, albums, pool)
        folders, sheets = FolderNotes(), CueSheetPlan()
        open_songs = [one for one in looked if one.status is None]
        list(pool.map(lambda one: self._tags(one, folders, sheets), open_songs))
        self._targets(looked, claims)
        if self._choice.one_gain:
            for album in albums:
                self._keep_whole(album)
        return [(one.song.key, self._document(one)) for one in looked]

    def _look(self, song: CheckSong, earlier: Reading | None) -> _Looked:
        """Everything that is read of one song, as far as it does not depend on its album."""

        source, choice = song.path, self._choice
        item = ConversionPreviewItem(source, None, "unsupported")
        if choice.surely_has_it(source):
            return _Looked(song, item).out("unneeded", _has_format(choice.chain))
        if self._should_stop():
            raise SoundCancelled
        placed = place_song(
            song.candidate, choice.suffix(source), choice.placement, (), set(), choice.max_path
        )
        looked = _Looked(song, placed.item)
        if placed.status is None and not looked.name_taken:
            return self._in_the_way(looked)
        try:
            status = placed.status or checked_source_status(source)
            known = (status.st_size, status.st_mtime_ns)
            reading = earlier
            if reading is None or (reading.size_bytes, reading.modified_time_ns) != known:
                identity = capture_file_identity(source)
                reading = Reading(
                    identity.size_bytes,
                    identity.modified_time_ns,
                    identity.sha256_hex,
                    self._engine.look(source),
                )
            looked.reading = reading
            looked = self._format(looked)
            if looked.status is not None:
                return looked
            if looked.name_taken and self._chain.kinds == (StepKind.SAVE,):
                if not looked.new_format:
                    return looked.out("unneeded", _has_format(choice.chain))
                return looked.out("refused", NAME_TAKEN)
            if self._chain.find(CutStep) is not None and reading.silence is None:
                reading = replace(reading, silence=self._read_silence(source, self._should_stop))
            if reading.plain is None and self._measured_as_it_is(looked):
                measure = self._engine.measure(source, is_cancelled=self._should_stop)
                reading = reading.with_measure(None, measure)
            looked.reading = reading
            if changed_since(source, status, _identity(source, reading)):
                return looked.out("refused", "The song changed while it was checked.", "changed")
        except SoundCancelled:
            raise
        except SoundEngineError as error:
            return looked.out("refused", _plain(error), "unreadable")
        except ConversionPlanningError as error:
            return looked.out("refused", str(error))
        except (LosslessCodecError, MetadataMutationError, MutagenError, OSError) as error:
            return looked.out("refused", cannot_read(error), "unreadable")
        except ValueError as error:
            return looked.out("refused", str(error)[:300])
        return looked

    def _in_the_way(self, looked: _Looked) -> _Looked:
        item = looked.item
        if looked.name_taken:
            return looked.out("refused", NAME_TAKEN)
        why = "unreadable" if item.status == "unreadable" else ""
        reason = item.reason or "This song can't be written."
        return looked.out("refused", cannot_read(reason) if why else reason, why)

    def _format(self, looked: _Looked) -> _Looked:
        """The format of the new file. A song in a format that BeatNeat can't write has none
        until something is to be done to it."""

        if looked.reading is None:
            return looked
        sound, choice = looked.reading.sound, self._choice
        save = self._chain.find(SaveStep)
        channels = self._chain.find(ChannelsStep)
        most = None if channels is None else channels.channels
        own = own_format(looked.song.path.suffix, sound, flac_level=choice.flac_level)
        if save is None:
            if own is None:
                name = looked.song.path.suffix.removeprefix(".").upper()
                return looked.out(
                    "refused", f"BeatNeat can't write {name} files like this one. Add “Save as”."
                )
            looked.audio = plan_saved_audio(sound.audio, own, channels=most)
        else:
            options = save.options()
            if options.target is ConversionTarget.FLAC and options.quality is None:
                options = replace(options, quality=choice.flac_level)
            looked.audio = plan_saved_audio(
                sound.audio,
                options,
                channels=most,
                lossy_source_bits=save.lossy_source_bits or choice.lossy_source_bits,
                raise_rate_to_hz=save.raise_rate_to_hz,
            )
            whole = replace(looked.audio, channels=sound.audio.channels)
            looked.new_format = new_format(sound, None if own is None else own.target, whole)
        if looked.audio.target not in self._engine.abilities().targets:
            return looked.out("refused", "This FFmpeg can't write the format of the new file.")
        nearer = self._chain.find(RangeStep)
        return looked if nearer is None else self._with_names(looked, [nearer])

    def _with_names(self, looked: _Looked, steps: Sequence[SoundStep]) -> _Looked:
        """Refuse a song whose channels have no names when this ffmpeg needs them for a step."""

        if looked.reading is None or looked.audio is None:
            return looked
        own, new = looked.reading.sound.audio, looked.audio.channels
        speakers = own.speakers if new == own.channels else ()
        if self._engine.abilities().needs_names(steps, new, speakers):
            return looked.out("refused", NO_NAMES)
        return looked

    def _measured_as_it_is(self, looked: _Looked) -> bool:
        if changes_the_level(self._steps_for(looked)):
            return True
        return self._asks_how_loud(looked) and not self._works_through(looked)

    def _steps_for(self, looked: _Looked) -> list[SoundStep]:
        """The steps of the chain without those that can't do anything to this song."""

        if looked.reading is None:
            return list(self._chain.steps)
        audio = looked.reading.sound.audio
        return [step for step in self._chain.steps if can_do_something(step, audio)]

    def _asks_how_loud(self, looked: _Looked) -> bool:
        """Whether anything of the plan depends on the loudness or the peaks of the song."""

        kinds = {step.step for step in self._steps_for(looked)}
        if kinds - {StepKind.CUT, StepKind.SAVE}:
            return True
        if looked.audio is None or looked.reading is None:
            return False
        if not looked.new_format and StepKind.CUT not in kinds:
            return False
        source = looked.reading.sound.audio
        return (
            not looked.audio.target.lossless
            or not source.lossless
            or looked.audio.sample_rate_hz != source.sample_rate_hz
        )

    def _works_through(self, looked: _Looked) -> bool:
        """Whether the song is surely measured as the new file will be, not as it is: after a
        step that changes the level, or at a lower sample rate. A cut is only known later."""

        lower = (
            looked.audio is not None
            and looked.audio.sample_rate_hz < looked.audio.source_sample_rate_hz
            and self._asks_how_loud(looked)
        )
        return lower or changes_the_level(self._steps_for(looked))

    def _early(self, album: Sequence[_Looked]) -> None:
        """The steps before Loudness, for the songs of one album."""

        still = [one for one in album if one.status is None and one.reading is not None]
        cut = self._chain.find(CutStep)
        continuous = cut is not None and plays_on(_edges(still))
        ranges = [_range_lu(one) for one in still]
        widest = max((value for value in ranges if value is not None), default=None)
        for one, own_range in zip(still, ranges, strict=True):
            if one.reading is None or one.audio is None:
                continue
            keep: SampleRange | None = None
            not_cut = ""
            if cut is not None:
                keep, not_cut = cut_of(
                    cut, one.song.path, one.reading, one.song.facts, continuous=continuous
                )
            wide = widest if self._choice.album_as_one and own_range is not None else own_range
            steps, left_out = early_steps(
                self._chain,
                one.reading.sound,
                keep=keep,
                not_cut=not_cut,
                range_lu=wide,
                silent=one.reading.plain is not None and one.reading.plain.true_peak == 0,
            )
            if not any(step.step is StepKind.CUT for step in steps):
                keep = None
            one.plan_song = SongToPlan(
                one.song.key,
                one.reading.sound,
                one.reading.sha256,
                one.audio,
                one.new_format,
                steps,
                left_out,
                keep,
                one.reading.plain,
            )

    def _measure_after(
        self,
        looked: Sequence[_Looked],
        albums: Sequence[Sequence[_Looked]],
        pool: ThreadPoolExecutor,
    ) -> None:
        """How loud the new files are before their gain, where that isn't how loud the song is."""

        around: dict[str, Context] = {}
        if hears_the_song_beside(self._chain):
            for album in albums:
                plans = {
                    one.song.key: before_loudness(one.plan_song)
                    for one in album
                    if one.status is None and one.plan_song is not None
                }
                around.update(contexts(places(one.song for one in album), plans))

        def measure(one: _Looked) -> None:
            if one.status is not None or one.plan_song is None or one.reading is None:
                return
            if not self._asks_how_loud(one):
                return
            plan = before_loudness(one.plan_song)
            if plan.measured_after_steps:
                self._measure(one, plan, around.get(one.song.key, ALONE))
            elif one.reading.plain is None:
                self._measure(one, None, ALONE)

        for one, _done in zip(looked, pool.map(measure, looked), strict=True):
            if one.reading is not None and self._works_through(one):
                self._said(one.song.path)

    def _measure(self, one: _Looked, plan: SongPlan | None, context: Context) -> None:
        if one.reading is None or one.plan_song is None:
            return
        found = one.reading.measured(plan)
        if found is None:
            try:
                measure = self._engine.measure(
                    one.song.path, plan, context=context, is_cancelled=self._should_stop
                )
            except SoundEngineError as error:
                one.out("refused", _plain(error), "unreadable")
                return
            except OSError as error:
                one.out("refused", cannot_read(error), "unreadable")
                return
            one.reading = one.reading.with_measure(plan, measure)
            found = one.reading.measured(plan)
        plain = one.reading.plain
        if plan is not None and plan.does(StepKind.CHANNELS) and plain and found:
            before = plain.mean_square if plain.mean_square is not None else plain.true_peak**2
            after = found.mean_square if found.mean_square is not None else found.true_peak**2
            if lost_in_mix(before, after):
                one.out("held", LOST_MIX)
        one.plan_song = replace(one.plan_song, measure=found)

    def _plan(self, album: Sequence[_Looked]) -> None:
        still = [one for one in album if one.status is None and one.plan_song is not None]
        if self._choice.one_gain:
            groups = [still] if self._is_whole(album) else []
        elif self._choice.album_as_one:
            groups = [still]
        else:
            groups = [[one] for one in still]
        for group in groups:
            songs = [one.plan_song for one in group if one.plan_song is not None]
            planned = plan_songs(self._chain, songs, one_gain=self._choice.one_gain)
            for one in group:
                one.planned = planned[one.song.key]
                if one.plan is not None:
                    self._with_names(one, one.plan.steps)  # the limiter is only known now

    def _finished(
        self,
        looked: Sequence[_Looked],
        albums: Sequence[Sequence[_Looked]],
        pool: ThreadPoolExecutor,
    ) -> None:
        """A limiter changes the waveform. Only a constant gain can use the shifted histogram."""
        around: dict[str, Context] = {}
        for album in albums:
            plans = {one.song.key: one.plan for one in album if one.plan is not None}
            if any(plan.does(StepKind.LIMITER) for plan in plans.values()):
                around.update(contexts(places(one.song for one in album), plans))

        def measure(one: _Looked) -> None:
            plan = one.plan
            if one.status is not None or plan is None or one.planned is None:
                return
            if not plan.does(StepKind.LIMITER):
                return
            try:
                result = self._engine.measure(
                    one.song.path,
                    plan,
                    context=around.get(one.song.key, ALONE),
                    finished=True,
                    is_cancelled=self._should_stop,
                )
            except SoundCancelled:
                raise
            except (SoundEngineError, OSError) as error:
                one.out("refused", str(error), "unreadable")
                return
            one.finished = result
            one.planned = replace(
                one.planned,
                loudness_lufs=lufs_of(result),
                true_peak_dbtp=result.true_peak_dbtp,
                range_lu=result.range_lu,
            )

        limited = [one for one in looked if one.plan and one.plan.does(StepKind.LIMITER)]
        if limited:
            list(pool.map(measure, limited))
        target = self._chain.find(LoudnessStep)
        if target is None:
            return
        for album in albums:
            for group in [album] if self._choice.one_gain else [[one] for one in album]:
                active = [one for one in group if one.status is None and one.planned is not None]
                if not any(
                    (one.plan and one.plan.does(StepKind.LOUDNESS))
                    or (one.planned and one.planned.peak_limited)
                    for one in active
                ):
                    continue
                if self._choice.one_gain:
                    # A shared gain puts a limiter on all tracks if one needs it.
                    songs = [
                        replace(one.plan_song, measure=one.finished or one.plan_song.measure)
                        for one in active
                        if one.plan_song is not None
                    ]
                    gain = next(
                        (one.plan.gain_db for one in active if one.plan and not one.finished), 0.0
                    )
                    reach = lufs_of(combined(songs), gain)
                else:
                    reach = next(one.planned.loudness_lufs for one in active if one.planned)
                if reach is not None and abs(reach - target.target_lufs) > 0.1:
                    for one in active:
                        if one.planned:
                            one.missed = reach
                            one.planned = replace(one.planned, peak_limited=True)

    def _is_whole(self, album: Sequence[_Looked]) -> bool:
        """Whether an album can get one gain. If not, its songs are held with the reason."""

        first = album[0].song
        reason: str | None = None
        if first.album_key is None:
            reason = "It has no album in its tags, so its loudness can only be set by song."
        else:
            reason = self._whole_album(first.album_key, {one.song.key for one in album})
        bad = next((one for one in album if one.status is not None), None)
        if reason is None and bad is not None:
            reason = _bad_song(bad)
        if reason is None:
            return True
        for one in album:
            if one.status is None:
                one.out("held", reason)
        return False

    def _keep_whole(self, album: Sequence[_Looked]) -> None:
        """An album with one gain is written as a whole or not at all."""

        bad = next((one for one in album if one.status in {"held", "refused"}), None)
        if bad is None:
            return
        reason = _bad_song(bad)
        for one in album:
            if one.status in WRITTEN:
                one.out("held", reason)

    def _tags(self, one: _Looked, folders: FolderNotes, sheets: CueSheetPlan) -> None:
        """What the tags say about the plan: times that a cut would move, and what stays away."""

        plan, source = one.plan, one.song.path
        if plan is None or one.reading is None or one.name_taken:
            return
        renamed = one.item.target is not None and one.item.target.name != source.name
        try:
            if plan.does(StepKind.CUT):
                wrong = times_that_would_move(source, plan.keep, plan.source, folders)
                if wrong is not None:
                    one.out("held", wrong)
                    return
            # A copy takes its cue sheet along (``_cue_sheets``). That of a replaced song stays.
            sheet = sheets.match(source) if renamed and one.item.retire_source else None
            if sheet is not None and sheet.kind == "names":
                one.notes.append(f"The cue sheet {sheet.sheet} names this song and stays as it is.")
            tags = read_conversion_tags(source, plan.audio.target)
            same = not one.new_format or source.suffix.casefold() == plan.audio.target.suffix
            inside = places_inside(source) if same and _places_move(plan) else None
            stays = () if same else tags.unmapped
            if same and source.suffix.casefold() == ".m4a":
                # Its chapters are no tags, so they are planned like those of another format.
                stays = tuple(name for name in tags.unmapped if "hapter" in name)
            elif same and UNREADABLE in tags.unmapped and lose_frames(source):
                stays = (UNREADABLE,)
            if plan.does(StepKind.CUT):
                try:
                    # Also for another format: marks that can't be read are no marks to it.
                    marks = read_chapters(source)
                except ValueError:
                    one.out("held", CUT_UNREADABLE)
                    return
                moved = cut_chapters(marks if same else tags.chapters, plan)
                one.notes += cut_texts(moved)
                tags = replace(tags, chapters=moved.chapters)
            chapters = tags.chapter_preview(
                source,
                plan.audio,
                length_ms=round(plan.output_samples * 1000 / plan.audio.sample_rate_hz),
            )
            if chapters.reason:
                one.out("held", chapters.reason)
                return
            if chapters.note:
                one.notes.append(chapters.note)
        except (LosslessCodecError, MutagenError, OSError, ValueError, MemoryError) as error:
            one.out("refused", cannot_read(error), "unreadable")
            return
        if inside is not None:
            one.out("held", f"The {inside} inside the file would no longer fit the new sound.")
            return
        one.item = replace(
            one.item,
            tags_to_copy=tags.names(),
            unmapped_fields=stays,
            chapters=chapters,
        )

    def _targets(self, looked: Sequence[_Looked], claims: Claims) -> None:
        """The last word on each song: what is done, where it goes and what goes along."""

        choice, indexes = self._choice, []
        for index, one in enumerate(looked):
            if one.status is not None or one.reading is None:
                continue
            plan, item = one.plan, one.item
            if plan is None and (choice.placement.output_root is None or one.name_taken):
                one.out("unneeded", _nothing_to_do(one))
                continue
            target = item.target
            if target is None:
                one.out("refused", "This song can't be written.")
                continue
            if one.name_taken:
                one.out("refused", NAME_TAKEN)
                continue
            if (
                plan is not None
                and item.retire_source
                and not may_replace(plan.mark, enhanced_may_replace=choice.enhanced_may_replace)
            ):
                one.out("refused", ENHANCED_STAYS_AWAY)
                continue
            if (reason := _reserved(target, choice)) is not None:
                one.out("refused", reason)
                continue
            if (key := normalize_path(target)) in claims.targets:
                one.out("refused", SAME_TARGET)
                continue
            claims.targets.add(key)
            one.item = replace(
                item,
                status="ready",
                source_identity=_identity(one.song.path, one.reading),
                audio=None if plan is None else plan.audio,
            )
            indexes.append(index)
        items = [looked[index].item for index in indexes]
        copies = plan_companions(items, claims.targets, claims.folders, choice.intake_folders)
        moves = {group.sources[0]: group.moves for group in copies}
        for index, item in zip(indexes, items, strict=True):
            one = looked[index]
            one.item = item
            if item.status != "ready":
                one.out("refused", item.reason or "Its lyrics or covers can't go along.")
            elif one.plan is None:
                one.out("copy", f"Copied as it is. {_nothing_to_do(one)}")
            else:
                one.out("ready", "")
                one.notes = notes_of(one.plan, item, one.notes)
            one.album_copies = moves.get(item.source, ())
        self._cue_sheets([looked[index] for index in indexes])

    @staticmethod
    def _cue_sheets(looked: Sequence[_Looked]) -> None:
        """Which copies can't take their cue sheet along, and why. The write makes the new
        sheets."""

        cues = cue_sheets_of((one.item, one.plan) for one in looked if one.is_written)
        for one in looked:
            if (reason := cues.stays.get(one.song.path)) is not None:
                one.notes.append(reason)

    def _document(self, one: _Looked) -> Document:
        song, item = one.song, one.item
        written = one.is_written
        plan = one.plan if written else None
        work: SoundWork | None = None
        if written and one.reading is not None:
            work = SoundWork(
                item,
                one.reading.sound,
                plan,
                song.album_id,
                self._choice.one_gain and song.album_id is not None,
                song.facts.disc,
                song.facts.number,
                one.album_copies,
            )
        can_undo = written and self._choice.recovery_root is not None
        mark = SoundMark.KEEPS if plan is None else plan.mark
        planned = one.planned or PlannedSong(None)
        before = None if one.reading is None else before_of(one.reading)
        row = {
            "path": str(song.path),
            "target": str(item.target) if written and item.target is not None else None,
            "status": one.status,
            "reason": one.reason or None,
            "tick": can_undo and not (mark is SoundMark.ADDS and item.retire_source),
            "can_undo": can_undo,
            "change": None if work is None else work.key(),
            "album_group": song.album_id if work is not None and work.together else None,
            "title": song.facts.title,
            "artist": song.artist,
            "album": song.album,
            "mark": mark.value if written else None,
            "made_from_lossy": plan is not None
            and plan.audio.target.lossless
            and not plan.source.audio.lossless,
            "gain_db": 0.0 if plan is None else plan.gain_db,
            "headroom_db": 0.0 if plan is None else plan.headroom_db,
            "peak_limited": planned.peak_limited,
            "steps": step_rows(plan),
            "left_out": [
                {"step": left.step.value, "reason": left.reason} for left in planned.left_out
            ],
            "missed_target_lufs": one.missed,
            "notes": one.notes
            + (
                []
                if one.missed is None
                else [f"The target can't be reached. The result is {one.missed:.1f} LUFS."]
            ),
            "before": before,
            "after": (
                after_of(one.reading, planned, item.chapters)
                if written and one.reading is not None
                else None
            ),
        }
        document: Document = {"row": row, "why": one.why}
        if work is not None:
            document["work"] = WORK.dump_python(work, mode="json")
        if one.reading is not None:
            document["reading"] = READING.dump_python(one.reading, mode="json")
        return document


def places(songs: Iterable[CheckSong]) -> list[AlbumPlace]:
    """The songs of one album in their order. Two files with one number are copies: which of
    them the next song follows is not known."""

    numbered = [song for song in songs if song.facts.number and song.album_key is not None]
    count = Counter((song.facts.disc, song.facts.number) for song in numbered)
    return [
        AlbumPlace(song.key, song.path, song.facts.disc, song.facts.number or 0, True)
        for song in numbered
        if count[song.facts.disc, song.facts.number] == 1
    ]


def _by_folder(songs: Sequence[CheckSong], at_once: int) -> Iterator[list[CheckSong]]:
    some: list[CheckSong] = []
    for _folder, members in groupby(songs, key=lambda song: song.folder):
        some.extend(members)
        if len(some) >= at_once:
            yield some
            some = []
    if some:
        yield some


def _albums(looked: Sequence[_Looked]) -> list[list[_Looked]]:
    """The songs by album; one without an album stands alone."""

    found: defaultdict[object, list[_Looked]] = defaultdict(list)
    for one in looked:
        found[one.song.album_key or one.song.key].append(one)
    return list(found.values())


def _edges(album: Sequence[_Looked]) -> Iterator[TrackEdges]:
    for one in album:
        silence = None if one.reading is None else one.reading.silence
        if silence is not None and one.song.facts.number:
            yield TrackEdges(
                one.song.key,
                one.song.facts.disc,
                one.song.facts.number,
                silence.start_db,
                silence.end_db,
            )


def _range_lu(one: _Looked) -> float | None:
    plain = None if one.reading is None else one.reading.plain
    return None if plain is None else plain.range_lu


def _identity(source: Path, reading: Reading) -> PathIdentity:
    return PathIdentity(source, reading.size_bytes, reading.modified_time_ns, reading.sha256)


def _places_move(plan: SongPlan) -> bool:
    return plan.output_samples != plan.source.samples


def _reserved(target: Path, choice: CheckChoice) -> str | None:
    if choice.recovery_root is not None and target.is_relative_to(choice.recovery_root):
        return "Choose a path outside the recovery folder."
    if any(target.is_relative_to(root) for root in choice.export_roots):
        return "Choose an export path outside the Library."
    return None


def _has_format(chain: SoundChain) -> str:
    save = chain.find(SaveStep)
    return "It has this format already." if save is not None else "It needs nothing."


def _nothing_to_do(one: _Looked) -> str:
    left = () if one.planned is None else one.planned.left_out
    return left[-1].reason if len(left) == 1 else "It needs nothing of these steps."


def _bad_song(bad: _Looked) -> str:
    return (
        f"The album gets one gain, and “{bad.song.path.name}” can't be done: {bad.reason} "
        "Or set the loudness by song."
    )


def cannot_read(error: object) -> str:
    """Why a song can't be read, in words: also what a write says of a song that went away."""

    if isinstance(error, FileNotFoundError) or getattr(error, "kind", None) == SOURCE_MISSING:
        return SONG_GONE
    return f"The file can't be read: {without_codes(error)[:200]}"


# FFmpeg starts a line with the name and the address of one of its parts: "[mp3 @ 000001d2c0]".
_PART: Final = re.compile(r"\[[^\[\]@]+ @ (?:0x)?[0-9a-fA-F]+\]\s*")


def _plain(error: object) -> str:
    """The reason without the addresses, and never FFmpeg's words alone."""

    said = str(error)
    plain = _PART.sub("", said).strip()
    return cannot_read(plain) if _PART.match(said) else plain


__all__ = [
    "ENHANCED_STAYS_AWAY",
    "NAME_TAKEN",
    "SONG_GONE",
    "AlbumKey",
    "CheckChoice",
    "CheckSong",
    "Claims",
    "SoundCheck",
    "WholeAlbum",
    "cannot_read",
    "places",
    "too_many_channels",
]
