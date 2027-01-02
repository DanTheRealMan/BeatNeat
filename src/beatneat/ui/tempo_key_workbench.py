"""BPM and key (0.9.10): settings on the left, tempo and key on the right.

A measurement keeps what it heard in each song. Which tags to fill, and what happens to a tag
that has a value, only sorts those readings anew (``automation/tempo_key_review.py``). Nothing
starts ticked, and Apply writes exactly the listed values of the ticked songs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.automation.tempo_key_review import (
    CHANGED,
    GROUPS,
    MEASURE_AGAIN,
    TempoKeyReading,
    TempoKeyReview,
    TempoKeySorted,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.domain.tempo_key_choice import (
    MEASURED_TAGS,
    PROTECTED,
    MeasuredTag,
    TempoKeyChoice,
)
from beatneat.messages import Message, display_number
from beatneat.optional_addons import addon_available
from beatneat.ui import review_messages as labels
from beatneat.ui import run_capacity
from beatneat.ui.audio_problems import audio_problem
from beatneat.ui.measuring_fills import FillKind, FillsPage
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
    Stage,
    beside_the_tags,
    run_items,
    setting_name,
)
from beatneat.ui.measuring_parts import Cell, MeasureColumn, MeasureRow
from beatneat.ui.messages_tools_audio import SOUND_RENAME_LEFT, SOUND_SHORT, SOUND_UNKNOWN
from beatneat.ui.tool_changes import CellNote
from beatneat.ui.tool_chips import CountChip
from beatneat.ui.tool_inspector import InspectorAction
from beatneat.ui.tool_left_open import CHANGED as FILE_CHANGED
from beatneat.ui.tool_left_open import UNREACHABLE, UNREADABLE, LeftOpen
from beatneat.ui.tool_model import Change, Why
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

_SUGGESTED, _TAGGED, _BLANK, _FAILED = GROUPS
_WRITTEN: Final = "written"
_UNDONE: Final = "undone"
_AGAIN: Final = "again"
# The failed songs in the line above the list. The others are only "not checked".
_LEFT: Final = {
    CHANGED: FILE_CHANGED,
    MEASURE_AGAIN: _AGAIN,
    "unsupported_format": OTHER_KIND,
    "read_failed": UNREADABLE,
    "tag_read_failed": UNREADABLE,
    "decode_failed": UNREADABLE,
}
_PLACE_SECONDS: Final = 15
_TAG_NAMES: Final[Mapping[MeasuredTag, Any]] = {
    "bpm": labels.AUDIO_TEMPO_BPM,
    "initial_key": labels.AUDIO_TEMPO_INITIAL,
}
# Why a song has no suggestion.
_REASONS: Final = {
    CHANGED: labels.TOOL_MEASURE_FILE_CHANGED,
    MEASURE_AGAIN: labels.TOOL_TEMPO_AGAIN,
    _UNDONE: labels.TOOL_TEMPO_UNDONE,
    "unavailable": labels.AUDIO_TEMPO_UNAVAILABLE,
    "unsupported_format": labels.AUDIO_TEMPO_UNSUPPORTED,
    "read_failed": labels.AUDIO_TEMPO_UNREADABLE,
    "tag_read_failed": labels.AUDIO_TEMPO_UNREADABLE,
    "decode_failed": SOUND_UNKNOWN,
}
# What the service says of one song, in words that the language of the window can replace.
NOTICES: Final = {
    message.text: message
    for message in (
        labels.TOOL_TEMPO_OTHER_TAGS,
        labels.TOOL_TEMPO_OTHER_FILE,
        labels.AUDIO_TEMPO_WRITER,
    )
}


def _said(text: str) -> str:
    message = NOTICES.get(text)
    return message() if message else audio_problem(text)


class _Readings:
    """The readings of one measurement, kept while the page lists them. Only the thread that
    reads the list uses it."""

    def __init__(self, sessions: SessionFactory, run_id: str) -> None:
        self.run_id = run_id
        self.review = TempoKeyReview(sessions, run_id)
        self._sorted: dict[TempoKeyChoice, TempoKeySorted] = {}
        self._stamp = 0

    def sorted(self, choice: TempoKeyChoice, stamp: int) -> TempoKeySorted:
        """``stamp`` changes when files were written or restored."""

        if stamp != self._stamp:
            self._stamp = stamp
            self._sorted.clear()
        if (found := self._sorted.get(choice)) is None:
            found = self._sorted[choice] = self.review.sort(choice)
        return found


class TempoKeyWorkbench(FillsPage):
    """Tools > Audio files > BPM and key."""

    key = "tempo_key"
    measure_operation = "library.tempo_key.batch.measure"
    write_operation = "library.tempo_key.batch.execute"
    fill_kind = FillKind(
        "library.tempo_key.batch.writes",
        "library.tempo_key.batch.undo",
        labels.TOOL_TEMPO_UNDO_TITLE,
    )
    measure_action = "measure tempo and key"
    write_action = "write tempo and key tags"
    undo_action = "undo the tempo and key tags"
    page_rows = 1_000
    reason_words: Mapping[str, Message] = {
        **FillsPage.reason_words,
        _AGAIN: labels.TOOL_TEMPO_LEFT_AGAIN,
        _BLANK: labels.TOOL_TEMPO_LEFT_BLANK,
    }

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        parent: QWidget | None = None,
    ) -> None:
        self._readings: _Readings | None = None
        # What this page wrote, and what it restored (path: the reading).
        self._written: dict[str, TempoKeyReading] = {}
        self._restored: dict[str, TempoKeyReading] = {}
        self._reached: MeasureReached | None = None
        self._stamp = 0
        # Ticked songs that this Apply leaves for the next one (the first 50 go alone).
        self._waiting = 0
        self._protected: frozenset[MeasuredTag] = frozenset()
        super().__init__(
            service_factory,
            title=labels.AUDIO_TEMPO_TITLE(),
            help_topic="audio-integrity",
            description=labels.TOOL_TEMPO_DESCRIPTION(),
            confirm=confirm,
            session_factory=session_factory,
            parent=parent,
        )

    # The settings -----------------------------------------------------------------------------

    def build_settings(self, column: QVBoxLayout) -> None:
        column.addWidget(setting_name(labels.TOOL_TEMPO_TAGS()))
        self.tag_boxes: dict[MeasuredTag, QCheckBox] = {}
        for tag in MEASURED_TAGS:
            box = QCheckBox(_TAG_NAMES[tag]())
            box.setObjectName(f"tempoTag_{tag}")
            box.setChecked(True)
            box.toggled.connect(self._tags_chosen)
            self.tag_boxes[tag] = box
            column.addWidget(box)

        column.addWidget(setting_name(labels.TOOL_TEMPO_EXISTING()))
        self.keep_button = QRadioButton(labels.TOOL_TEMPO_KEEP())
        self.keep_button.setObjectName("tempoKeep")
        self.keep_button.setChecked(True)
        self.replace_button = QRadioButton(labels.TOOL_TEMPO_REPLACE())
        self.replace_button.setObjectName("tempoReplace")
        self.replace_button.setToolTip(labels.TOOL_TEMPO_REPLACE_TIP())
        group = QButtonGroup(self)
        for button in (self.keep_button, self.replace_button):
            group.addButton(button)
            column.addWidget(button)
        self.replace_button.toggled.connect(lambda _on: self.readings_changed())

        vote = QLabel(labels.TOOL_TEMPO_VOTE())
        vote.setObjectName("toolPageNote")
        vote.setWordWrap(True)
        column.addWidget(vote)
        self.addon_button = QPushButton(labels.AUDIO_TEMPO_ADDONS())
        self.addon_button.setObjectName("tempoAddons")
        self.addon_button.setProperty("actionIcon", "none")
        self.addon_button.clicked.connect(self.addons_requested)
        column.addWidget(self.addon_button)

    def show_settings(self, settings: UserSettings) -> None:
        saved = {"bpm": settings.field_policy_bpm, "initial_key": settings.field_policy_initial_key}
        self._protected = frozenset(tag for tag in MEASURED_TAGS if saved[tag] in PROTECTED)
        blockers = [
            QSignalBlocker(part)
            for part in (*self.tag_boxes.values(), self.keep_button, self.replace_button)
        ]
        for tag, box in self.tag_boxes.items():
            box.setChecked(tag not in self._protected)
        # Settings may treat the two tags differently. The page then starts with the choice that
        # changes less.
        open_tags = [saved[tag] for tag in MEASURED_TAGS if tag not in self._protected]
        replaces = bool(open_tags) and all(policy == "propose" for policy in open_tags)
        (self.replace_button if replaces else self.keep_button).setChecked(True)
        blockers.clear()
        self.pilot_box.setChecked(settings.tools_write_pilot_first)
        self._follow_tags()

    def _tags_chosen(self, _on: bool) -> None:
        self._follow_tags()
        self.readings_changed()

    def _follow_tags(self) -> None:
        """One tag stays chosen, and a tag that Settings protects can't be."""

        chosen = [tag for tag, box in self.tag_boxes.items() if box.isChecked()]
        for tag, box in self.tag_boxes.items():
            protected, last = tag in self._protected, chosen == [tag]
            box.setEnabled(not protected and not last)
            box.setToolTip(
                labels.TOOL_TEMPO_PROTECTED()
                if protected
                else labels.TOOL_TEMPO_LAST_TAG()
                if last
                else ""
            )

    @property
    def _choice(self) -> TempoKeyChoice:
        # With both tags protected nothing is suggested, whatever is chosen here.
        tags = tuple(tag for tag, box in self.tag_boxes.items() if box.isChecked())
        return TempoKeyChoice(
            tags=tags or MEASURED_TAGS,
            existing="replace" if self.replace_button.isChecked() else "keep",
        )

    def view_options(self) -> Document:
        return self._choice.model_dump(mode="json")

    def view_facts(self) -> Sequence[str]:
        tags = self._choice.tags
        return (
            self._title if len(tags) == len(MEASURED_TAGS) else _TAG_NAMES[tags[0]](),
            labels.TOOL_TEMPO_FACT_REPLACE()
            if self.replace_button.isChecked()
            else labels.TOOL_TEMPO_FACT_KEEP(),
        )

    def missing_addon(self) -> str:
        return "" if addon_available("audio-analysis") else labels.AUDIO_TEMPO_ADDON_NEEDED()

    def update_view(self, _stage: Stage, *, settings: bool) -> None:
        self.addon_button.setVisible(settings and bool(self.missing_addon()))

    # Counting and reading ---------------------------------------------------------------------

    def count(self, service: ToolService, request: Document) -> MeasureCount:
        found = service.invoke("library.tempo_key.batch.plan", request)
        tracks = int(found["potential_count"])
        return MeasureCount(
            tracks,
            labels.TOOL_MEASURE_COUNT(tracks=tracks, n=int(found["total"])),
            note=_last_reading(found.get("current_measurement") or {}),
            problem=(
                labels.TOOL_TEMPO_BOTH_PROTECTED()
                if len(self._protected) == len(MEASURED_TAGS)
                else ""
            ),
            away=int(found["out_of_reach_count"]),
            gone=int(found["gone_count"]),
        )

    def readings_outdated(self) -> None:
        self._stamp += 1

    def read_rows(
        self, service: ToolService, run_id: str, options: Document, group: str, offset: int
    ) -> MeasureRows:
        run, written, restored, stamp = self.run, self._written, self._restored, self._stamp
        kept = self._readings
        if kept is None or kept.run_id != run_id:
            kept = self._readings = _Readings(service.session_factory, run_id)
        choice = TempoKeyChoice.model_validate(options)
        if run.get("status") != "completed":
            wanted = min(self.page_rows, max(0, LIVE_ROWS - offset))
            live = kept.review.live(choice, offset=offset, limit=wanted) if wanted else ()
            done = int((run.get("progress") or {}).get("done") or 0)
            return MeasureRows([_row(reading, group, choice) for reading in live], done, extra=True)
        # The files that this page wrote or restored are no longer the measured ones.
        own = {reading.place for reading in (*written.values(), *restored.values())}
        found = kept.sorted(choice, stamp)
        places: dict[str, Sequence[int]] = {
            name: [place for place in places if place not in own] if own else places
            for name, places in found.places.items()
        }
        counts = {name: len(listed) for name, listed in places.items()}
        reached = _how_far(run, counts, found, len(own))
        counts[_WRITTEN], counts[_UNDONE] = len(written), len(restored)
        end = offset + self.page_rows
        if group == _WRITTEN:
            rows = [_written_row(reading) for reading in list(written.values())[offset:end]]
        elif group == _UNDONE:
            back = sorted(restored.values(), key=lambda reading: reading.place)
            rows = [_restored_row(reading) for reading in back[offset:end]]
        else:
            readings = kept.review.rows(choice, places[group][offset:end])
            rows = [_row(reading, group, choice) for reading in readings]
        return MeasureRows(rows, counts[group], counts, extra=reached)

    def how_far(self) -> MeasureReached:
        return self._reached if self._reached and self.has_readings else super().how_far()

    def show_extra(self, extra: Any) -> None:
        self._reached = extra if isinstance(extra, MeasureReached) else None
        if extra is None:
            # Another measurement: nothing of this one counts any more.
            self._readings, self._written, self._restored = None, {}, {}

    # The list ---------------------------------------------------------------------------------

    def columns(self) -> Sequence[MeasureColumn]:
        return (
            MeasureColumn("track", labels.AUDIO_LEVEL_TRACK(), 260),
            MeasureColumn("bpm", labels.AUDIO_TEMPO_BPM(), 110),
            MeasureColumn("key", labels.TOOL_TEMPO_KEY(), 110),
            MeasureColumn("agree", labels.TOOL_TEMPO_AGREE(), 180, reason=True),
        )

    def chips(self) -> Sequence[CountChip]:
        return (
            CountChip(_SUGGESTED, labels.TOOL_TEMPO_SUGGESTED(), labels.TOOL_TEMPO_SUGGESTED_TIP()),
            CountChip(_TAGGED, labels.TOOL_TEMPO_TAGGED(), labels.TOOL_TEMPO_TAGGED_TIP()),
            CountChip(_BLANK, labels.TOOL_TEMPO_BLANK(), labels.TOOL_TEMPO_BLANK_TIP()),
            CountChip(_FAILED, labels.TOOL_TEMPO_FAILED(), labels.TOOL_TEMPO_FAILED_TIP()),
            CountChip(_WRITTEN, labels.TOOL_TEMPO_WRITTEN(), labels.TOOL_TEMPO_WRITTEN_TIP()),
            CountChip(_UNDONE, labels.TOOL_TEMPO_RESTORED(), labels.TOOL_TEMPO_RESTORED_TIP()),
        )

    def proposal(self, row: MeasureRow) -> object:
        # A tick for the key of a song never agrees to another tempo as well.
        return dict(row.data.proposed)

    def why(self, row: MeasureRow) -> Why:
        reading: TempoKeyReading = row.data
        name = PureWindowsPath(reading.path).name
        if row.group in {_FAILED, _UNDONE}:
            return Why(name, reading.path, text=_reason(reading))
        changes = tuple(
            (_TAG_NAMES[tag](), Change(_tag(reading, tag), str(reading.proposed[tag])))
            for tag in MEASURED_TAGS
            if tag in reading.proposed
        )
        facts = [
            (labels.AUDIO_TEMPO_BPM(), _fact(_tempo(reading.bpm), reading, "bpm")),
            (
                labels.TOOL_TEMPO_KEY(),
                SOUND_SHORT()
                if reading.too_short
                else _fact(_key_words(reading), reading, "initial_key"),
            ),
        ]
        if earlier := _earlier(reading.earlier_bpm, reading.earlier_key):
            facts.append((labels.TOOL_TEMPO_EARLIER(), earlier))
        notes = [_said(reading.note)]
        if row.group == _WRITTEN:
            here = row.key in self.changes
            notes = [labels.AUDIO_LEVEL_UNDO_HELP() if here else labels.TOOL_MEASURE_UNDO_THERE()]
        elif "bpm" in reading.proposed and reading.bpm_agreements == 1:
            notes.append(labels.TOOL_TEMPO_ONE_PLACE())
        return Why(
            name,
            reading.path,
            changes=changes,
            facts=tuple(facts),
            note=" ".join(note for note in notes if note),
        )

    def row_actions(self, row: MeasureRow) -> Sequence[InspectorAction]:
        reading: TempoKeyReading = row.data
        return (
            self.play_action(row.key),
            *(
                self.play_action(
                    row.key,
                    start,
                    _PLACE_SECONDS,
                    text=labels.TOOL_TEMPO_PLAY_AT(time=_clock(start)),
                )
                for start in reading.places
                if start > 0
            ),
        )

    # Writing ----------------------------------------------------------------------------------

    def apply(self) -> None:
        chosen = self.chosen
        self._waiting = len(chosen) - len(self._now(chosen))
        super().apply()

    def plan(
        self,
        service: ToolService,
        run_id: str,
        options: Document,
        rows: Sequence[MeasureRow],
        steps: MeasureSteps,
    ) -> MeasurePlan:
        listed = {row.key: row.data for row in rows}
        left_out: dict[str, str] = {}
        ready: dict[str, TempoKeyReading] = {}
        found: Document = {}
        # One plan is one confirmation. When it holds a change that was not listed (the rules in
        # Settings changed meanwhile), it is made again without that song.
        for _attempt in range(3):
            paths = [path for path in listed if path not in left_out]
            if not paths:
                break
            found = steps.follow_run(
                service,
                "library.tempo_key.batch.preview",
                {"run_id": run_id, "paths": paths, **options},
            )
            steps.check()
            ready, other = {}, False
            for item in found.get("items") or ():
                path = str(item["path"])
                reading = listed.get(path)
                if item.get("status") != "ready":
                    left_out[path] = _said(str(item.get("message") or ""))
                elif reading is None or not _same(item, reading):
                    left_out[path], other = labels.TOOL_TEMPO_NOT_LISTED(), True
                else:
                    ready[path] = reading
            if not other:
                break
            ready = {}
        if not ready or not run_capacity.token(found):
            return MeasurePlan(left_out=left_out, nothing=labels.TOOL_TEMPO_NOTHING())
        return MeasurePlan(
            {"confirmation_id": run_capacity.token(found)},
            run_capacity.recovery_question(
                _question(tuple(ready.values()), left_out, self._waiting), found
            ),
            left_out,
        )

    def written(self, run: Document) -> MeasureWritten:
        planned = {row.key: row.data for row in self._planned}
        changes: dict[str, str] = {}
        left_out: dict[str, str] = {}
        for item in run_items(run):
            path = str(item["path"])
            if item.get("status") == "written" and item.get("operation_id"):
                changes[path] = str(item["operation_id"])
            else:
                left_out[path] = _said(str(item.get("message") or ""))
        self._written = {
            **self._written,
            **{path: planned[path] for path in changes if path in planned},
        }
        missed = {**self.model.left_out, **left_out}
        words = [labels.TOOL_TEMPO_DONE(n=len(changes))] if changes or left_out else []
        if missed:
            words.append(
                labels.TOOL_MEASURE_LEFT(n=len(missed), detail=next(iter(missed.values())))
            )
        told = {*changes, *missed, *(item["path"] for item in run_items(run, in_doubt=True))}
        waiting = sum(row.key not in told for row in self.chosen)
        if changes and waiting:
            words.append(labels.TOOL_TEMPO_REST(n=waiting))
        if changes:
            words.append(labels.TOOL_MEASURE_BACKUPS())
        return MeasureWritten(
            " ".join(words), changes, left_out, "danger" if left_out and not changes else "ok"
        )

    def undone(self, restored: Sequence[str]) -> None:
        gone = {path: self._written[path] for path in restored if path in self._written}
        self._written = {path: kept for path, kept in self._written.items() if path not in gone}
        self._restored = {**self._restored, **gone}

    # The words --------------------------------------------------------------------------------

    def idle_text(self) -> str:
        return labels.TOOL_TEMPO_EMPTY()

    def apply_text(self, tracks: int) -> str:
        return labels.TOOL_TEMPO_APPLY(n=tracks)

    def apply_note(self) -> str:
        return labels.TOOL_TEMPO_APPLY_NOTE()


