"""What a finished loudness measurement means for one method, level and target (0.9.10).

Measuring takes minutes, a gain takes none: another method, level or target uses the same
readings again. ``LevelingReview`` works the gains out from the saved readings and the Library
alone, so a page can list them at once. ``preview_leveling`` works them out in the same way,
looks at each file again, and saves the changes that are still the listed ones.

Each listed change has a key (``change_key``). A page sends the keys of the ticked tracks; a
track whose change became another one in the meantime is left out and says so.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select

from beatneat.application import run_capacity
from beatneat.application.gui_yield import pause_for_gui
from beatneat.audio.aac_global_gain import AAC_SUFFIXES
from beatneat.audio.loudness import combine_loudness
from beatneat.automation.audio_leveling_operations import (
    _AAC_SETTING_TAGS,
    _OPTIONS,
    ALBUM_NO_READING,
    ALBUM_NONE,
    ALBUM_NOT_MEASURED,
    ALBUM_SIZE,
    HAS_TAGS,
    LEVELING_MEASURE,
    NO_GAIN_FORMAT,
    NO_TAG_FORMAT,
    AlbumCheck,
    AlbumGain,
    AlbumKey,
    LevelingItem,
    LevelingRequest,
    MeasuredLevel,
    _gain,
    _in_album,
    _no_lossless_gain,
    _notice,
    _preview_choices,
    _preview_one,
    _supports_method,
    _tags_only_reasons,
    check_album,
    hold_incomplete_albums,
    require_scanned_album_tags,
)
from beatneat.config import UserSettings
from beatneat.db.audio_leveling_repository import AudioLevelingStore
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.audio_leveling import (
    AacGainChoice,
    LevelingMethod,
    LevelingMode,
    LevelingOptions,
    PhysicalBothMode,
)
from beatneat.domain.leveling_preview import LevelingChoice, LevelingPreview

if TYPE_CHECKING:
    from beatneat.automation.audio_leveling_operations import AudioLevelingOperations

# Their gain at -23 LUFS goes to Opus's own tags, so the codec has to be known.
_MAY_HOLD_OPUS: Final = frozenset({".opus", ".ogg", ".oga"})
GONE: Final = "The file is no longer in the Library."
CHANGED: Final = "The file changed after it was measured. Measure it again."
MEASURE_AGAIN: Final = "Measure this track again for this choice."
_AAC_NOT_CHECKED: Final = (
    "Tags only: this AAC file was not checked for lossless gain. Measure it again for that."
)
_OTHER_CHANGE: Final = "Its change is no longer the one that was listed. Look at it again."
_WHOLE_ALBUM: Final = "Its album shares one gain. Tick every track of the album."
NOT_READ: Final = "It has loudness tags, so it was not measured. Measure again to include it."


@dataclass(frozen=True, slots=True)
class LevelingRows:
    """The planned changes in the order of the measurement, and the options behind them."""

    options: LevelingOptions
    items: tuple[LevelingItem, ...]


def change_key(item: LevelingItem) -> str:
    """Names one planned change: the same key means that the same would be written."""

    change = [
        item.gain_method,
        item.track_gain_db,
        item.album_gain_db,
        item.applied_gain_db,
        str(item.target),
        item.existing_tags,
        item.native_r128,
    ]
    return hashlib.sha256(json.dumps(change).encode()).hexdigest()[:16]


class LevelingReview:
    """Only summaries are cached; ``refresh`` after a write reads what
    the Library says about the files again."""

    def __init__(self, sessions: SessionFactory, run: Mapping[str, Any]) -> None:
        self.sessions = sessions
        self.run_id = str(run["run_id"])
        self._store = AudioLevelingStore(sessions)
        self._arguments: Mapping[str, Any] = run.get("arguments") or {}
        self._result: Mapping[str, Any] = run.get("result") or {}
        self._levels: list[float] = []
        self._last_level = 0
        self.refresh()

    def refresh(self) -> None:
        self._current: list[MeasuredLevel] | None = None
        self._checked: dict[AlbumKey, AlbumCheck] = {}

    def settings(self) -> UserSettings:
        with self.sessions() as session:
            return UserSettingsRepository(session).load()

    def measured_with(self, settings: UserSettings) -> LevelingOptions:
        """The options of the measurement, also while it still runs."""

        if options := self._result.get("options"):
            return _OPTIONS.validate_python(options)
        both, aac = self._arguments.get("_physical_both"), self._arguments.get("_aac_gain")
        return LevelingRequest.model_validate(self._arguments["request"]).options(
            settings,
            physical_both=PhysicalBothMode(both) if both else None,
            aac_gain=AacGainChoice(aac) if aac else None,
        )

    def live(self, choice: LevelingChoice, *, offset: int, limit: int) -> LevelingRows:
        """The first readings of a measurement that still runs. Albums are not whole yet, so
        each track shows its own gain."""

        settings = self.settings()
        made = self.measured_with(settings)
        rows = [
            self._reading(source, document)
            for source, document in self._store.readings(
                self.run_id, summary=True, offset=offset, limit=limit
            )
        ]
        options = replace(
            _options_for(made, choice, settings, rows),
            mode=LevelingMode.TRACK,
        )
        if choice.missing_only:
            rows = [_for_options(row, made, made, True) for row in rows]
        return LevelingRows(options, tuple(self._planned(rows, options, settings, {}, {})))

    def rows(self, choice: LevelingChoice) -> LevelingRows:
        """Every reading with the change it means now. No file is read."""

        settings = self.settings()
        made = self.measured_with(settings)
        rows = self.known()
        options = _options_for(made, choice, settings, rows)
        rows = [_for_options(row, made, options, choice.missing_only) for row in rows]
        albums, held = self._albums(rows, options, settings)
        items = self._planned(rows, options, settings, albums, held)
        return LevelingRows(options, tuple(_one_target_each(hold_incomplete_albums(items))))

    def plan(
        self,
        choice: LevelingChoice,
        chosen: Mapping[str, str] | None,
        report: Callable[[int, int, str], bool],
    ) -> tuple[LevelingRows, dict[str, str]] | None:
        """Work the chosen changes out again and look at each file. ``report`` says how far it
        is and answers whether to stop (then this returns None)."""

        settings = self.settings()
        made = self.measured_with(settings)
        keys = {normalize_path(path): key for path, key in (chosen or {}).items()}
        known = self.known(sorted(keys) if chosen is not None else None)
        options = _options_for(made, choice, settings, known)
        rows = [_for_options(row, made, options, choice.missing_only) for row in known]
        albums, held = self._albums(rows, options, settings, partial=chosen is not None)
        names = {normalize_path(path): path for path in chosen or {}}
        left_out = {
            names[key]: GONE for key in keys.keys() - {normalize_path(row.source) for row in rows}
        }
        # The list looks at no folder; a plan does: another file in it may belong to the album.
        members: dict[AlbumKey, set[str]] = defaultdict(set)
        for row in rows:
            if row.album_key in albums:
                members[row.album_key].add(normalize_path(row.source))
        strangers: dict[AlbumKey, str] = {}
        for key in dict.fromkeys(row.album_key for row in rows):
            if key is None or key not in albums:
                continue
            if report(0, len(rows), key[0]):
                return None
            check = check_album(self.sessions, key, members[key], settings)
            if check.membership is None:
                strangers[key] = held[key] = check.reason or ALBUM_NOT_MEASURED
                del albums[key]
        tags_only = _tags_only_reasons(rows, options, albums) if options.uses_album_gain else {}
        items = []
        for index, row in enumerate(self._full(rows)):
            if report(index, len(rows), str(row.source)):
                return None
            if row.loudness is not None and options.uses_album_gain and not made.uses_album_gain:
                row = self._with_album_tags_checked(row)
            item = _preview_one(
                row,
                options,
                albums.get(row.album_key) if row.album_key else None,
                settings,
                tags_only=tags_only.get(index)
                if options.uses_album_gain
                else _tags_only_reasons([row], options, {}).get(0),
            )
            items.append(_with_album_reason(item, held))
        report(len(rows), len(rows), "")
        items = _one_target_each(items)
        if chosen is not None:
            whole = Counter(row.album_key for row in rows)
            ticked = Counter(item.album_key for item in items)
            items = [
                _held(item, strangers[item.album_key])
                if item.album_key is not None and item.album_key in strangers
                else _held(item, _WHOLE_ALBUM)
                if item.album_membership is not None
                and ticked[item.album_key] < whole[item.album_key]
                else _held(item, _OTHER_CHANGE)
                if item.status == "ready" and change_key(item) != keys[normalize_path(item.source)]
                else item
                for item in items
            ]
        items = hold_incomplete_albums(items)
        if chosen is not None:
            left_out |= {
                names[normalize_path(item.source)]: item.reason or _OTHER_CHANGE
                for item in items
                if item.status != "ready"
            }
        return LevelingRows(options, tuple(items)), left_out

    def levels(self) -> list[float]:
        """How loud every track was when it was measured, as far as the measurement got."""

        if self._current is not None:
            # Pre-0.9.10 files have only the histogram. Recover those levels lazily.
            missing = [
                row
                for row in self._current
                if row.loudness is not None and row.integrated_lufs is None
            ]
            older = (
                row.loudness.integrated_lufs
                for row in self._full(missing)
                if row.loudness is not None
            )
            return [
                row.integrated_lufs if row.integrated_lufs is not None else next(older)
                for row in self._current
                if row.loudness is not None
            ]
        self._last_level, found = self._store.levels(self.run_id, after=self._last_level)
        self._levels.extend(found)
        return self._levels

    # The readings -----------------------------------------------------------------------------

    def known(self, sources: Sequence[str] | None = None) -> list[MeasuredLevel]:
        """Keep only summaries between passes, including the original gate result."""
        if sources is None and self._current is not None:
            return self._current
        files = self._store.library_files(self.run_id, sources)
        found = []
        for source, document in self._store.readings(self.run_id, sources=sources, summary=True):
            pause_for_gui()
            found.append(_current(self._reading(source, document), files))
        if sources is None:
            self._current = found
        return found

    def _reading(self, source: str, document: str) -> MeasuredLevel:
        row = MeasuredLevel.model_validate_json(document)
        if normalize_path(row.source) != source:
            raise ValueError("The measurements are unavailable. Measure the scope again.")
        return row

    def _full(self, rows: Sequence[MeasuredLevel]) -> Iterator[MeasuredLevel]:
        """Reattach one original histogram for exact gating, keeping option and file holds."""
        paths = [normalize_path(row.source) for row in rows]
        readings = self._store.readings(self.run_id, sources=paths)
        for row, (source, document) in zip(rows, readings, strict=True):
            if normalize_path(row.source) != source:
                raise ValueError("The measurements are unavailable. Measure the scope again.")
            if row.loudness is None:
                yield row
                continue
            original = self._reading(source, document)
            yield row.model_copy(update={"loudness": original.loudness})

    def _planned(
        self,
        rows: Sequence[MeasuredLevel],
        options: LevelingOptions,
        settings: UserSettings,
        albums: Mapping[AlbumKey, AlbumGain],
        held: Mapping[AlbumKey, str],
    ) -> list[LevelingItem]:
        tags_only = (
            _tags_only_reasons(rows, options, dict(albums)) if options.uses_album_gain else {}
        )
        items = []
        for index, row in enumerate(self._full(rows)):
            pause_for_gui()
            album = albums.get(row.album_key) if row.album_key else None
            item = _preview_one(
                row,
                options,
                album,
                settings,
                tags_only=tags_only.get(index)
                if options.uses_album_gain
                else _tags_only_reasons([row], options, {}).get(0),
                files=False,
            )
            items.append(_with_album_reason(item, held))
        return items

    def _albums(
        self,
        rows: Sequence[MeasuredLevel],
        options: LevelingOptions,
        settings: UserSettings,
        *,
        partial: bool = False,
    ) -> tuple[dict[AlbumKey, AlbumGain], dict[AlbumKey, str]]:
        """The one gain of every album that was measured whole, and what holds the others."""

        if not options.uses_album_gain:
            return {}, {}
        groups: dict[AlbumKey, list[MeasuredLevel]] = defaultdict(list)
        for row in rows:
            if row.album_key is not None:
                groups[row.album_key].append(row)
        found: dict[AlbumKey, AlbumGain] = {}
        held: dict[AlbumKey, str] = {}
        for key, members in groups.items():
            if len(members) < 2 and not partial:
                held[key] = ALBUM_SIZE
                continue
            if silent := next((row for row in members if row.loudness is None), None):
                held[key] = ALBUM_NO_READING.format(file=_in_album(silent.source))
                continue
            pause_for_gui()
            sources = [normalize_path(row.source) for row in members]
            if key not in self._checked:
                self._checked[key] = check_album(
                    self.sessions, key, set(sources), settings, live=False
                )
            membership = self._checked[key].membership
            if membership is None:
                held[key] = self._checked[key].reason or ALBUM_NOT_MEASURED
                if partial and held[key] == ALBUM_NOT_MEASURED:
                    held[key] = _WHOLE_ALBUM
                continue
            meter = combine_loudness(
                row.loudness for row in self._full(members) if row.loudness is not None
            )
            with suppress(ValueError):
                found[key] = _gain(options, meter), meter, membership
        return found, held

    def _with_album_tags_checked(self, row: MeasuredLevel) -> MeasuredLevel:
        """A measurement for track gains did not compare the album tags with the Library's."""

        with self.sessions() as session:
            record = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(row.source)
                )
            )
        try:
            if record is None:
                raise ValueError(GONE)
            require_scanned_album_tags(record)
        except (OSError, ValueError) as error:
            return _without_reading(row, str(error))
        return row


