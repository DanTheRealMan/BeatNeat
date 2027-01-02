"""Audio leveling (0.9.10): settings on the left, loudness and gains on the right.

Measuring reads every track once and keeps its loudness. Another method, level or target then
only works the gains out again (``automation/leveling_review.py``), which takes a moment. Apply
sends each ticked track with the change that was listed for it, so nothing else is written.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select

from beatneat.automation.audio_leveling_operations import (
    HAS_TAGS,
    NO_TAG_FORMAT,
    LevelingItem,
)
from beatneat.automation.leveling_review import (
    CHANGED,
    GONE,
    MEASURE_AGAIN,
    NOT_READ,
    LevelingReview,
    LevelingRows,
    change_key,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audio_leveling import (
    MAX_TRUE_PEAK_DBTP,
    GainMethod,
    LevelingMethod,
    LevelingMode,
    LevelingOptions,
    PhysicalBothMode,
)
from beatneat.domain.format_conversion import left_as_changed
from beatneat.domain.leveling_preview import LevelingChoice
from beatneat.domain.loudness import (
    ALBUM_GAIN,
    ALBUM_PEAK,
    ALBUM_TAGS,
    R128_ALBUM_GAIN,
    R128_TRACK_GAIN,
    TRACK_GAIN,
    TRACK_PEAK,
    TRACK_TAGS,
)
from beatneat.domain.sound_chain import LoudnessStep
from beatneat.messages import Message, display_number
from beatneat.ui import messages_tools_audio as audio_words
from beatneat.ui import review_messages as labels
from beatneat.ui import run_capacity
from beatneat.ui.audio_problems import audio_problem
from beatneat.ui.leveling_choices import METHODS, MODES, LevelingChoices
from beatneat.ui.loudness_spread import LoudnessSpread, loudness_bands
from beatneat.ui.measuring_page import (
    LIVE_ROWS,
    OTHER_KIND,
    Document,
    MeasureCount,
    MeasurePlan,
    MeasureReached,
    MeasureRows,
    MeasureSteps,
    MeasureWritten,
    MeasuringPage,
    Stage,
    beside_the_tags,
    run_items,
)
from beatneat.ui.measuring_parts import Cell, MeasureColumn, MeasureRow
from beatneat.ui.tool_changes import CellNote
from beatneat.ui.tool_chips import CountChip
from beatneat.ui.tool_inspector import InspectorAction
from beatneat.ui.tool_left_open import CHANGED as FILE_CHANGED
from beatneat.ui.tool_left_open import MISSING, LeftOpen
from beatneat.ui.tool_model import Why
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

_READY, _INSTEAD, _HELD, _SKIPPED, _WRITTEN = "ready", "instead", "held", "skipped", "written"
# What a change does to the audio: beside Apply, and with its number of tracks.
_KINDS: Final[Mapping[LevelingMethod, tuple[Message, Message]]] = {
    LevelingMethod.REENCODE: (labels.TOOL_LEVEL_APPLY_REENCODE, labels.TOOL_LEVEL_KIND_REENCODE),
    LevelingMethod.MP3: (labels.TOOL_LEVEL_APPLY_LOSSLESS, labels.TOOL_LEVEL_KIND_LOSSLESS),
    LevelingMethod.TAGS: (labels.TOOL_LEVEL_APPLY_TAGS, labels.TOOL_LEVEL_KIND_TAGS),
}
# Why a track has no reading that counts for the choices of the page.
_TAGGED: Final = "tagged"
_AGAIN: Final = "again"
_NO_GAIN: Final = "no_gain"
_CANT: Final = "cant"
_NO_READING: Final = {
    HAS_TAGS: _TAGGED,
    NOT_READ: _AGAIN,
    MEASURE_AGAIN: _AGAIN,
    NO_TAG_FORMAT: OTHER_KIND,
    CHANGED: FILE_CHANGED,
    GONE: MISSING,
}
# What the service says of one track, in words that the language of the window can replace.
NOTICES: Final = {
    message.text: message
    for message in (
        labels.AUDIO_LEVEL_LOWER,
        labels.AUDIO_LEVEL_KEPT,
        labels.AUDIO_LEVEL_UNREADABLE,
        labels.AUDIO_LEVEL_NOTICE,
        labels.AUDIO_LEVEL_AAC_NOTICE,
        labels.AUDIO_LEVEL_SHARED,
        labels.AUDIO_LEVEL_HELD,
        labels.AUDIO_LEVEL_REMOVE,
        labels.TOOL_LEVEL_GONE,
        labels.TOOL_MEASURE_FILE_CHANGED,
        labels.TOOL_LEVEL_MEASURE_AGAIN,
        labels.TOOL_LEVEL_AAC_UNCHECKED,
        labels.TOOL_LEVEL_OTHER_CHANGE,
        labels.TOOL_LEVEL_WHOLE_ALBUM,
        labels.TOOL_LEVEL_HAS_TAGS,
        labels.TOOL_LEVEL_NO_GAIN_FORMAT,
        labels.TOOL_LEVEL_NO_TAG_FORMAT,
        labels.TOOL_LEVEL_TAGS_NOT_READ,
        labels.TOOL_LEVEL_ALBUM_NOT_MEASURED,
        labels.TOOL_LEVEL_ALBUM_NONE,
        labels.TOOL_LEVEL_ALBUM_SIZE,
        labels.TOOL_LEVEL_ALBUM_INCOMPLETE,
        labels.TOOL_LEVEL_ALBUM_FOLDER,
    )
}


def _filled(message: Message) -> re.Pattern[str]:
    """Finds the names and numbers that the service put into the text of ``message``."""

    parts = re.split(r"\{(\w+)\}", message.text)
    for place, name in enumerate(parts):
        number = message.fields.get(name) == "number"
        parts[place] = (
            re.escape(name) if place % 2 == 0 else f"(?P<{name}>{'[0-9]+' if number else '.+'})"
        )
    return re.compile("".join(parts), re.DOTALL)


# These name files, so the text of the service is taken apart again.
NAMING_NOTICES: Final = {
    message.text: (_filled(message), message)
    for message in (
        labels.TOOL_LEVEL_BELOW,
        labels.TOOL_LEVEL_NO_GAIN_CODEC,
        labels.TOOL_LEVEL_ALBUM_SAME_TRACK,
        labels.TOOL_LEVEL_ALBUM_NO_READING,
        labels.TOOL_LEVEL_UNKNOWN_FILE,
        labels.TOOL_LEVEL_UNKNOWN_FILES,
    )
}


def _said(text: str | None) -> str:
    prefix = labels.TOOL_LEVEL_REMOVE_OLD.text + " "
    if text and text.startswith(prefix):
        return f"{labels.TOOL_LEVEL_REMOVE_OLD()} {_said(text.removeprefix(prefix))}"
    if message := NOTICES.get(text or ""):
        return message()
    for pattern, message in NAMING_NOTICES.values():
        if found := pattern.fullmatch(text or ""):
            return message(
                **{
                    name: int(value) if message.fields[name] == "number" else value
                    for name, value in found.groupdict().items()
                }
            )
    return audio_problem(text or "")


def _signed(value: float, unit: str = "") -> str:
    shown = display_number(value, decimals=1)
    return f"{'+' if value > 0 and not shown.startswith('+') else ''}{shown}{unit}"


@dataclass(frozen=True, slots=True)
class _Listed:
    """The readings under one choice, sorted into the chips."""

    options: LevelingOptions
    groups: Mapping[str, Sequence[LevelingItem]]
    # How many tracks have a reading, and what the others and the held ones are.
    read: int
    unread: Mapping[str, int]
    held: int

    @property
    def counts(self) -> dict[str, int]:
        return {group: len(items) for group, items in self.groups.items()}


@dataclass(frozen=True, slots=True)
class _Shown:
    """What comes with a page of readings: the bands of the spread, and how far they reach."""

    bands: tuple[int, ...]
    reached: MeasureReached | None = None


class _Readings:
    """The readings of one measurement, kept while the page lists them. Only the thread that
    reads the list uses it."""

    def __init__(self, sessions: SessionFactory, run: Mapping[str, Any]) -> None:
        self.run_id = run.get("run_id")
        self.done = run.get("status") == "completed"
        self.review = LevelingReview(sessions, run)
        self._listed: dict[LevelingChoice, _Listed] = {}
        self._stamp = 0

    def listed(self, choice: LevelingChoice, written: Container[str], stamp: int) -> _Listed:
        """``stamp`` changes when files were written or restored."""

        if stamp != self._stamp:
            self._stamp = stamp
            self._listed.clear()
            self.review.refresh()
        if (found := self._listed.get(choice)) is None:
            found = self._listed[choice] = _sorted(self.review.rows(choice), written)
        return found


def _sorted(rows: LevelingRows, written: Container[str]) -> _Listed:
    groups: dict[str, list[LevelingItem]] = {
        group: [] for group in (_READY, _INSTEAD, _HELD, _SKIPPED, _WRITTEN)
    }
    for item in rows.items:
        if str(item.source) in written:
            groups[_WRITTEN].append(item)
        elif item.status == "ready":
            groups[_READY].append(item)
            if _tags_instead(item, rows.options):
                groups[_INSTEAD].append(item)
        else:
            groups[_SKIPPED if item.status == "skipped" else _HELD].append(item)
    unread = Counter(
        _no_reading(item)
        for group in (_HELD, _SKIPPED)
        for item in groups[group]
        if item.measured_lufs is None
    )
    held = sum(item.measured_lufs is not None for item in groups[_HELD])
    return _Listed(rows.options, groups, len(rows.items) - unread.total(), unread, held)


def _no_reading(item: LevelingItem) -> str:
    """Why this track has no reading for the chosen method. What lossless gain can't change is
    skipped; for the others the list has the details."""

    return _NO_READING.get(item.reason or "") or (_NO_GAIN if item.status == "skipped" else "")


def _tags_instead(item: LevelingItem, options: LevelingOptions) -> bool:
    return options.method is not LevelingMethod.TAGS and item.gain_method is GainMethod.TAGS


@dataclass(frozen=True, slots=True)
class _Reading:
    """What a row of the table knows: the planned change, and the choice behind it."""

    item: LevelingItem
    options: LevelingOptions

    def with_result(self, result: Mapping[str, Any]) -> _Reading:
        if self.item.applied_gain_db is None:
            return self
        peak = (result.get("outcome") or {}).get("output_true_peak_dbtp")
        return replace(
            self,
            item=self.item.model_copy(
                update={"true_peak_dbtp": peak, "track_peak_dbtp": None, "album_peak_dbtp": None}
            ),
        )


def _playback_peaks(item: LevelingItem) -> str:
    if item.track_peak_dbtp is None or item.album_peak_dbtp is None:
        return ""
    return labels.TOOL_LEVEL_PLAYBACK_PEAKS(
        track=display_number(item.track_peak_dbtp, decimals=1),
        album=display_number(item.album_peak_dbtp, decimals=1),
    )


class LevelingWorkbench(MeasuringPage):
    """Tools > Audio files > Audio leveling."""

    # A person made another choice, or an earlier measurement was opened with its own.
    choices_changed = Signal()

    key = "audio_leveling"
    pilot_default = False
    measure_operation = "library.leveling.measure"
    write_operation = "library.leveling.execute"
    undo_operation = "library.leveling.undo"
    measure_action = "measure the tracks"
    write_action = "apply audio leveling"
    # Every change has an Undo from a verified backup, and the review shows each one.
    starts_ticked = True
    most_rows = 20_000  # Increment for Show more, independent of the number measured.
    page_rows = 2_000
    live_extra = True
    reason_words: Mapping[str, Message] = {
        **MeasuringPage.reason_words,
        _TAGGED: labels.TOOL_LEVEL_LEFT_TAGGED,
        _AGAIN: labels.TOOL_LEVEL_LEFT_AGAIN,
        _NO_GAIN: labels.TOOL_LEVEL_LEFT_NO_GAIN,
        _CANT: labels.TOOL_LEVEL_LEFT_HELD,
    }

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        staged: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        self._readings: _Readings | None = None
        # The changes of every Apply on this page, for this measurement (path: its reading).
        self._written: dict[str, _Reading] = {}
        self._reached: MeasureReached | None = None
        self._stamp = 0
        super().__init__(
            service_factory,
            title=labels.AUDIO_LEVEL_TITLE(),
            help_topic="audio-integrity",
            description=labels.TOOL_LEVEL_DESCRIPTION(),
            confirm=confirm,
            session_factory=session_factory,
            staged=staged,
            parent=parent,
        )

    def build_steps(self) -> Iterator[None]:
        yield from super().build_steps()
        self.add_above_readings(self.spread)

    # The settings -----------------------------------------------------------------------------

    def build_settings(self, column: QVBoxLayout) -> None:
        self.missing_box = QCheckBox(labels.AUDIO_LEVEL_MISSING())
        self.missing_box.setObjectName("levelMissingOnly")
        self.missing_box.toggled.connect(self._missing_chosen)

        self.choices = LevelingChoices(spacing=column.spacing())
        self.choices.changed.connect(self._chosen)
        self.choices.changed.connect(self.header.refresh_effective)
        self.method_buttons, self.lossy_box = self.choices.method_buttons, self.choices.lossy_box
        self.mode, self.target = self.choices.mode, self.choices.target
        column.addWidget(self.choices)
        column.addWidget(self.missing_box)

        self.choice_note = QLabel(labels.TOOL_LEVEL_KEPT())
        self.choice_note.setObjectName("toolPageNote")
        self.choice_note.setWordWrap(True)
        column.addWidget(self.choice_note)

        self.spread = LoudnessSpread()
        self.spread.hide()

    def show_settings(self, settings: UserSettings) -> None:
        self._show_choices(
            {
                "method": settings.audio_leveling_method,
                "mode": settings.audio_leveling_mode,
                "target_lufs": settings.audio_leveling_target_lufs,
                "allow_lossy_reencode": settings.audio_leveling_allow_lossy_reencode,
            },
            missing=settings.audio_leveling_missing_only,
            both_with_gain=settings.audio_leveling_physical_both == "album_and_tags",
        )

    def show_measured(self, run: Document) -> None:
        request = (run.get("arguments") or {}).get("request") or {}
        self._show_choices(self._made_with(run), missing=request.get("missing_only"))
        self.choices_changed.emit()

    def step(self, old: LoudnessStep) -> LoudnessStep:
        """These choices as a step of the Sound workshop. What the page doesn't show stays as in
        ``old``."""

        return LoudnessStep.model_validate(
            old.model_dump()
            | self.choices.options()
            | {"missing_only": self.missing_box.isChecked()}
        )

    def show_step(self, step: LoudnessStep) -> None:
        """Show the choices of this step, and what they make of the readings."""

        if self.step(step) == step:
            return
        self._show_choices(
            step.model_dump(mode="json"),
            missing=step.missing_only,
            both_with_gain=step.physical_both is PhysicalBothMode.ALBUM_AND_TAGS,
        )
        self.settings_changed()
        self.readings_changed()

    def _show_choices(
        self,
        options: Mapping[str, object],
        *,
        missing: bool | None,
        both_with_gain: bool | None = None,
    ) -> None:
        """Show these choices without counting or listing anything. None keeps a choice."""

        if missing is not None:
            with QSignalBlocker(self.missing_box):
                self.missing_box.setChecked(missing)
        self.choices.show_options(options, both_with_gain=both_with_gain)
        self.spread.set_target(self._target)

    @property
    def method(self) -> str:
        return self.choices.method

    @property
    def _target(self) -> int:
        return self.choices.target_lufs

    def choose_method(self, method: str) -> None:
        """The Loudness tags entry opens the tool with Tags only chosen."""

        if method in self.method_buttons:
            self.method_buttons[method].setChecked(True)

    def _chosen(self, what: str) -> None:
        if what == "method":
            # It decides which files can be measured, and what the readings mean.
            self.settings_changed()
        elif what == "target":
            self.spread.set_target(self._target)
        self.readings_changed()
        self.choices_changed.emit()

    def _missing_chosen(self, _on: bool) -> None:
        # Reopening the options to change the filter should show the new candidates.
        if self.has_readings and self.group == _WRITTEN:
            self.group_chips.set_value(_READY)
        self.settings_changed()
        self.readings_changed()
        self.choices_changed.emit()

    def request(self) -> Document:
        return {
            "request": {
                "scope": self.tracks.scope(),
                "missing_only": self.missing_box.isChecked(),
                **self.choices.options(),
            }
        }

    def request_scope(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        return super().request_scope(request.get("request") or {})

    def view_options(self) -> Document:
        method = self.method
        if self.needs_measuring():
            method = str(self._made_with(self.run).get("method") or method)
        return {
            "method": method,
            "mode": self.mode.value(),
            "target_lufs": self._target,
            "missing_only": self.missing_box.isChecked(),
        }

    def view_facts(self) -> Sequence[str]:
        names = {value: name for value, name, _badge, _tip in METHODS}
        return (
            names[str(self.view_options()["method"])](),
            dict(MODES)[self.mode.value()](),
            labels.TOOL_LEVEL_TARGET(number=str(self._target)),
            *((labels.AUDIO_LEVEL_MISSING(),) if self.missing_box.isChecked() else ()),
        )

    @staticmethod
    def _made_with(run: Mapping[str, Any]) -> Mapping[str, Any]:
        """The method, mode and target of a measurement, also while it runs."""

        request = (run.get("arguments") or {}).get("request") or {}
        return {**request, **((run.get("result") or {}).get("options") or {})}

    def needs_measuring(self) -> str:
        if not self.has_readings:
            return ""
        made = self._made_with(self.run)
        measured, method = made.get("method"), self.method
        if measured == method:
            lossy = bool(made.get("allow_lossy_reencode"))
            changed = method == "reencode" and lossy != self.lossy_box.isChecked()
            return labels.TOOL_LEVEL_NEW() if changed else ""
        if method == "reencode":
            return labels.TOOL_LEVEL_AGAIN()
        return labels.TOOL_LEVEL_AWAY() if measured == "reencode" else ""

    # Counting and reading ---------------------------------------------------------------------

    def count(self, service: ToolService, request: Document) -> MeasureCount:
        found = service.invoke("library.leveling.plan", request)
        tracks = int(found["potential_count"])
        scope = (request.get("request") or {}).get("scope") or {}
        album = str(scope.get("album") or "")
        albums: tuple[str, ...] = ()
        if album and service.session_factory:
            field = InventoryRecordModel.album
            with service.session_factory() as session:
                matches = session.scalars(
                    select(field)
                    .where(
                        field.contains(album, autoescape=True),
                        InventoryRecordModel.status.not_in(("missing", "unavailable")),
                    )
                    .distinct()
                    .order_by(field)
                    .limit(12)
                )
                albums = tuple(title for title in matches if title)
        if album and not found["total"] and not scope.get("album_artist"):
            return MeasureCount(
                0,
                audio_words.SOUND_NO_ALBUM(name=album),
                note=audio_words.SOUND_ALBUM_LIKE(album=albums[0]) if albums else "",
                albums=albums,
            )
        return MeasureCount(
            # A scope made entirely of excluded files still has a list to show.
            int(found["total"]),
            self.count_text(tracks, int(found["total"])),
            albums=albums,
            note=_said(found.get("notice")),
            away=int(found["out_of_reach_count"]),
            gone=int(found["gone_count"]),
        )

    def count_text(self, tracks: int, total: int) -> str:
        return labels.TOOL_MEASURE_COUNT(tracks=tracks, n=total)

    def readings_outdated(self) -> None:
        self._stamp += 1

    def read_rows(
        self, service: ToolService, run_id: str, options: Document, group: str, offset: int
    ) -> MeasureRows:
        run, written, stamp = self.run, self._written, self._stamp
        done = run.get("status") == "completed"
        kept = self._readings
        if kept is None or (kept.run_id, kept.done) != (run_id, done):
            kept = self._readings = _Readings(service.session_factory, run)
        choice = LevelingChoice.model_validate(options)
        if not done:
            wanted = min(self.page_rows, max(0, LIVE_ROWS - offset))
            live = kept.review.live(choice, offset=offset, limit=wanted) if wanted else None
            return MeasureRows(
                [self._row(item, live.options, group) for item in live.items] if live else (),
                int((run.get("progress") or {}).get("done") or 0),
                extra=_Shown(loudness_bands(kept.review.levels())),
            )
        listed = kept.listed(choice, written, stamp)
        items = listed.groups[group][offset : offset + self.page_rows]
        return MeasureRows(
            [
                self._written_row(written[str(item.source)])
                if group == _WRITTEN
                else self._row(item, listed.options, group)
                for item in items
            ],
            len(listed.groups[group]),
            listed.counts,
            _Shown(loudness_bands(kept.review.levels()), self._how_far(run, listed)),
        )

    def _how_far(self, run: Document, listed: _Listed) -> MeasureReached:
        """How much of the chosen tracks the list covers, for the method that is chosen now."""

        result = run.get("result") or {}
        total = int(result.get("total") or listed.read + sum(listed.unread.values()))
        never = max(0, total - listed.read - sum(listed.unread.values()))
        # Lossless gain measures MP3 and M4A files only; the other methods read more kinds.
        lossless = listed.options.method is LevelingMethod.MP3
        made = self._made_with(run).get("method")
        why = _NO_GAIN if lossless else _AGAIN if made == "mp3" else OTHER_KIND
        reasons = Counter(listed.unread) + Counter({why: never})
        return MeasureReached(
            listed.read,
            LeftOpen(
                reasons.total(),
                listed.held,
                {reason: count for reason, count in reasons.items() if reason},
                {_CANT: listed.held},
            ),
            total,
        )

    def how_far(self) -> MeasureReached:
        return self._reached if self._reached and self.has_readings else super().how_far()

    def show_extra(self, extra: Any) -> None:
        shown = extra if isinstance(extra, _Shown) else _Shown(())
        self._reached = shown.reached
        if extra is None:
            # Another measurement: nothing of this one counts any more.
            self._written, self._readings = {}, None
        self.spread.show_bands(shown.bands)

    def update_view(self, _stage: Stage, *, settings: bool) -> None:
        stale = bool(self._outdated())
        self.group_chips.setVisible(self.has_readings and not stale)
        self.table.setVisible(not stale)
        if stale:
            self.bar.all_button.hide()
            self.summary.headline_label.setText(audio_words.SOUND_REMEASURE())
        self.spread.setVisible(not stale and settings and any(self.spread.counts))
        self.choice_note.setText(self.needs_measuring() or labels.TOOL_LEVEL_KEPT())

    # The list ---------------------------------------------------------------------------------

    def columns(self) -> Sequence[MeasureColumn]:
        return (
            MeasureColumn("track", labels.AUDIO_LEVEL_TRACK(), 260),
            MeasureColumn("now", labels.TOOL_LEVEL_NOW(), 80, right=True),
            MeasureColumn("gain", labels.TOOL_LEVEL_GAIN(), 230, reason=True),
            MeasureColumn("after", labels.TOOL_LEVEL_AFTER(), 215, right=True),
        )

    def chips(self) -> Sequence[CountChip]:
        return (
            CountChip(_READY, labels.AUDIO_LEVEL_READY(), labels.TOOL_LEVEL_READY_TIP()),
            CountChip(_INSTEAD, labels.TOOL_LEVEL_INSTEAD(), labels.TOOL_LEVEL_INSTEAD_TIP()),
            CountChip(_HELD, labels.TOOL_LEVEL_HELD(), labels.TOOL_LEVEL_HELD_TIP()),
            CountChip(_SKIPPED, labels.AUDIO_LEVEL_SKIPPED(), labels.TOOL_LEVEL_SKIPPED_TIP()),
            CountChip(_WRITTEN, labels.TOOL_LEVEL_WRITTEN(), labels.TOOL_LEVEL_WRITTEN_TIP()),
        )

    @staticmethod
    def _row(item: LevelingItem, options: LevelingOptions, group: str) -> MeasureRow:
        ready = item.status == "ready"
        gain = _gain_of(item, options)
        change: Cell = CellNote("left_out", _said(item.reason))
        if ready:
            change = _change_words(item, options)
        now, after = item.measured_lufs, item.true_peak_dbtp if ready else None
        return MeasureRow(
            str(item.source),
            group,
            (
                item.source.name,
                "" if now is None else display_number(now, decimals=1),
                change,
                ""
                if after is None
                else (
                    (_playback_peaks(item) if item.applied_gain_db is None else "")
                    or display_number(after, decimals=1)
                ),
            ),
            writes=ready,
            sort=(None, now, gain if ready else None, after),
            data=_Reading(item, options),
        )

    @classmethod
    def _written_row(cls, reading: _Reading) -> MeasureRow:
        item, options = reading.item, reading.options
        row = cls._row(item, options, _WRITTEN)
        track, now, _gain, after = row.cells
        words = labels.TOOL_LEVEL_GAIN_WRITTEN(gain=_gain_words(item, options))
        # New audio has another loudness now, which was not measured.
        kept = now if item.gain_method is GainMethod.TAGS else ""
        return replace(row, cells=(track, kept, words, after), writes=False)

    def why(self, row: MeasureRow) -> Why:
        reading: _Reading = row.data
        item, options = reading.item, reading.options
        facts: list[tuple[str, str]] = []
        if item.measured_lufs is not None:
            number = display_number(item.measured_lufs, decimals=1)
            facts.append(
                (labels.AUDIO_LEVEL_LOUDNESS(), labels.TOOL_LEVEL_LOUDNESS_NOW(number=number))
            )
        if item.measured_peak_dbtp is not None:
            number = display_number(item.measured_peak_dbtp, decimals=1)
            facts.append((labels.TOOL_LEVEL_PEAK(), labels.TOOL_LEVEL_PEAK_NOW(number=number)))
        if item.status != "ready":
            return Why(
                item.source.name, str(item.source), text=_said(item.reason), facts=tuple(facts)
            )
        facts.append((labels.TOOL_LEVEL_GAIN(), _gain_reason(item, options)))
        if peaks := _playback_peaks(item):
            facts.append((labels.TOOL_LEVEL_AFTER(), peaks))
        facts.append((labels.TOOL_LEVEL_WRITES(), _writes(item, options)))
        if item.target is not None and item.target != item.source:
            facts.append((labels.AUDIO_LEVEL_DESTINATION(), item.target.name))
        notes = [_said(item.reason), _said(item.warning)]
        if row.group == _WRITTEN:
            here = row.key in self.changes
            notes = [
                self.model.left_out.get(row.key)
                or (labels.AUDIO_LEVEL_UNDO_HELP() if here else labels.TOOL_MEASURE_UNDO_THERE())
            ]
        return Why(
            item.source.name,
            str(item.source),
            facts=tuple(facts),
            note=" ".join(note for note in notes if note),
            technical=((labels.TOOL_LEVEL_TAG_NAMES(), ", ".join(_tag_names(item, options))),)
            if item.gain_method is GainMethod.TAGS or options.writes_result_tags
            else (),
        )

    def row_actions(self, row: MeasureRow) -> Sequence[InspectorAction]:
        return (self.play_action(row.key),)

    # Writing ----------------------------------------------------------------------------------

    def plan(
        self,
        service: ToolService,
        run_id: str,
        options: Document,
        rows: Sequence[MeasureRow],
        steps: MeasureSteps,
    ) -> MeasurePlan:
        found = steps.follow_run(
            service,
            "library.leveling.preview",
            {
                "measurement_run_id": run_id,
                **options,
                "chosen": {row.key: change_key(row.data.item) for row in rows},
            },
        )
        steps.check()
        left_out = {path: _said(why) for path, why in (found.get("left_out") or {}).items()}
        if not run_capacity.token(found):
            return MeasurePlan(left_out=left_out, nothing=labels.TOOL_LEVEL_NOTHING())
        ready = [row.data for row in rows if row.key not in left_out]
        return MeasurePlan(
            {"confirmation_id": run_capacity.token(found)},
            run_capacity.recovery_question(_question(ready, left_out), found),
            left_out,
        )

    def written(self, run: Document) -> MeasureWritten:
        planned = {row.key: row.data for row in self._planned}
        changes: dict[str, str] = {}
        left_out: dict[str, str] = {}
        for item in run_items(run):
            path = str(item["scope"])
            if item.get("state") == "COMMITTED" and item.get("operation_id"):
                changes[path] = str(item["operation_id"])
                if path in planned:
                    planned[path] = planned[path].with_result(item)
            else:
                left_out[path] = _said(str(item.get("message") or ""))
        self._written = {
            **self._written,
            **{path: planned[path] for path in changes if path in planned},
        }
        missed = {**self.model.left_out, **left_out}
        words = [labels.TOOL_LEVEL_DONE(n=len(changes))] if changes or left_out else []
        if missed:
            words.append(
                labels.TOOL_MEASURE_LEFT(n=len(missed), detail=next(iter(missed.values())))
            )
        if changes:
            self.change_button.setChecked(False)
            self.group_chips.set_value(_WRITTEN)
            words.append(labels.TOOL_MEASURE_BACKUPS())
        return MeasureWritten(
            " ".join(words), changes, left_out, "danger" if left_out and not changes else "ok"
        )

    def undo_change(self, service: ToolService, operation: str) -> str:
        found = service.invoke(self.undo_operation, {"operation_id": operation})
        # "FAILED": the write had stopped in the middle, and the original is back at its place,
        # unless another program put a file there since.
        if found.get("state") in {"UNDONE", "FAILED"} and not left_as_changed(found):
            return ""
        return _said(str(found.get("message") or "")) or labels.AUDIO_LEVEL_CHECK_LEVEL()

    def undone(self, restored: Sequence[str]) -> None:
        gone = set(restored)
        self._written = {path: kept for path, kept in self._written.items() if path not in gone}

    # The words --------------------------------------------------------------------------------

    def idle_text(self) -> str:
        return labels.TOOL_LEVEL_EMPTY()

    def measuring_text(self) -> str:
        return labels.AUDIO_LEVEL_MEASURING()

    def apply_text(self, tracks: int) -> str:
        return labels.TOOL_LEVEL_APPLY(n=tracks)

    def apply_note(self) -> str:
        kinds = _kinds(row.data for row in self.chosen)
        return " ".join(_KINDS[kind][0]() for kind in kinds)

    def undo_question(self, changes: int) -> WriteConfirmationSpec:
        return replace(
            super().undo_question(changes),
            steps=(labels.AUDIO_LEVEL_UNDO_GUARD(),),
            confirm_label=labels.AUDIO_LEVEL_UNDO_LEVEL(),
        )


def _kind(item: LevelingItem) -> LevelingMethod:
    """What the change does to the audio. A gain of 0 dB leaves it as it is."""

    if item.gain_method is GainMethod.TAGS or not item.applied_gain_db:
        return LevelingMethod.TAGS
    reencoded = item.gain_method is GainMethod.REENCODE
    return LevelingMethod.REENCODE if reencoded else LevelingMethod.MP3


def _kinds(readings: Iterable[_Reading]) -> dict[LevelingMethod, int]:
    """How many tracks each kind of change has, new audio first."""

    found = Counter(_kind(reading.item) for reading in readings)
    return {kind: found[kind] for kind in _KINDS if found[kind]}


def _gain_of(item: LevelingItem, options: LevelingOptions) -> float | None:
    """The gain that a player or the file applies: the one in the list."""

    if item.applied_gain_db is not None:
        return item.applied_gain_db
    if options.mode is LevelingMode.ALBUM:
        return item.album_gain_db
    return item.track_gain_db


def _gain_words(item: LevelingItem, options: LevelingOptions) -> str:
    gain = _gain_of(item, options)
    words = "" if gain is None else _signed(gain, " dB")
    if (
        item.applied_gain_db is None
        and options.mode is LevelingMode.BOTH
        and item.album_gain_db is not None
    ):
        return labels.TOOL_LEVEL_GAIN_ALBUM(track=words, album=_signed(item.album_gain_db, " dB"))
    return words


def _change_words(item: LevelingItem, options: LevelingOptions) -> str:
    """The gain, and that a track of another method gets tags only."""

    gain = _gain_words(item, options)
    return labels.TOOL_LEVEL_GAIN_TAGS(gain=gain) if _tags_instead(item, options) else gain


def _gain_reason(item: LevelingItem, options: LevelingOptions) -> str:
    """The gain, and why it is smaller than the target asks for."""

    words = _gain_words(item, options)
    if not item.peak_limited:
        return words
    if options.mode is LevelingMode.TRACK and item.measured_lufs is not None:
        wanted = options.target_lufs - item.measured_lufs
        if math.isfinite(wanted) and abs(wanted - (_gain_of(item, options) or 0.0)) >= 0.1:
            return labels.TOOL_LEVEL_LIMITED(
                gain=words,
                wanted=_signed(wanted, " dB"),
                peak=display_number(MAX_TRUE_PEAK_DBTP, decimals=0),
            )
        return words
    return labels.TOOL_LEVEL_LIMITED_ALBUM(
        gain=words, peak=display_number(MAX_TRUE_PEAK_DBTP, decimals=0)
    )


def _writes(item: LevelingItem, options: LevelingOptions) -> str:
    if item.applied_gain_db == 0 and item.existing_tags and not options.writes_result_tags:
        return labels.TOOL_LEVEL_REMOVE_OLD()
    if _kind(item) is LevelingMethod.TAGS:
        if options.writes_result_tags:
            return labels.TOOL_LEVEL_TAGS_BOTH()
        if item.album_gain_db is None:
            return labels.TOOL_LEVEL_TAGS_TRACK()
        if options.mode is LevelingMode.ALBUM:
            return labels.TOOL_LEVEL_TAGS_ALBUM()
        return labels.TOOL_LEVEL_TAGS_BOTH()
    if item.gain_method is GainMethod.REENCODE:
        moves = item.target is not None and item.target.suffix != item.source.suffix
        change = (
            labels.TOOL_LEVEL_NEW_FILE(name=item.target.suffix.removeprefix(".").upper())
            if moves and item.target is not None
            else labels.TOOL_LEVEL_NEW_AUDIO()
        )
    else:
        change = (
            labels.AUDIO_LEVEL_AAC()
            if item.gain_method is GainMethod.AAC_FRAME_GAIN
            else labels.AUDIO_LEVEL_MP3()
        )
    return labels.TOOL_LEVEL_WITH_TAGS(change=change) if options.writes_result_tags else change


def _tag_names(item: LevelingItem, options: LevelingOptions) -> list[str]:
    track = item.track_gain_db is not None or options.writes_result_tags
    album = item.album_gain_db is not None or options.writes_result_tags
    if item.native_r128:
        return [R128_TRACK_GAIN] * track + [R128_ALBUM_GAIN] * album
    return [TRACK_GAIN, TRACK_PEAK] * track + [ALBUM_GAIN, ALBUM_PEAK] * album


def _old_tags(item: LevelingItem, options: LevelingOptions) -> str:
    """What happens to the loudness tags that the track has: "replaced", "removed", or ""."""

    gained = item.applied_gain_db is not None
    if gained and not options.writes_result_tags:
        return "removed" if item.existing_tags else ""
    names: set[str] = set()
    if item.track_gain_db is not None or options.writes_result_tags:
        names.update((*TRACK_TAGS, R128_TRACK_GAIN))
    if item.album_gain_db is not None or options.writes_result_tags:
        names.update((*ALBUM_TAGS, R128_ALBUM_GAIN))
    return "replaced" if names.intersection(item.existing_tags) else ""


def _question(ready: Sequence[_Reading], left_out: Mapping[str, str]) -> WriteConfirmationSpec:
    """Every track with its gain. Lost quality, files that become other files and tracks that
    are left out stand first, each with its number."""

    lossy = [
        reading
        for reading in ready
        if reading.item.audio is not None
        and _kind(reading.item) is LevelingMethod.REENCODE
        and not reading.item.audio.lossless
    ]
    kinds = _kinds(ready)
    said = [_KINDS[kind][1](n=count) for kind, count in kinds.items()]
    gained = [reading for reading in ready if _kind(reading.item) is not LevelingMethod.TAGS]
    if also := sum(reading.options.writes_result_tags for reading in gained):
        said.append(labels.TOOL_LEVEL_KIND_ALSO_TAGS(n=also))
    old_tags = Counter(_old_tags(reading.item, reading.options) for reading in ready)
    moved = [reading for reading in ready if reading.item.target not in (None, reading.item.source)]
    problems = [
        labels.TOOL_MEASURE_LEFT_GROUP(n=count, detail=why)
        for why, count in Counter(left_out.values()).items()
    ]
    if replaced := old_tags["replaced"]:
        problems.append(labels.TOOL_LEVEL_TAGS_REPLACED(n=replaced))
    if removed := old_tags["removed"]:
        problems.append(labels.TOOL_LEVEL_TAGS_REMOVED(n=removed))
    if lossy:
        problems.append(labels.TOOL_LEVEL_LOSSY(n=len(lossy)))
    if moved:
        problems.append(labels.TOOL_LEVEL_MOVES(n=len(moved)))
    rows = []
    for reading in ready:
        item = reading.item
        name, source = item.source.name, str(item.source)
        if item.target is not None and item.target != item.source:
            rows.append(
                ChangeRow(name, labels.AUDIO_LEVEL_DESTINATION(), source, str(item.target), source)
            )
        rows.append(
            ChangeRow(
                name, labels.TOOL_LEVEL_GAIN(), None, _change_words(item, reading.options), source
            )
        )
    return WriteConfirmationSpec(
        labels.AUDIO_LEVEL_CONFIRM_TITLE(),
        "\n".join((labels.TOOL_LEVEL_QUESTION(n=len(ready)), *said)),
        tuple(rows),
        (labels.AUDIO_LEVEL_BACKUP(), labels.AUDIO_LEVEL_VERIFY()),
        confirm_label=labels.AUDIO_LEVEL_APPLY(),
        problems=tuple(problems),
        # A gain changes the audio, so nothing is promised about it.
        unchanged=(labels.AUDIO_OTHER_TRACKS(),) if gained or moved else beside_the_tags(),
        reversibility=labels.AUDIO_LEVEL_UNDO_HELP(),
        can_undo=True,
    ).for_files(reading.item.source for reading in ready)


__all__ = ["LevelingWorkbench"]