def _how_far(
    run: Document, counts: Mapping[str, int], found: TempoKeySorted, own: int
) -> MeasureReached:
    """How much of the chosen songs was measured. ``counts`` leaves out the ``own`` songs that
    this page wrote or restored: they had their answer, although their file is another one now."""

    failed = found.failed - Counter({CHANGED: len(found.places[_FAILED]) - counts[_FAILED]})
    listed = sum(counts.values()) + own
    result = run.get("result") or {}
    total = max(listed, int(result.get("total") or 0))
    # A nightly run ends while the folder of some songs is away.
    away = min(total - listed, int(result.get("waiting_count") or 0))
    reasons = Counter({OTHER_KIND: total - listed - away, UNREACHABLE: away})
    for why, songs in failed.items():
        reasons[_LEFT.get(why, "")] += songs
    unread = reasons.total()
    return MeasureReached(
        total - unread,
        LeftOpen(
            unread,
            counts[_BLANK],
            {why: songs for why, songs in reasons.items() if why},
            {_BLANK: counts[_BLANK]},
        ),
        total,
    )


def _same(item: Mapping[str, Any], reading: TempoKeyReading) -> bool:
    shown = reading.change_key
    return item.get("current") == shown["current"] and item.get("proposed") == shown["proposed"]


def _clock(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}:{rest:02d}"