def preview_leveling(
    operations: AudioLevelingOperations, request: LevelingPreview, controls: Any = None
) -> dict[str, Any]:
    """``library.leveling.preview``: plan the writes of a finished measurement and save them for
    one confirmed run. With ``chosen`` only those tracks, each with the change it was listed
    with; the others are in ``left_out`` with their reasons."""

    run = operations.service.get_operation_run(request.measurement_run_id, items_limit=0)
    result = run.get("result")
    if (
        run.get("operation") != LEVELING_MEASURE
        or run.get("status") != "completed"
        or not isinstance(result, dict)
        or result.get("stopped") is True
    ):
        raise ValueError("Finish measuring the leveling scope before previewing changes.")
    review = LevelingReview(operations.sessions, run)
    # A resumed run can have checkpoints for tracks that left the scope while paused.
    # Don't let a matching count stand in for the actual list of measured tracks.
    expected = set(result["source_keys"])
    if len(expected) != len(result["source_keys"]) or not operations.store.sources_match(
        review.run_id, expected
    ):
        raise ValueError("The measurements are unavailable. Measure the scope again.")

    def report(done: int, total: int, path: str) -> bool:
        if controls is None:
            return False
        controls.position_progress(done, total, path)
        return bool(controls.should_stop())

    planned = review.plan(request, request.chosen, report)
    if planned is None:
        return {"stopped": True, "ready_count": 0, "confirmation_id": None}
    rows, left_out = planned
    options, items = rows.options, rows.items
    ready = [item for item in items if item.status == "ready"]
    confirmation, room = (
        operations.retain(
            options, ready, ffmpeg=str(result["ffmpeg"]), fpcalc=str(result["fpcalc"])
        )
        if ready
        else (None, None)
    )
    answer = {
        "total": int(result["total"]),
        "ready_count": len(ready),
        **run_capacity.confirmation_fields(confirmation, room),
        "notice": _notice(options.method, options.aac_gain),
    }
    if request.chosen is not None:
        return {**answer, "left_out": left_out}
    return {
        **answer,
        "items": [
            {
                **item.model_dump(
                    mode="json",
                    exclude={"identity", "audio", "album_membership", "existing_tags"},
                ),
                "change": change_key(item),
            }
            for item in items
        ],
    }


