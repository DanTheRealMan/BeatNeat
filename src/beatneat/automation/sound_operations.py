"""The Sound workshop's operations: count, check, list, confirm (0.9.11).

``library.sound.plan`` only counts, ``.check`` reads the songs as a run, ``.rows`` lists what it
found and ``.preview`` keeps the chosen songs for one confirmed write (``sound_writes``). Leveling
alone and a cut alone, both in place, belong to their own tools: the plan names them.
"""

from __future__ import annotations

import os
import time
from array import array
from bisect import bisect_right
from collections import Counter, OrderedDict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from itertools import batched
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.companion_files import is_audio_name
from beatneat.application.folder_rest_plan import album_folder
from beatneat.application.format_conversion_preview import (
    ConversionCandidate,
    ConversionLocation,
)
from beatneat.application.format_conversion_transactions import can_undo
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.path_readiness import settings_max_path
from beatneat.application.sound_check import (
    ENHANCED_STAYS_AWAY,
    CheckChoice,
    CheckSong,
    Claims,
    SoundCheck,
    WholeAlbum,
    too_many_channels,
)
from beatneat.application.sound_estimate import (
    SongSize,
    SoundEstimate,
    Speed,
    estimate,
    free_bytes,
    no_room,
    whole_seconds,
    work_seconds,
)
from beatneat.application.sound_readings import (
    READING,
    Reading,
    ReadSilence,
    SongFacts,
    silence_reader,
)
from beatneat.application.sound_recipes import SoundRecipes
from beatneat.application.sound_rows import STATUSES, WRITTEN, SoundStatus
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.media import is_hidden_or_staging_name
from beatneat.audio.sound_engine import FfmpegSoundEngine
from beatneat.automation.audio_leveling_operations import LEVELING_MEASURE, check_album
from beatneat.automation.format_conversion_operations import (
    WALKED_SUFFIXES,
    ConversionScope,
    FormatConversionOperations,
    FormatConversionRequest,
)
from beatneat.automation.loudness_operations import _group_key
from beatneat.automation.measure_left_out import songs_left_out
from beatneat.config import UserSettings
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.inventory_scope import library_files, normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_repair_journal import RepairJournal
from beatneat.db.sound_check_repository import CheckedSong, SoundCheckStore
from beatneat.domain.duplicate_albums import unit_id
from beatneat.domain.sound_chain import (
    NO_RECOVERY,
    STEP_NAMES,
    TRIM_SUFFIXES,
    LoudnessStep,
    SaveStep,
    SoundChain,
    SoundChainError,
    SoundRoute,
    SoundWriter,
    StepKind,
    from_document,
    may_replace,
    route,
    sound_mark,
    to_document,
)
from beatneat.domain.sound_plan import SoundEngine, SoundEngineError
from beatneat.domain.sound_requests import MAX_SOUND_SONGS, SoundRowsRequest

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

SOUND_CHECK: Final = "library.sound.check"
SOUND_PREVIEW: Final = "library.sound.preview"
SOUND_EXECUTE: Final = "library.sound.execute"
SOUND_UNDO: Final = "library.sound.undo"
TOO_MANY: Final = (
    f"Choose at most {MAX_SOUND_SONGS:,} songs at once: a folder, an album or a format."
)
_BESIDE_ITSELF: Final = (
    "Beside the songs there is no room for files with the same names. Add “Save as” with another "
    "format, choose another folder, or let the new files replace the songs."
)
BY_LEVELING: Final = "Audio leveling measures songs that only get another loudness."
_NO_FOLDER: Final = "Choose the folder for the new files."
_AT_ONCE: Final = 400
_KEPT_LISTS: Final = 4
_LOOKS_AT_ONCE: Final = 8
# What a row says once a write of its check took the song.
_IS_WRITTEN: Final = "It is written."
_WAS_PUT_BACK: Final = "The song was put back after the check. Check the songs again to change it."
_IN_THE_MIDDLE: Final = (
    "This song is being written now, or its write stopped in the middle. See History."
)
_AFTER_WRITE: Final[Mapping[str, tuple[SoundStatus, str] | None]] = {
    "FAILED": None,  # its original never left its place
    "COMMITTED": ("unneeded", _IS_WRITTEN),
    "UNDONE": ("held", _WAS_PUT_BACK),
}
_RUNNING: Final = frozenset({"queued", "running", "pausing", "cancelling", "stopping"})