def _tempo(value: float | None) -> str:
    if value is None:
        return ""
    whole = float(value).is_integer()
    return display_number(value, decimals=0 if whole else 1)


def _tag(reading: TempoKeyReading, tag: MeasuredTag) -> str:
    """The value of the tag in the file, as it was measured."""

    return ", ".join(value for value in reading.current.get(tag, ()) if value.strip())


def _key_words(reading: TempoKeyReading) -> str:
    """The measured key in words and as the tag writes it."""

    tag, (note, _, mode) = reading.key_tag, (reading.key or "").partition(" ")
    if tag is None:
        return SOUND_SHORT() if reading.too_short else ""
    words = labels.GMOOD_MINOR if mode == "minor" else labels.GMOOD_MAJOR
    return labels.TOOL_TEMPO_KEY_VALUE(key=words(pitch=note), tag=tag)


def _agreements(reading: TempoKeyReading, tag: MeasuredTag) -> int:
    return (reading.bpm_agreements if tag == "bpm" else reading.key_agreements) or 0


def _fact(value: str, reading: TempoKeyReading, tag: MeasuredTag) -> str:
    if not value:
        return labels.TOOL_TEMPO_FACT_NONE()
    if not reading.windows:
        return value
    return labels.TOOL_TEMPO_FACT(
        value=value, agreeing=_agreements(reading, tag), n=reading.windows
    )