def _without_reading(row: MeasuredLevel, reason: str, *, status: str = "blocked") -> MeasuredLevel:
    return row.model_copy(update={"status": status, "reason": reason, "loudness": None})


def _current(row: MeasuredLevel, files: Mapping[str, tuple[int, int]]) -> MeasuredLevel:
    if row.identity is None:
        return row
    now = files.get(normalize_path(row.source))
    if now == (row.identity.size_bytes, row.identity.modified_time_ns):
        return row
    return _without_reading(row, GONE if now is None else CHANGED)


def _options_for(
    made: LevelingOptions,
    choice: LevelingChoice,
    settings: UserSettings,
    rows: Sequence[MeasuredLevel],
) -> LevelingOptions:
    """The measured options with the choice made since. Re-encoding reads other facts of a file
    than the other methods do, so it needs its own measurement."""

    method, mode = choice.method or made.method, choice.mode or made.mode
    if method is not made.method and LevelingMethod.REENCODE in (method, made.method):
        raise ValueError("Re-encode needs its own measurement. Measure again.")
    options = replace(
        made,
        method=method,
        mode=mode,
        target_lufs=choice.target_lufs or made.target_lufs,
        # Nothing was measured for these settings yet, so they are taken as they are now.
        physical_both=(
            made.physical_both
            if made.writes_result_tags
            else PhysicalBothMode(settings.audio_leveling_physical_both)
        ),
        aac_gain=(
            made.aac_gain
            if method is made.method
            else AacGainChoice(settings.audio_leveling_aac_gain)
        ),
    )
    return _preview_choices(options, settings, rows)