class SoundRequest(BaseModel):
    """What is to be done to which songs."""

    model_config = ConfigDict(extra="forbid")

    scope: ConversionScope
    chain: SoundChain
    recipe_id: str | None = Field(default=None, max_length=64)

    @field_validator("chain", mode="before")
    @classmethod
    def _read(cls, value: object) -> SoundChain:
        return from_document(value)

    def document(self) -> dict[str, Any]:
        return {
            "scope": self.scope.model_dump(mode="json"),
            "chain": to_document(self.chain),
            "recipe_id": self.recipe_id,
        }


@dataclass(frozen=True, slots=True)
class _Ready:
    """A request with everything from Settings, or the one reason why it can't be done yet."""

    route: SoundRoute | None
    choice: CheckChoice | None
    blocked: str | None
    missing: tuple[StepKind, ...] = ()


def sound_engine(settings: UserSettings) -> SoundEngine:
    """The engine of this computer. A test puts another one here."""

    return FfmpegSoundEngine(
        codec=FfmpegCodec(executable=settings.ffmpeg_executable),
        fingerprints=ChromaprintAdapter(executable=settings.fingerprint_executable),
    )


def read_silence(settings: UserSettings) -> ReadSilence:
    found = FfmpegCodec(executable=settings.ffmpeg_executable).availability().ffmpeg
    return silence_reader(found or settings.ffmpeg_executable)


def _out_of_reach(folder: Path | None) -> str | None:
    """Why new files can't go there, before hours of checking: its drive or share isn't there."""

    if folder is None or any(place.exists() for place in (folder, *folder.parents)):
        return None
    return (
        f"BeatNeat can't reach {folder.anchor}. Turn on the drive or the share, or choose another "
        "folder."
    )