def _earlier(bpm: float | None, key: str | None) -> str:
    values = []
    if bpm is not None:
        values.append(labels.AUDIO_TEMPO_OLD_BPM(bpm=_tempo(bpm)))
    if key:
        values.append(labels.AUDIO_TEMPO_RETAINED(value=key))
    return labels.AUDIO_TEMPO_AND().join(values)


def _last_reading(found: Mapping[str, Any]) -> str:
    """What the last measurement of the one selected song found."""

    if not found:
        return ""
    windows = found.get("windows_read")
    values = []
    for value, agreeing in (
        (
            labels.TOOL_TEMPO_BPM_VALUE(number=_tempo(found["bpm"])) if found.get("bpm") else "",
            found.get("bpm_agreements"),
        ),
        (str(found.get("initial_key") or ""), found.get("key_agreements")),
    ):
        if value and agreeing and windows:
            value = labels.AUDIO_TEMPO_AGREEMENT(value=value, agreeing=agreeing, measured=windows)
        values.append(value)
    values.append(_earlier(found.get("retained_bpm"), found.get("retained_initial_key")))
    if details := labels.AUDIO_TEMPO_AND().join(value for value in values if value):
        return labels.AUDIO_TEMPO_LAST(details=details)
    return labels.AUDIO_TEMPO_NOT_FOUND()