def _for_options(
    row: MeasuredLevel,
    made: LevelingOptions,
    options: LevelingOptions,
    missing_only: bool | None = None,
) -> MeasuredLevel:
    """What a reading made for one method and target says about another."""

    if missing_only and row.existing_tags:
        return _without_reading(row, HAS_TAGS, status="skipped")
    if missing_only is False and row.reason == HAS_TAGS:
        return _without_reading(row, NOT_READ, status="skipped")
    suffix = row.source.suffix.casefold()
    if row.loudness is None:
        if row.reason in {NO_GAIN_FORMAT, NO_TAG_FORMAT} and options.method is not made.method:
            reason = (
                MEASURE_AGAIN
                if _supports_method(row.source, options.method)
                else (NO_GAIN_FORMAT if options.method is LevelingMethod.MP3 else NO_TAG_FORMAT)
            )
            return _without_reading(row, reason, status="skipped")
        if options.method is not made.method and row.status == "skipped" and row.codec:
            return _without_reading(row, MEASURE_AGAIN)
        return row
    if options.target_lufs != made.target_lufs:
        if row.codec is None and options.target_lufs == -23 and suffix in _MAY_HOLD_OPUS:
            return _without_reading(row, MEASURE_AGAIN)
        row = row.model_copy(
            update={"native_r128": row.codec == "opus" and options.target_lufs == -23}
        )
    if options.method is made.method:
        return row
    if options.method is LevelingMethod.TAGS:
        return row.model_copy(update={"aac": None, "tags_only": None})
    if row.codec is None:
        return _without_reading(row, MEASURE_AGAIN)
    if suffix == ".mp3" and row.codec != "mp3":
        return _without_reading(row, "Lossless MP3 gain needs MP3 audio in an MP3 file.")
    if suffix == ".mp3":
        return row
    if suffix not in AAC_SUFFIXES or row.codec != "aac":
        return _without_reading(row, _no_lossless_gain(row.codec), status="skipped")
    lossless = options.aac_gain is AacGainChoice.LOSSLESS_GAIN
    return row.model_copy(update={"tags_only": _AAC_NOT_CHECKED if lossless else _AAC_SETTING_TAGS})


def _with_album_reason(item: LevelingItem, held: Mapping[AlbumKey, str]) -> LevelingItem:
    """A track that waits for its album says what holds the album."""

    if item.reason != ALBUM_NOT_MEASURED:
        return item
    why = ALBUM_NONE if item.album_key is None else held.get(item.album_key, item.reason)
    return item.model_copy(update={"reason": why})


def _held(item: LevelingItem, reason: str) -> LevelingItem:
    return item.model_copy(update={"status": "blocked", "reason": reason})


def _one_target_each(items: Sequence[LevelingItem]) -> list[LevelingItem]:
    targets = Counter(
        normalize_path(item.target)
        for item in items
        if item.target is not None and item.status == "ready"
    )
    return [
        _held(item, "More than one track uses this destination.")
        if item.target is not None
        and item.status == "ready"
        and targets[normalize_path(item.target)] > 1
        else item
        for item in items
    ]