class SoundWorkshop:
    """Plans of the Sound workshop. Nothing here writes a song."""

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.store = SoundCheckStore(self.sessions)
        self.conversions = FormatConversionOperations(service)

    # -- count ----------------------------------------------------------------------------------

    def plan(self, request: SoundRequest) -> dict[str, Any]:
        """``library.sound.plan``: how many songs, how long and how large. No song is read."""

        settings = self.service._settings()
        ready = self._ready(request, settings)
        choice = ready.choice
        trims = ready.route is not None and ready.route.writer is SoundWriter.TRIM
        found = self._candidates(request, settings, choice, every=trims)
        workers = settings.conversion_workers
        songs = [] if found.count > MAX_SOUND_SONGS else self._songs(found.listed)
        with self.sessions() as session:
            left_out = songs_left_out(session, request.scope, self.conversions._roots(settings))
            speed = Speed.of(session)
        sizes = [size for _song, size in songs]
        expected = estimate(request.chain, sizes, workers=workers, speed=speed)
        where = self._where(choice, found.listed)
        expected = replace(expected, free_bytes=None if where is None else free_bytes(where))
        blocked = ready.blocked
        if blocked is None and choice is not None and expected.free_bytes is None:
            blocked = _out_of_reach(choice.placement.output_root)
        can = sound_engine(settings).abilities() if blocked is None else None
        if blocked is None and found.count > MAX_SOUND_SONGS:
            blocked = TOO_MANY
        notice = None
        if where is not None:
            notice = no_room(
                expected.new_bytes,
                replaced_bytes=expected.backup_bytes,
                target=where,
                recovery=None if choice is None else choice.recovery_root,
                free=expected.free_bytes,
            )
        return {
            "writer": None if ready.route is None else ready.route.writer.value,
            "page": None if ready.route is None else ready.route.page.value,
            "mark": sound_mark(request.chain).value if request.chain.steps else None,
            "total": found.total,
            "potential_count": found.count - found.same_format,
            "kinds": dict(found.kinds),
            **left_out.document(),
            "missing_steps": [kind.value for kind in ready.missing],
            "too_many_channels_count": sum(
                can is not None and too_many_channels(request.chain, can, size.channels)
                for size in sizes
            ),
            "blocked": blocked,
            "notice": notice,
            "estimate": expected.document(),
            "pass_on": self._pass_on(ready.route, request, found.listed),
        }

    def _ready(self, request: SoundRequest, settings: UserSettings) -> _Ready:
        chain = request.chain
        try:
            way = route(chain)
        except SoundChainError as error:
            return _Ready(None, None, str(error))
        recovery = self.conversions._recovery_root(settings)
        away = chain.place.value in {
            ConversionLocation.MIRROR_TREE.value,
            ConversionLocation.EXPORT_ONLY.value,
        }
        save = chain.find(SaveStep)
        if away and chain.folder is None:
            return _Ready(way, None, _NO_FOLDER)
        if save is None and chain.place.value == ConversionLocation.BESIDE.value:
            return _Ready(way, None, _BESIDE_ITSELF)
        try:
            _options, placement = self.conversions._selections(
                settings, self._as_conversion(request)
            )
        except (OSError, ValueError) as error:
            return _Ready(way, None, str(error))
        choice = CheckChoice(
            chain,
            placement,
            recovery,
            export_roots=(
                self.conversions._roots(settings)
                if placement.location is ConversionLocation.EXPORT_ONLY
                else ()
            ),
            intake_folders=tuple(settings.intake_folders),
            max_path=settings_max_path(settings),
            flac_level=settings.flac_compression_level,
            lossy_source_bits=settings.sound_lossy_source_bits,
            enhanced_may_replace=settings.sound_enhanced_may_replace,
        )
        if recovery is None:
            return _Ready(way, choice, NO_RECOVERY)
        if chain.in_place and not may_replace(
            sound_mark(chain), enhanced_may_replace=choice.enhanced_may_replace
        ):
            return _Ready(way, choice, ENHANCED_STAYS_AWAY)
        try:
            missing = sound_engine(settings).abilities().missing(chain)
        except SoundEngineError as error:
            return _Ready(way, choice, str(error))
        if missing:
            names = ", ".join(f"“{STEP_NAMES[kind]}”" for kind in missing)
            return _Ready(way, choice, f"The FFmpeg of this computer can't do {names}.", missing)
        return _Ready(way, choice, None)

    @staticmethod
    def _as_conversion(request: SoundRequest) -> FormatConversionRequest:
        """The same scope and place, for what a conversion and the workshop do alike."""

        chain = request.chain
        return FormatConversionRequest(
            scope=request.scope,
            location=ConversionLocation(chain.place.value),
            output_root=None if chain.folder is None else Path(chain.folder),
            export_by_album=chain.by_album,
            cover_max_dimension=None,
        )

    def _candidates(
        self,
        request: SoundRequest,
        settings: UserSettings,
        choice: CheckChoice | None,
        *,
        every: bool = False,
        elsewhere: Callable[[Path], bool] = lambda _path: False,
    ) -> _Found:
        """The songs of the scope, without those that belong ``elsewhere``. Songs that have the
        format already are listed too, unless there are too many: then they are only counted. Of
        too many songs to look at only the first is listed, unless a tool wants ``every`` one."""

        suffixes = {f".{one.removeprefix('.').casefold()}" for one in request.scope.suffixes}
        if request.scope.library and not suffixes & WALKED_SUFFIXES and not (every and suffixes):
            return self._in_library(settings, choice, suffixes, elsewhere)
        found: list[ConversionCandidate] = []
        same: list[ConversionCandidate] = []
        kinds: Counter[str] = Counter()
        for number, (one, wanted) in enumerate(self._of_every_kind(request, settings)):
            if number % 2_000 == 0:
                pause_for_gui()
            kinds[one.path.suffix.casefold()] += 1
            if not wanted or elsewhere(one.path):
                continue
            has_it = choice is not None and choice.surely_has_it(one.path)
            (same if has_it else found).append(one)
        total = len(found) + len(same)
        if total <= MAX_SOUND_SONGS:
            return _Found([*found, *same], total, len(same), 0, kinds=kinds)
        return _Found(found, total, 0, len(same), kinds=kinds)

    def _of_every_kind(
        self, request: SoundRequest, settings: UserSettings
    ) -> Iterator[tuple[ConversionCandidate, bool]]:
        """The songs of the scope, and whether each is of a kind that was asked for."""

        scope = request.scope
        kinds = {f".{suffix.removeprefix('.').casefold()}" for suffix in scope.suffixes}
        if not kinds:
            for one in self.conversions._candidates(self._as_conversion(request), settings):
                yield one, True
            return
        whole = request.model_copy(update={"scope": scope.model_copy(update={"suffixes": []})})
        seen: set[Path] = set()
        for one in self.conversions._candidates(self._as_conversion(whole), settings):
            if wanted := one.path.suffix.casefold() in kinds:
                seen.add(one.path)
            yield one, wanted
        # Of these kinds, the drives are looked through too: an older scan did not list them.
        if scope.library and kinds & WALKED_SUFFIXES:
            for one in self.conversions._candidates(self._as_conversion(request), settings):
                if one.path not in seen:
                    yield one, True

    def _in_library(
        self,
        settings: UserSettings,
        choice: CheckChoice | None,
        suffixes: AbstractSet[str],
        elsewhere: Callable[[Path], bool],
    ) -> _Found:
        """The songs of the whole Library: counted by their names alone, and only those that are
        listed are read. A large Library is counted in a second that way."""

        model = InventoryRecordModel
        roots = [(root, os.path.join(normalize_path(root), "")) for root in self._roots(settings)]
        inside = tuple(start for _root, start in roots)
        # What the end of a name says: whether it is a song at all, and None for one that is not
        # in this scope, else whether it has the format already.
        ends: dict[str, tuple[bool, bool | None]] = {}
        kinds: Counter[str] = Counter()
        found, same = array("q"), array("q")
        more = same_more = 0
        rows = select(model.id, model.normalized_path, model.filename)
        with self.sessions() as session:
            rows = rows.where(*library_files(session))
            for number, (place, key, name) in enumerate(
                session.execute(rows.order_by(model.id).execution_options(yield_per=1_000))
            ):
                if number % 2_000 == 0:
                    pause_for_gui()
                dot = name.rfind(".")
                suffix = name[dot:].casefold() if 0 < dot < len(name) - 1 else ""
                if suffix not in ends:
                    path = Path(f"song{suffix}")
                    audio = is_audio_name(path)
                    wanted = audio and not elsewhere(path)
                    wanted = wanted and (not suffixes or suffix in suffixes)
                    has_it = choice is not None and choice.surely_has_it(path)
                    ends[suffix] = audio, has_it if wanted else None
                a_song, has_it_already = ends[suffix]
                if not a_song or not key.startswith(inside) or is_hidden_or_staging_name(name):
                    continue
                kinds[suffix] += 1
                if has_it_already is None:
                    continue
                if has_it_already:
                    same_more += 1
                    if len(same) <= MAX_SOUND_SONGS:
                        same.append(place)
                else:
                    more += 1
                    if len(found) <= MAX_SOUND_SONGS:
                        found.append(place)
            total = more + same_more
            if total <= MAX_SOUND_SONGS:
                named = self._named(session, [*found, *same], roots)
                return _Found(named, total, same_more, 0, kinds=kinds)
            listed = found[:1] if more > MAX_SOUND_SONGS else found
            named = self._named(session, listed, roots)
            return _Found(named, total, 0, same_more, more, kinds)

    def _roots(self, settings: UserSettings) -> tuple[Path, ...]:
        return self.conversions._roots(settings)

    @staticmethod
    def _named(
        session: Session, places: Sequence[int], roots: Sequence[tuple[Path, str]]
    ) -> list[ConversionCandidate]:
        """The songs with these ids, in this order."""

        model = InventoryRecordModel
        found: dict[int, ConversionCandidate] = {}
        for some in batched(places, _AT_ONCE):
            query = select(
                model.id,
                model.normalized_path,
                model.path,
                model.album_artist,
                model.artist,
                model.album,
            ).where(model.id.in_(some))
            for place, key, path, *names in session.execute(query):
                root = next(root for root, start in roots if key.startswith(start))
                found[place] = ConversionCandidate(Path(path), root, *names)
            pause_for_gui()
        return [found[place] for place in places if place in found]

    def _songs(self, candidates: Sequence[ConversionCandidate]) -> list[tuple[CheckSong, SongSize]]:
        """The songs with what the Library knows of them, folder by folder."""

        model = InventoryRecordModel
        by_key = {normalize_path(one.path): one for one in candidates}
        records: dict[str, InventoryRecordModel] = {}
        with self.sessions() as session:
            for keys in batched(by_key, _AT_ONCE):
                query = select(model).where(model.normalized_path.in_(keys))
                records.update((row.normalized_path, row) for row in session.scalars(query))
                pause_for_gui()
        songs = [_song(key, one, records.get(key)) for key, one in by_key.items()]
        return sorted(songs, key=lambda pair: (pair[0].folder, pair[0].key))

    @staticmethod
    def _where(
        choice: CheckChoice | None, candidates: Sequence[ConversionCandidate]
    ) -> Path | None:
        """The folder whose drive the new files need."""

        if choice is not None and choice.placement.output_root is not None:
            return choice.placement.output_root
        return candidates[0].path.parent if candidates else None

    @staticmethod
    def _pass_on(
        way: SoundRoute | None, request: SoundRequest, candidates: Sequence[ConversionCandidate]
    ) -> dict[str, Any] | None:
        """The operation of the tool that does this chain, with its arguments."""

        if way is None:
            return None
        if way.writer is SoundWriter.LEVELING:
            return {
                "operation": "library.leveling.measure",
                "arguments": {"request": leveling_request(request)},
            }
        if way.writer is SoundWriter.TRIM:
            paths = [str(one.path) for one in candidates if _trims(one.path)]
            arguments = (
                {} if request.scope.library and not request.scope.suffixes else {"paths": paths}
            )
            return {"operation": "audio.trim.find", "arguments": arguments}
        return None

    # -- check ----------------------------------------------------------------------------------

    def start_check(
        self, wanted: SoundRequest, readings_from: str | None
    ) -> tuple[str, dict[str, object]]:
        """The run that a check starts. What can't be done is refused before it."""

        self._require_named(wanted, readings_from)
        ready = self._ready(wanted, self.service._settings())
        if ready.route is not None and ready.route.writer is SoundWriter.LEVELING:
            return LEVELING_MEASURE, {"request": leveling_request(wanted)}
        return SOUND_CHECK, self.arguments_for_check(wanted, readings_from)

    def arguments_for_check(
        self, wanted: SoundRequest, readings_from: str | None
    ) -> dict[str, object]:
        """What a check runs with, however it was started. What can't be done is refused."""

        ready = self._ready(wanted, self.service._settings())
        if ready.route is not None and ready.route.writer is SoundWriter.LEVELING:
            raise ValueError(BY_LEVELING)
        if ready.blocked is not None:
            raise ValueError(ready.blocked)
        self._require_named(wanted, readings_from)
        return {"request": wanted.document(), "readings_from": readings_from}

    def check(
        self, wanted: SoundRequest, readings_from: str | None, controls: Any
    ) -> dict[str, Any]:
        """``library.sound.check``: read the songs and plan each one. One run, one answer."""

        settings = self.service._settings()
        ready = self._ready(wanted, settings)
        if ready.blocked is not None or ready.choice is None or ready.route is None:
            raise ValueError(ready.blocked or "Choose at least one step.")
        if ready.route.writer is SoundWriter.LEVELING:
            raise ValueError(BY_LEVELING)
        choice, run_id = ready.choice, str(controls.run_id)
        if ready.route.writer is SoundWriter.TRIM:
            # Trim cuts these formats without a new encoding, and lists them itself.
            found = self._candidates(wanted, settings, choice, elsewhere=_trims)
        else:
            found = self._candidates(wanted, settings, choice)
        if found.count > MAX_SOUND_SONGS:
            raise ValueError(TOO_MANY)
        songs = self._songs(found.listed)
        earlier_run = self._earlier_check(readings_from)
        done = self.store.songs(run_id)
        had = {one.key for one in done}
        waiting = [song for song, _size in songs if song.key not in had]
        sizes = {song.key: size for song, size in songs}
        count = len(songs) - len(waiting)
        with self.sessions() as session:
            left_out = songs_left_out(session, wanted.scope, self.conversions._roots(settings))
            speed = Speed.of(session)
        started, reused, expected = time.monotonic(), 0, 0.0

        def readings(keys: Sequence[str]) -> dict[str, Reading]:
            nonlocal reused
            if earlier_run is None:
                return {}
            kept = {
                key: READING.validate_python(value)
                for key, value in self.store.parts(earlier_run, keys, "reading").items()
            }
            reused += len(kept)
            return kept

        def said(path: Path) -> None:
            nonlocal count
            count += 1
            controls.position_progress(count, len(songs), str(path))

        def save(rows: Sequence[tuple[str, dict[str, Any]]]) -> None:
            nonlocal expected
            self.store.save(run_id, rows)
            for key, _document in rows:
                size = sizes[key]
                expected += work_seconds("check", wanted.chain, size.suffix, size.length)

        controls.position_progress(count, len(songs))
        finished = SoundCheck(
            sound_engine(settings),
            read_silence(settings),
            choice,
            whole_album=self._whole_album(settings),
            workers=settings.conversion_workers,
            should_stop=controls.should_stop,
            said=said,
        ).run(waiting, save, earlier=readings, claims=self._claims(run_id, done))
        took = time.monotonic() - started
        if not reused:
            speed = speed.learned(
                "check", took=took, expected=expected / settings.conversion_workers
            )
            with self.sessions.begin() as session:
                speed.save(session)
        return {
            "writer": ready.route.writer.value,
            "mark": sound_mark(wanted.chain).value,
            "total": len(songs) + found.only_counted,
            "checked_count": len(self._list(run_id)) + found.only_counted,
            **self._counts(run_id, found.only_counted),
            **left_out.document(),
            "stopped": not finished,
            "only_counted": found.only_counted,
            "estimate": self._estimate(run_id, wanted.chain, settings, speed).document(),
        }

    def _whole_album(self, settings: UserSettings) -> WholeAlbum:
        return lambda key, members: check_album(self.sessions, key, members, settings).reason

    def _require_named(self, wanted: SoundRequest, readings_from: str | None) -> None:
        """The recipe and the earlier check that a request names are there."""

        self._earlier_check(readings_from)
        if wanted.recipe_id is not None:
            with self.sessions() as session:
                SoundRecipes(session).get(wanted.recipe_id)

    def _earlier_check(self, run_id: str | None) -> str | None:
        if run_id is None:
            return None
        run = self.service.get_operation_run(run_id, items_limit=0)
        if run.get("operation") != SOUND_CHECK:
            raise ValueError("Take the readings of an earlier check of the Sound workshop.")
        return run_id

    def _claims(self, run_id: str, done: Sequence[CheckedSong]) -> Claims:
        """What the songs that a paused check has planned already took."""

        claims = Claims()
        written = [one.key for one in done if one.status in WRITTEN]
        for work in self.store.parts(run_id, written, "work").values():
            item = work["item"]
            source, target = Path(item["source"]), Path(item["target"])
            claims.targets.add(normalize_path(target))
            if source.parent != target.parent:
                claims.folders.setdefault(target.parent, set()).add(source.parent)
            for move in (*item["lyrics_copies"], *work["album_copies"]):
                claims.targets.add(normalize_path(move["target_path"]))
        return claims

    # -- list -----------------------------------------------------------------------------------

    def rows(self, request: SoundRowsRequest) -> dict[str, Any]:
        """``library.sound.rows``: the songs of a check in the order they were checked, also
        while it runs."""

        run = self.service.get_operation_run(request.check_run_id, items_limit=0)
        if run.get("operation") != SOUND_CHECK:
            raise ValueError("Choose a check of the Sound workshop.")
        groups, written = self._groups(request.check_run_id)
        result = run.get("result")
        only_counted = int(result.get("only_counted") or 0) if isinstance(result, dict) else 0
        asked = groups.songs if request.status is None else groups.by_status[request.status]
        start = bisect_right(asked, request.after, key=lambda one: one.place) + request.offset
        page = asked[start : start + request.limit]
        found = self.store.parts(request.check_run_id, [one.key for one in page], "row")
        since = {one.key: written[one.key] for one in page if one.key in written}
        undo = self._can_undo([one.entry for one in since.values()])
        return {
            "items": [_as_now(found[one.key], since.get(one.key), undo) for one in page],
            "total": len(asked),
            # A song that was written meanwhile leaves its status, and every offset moves.
            "next_after": page[-1].place if page else request.after,
            "counts": groups.counts(only_counted),
            "only_counted": only_counted,
            "running": run.get("status") in _RUNNING,
        }

    def _list(self, run_id: str) -> Sequence[CheckedSong]:
        """The songs of a check, as a write since then left them."""

        return self._groups(run_id)[0].songs

    def _can_undo(self, entries: Sequence[str]) -> frozenset[str]:
        """Which of these entries of the conversion journal Undo can take."""

        if not entries:
            return frozenset()
        found = RepairJournal(self.sessions, FORMAT_CONVERSION_SPEC).entries(entries)
        with ThreadPoolExecutor(_LOOKS_AT_ONCE, thread_name_prefix="sound-undo") as pool:
            possible = pool.map(can_undo, found)
            return frozenset(one.entry_id for one, can in zip(found, possible, strict=True) if can)

    def _groups(self, run_id: str) -> tuple[_Groups, Mapping[str, _Since]]:
        """The songs of a check by status, and those that a write of this check took, with their
        status now and what it means. Sorted out once, until more songs or writes come."""

        with _LISTS_LOCK:
            kept = self._kept(run_id)
            # Songs are only ever added, so the list grows.
            new = self.store.songs(run_id, after=kept.songs[-1].place if kept.songs else 0)
            kept.songs.extend(new)
            steps = self.store.writes(run_id, after=kept.journal)
            if steps:
                written = dict(kept.written)
                for step in steps:
                    kept.journal = step.sequence
                    now = _AFTER_WRITE.get(step.state, ("held", _IN_THE_MIDDLE))
                    key = normalize_path(step.path)
                    if now is None:
                        written.pop(key, None)
                    else:
                        written[key] = _Since(*now, step.entry)
                kept.written = written
            if kept.groups is None or new or steps:
                kept.groups = _Groups.of(
                    one._replace(status=kept.written[one.key].status, why="")
                    if one.key in kept.written
                    else one
                    for one in kept.songs
                )
            return kept.groups, kept.written

    def _kept(self, run_id: str) -> _Kept:
        found = _LISTS.setdefault((id(self.sessions), run_id), _Kept())
        _LISTS.move_to_end((id(self.sessions), run_id))
        while len(_LISTS) > _KEPT_LISTS:
            _LISTS.popitem(last=False)
        return found

    def _counts(self, run_id: str, only_counted: int) -> dict[str, int]:
        groups = self._groups(run_id)[0]
        return {
            **{f"{status}_count": count for status, count in groups.counts(only_counted).items()},
            "source_changed_count": sum(one.why == "changed" for one in groups.songs),
            "unreadable_count": sum(one.why == "unreadable" for one in groups.songs),
        }

    def _estimate(
        self, run_id: str, chain: SoundChain, settings: UserSettings, speed: Speed
    ) -> SoundEstimate:
        """The estimate of the write, now that it is known what each song needs."""

        keys = [one.key for one in self._list(run_id) if one.status in WRITTEN]
        return self.estimate_of(
            list(self.store.parts(run_id, keys, "row").values()), chain, settings, speed
        )

    @staticmethod
    def estimate_of(
        rows: Sequence[Mapping[str, Any]],
        chain: SoundChain,
        settings: UserSettings,
        speed: Speed,
    ) -> SoundEstimate:
        write, new, backup = 0.0, 0, 0
        for row in rows:
            path = Path(str(row["path"]))
            new += int(row["after"]["size_bytes"])
            backup += int(row["before"]["size_bytes"]) if chain.in_place else 0
            if row["status"] == "ready":
                write += work_seconds("write", chain, path.suffix, float(row["before"]["seconds"]))
        workers = settings.conversion_workers
        first = Path(str(rows[0]["target"])).parent if rows else None
        return SoundEstimate(
            0,
            whole_seconds(write / workers * speed.write),
            new,
            backup,
            workers,
            speed.measured,
            None if first is None else free_bytes(first),
        )

    # -- recipes --------------------------------------------------------------------------------

    def recipes(self) -> dict[str, Any]:
        """The saved recipes, and what the setting "Recipe on new songs" does now."""

        from beatneat.automation.sound_new_songs import status

        with self.sessions() as session:
            recipes = [one.document() for one in SoundRecipes(session).list()]
        return {"recipes": recipes, "new_songs": status(self.service)}

    def save_recipe(self, values: Mapping[str, Any]) -> dict[str, Any]:
        unknown = set(values) - {"id", "name", "chain"}
        if unknown or not isinstance(values.get("name"), str):
            raise ValueError("A recipe has a `name` and a `chain`, and an `id` when it is changed.")
        recipe_id = values.get("id")
        with self.sessions.begin() as session:
            recipe = SoundRecipes(session).save(
                str(values["name"]),
                from_document(values.get("chain")),
                None if recipe_id is None else str(recipe_id),
            )
            return {"recipe": recipe.document()}

    def delete_recipe(self, recipe_id: str) -> dict[str, Any]:
        with self.sessions.begin() as session:
            return {"deleted": SoundRecipes(session).delete(recipe_id).document()}