def _reason(reading: TempoKeyReading) -> str:
    """Why the song has no suggestion. The service's own details say more than the group does."""

    message = _REASONS.get(reading.reason)
    return audio_problem(reading.detail) or (
        message() if message else labels.AUDIO_TEMPO_NO_ESTIMATE()
    )


def _agree_words(reading: TempoKeyReading, choice_tags: Sequence[MeasuredTag]) -> str:
    """How many places agree, for the tags that the row is about."""

    if not reading.windows:
        return ""
    tags = [tag for tag in MEASURED_TAGS if tag in (reading.proposed or choice_tags)]
    votes = {tag: _agreements(reading, tag) for tag in tags if _agreements(reading, tag)}
    if len(set(votes.values())) == 2:
        return labels.TOOL_TEMPO_AGREE_EACH(
            bpm=votes["bpm"], key=votes["initial_key"], n=reading.windows
        )
    if not votes:
        return ""
    return labels.TOOL_TEMPO_AGREE_SAME(agreeing=next(iter(votes.values())), n=reading.windows)


def _row(reading: TempoKeyReading, group: str, choice: TempoKeyChoice) -> MeasureRow:
    name = PureWindowsPath(reading.path).name
    if reading.group == _FAILED:
        return MeasureRow(
            reading.path,
            _FAILED,
            (name, "", "", CellNote("left_out", _reason(reading))),
            data=reading,
        )
    cells: list[Cell] = []
    values: list[Any] = [None]
    for tag in MEASURED_TAGS:
        now, after = _tag(reading, tag), reading.proposed.get(tag)
        if tag == "initial_key" and reading.too_short and not now and after is None:
            cells.append(SOUND_SHORT())
        else:
            cells.append(now if after is None else Change(now, str(after)))
        shown = now if after is None else str(after)
        values.append(int(shown) if tag == "bpm" and shown.isdecimal() else shown or None)
    agree: Cell = _agree_words(reading, choice.tags)
    if reading.group == _BLANK:
        agree = CellNote("left_out", _blank_words(reading, choice))
    listed = [tag for tag in MEASURED_TAGS if tag in (reading.proposed or choice.tags)]
    agreements = [_agreements(reading, tag) for tag in listed]
    return MeasureRow(
        reading.path,
        group,
        (name, *cells, agree),
        writes=reading.group == _SUGGESTED,
        sort=(*values, min(agreements) if reading.group != _BLANK and reading.windows else None),
        data=reading,
    )