@dataclass(frozen=True, slots=True)
class _Found:
    listed: list[ConversionCandidate]
    total: int
    same_format: int  # in ``listed``
    only_counted: int  # not in ``listed``
    to_look_at: int | None = None  # when not all of them are in ``listed``
    # How many songs there are of each kind (".flac"), also of the kinds that nobody chose.
    kinds: Mapping[str, int] = field(default_factory=dict)

    @property
    def count(self) -> int:
        """The songs that a check has to look at."""

        return len(self.listed) if self.to_look_at is None else self.to_look_at


class _Since(NamedTuple):
    """What a write after the check did with a song. ``entry``: its entry in the journal."""

    status: SoundStatus
    reason: str
    entry: str


@dataclass(frozen=True, slots=True)
class _Groups:
    """The songs of a check at one moment, all of them and by status."""

    songs: Sequence[CheckedSong]
    by_status: Mapping[str, Sequence[CheckedSong]]

    @classmethod
    def of(cls, songs: Iterable[CheckedSong]) -> _Groups:
        found = tuple(songs)
        groups: dict[str, list[CheckedSong]] = {status: [] for status in STATUSES}
        for one in found:
            groups[one.status].append(one)
        return cls(found, groups)

    def counts(self, only_counted: int = 0) -> dict[str, int]:
        counts = {status: len(songs) for status, songs in self.by_status.items()}
        counts["unneeded"] += only_counted
        return counts