def _blank_words(reading: TempoKeyReading, choice: TempoKeyChoice) -> str:
    heard = {"bpm": reading.bpm is not None, "initial_key": reading.key_tag is not None}
    empty = [tag for tag in choice.tags if not heard[tag] and not _tag(reading, tag)]
    if "initial_key" in empty and reading.too_short:
        return SOUND_SHORT()
    if empty == ["bpm"]:
        return labels.TOOL_TEMPO_NO_BPM()
    return labels.TOOL_TEMPO_NO_KEY() if empty == ["initial_key"] else labels.TOOL_TEMPO_NO_BOTH()


def _written_row(reading: TempoKeyReading) -> MeasureRow:
    return MeasureRow(
        reading.path,
        _WRITTEN,
        (
            PureWindowsPath(reading.path).name,
            *(str(reading.proposed.get(tag) or _tag(reading, tag)) for tag in MEASURED_TAGS),
            _agree_words(reading, MEASURED_TAGS),
        ),
        data=reading,
    )


def _restored_row(reading: TempoKeyReading) -> MeasureRow:
    why = CellNote("left_out", labels.TOOL_TEMPO_UNDONE())
    return MeasureRow(
        reading.path,
        _UNDONE,
        (
            PureWindowsPath(reading.path).name,
            *(_tag(reading, tag) for tag in MEASURED_TAGS),
            why,
        ),
        data=TempoKeyReading(reading.place, reading.path, "failed", reading.status, reason=_UNDONE),
    )


def _question(
    ready: Sequence[TempoKeyReading], left_out: Mapping[str, str], waiting: int
) -> WriteConfirmationSpec:
    """Every tag with its old and new value. Songs that are left out, values that are replaced
    and ticked songs that wait stand first."""

    rows = tuple(
        ChangeRow(
            PureWindowsPath(reading.path).name,
            _TAG_NAMES[tag](),
            _tag(reading, tag) or None,
            str(reading.proposed[tag]),
            tooltip=reading.path,
        )
        for reading in ready
        for tag in MEASURED_TAGS
        if tag in reading.proposed
    )
    problems = [
        SOUND_RENAME_LEFT(file=PureWindowsPath(path).name, reason=why)
        for path, why in left_out.items()
    ]
    if replaced := sum(row.before is not None for row in rows):
        problems.append(labels.TOOL_TEMPO_REPLACED(n=replaced))
    if waiting > 0:
        problems.append(labels.TOOL_TEMPO_REST(n=waiting))
    return WriteConfirmationSpec(
        labels.AUDIO_TEMPO_CONFIRM_TEMPO(),
        labels.TOOL_TEMPO_QUESTION(n=len(ready)),
        rows,
        (labels.AUDIO_TEMPO_BACKUP_ALL(), labels.AUDIO_TEMPO_VERIFY_ALL()),
        confirm_label=labels.AUDIO_TEMPO_WRITE(),
        problems=tuple(problems),
        unchanged=beside_the_tags(),
        reversibility=labels.AUDIO_LEVEL_UNDO_HELP(),
        can_undo=True,
    ).for_files(reading.path for reading in ready)


__all__ = ["NOTICES", "TempoKeyWorkbench"]