@dataclass(slots=True)
class _Kept:
    """What was read of a check already. ``journal``: the last step of the writes since it."""

    songs: list[CheckedSong] = field(default_factory=list)
    written: dict[str, _Since] = field(default_factory=dict)
    journal: int = 0
    groups: _Groups | None = None


_LISTS: OrderedDict[tuple[int, str], _Kept] = OrderedDict()
_LISTS_LOCK: Final = Lock()


def leveling_request(request: SoundRequest) -> dict[str, Any]:
    """The same scope and choices for Audio leveling."""

    step = request.chain.find(LoudnessStep) or LoudnessStep()
    return {
        "scope": request.scope.model_dump(mode="json"),
        "method": step.method.value,
        "mode": step.mode.value,
        "target_lufs": step.target_lufs,
        "missing_only": step.missing_only,
        "allow_lossy_reencode": step.allow_lossy_reencode,
    }


def _as_now(row: dict[str, Any], since: _Since | None, undo: Collection[str]) -> dict[str, Any]:
    """The row of a song that was written after its check says so."""

    if since is None:
        return row
    now = {"status": since.status, "reason": since.reason, "can_undo": since.entry in undo}
    return {**row, **now, "tick": False}


def _trims(path: Path) -> bool:
    return path.suffix.casefold() in TRIM_SUFFIXES


def _song(
    key: str, candidate: ConversionCandidate, record: InventoryRecordModel | None
) -> tuple[CheckSong, SongSize]:
    path = candidate.path
    folder = normalize_path(album_folder(path))
    if record is None:
        try:
            size = os.stat(path).st_size
        except OSError:
            size = 0
        return (
            CheckSong(candidate, key, folder, artist=candidate.artist, album=candidate.album),
            SongSize(path.suffix.casefold(), size),
        )
    album = _group_key(record)
    return (
        CheckSong(
            candidate,
            key,
            folder,
            SongFacts(
                record.title, record.genre, max(record.disc_number or 1, 1), record.track_number
            ),
            record.artist,
            record.album,
            album,
            None if album is None else unit_id(*album),
        ),
        SongSize(
            path.suffix.casefold(),
            record.size_bytes,
            record.duration_seconds,
            record.sample_rate,
            record.channels,
        ),
    )


__all__ = [
    "MAX_SOUND_SONGS",
    "SOUND_CHECK",
    "SOUND_EXECUTE",
    "SOUND_PREVIEW",
    "SOUND_UNDO",
    "SoundRequest",
    "SoundWorkshop",
    "leveling_request",
    "read_silence",
    "sound_engine",
]
