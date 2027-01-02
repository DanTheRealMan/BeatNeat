"""The songs of the Sound workshop (0.9.11): what the steps do to each one, and the new files.

A chain of steps is checked first: that reads the songs, keeps a plan for each and writes nothing.
The list then says for every song what happens to it, what is left out and why. Apply sends the
ticked songs with exactly the plan that was listed for them.

The page is a :class:`~beatneat.ui.measuring_page.MeasuringPage`: counting, Pause and Continue,
the ticks, the question and Undo are its own. ``ui/sound_head.py`` holds the steps above it, and
``ui/sound_workshop.py`` joins the two.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, cast

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QFrame, QLabel, QVBoxLayout, QWidget

from beatneat.application.format_conversion_transactions import INTERRUPTED
from beatneat.db.engine import SessionFactory
from beatneat.domain.sound_chain import (
    NO_RECOVERY,
    LoudnessStep,
    SoundChain,
    SoundChainError,
    SoundMark,
    SoundStep,
    StepKind,
    from_document,
)
from beatneat.messages import Message
from beatneat.ui import review_messages as labels
from beatneat.ui import sound_calls as calls
from beatneat.ui.charts import format_bytes
from beatneat.ui.loudness_spread import LoudnessSpread, loudness_bands
from beatneat.ui.measuring_page import (
    LIVE_ROWS,
    Document,
    MeasureCount,
    MeasurePlan,
    MeasureReached,
    MeasureRows,
    MeasureSteps,
    MeasureUndone,
    MeasureWords,
    MeasureWritten,
    MeasuringPage,
    Stage,
    run_items,
)
from beatneat.ui.measuring_parts import Cell, MeasureColumn, MeasureRow
from beatneat.ui.page_parts import show_with_page
from beatneat.ui.path_words import path_end
from beatneat.ui.playlist_file_confirmation import (
    playlist_exception_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.sound_calls import SoundEstimate, SoundFacts, SoundReview, SoundRow
from beatneat.ui.sound_editors import PlaceSettings, StepSettings, whole_path
from beatneat.ui.sound_kinds import KindChips, kind_of, kinds_in, suffixes_of
from beatneat.ui.sound_picture import SongPicture
from beatneat.ui.sound_samples_panel import SoundSamplesPanel
from beatneat.ui.sound_words import (
    MARK_WORDS,
    NEEDS_FOLDER,
    STEP_WORDS,
    number,
    said_by_service,
    sentence,
    step_detail,
)
from beatneat.ui.tool_changes import CellNote
from beatneat.ui.tool_chips import CountChip
from beatneat.ui.tool_header import Touch
from beatneat.ui.tool_inspector import InspectorAction
from beatneat.ui.tool_left_open import CHANGED, UNREADABLE, LeftOpen
from beatneat.ui.tool_model import Why
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

# The chips. The first one lists what Apply can write: new files, and copies as they are.
_WRITE, _WRITTEN = "write", "written"
# What a check waits for, and the setting that says it.
_SETTING_OF: Final[Mapping[str, str]] = {NO_RECOVERY: "backup_directory"}
_LISTED: Final[Mapping[str, tuple[str, ...]]] = {
    _WRITE: (calls.READY, calls.COPY),
    calls.COPY: (calls.COPY,),
    calls.HELD: (calls.HELD,),
    calls.REFUSED: (calls.REFUSED,),
    calls.UNNEEDED: (calls.UNNEEDED,),
}
# So many files are undone in one request. Between two of them the page hears Cancel.
_UNDO_PART: Final = 25
# The question names so many different notes of the songs, the most usual ones first.
_NOTES: Final = 4
_UNDO_TOUCH: Final[Mapping[str, Touch]] = {"all": "undo", "some": "some_undo", "none": "no_undo"}


@dataclass(frozen=True, slots=True)
class SoundCount(MeasureCount):
    """The chosen songs, the steps that this computer can't do, and how many songs of each kind of
    files there are."""

    missing: frozenset[StepKind] = frozenset()
    kinds: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Shown:
    """What comes with a page of songs: the counts of every state, and how loud the songs are.
    ``bands`` is empty until every song that is saved was read: a part would mislead."""

    counts: Mapping[str, int] = field(default_factory=dict)
    bands: tuple[int, ...] = ()


class _Songs:
    """The planned songs of one check, kept while the page lists them. Only the thread that reads
    the list uses it."""

    def __init__(self, run_id: str, stamp: int) -> None:
        self.made_for = (run_id, stamp)
        self.counts: Mapping[str, int] = {}
        self._rows: dict[str, list[SoundRow]] = {}
        self._ended: set[str] = set()
        self._after: dict[str, int] = {}
        # How many songs of a state are listed: of a very large check, those that have the format
        # already are only counted.
        self._listed: dict[str, int] = {}

    def first(
        self, service: ToolService, states: Sequence[str], wanted: int, without: Mapping[str, Any]
    ) -> list[SoundRow]:
        """At least ``wanted`` songs in these states, or all there are, but ``without`` those
        that this page wrote."""

        found: list[SoundRow] = []
        for state in states:
            rows = self._rows.setdefault(state, [])
            while True:
                kept = [row for row in rows if row.path not in without]
                if state in self._ended or len(found) + len(kept) >= wanted:
                    break
                page = calls.read_page(
                    service, self.made_for[0], status=state, after=self._after.get(state, 0)
                )
                self.counts, self._listed[state] = page.counts, page.total
                self._after[state] = page.next_after
                rows.extend(page.items)
                if len(page.items) < calls.PAGE:
                    self._ended.add(state)
            found.extend(kept)
        return found

    def listed(self, states: Sequence[str]) -> int:
        return sum(self._listed.get(state, 0) for state in states)

    def read(self, service: ToolService) -> None:
        """The counts, when nothing was read yet."""

        if not self.counts:
            self.counts = calls.read_page(service, self.made_for[0], limit=1).counts

    def all_of(self, states: Sequence[str]) -> list[SoundRow] | None:
        """Every song in these states; None while some are not read."""

        if not self._ended.issuperset(states):
            return None
        return [row for state in states for row in self._rows[state]]


SOUND_WORDS: Final = MeasureWords(
    start=labels.SOUND_CHECK,
    again=labels.SOUND_CHECK_AGAIN,
    tip=labels.SOUND_CHECK_TIP,
    not_yet=labels.SOUND_NOT_CHECKED,
    note=labels.SOUND_NOTE,
    first=labels.SOUND_FIRST,
    latest=labels.SOUND_LATEST,
    latest_tip=labels.SOUND_LATEST_TIP,
    no_latest=labels.SOUND_NO_LATEST,
    listing=labels.SOUND_LISTING,
    waiting=labels.SOUND_WAITING,
    paused=labels.SOUND_PAUSED,
    cancelled=labels.SOUND_CANCELLED,
    when=labels.SOUND_CHECKED_WHEN,
    other_tracks=labels.SOUND_OTHER_SONGS,
    nothing_read=labels.SOUND_NOTHING_READ,
    nothing_there=labels.SOUND_NOTHING_THERE,
    newer=labels.SOUND_NEWER,
    not_listed=labels.SOUND_NOT_LISTED,
    which=labels.SOUND_WHICH,
    undoing=labels.SOUND_UNDOING,
)


class SoundSteps(MeasuringPage):
    """What a chain of steps does to the chosen songs."""

    key = "sound_workshop"
    pilot_default = False
    measure_operation = calls.CHECK
    write_operation = calls.EXECUTE
    undo_operation = calls.UNDO
    measure_action = "check the songs"
    write_action = "save the new files"
    undo_action = "undo the new files"
    # The review shows every change, and each that can be undone. The others wait for a tick.
    starts_ticked = True
    page_rows = calls.PAGE
    words = SOUND_WORDS
    reason_words: Mapping[str, Message] = {
        calls.HELD: labels.SOUND_LEFT_HELD,
        calls.REFUSED: labels.SOUND_LEFT_REFUSED,
    }

    # A person changed a setting of a step, or chose another place.
    step_changed = Signal(object)
    place_changed = Signal(object, object, bool)
    # An earlier check was opened: its chain. Then the steps that this computer can't do.
    chain_opened = Signal(object)
    missing_found = Signal(object)

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        parent: QWidget | None = None,
    ) -> None:
        self.chain = SoundChain()
        self.recipe_id = ""
        self._songs: _Songs | None = None
        # The songs that this page wrote since this check (path: its plan).
        self._written: dict[str, SoundRow] = {}
        # Whether each file that this page wrote took the place of its original. It outlives the
        # check, as the Undo does.
        self._replaced: dict[str, bool] = {}
        self._undo_paths: tuple[str, ...] = ()
        self._shown = _Shown()
        self._stamp = 0
        self.listening: SoundSamplesPanel | None = None
        # Calls ``set_listening``. The window gives this, and the first goal or step asks for it.
        self.bring_listening: Callable[[], None] | None = None
        # The readings of the last whole check: the next one need not read the same songs again.
        self._readings_from = ""
        self._made: tuple[object, SoundChain] = (None, SoundChain())
        self._told_missing: frozenset[StepKind] = frozenset()
        super().__init__(
            service_factory,
            title=labels.SOUND_TITLE(),
            help_topic="audio-integrity",
            description=labels.SOUND_DESCRIPTION(),
            confirm=confirm,
            session_factory=session_factory,
            parent=parent,
        )
        self.add_above_readings(self.spread)
        page = cast("QWidget", self.page_scroll.widget())
        cast("QVBoxLayout", page.layout()).addWidget(self._room, 1)

    def build_pane(self) -> QWidget:
        """Why, the picture of the song, and below them the room for listening."""

        pane = QWidget()
        pane.setObjectName("soundPane")
        self.pane_column = QVBoxLayout(pane)
        self.pane_column.setContentsMargins(0, 0, 0, 0)
        self.pane_column.setSpacing(8)
        self.picture_card = QFrame()
        self.picture_card.setObjectName("soundPictureCard")
        card = QVBoxLayout(self.picture_card)
        card.setContentsMargins(14, 10, 14, 8)
        self.picture = SongPicture()
        card.addWidget(self.picture)
        self.pane_column.addWidget(self.picture_card)
        self.pane_column.addWidget(self.why_pane, 1)
        return pane

    def set_listening(self, panel: SoundSamplesPanel) -> None:
        """Put the part that plays before and after below the picture. It follows the selected
        song, and closes with the page."""

        self.listening = panel
        self.pane_column.insertWidget(1, panel)
        self._reorder.start()

    def _player(self) -> SoundSamplesPanel | None:
        """That part. The page opens without it while the person still chooses a goal."""

        wanted = bool(self.chain.steps) or self.has_readings
        if self.listening is None and wanted and self.bring_listening is not None:
            self.bring_listening()
        return self.listening

    def shutdown(self) -> None:
        super().shutdown()
        if self.listening is not None:
            self.listening.shutdown()

    # The settings -------------------------------------------------------------------------------

    def build_settings(self, column: QVBoxLayout) -> None:
        self.kinds = KindChips()
        self.kinds.changed.connect(self._kinds_chosen)
        self.kinds.hide()
        column.addWidget(self.kinds)
        # The kinds of files that a person wants; None: every kind.
        self._wanted_kinds: frozenset[str] | None = None
        self._kinds_told: Mapping[str, int] = {}
        self.step_settings = StepSettings()
        self.step_settings.changed.connect(self.step_changed)
        column.addWidget(self.step_settings)
        self.place_settings = PlaceSettings()
        self.place_settings.changed.connect(self.place_changed)
        column.addWidget(self.place_settings)
        self._at_goals = False
        # While the goals stand alone, the free room is below them. Like the spread, which stands
        # above the list, it gets its place in ``__init__``.
        self._room = QWidget(self)
        self.spread = LoudnessSpread()
        self.spread.hide()

    def show_chain(self, chain: SoundChain, open_step: StepKind | None, recipe_id: str) -> None:
        """Show the settings of the open step and the place. Another chain is another check: what
        is listed stays, but nothing of it can be written any more."""

        changed = chain != self.chain
        self.chain, self.recipe_id, self._at_goals = chain, recipe_id, False
        self._player()
        self._show_step(open_step)
        self.place_settings.show_place(chain)
        if changed:
            self.settings_changed()
        else:
            self._update()

    def show_goals(self) -> None:
        """The person chooses a goal above: nothing else is on the page meanwhile."""

        self._at_goals = True
        self.outcome.show_outcome("")
        self._update()

    def show_step(self, kind: StepKind | None) -> None:
        """A person opened this step: show its settings, also beside a finished check."""

        self._show_step(kind)
        if self.has_readings:
            self.change_button.setChecked(True)

    def _show_step(self, kind: StepKind | None) -> None:
        step: SoundStep | None = next(
            (step for step in self.chain.steps if step.step == kind), None
        )
        self.step_settings.show_step(step)
        if isinstance(step, LoudnessStep):
            # A combined recipe applies gain to the new audio. Tags alone use SoundLeveling.
            from beatneat.ui.messages_settings import TOOL_AUDIO_TARGET

            target = self.step_settings.findChild(QComboBox, "soundLoudnessTarget")
            if target is not None:
                target.setAccessibleName(TOOL_AUDIO_TARGET())
                for label in self.step_settings.findChildren(QLabel):
                    if label.buddy() is target:
                        label.setText(TOOL_AUDIO_TARGET())
                        break

    def request(self) -> Document:
        if not self.chain.steps:
            raise ValueError(labels.SOUND_SENTENCE_NONE())
        try:
            scope = self.tracks.scope()
        except ValueError as error:
            if self.tracks.value == "paths":
                raise
            raise ValueError(labels.SOUND_CHOOSE()) from error
        if self._wanted_kinds is not None:
            if not self._wanted_kinds:
                raise ValueError(labels.CONVERT_CHOOSE_KIND())
            scope["suffixes"] = suffixes_of(self._wanted_kinds)
        if self.chain.place in NEEDS_FOLDER and not whole_path(self.chain.folder):
            raise ValueError(labels.SOUND_FOLDER_MISSING())
        asked = calls.request(scope, self.chain, self.recipe_id)
        return asked | ({"readings_from": self._readings_from} if self._readings_from else {})

    def request_scope(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        return super().request_scope(request.get("request") or {})

    def _chosen_scope(self) -> object:
        chosen = super()._chosen_scope()
        if isinstance(chosen, dict) and self._wanted_kinds is not None:
            chosen["suffixes"] = suffixes_of(self._wanted_kinds)
        return chosen

    def choose_kinds(self, kinds: Collection[str] | None) -> None:
        """Only songs in files of these kinds; None: of every kind."""

        wanted = None if kinds is None else frozenset(kinds)
        if wanted != self._wanted_kinds:
            self._wanted_kinds = wanted
            self._show_kinds()
            self.settings_changed()

    def _kinds_chosen(self) -> None:
        chosen = self.kinds.chosen()
        self.choose_kinds(None if self.kinds.every() else chosen)

    def _show_kinds(self) -> None:
        """A chip for each kind that is there. One that was chosen stays, also without a file."""

        counts = dict(self._kinds_told)
        for kind in self._wanted_kinds or ():
            counts.setdefault(kind, 0)
        self.kinds.show_kinds(counts, self._wanted_kinds)
        self.kinds.setVisible(len(counts) > 1 or self._wanted_kinds is not None)

    def show_measured(self, run: Document) -> None:
        try:
            chain = from_document(self._request_of(run).get("chain"))
        except SoundChainError as error:
            self.outcome.show_outcome(str(error), "danger")
            return
        self.recipe_id = str(self._request_of(run).get("recipe_id") or "")
        suffixes = (self._request_of(run).get("scope") or {}).get("suffixes")
        self._wanted_kinds = frozenset(map(kind_of, suffixes)) if suffixes else None
        self._show_kinds()
        self.chain, self._at_goals = chain, False
        self.chain_opened.emit(chain)

    @staticmethod
    def _request_of(run: Mapping[str, Any]) -> Mapping[str, Any]:
        found: Mapping[str, Any] = (run.get("arguments") or {}).get("request") or {}
        return found

    def _made_with(self) -> SoundChain | None:
        """The chain of the check that is listed."""

        run_id = self.run.get("run_id")
        if self._made[0] != run_id:
            try:
                self._made = (run_id, from_document(self._request_of(self.run).get("chain")))
            except SoundChainError:
                return None
        return self._made[1]

    def needs_measuring(self) -> str:
        if not self.has_readings or self._made_with() == self.chain:
            return ""
        return labels.SOUND_OTHER_STEPS()

    def start_over(self) -> None:
        """Another goal: the old list goes. What this page wrote keeps its Undo in the bar."""

        if self.stage in {"setup", "review"}:
            self._forget()
            self.outcome.show_outcome("")
            self._update()

    # Counting and reading -------------------------------------------------------------------------

    def count(self, service: ToolService, request: Document) -> MeasureCount:
        found = calls.read_scope(service.invoke(calls.PLAN, {"request": request["request"]}))
        problem = said_by_service(found.blocked)
        if found.elsewhere:
            problem = labels.SOUND_ELSEWHERE()
        if found.missing:
            steps = ", ".join(STEP_WORDS[kind]() for kind in STEP_WORDS if kind in found.missing)
            problem = labels.SOUND_STEPS_MISSING(steps=steps)
        new = found.estimate.new_bytes
        size = labels.SOUND_ESTIMATE_NEW(size=format_bytes(new)) if new else ""
        # Only a chain that saves another format knows before the check which songs have it.
        text = labels.SOUND_COUNT(n=found.total)
        if same := found.total - found.possible:
            text = f"{text} · {labels.SOUND_COUNT_SAME(n=same)}"
            if not found.possible:
                problem = problem or labels.SOUND_ALL_SAME()
        many = found.too_many_channels
        surround = ""
        if many:
            surround = labels.SOUND_COUNT_SURROUND(n=many, step=STEP_WORDS[StepKind.RANGE]())
        return SoundCount(
            found.possible,
            text,
            note=" · ".join(filter(None, (size, found.notice, surround))),
            problem=problem,
            away=found.away,
            gone=found.gone,
            missing=found.missing,
            kinds=kinds_in(found.kinds),
            setting=_SETTING_OF.get(found.blocked, ""),
        )

    def readings_outdated(self) -> None:
        self._stamp += 1

    def read_rows(
        self, service: ToolService, run_id: str, options: Document, group: str, offset: int
    ) -> MeasureRows:
        del options
        written = self._written
        if not group:  # the check still runs
            live = calls.read_page(
                service, run_id, offset=offset, limit=max(1, min(self.page_rows, LIVE_ROWS))
            )
            return MeasureRows(
                [_row(song, group) for song in live.items], sum(live.counts.values())
            )
        songs = self._songs
        if songs is None or songs.made_for != (run_id, self._stamp):
            songs = self._songs = _Songs(run_id, self._stamp)
        songs.read(service)
        if group == _WRITTEN:
            found = list(written.values())
            total = len(found)
        else:
            states = _LISTED[group]
            found = songs.first(service, states, offset + self.page_rows, written)
            total = songs.listed(states)
        counts = self._counts(songs.counts, written)
        if group in counts:
            total = min(total, counts[group])
        saved = songs.all_of(_LISTED[_WRITE])
        levels = [
            song.before.loudness_lufs
            for song in saved or ()
            if song.before.loudness_lufs is not None
        ]
        return MeasureRows(
            [_row(song, group) for song in found[offset : offset + self.page_rows]],
            total,
            counts,
            _Shown(songs.counts, loudness_bands(levels) if levels else ()),
        )

    @staticmethod
    def _counts(states: Mapping[str, int], written: Mapping[str, SoundRow]) -> dict[str, int]:
        """The chips' numbers. The service counts a song that was written among those with
        nothing to do; this page lists it under Saved instead."""

        return {
            _WRITE: states[calls.READY] + states[calls.COPY],
            calls.COPY: states[calls.COPY],
            calls.HELD: states[calls.HELD],
            calls.REFUSED: states[calls.REFUSED],
            calls.UNNEEDED: max(0, states[calls.UNNEEDED] - len(written)),
            _WRITTEN: len(written),
        }

    def how_far(self) -> MeasureReached:
        """All is well only when every song was checked and none is held back or can't be done."""

        found = self.run.get("result") or {}
        if found.get("total") is None or found.get("checked_count") is None:
            return replace(super().how_far(), total=None)
        total, checked = int(found["total"]), int(found["checked_count"])
        unreadable, changed = (
            int(found.get(name) or 0) for name in ("unreadable_count", "source_changed_count")
        )
        read = max(0, checked - unreadable - changed)
        states = self._shown.counts or {
            state: int(found.get(f"{state}_count") or 0) for state in calls.STATES
        }
        held = states[calls.HELD]
        refused = max(0, states[calls.REFUSED] - unreadable - changed)
        left = LeftOpen(
            max(0, total - read),
            held + refused,
            {UNREADABLE: unreadable, CHANGED: changed},
            {calls.HELD: held, calls.REFUSED: refused},
        )
        # A check that says it was stopped never knows its whole scope.
        return MeasureReached(read, left, None if found.get("stopped") else total)

    def _found_fact(self, ready: int) -> str:
        """Saved songs were found too, and what stays open has the words of the list above it."""

        left = self.reached().left.words(self.reason_words)
        found = super()._found_fact(ready + len(self._written))
        return found.replace(self.reached().left.short(), left) if left else found

    def show_extra(self, extra: Any) -> None:
        self._shown = extra if isinstance(extra, _Shown) else _Shown()
        if extra is None:
            # Another check: nothing of this one counts any more.
            self._written, self._songs = {}, None
        elif self.has_readings:
            self._readings_from = str(self.run.get("run_id") or "")
        self.spread.show_bands(self._shown.bands)
        if (player := self._player()) is not None:
            listed = self.has_readings and extra is not None
            player.show_check(
                str(self.run.get("run_id") or "") if listed else "",
                self._made_with() if listed else None,
                self._written,
            )

    def update_view(self, stage: Stage, *, settings: bool) -> None:
        made = self._made_with() if self.has_readings else self.chain
        loudness = made.find(LoudnessStep) if made is not None else None
        if loudness is not None and self.spread.chart.target != loudness.target_lufs:
            self.spread.set_target(loudness.target_lufs)
        self.spread.setVisible(
            settings and self.has_readings and loudness is not None and any(self._shown.bands)
        )
        self.set_touches(("files", _UNDO_TOUCH[self._undo_kind(self.listed_rows)]))
        counted = self._counted
        if isinstance(counted, SoundCount) and counted.missing != self._told_missing:
            self._told_missing = counted.missing
            self.missing_found.emit(counted.missing)
        if isinstance(counted, SoundCount) and counted.kinds != self._kinds_told:
            self._kinds_told = counted.kinds
            self._show_kinds()
        # Nothing to check while no step is chosen: the head asks for a goal or the first step.
        idle = stage in {"setup", "review"}
        shown = not idle or bool(not self._at_goals and (self.chain.steps or self.has_readings))
        for part in (self.splitter, self.steps, self.bar):
            show_with_page(part, shown)
        show_with_page(self._room, not shown)

    # The list -------------------------------------------------------------------------------------

    def columns(self) -> Sequence[MeasureColumn]:
        return (
            MeasureColumn("song", labels.SOUND_COLUMN_SONG(), 180),
            MeasureColumn("now", labels.SOUND_COLUMN_NOW(), 160),
            MeasureColumn("done", labels.SOUND_COLUMN_DONE(), 205, reason=True),
            MeasureColumn("new", labels.SOUND_COLUMN_NEW(), 175),
            MeasureColumn("mark", labels.SOUND_COLUMN_MARK(), 145),
        )

    def chips(self) -> Sequence[CountChip]:
        return (
            CountChip(_WRITE, labels.SOUND_CHIP_WRITE(), labels.SOUND_CHIP_WRITE_TIP()),
            CountChip(calls.COPY, labels.SOUND_CHIP_COPY(), labels.SOUND_CHIP_COPY_TIP()),
            CountChip(calls.HELD, labels.SOUND_CHIP_HELD(), labels.SOUND_CHIP_HELD_TIP()),
            CountChip(calls.REFUSED, labels.SOUND_CHIP_REFUSED(), labels.SOUND_CHIP_REFUSED_TIP()),
            CountChip(
                calls.UNNEEDED, labels.SOUND_CHIP_UNNEEDED(), labels.SOUND_CHIP_UNNEEDED_TIP()
            ),
            CountChip(_WRITTEN, labels.SOUND_CHIP_WRITTEN(), labels.SOUND_CHIP_WRITTEN_TIP()),
        )

    def proposal(self, row: MeasureRow) -> object:
        song: SoundRow = row.data
        return song.change

    def starts_row_ticked(self, row: MeasureRow) -> bool:
        song: SoundRow = row.data
        return song.tick

    def show_row(self, row: MeasureRow | None) -> None:
        song: SoundRow | None = row.data if row is not None else None
        super().show_row(row)
        facts = (song.before, song.after) if song is not None else (SoundFacts(), SoundFacts())
        self.picture.show_song(*facts)
        self.picture_card.setVisible(bool(self.picture.lines))
        if (player := self._player()) is not None:
            run_id = str(self.run.get("run_id") or "") if self.has_readings else ""
            saved = row is not None and row.group == _WRITTEN
            player.show_song(run_id, song, saved=saved)
            # A song that stays as it is has nothing to compare: its reason comes first.
            stays = row is not None and bool(self._left_reason(row))
            player.setVisible(song is None or saved or (song.writes and not stays))

    def _left_reason(self, row: MeasureRow) -> str:
        """Why the last Apply left this song out, else ""."""

        return "" if row.group == _WRITTEN else self.model.left_out.get(row.key, "")

    def why(self, row: MeasureRow) -> Why:
        song: SoundRow = row.data
        now, new = _format(song.before), _format(song.after)
        facts = [
            (_step_name(step.kind, step.name), step_detail(step.detail)) for step in song.steps
        ]
        facts += [
            (_step_name(step.kind), labels.SOUND_FACT_LEFT(reason=step.reason))
            for step in song.left_out
        ]
        if song.writes:
            facts.append((labels.SOUND_FACT_SOUND(), MARK_WORDS[song.mark][0]()))
            if now and new:
                facts.append((labels.SOUND_FACT_FORMAT(), f"{now} → {new}"))
            if song.target and song.target != song.path:
                facts.append((labels.SOUND_FACT_FILE(), song.target))
        text = (
            self._left_reason(row)
            or song.reason
            or (labels.SOUND_COPIED() if song.status == calls.COPY else "")
        )
        notes = list(song.notes)
        if row.group == _WRITTEN:
            here = row.key in self._undoable()
            if song.can_undo:
                notes = [
                    *song.written_notes,
                    self._undo_words(song) if here else labels.TOOL_MEASURE_UNDO_THERE(),
                ]
        if song.after.estimated:
            notes.append(labels.SOUND_ESTIMATES())
        if song.attenuation_db:
            notes.append(labels.SOUND_RETRY(db=f"{song.attenuation_db:.2f}"))
        if song.writes and not song.can_undo:
            notes.append(labels.SOUND_SONG_NO_UNDO())
        return Why(
            song.name,
            song.path,
            text=text,
            facts=tuple((name, value) for name, value in facts if value),
            note=" ".join(notes),
        )

    def _undo_words(self, song: SoundRow) -> str:
        # Another format gives a replaced song a new name too, so the name alone doesn't tell.
        replaced = self._replaced.get(song.path, song.target == song.path)
        return (labels.SOUND_ASK_UNDO_REPLACE if replaced else labels.SOUND_ASK_UNDO_COPIES)()

    def row_actions(self, row: MeasureRow) -> Sequence[InspectorAction]:
        song: SoundRow = row.data
        actions = [self.play_action(song.path)]
        if row.group == _WRITTEN and song.target not in {"", song.path}:
            actions.append(self.play_action(song.target, text=labels.SOUND_PLAY_NEW()))
        return actions

    # Writing --------------------------------------------------------------------------------------

    def plan(
        self,
        service: ToolService,
        run_id: str,
        options: Document,
        rows: Sequence[MeasureRow],
        steps: MeasureSteps,
    ) -> MeasurePlan:
        del options
        chosen = {row.key: row.data.change for row in rows}
        review = calls.read_review(
            steps.follow_run(service, calls.PREVIEW, {"check_run_id": run_id, "chosen": chosen})
        )
        steps.check()
        ready = [row.data for row in rows if row.key not in review.left_out]
        if not (review.confirmation and ready):
            left = [*review.left_out.values()]
            why = labels.TOOL_MEASURE_LEFT(n=len(left), detail=left[0]) if left else ""
            return MeasurePlan(
                left_out=review.left_out, nothing=f"{labels.SOUND_NOTHING()} {why}".strip()
            )
        arguments = {"confirmation_id": review.confirmation}
        if exception := review.playlists.get("playlist_exception_confirmation_id"):
            arguments["playlist_exception_confirmation_id"] = str(exception)
        return MeasurePlan(arguments, self._question(ready, review), review.left_out)

    def _question(self, ready: Sequence[SoundRow], review: SoundReview) -> WriteConfirmationSpec:
        """The sentence, the room it takes, each song with its new file, and what is lost."""

        chain = self._made_with() or self.chain
        count, replaces = len(ready), chain.in_place
        said = sentence(chain, self.request_scope(self._measured), selected=count).plain
        title = (labels.SOUND_ASK_REPLACE if replaces else labels.SOUND_ASK_COPIES)(n=count)
        undo = self._undo_kind_of(ready) if review.undo == "all" else review.undo
        problems = _no_room(review.estimate)
        problems += [
            labels.TOOL_MEASURE_LEFT_GROUP(n=found, detail=why)
            for why, found in Counter(review.left_out.values()).items()
        ]
        # What a song loses counts as a problem only where its original goes.
        losses = _losses(ready)
        problems += losses if replaces else []
        rows = tuple(_question_row(song, replaces=replaces) for song in ready)
        steps = [labels.SOUND_ASK_BACKUP()] if replaces else []
        return WriteConfirmationSpec(
            title,
            "\n".join((said, *_room(review.estimate), *([] if replaces else losses))),
            rows + playlist_removal_rows(dict(review.playlists)),
            (*steps, labels.SOUND_ASK_VERIFY()),
            confirm_label=self.apply_text(count).rstrip("…"),
            unchanged=(labels.AUDIO_OTHER_TRACKS(),),
            reversibility=self._undo_line(ready, undo, replaces=replaces),
            no_undo=undo != "all",
            **playlist_exception_dialog_fields(
                review.playlists.get("playlist_problems", ()),
                tuple(problems),
                review.playlists.get("playlist_notes", ()),
            ),
        )

    @staticmethod
    def _undo_line(ready: Sequence[SoundRow], undo: str, *, replaces: bool) -> str:
        back = (labels.SOUND_ASK_UNDO_REPLACE if replaces else labels.SOUND_ASK_UNDO_COPIES)()
        if undo == "all":
            return back
        if undo == "none":
            return labels.SOUND_ASK_UNDO_NONE()
        without = sum(not song.can_undo for song in ready)
        left = labels.SOUND_ASK_UNDO_SOME(n=without) if without else labels.SOUND_ASK_UNDO_NOT_ALL()
        return f"{back} {left}"

    def written(self, run: Document) -> MeasureWritten:
        planned = {row.key: row.data for row in self._planned}
        changes: dict[str, str] = {}
        no_undo: set[str] = set()
        left_out: dict[str, str] = {}
        cancelled = run.get("status") == "cancelled"
        for item in run_items(run):
            path = str(item.get("path") or item["scope"])
            if path in planned and item.get("state") == "COMMITTED":
                planned[path] = _saved_song(planned[path], item)
            if item.get("state") != "COMMITTED":
                if cancelled and item.get("message") == INTERRUPTED:
                    continue  # Taken back because the person stopped: it stays chosen.
                why = said_by_service(str(item.get("message") or ""))
                left_out[path] = why or labels.TOOL_MEASURE_NOT_CHANGED()
            elif item.get("operation_id") and item.get("can_undo", _can_undo(planned.get(path))):
                changes[path] = str(item["operation_id"])
            else:
                no_undo.add(path)
        done = {**dict.fromkeys(changes), **dict.fromkeys(no_undo)}
        self._written = {
            **self._written,
            **{path: planned[path] for path in done if path in planned},
        }
        missed = {**self.model.left_out, **left_out}
        replaces = (self._made_with() or self.chain).in_place
        self._replaced |= dict.fromkeys(done, replaces)
        said = []
        if done or left_out:
            words = labels.SOUND_DONE_REPLACE if replaces else labels.SOUND_DONE_COPIES
            said.append(words(n=len(done)))
        if missed:
            said.append(labels.TOOL_MEASURE_LEFT(n=len(missed), detail=next(iter(missed.values()))))
        if no_undo:
            said.append(labels.SOUND_ASK_UNDO_SOME(n=len(no_undo)))
        return MeasureWritten(
            " ".join(said),
            changes,
            left_out,
            "danger" if left_out and not done else "ok",
            frozenset(no_undo),
        )

    def undo_changes(
        self, service: ToolService, changes: Sequence[tuple[str, str]], steps: MeasureSteps
    ) -> MeasureUndone:
        """Undo in parts, so that Cancel is heard and the page says how far it is."""

        restored: list[str] = []
        left_out: dict[str, str] = {}
        unsure: set[str] = set()
        in_doubt: set[str] = set()
        stopped = False
        for part in calls.in_parts(changes, _UNDO_PART):
            steps.report(len(restored) + len(left_out), len(changes), part[0][0])
            if stopped := steps.stopped:
                break
            paths = {operation: path for path, operation in part}
            try:
                found = service.invoke(self.undo_operation, {"operation_ids": list(paths)})
                said = {str(item["operation_id"]): item for item in found["items"]}
            except Exception as error:
                lost = isinstance(error, OSError)
                why = str(error) or type(error).__name__
                said = {}
                if lost:
                    why = labels.TOOL_MEASURE_UNCONFIRMED()
                    unsure.update(paths.values())
            else:
                why = labels.TOOL_MEASURE_NOT_CHANGED()
            for operation, path in paths.items():
                item = said.get(operation, {})
                # "FAILED": the write had stopped in the middle, and the original is in its place.
                if item.get("state") in {"UNDONE", "FAILED"} or self.change_undone(
                    service, operation
                ):
                    restored.append(path)
                    unsure.discard(path)
                    continue
                left_out[path] = str(item.get("message") or why)
                if path not in unsure and self.change_in_doubt(service, operation):
                    in_doubt.add(path)
        return MeasureUndone(
            tuple(restored), left_out, stopped, frozenset(unsure), frozenset(in_doubt)
        )

    def undone(self, restored: Sequence[str]) -> None:
        gone = set(restored)
        self._written = {path: kept for path, kept in self._written.items() if path not in gone}

    def _undo_kind(self, rows: Sequence[MeasureRow]) -> str:
        return self._undo_kind_of([row.data for row in rows])

    @staticmethod
    def _undo_kind_of(songs: Sequence[SoundRow]) -> str:
        with_undo = sum(song.can_undo for song in songs)
        if with_undo == len(songs):
            return "all"
        return "some" if with_undo else "none"

    # The words ------------------------------------------------------------------------------------

    def idle_text(self) -> str:
        return labels.WORKSHOP_EMPTY()

    def measured_text(self, tracks: int) -> str:
        return labels.SOUND_CHECKED(n=tracks)

    def measuring_text(self) -> str:
        return labels.SOUND_CHECKING()

    def apply_text(self, tracks: int) -> str:
        chain = self._made_with() or self.chain
        words = labels.SOUND_APPLY_REPLACE if chain.in_place else labels.SOUND_APPLY_COPIES
        return words(n=tracks)

    def apply_note(self) -> str:
        without = sum(not row.data.can_undo for row in self.chosen)
        return labels.SOUND_APPLY_NO_UNDO(n=without) if without else labels.SOUND_APPLY_NOTE()

    def undo_fact(self) -> str:
        kind = self._undo_kind(self.listed_rows)
        if kind == "all":
            return super().undo_fact()
        some = kind == "some"
        return (labels.TOOL_PAGE_FACT_SOME_UNDO if some else labels.TOOL_PAGE_FACT_NO_UNDO)()

    def _ask_undo(self, changes: Sequence[tuple[str, str]]) -> None:
        self._undo_paths = tuple(path for path, _operation in changes)
        super()._ask_undo(changes)

    def undo_question(self, changes: int) -> WriteConfirmationSpec:
        summary = self._by_place(
            self._undo_paths, labels.SOUND_UNDO_ASK_REPLACE, labels.SOUND_UNDO_ASK_COPIES
        )
        question = super().undo_question(changes)
        return replace(question, summary=summary, steps=(labels.SOUND_UNDO_GUARD(),))

    def restored_text(self, restored: Sequence[str]) -> str:
        return self._by_place(restored, labels.SOUND_UNDONE_REPLACE, labels.SOUND_UNDONE_COPIES)

    def _by_place(self, paths: Sequence[str], replaced: Message, copied: Message) -> str:
        """A sentence for the songs that were replaced, and one for the new files beside theirs.
        An Undo can hold both: the files of several checks."""

        back = sum(self._replaced.get(path, False) for path in paths)
        away = len(paths) - back
        said = (replaced(n=back) if back else "", copied(n=away) if away or not back else "")
        return " ".join(filter(None, said))


def _saved_song(song: SoundRow, item: Document) -> SoundRow:
    said = tuple(said_by_service(str(note)) for note in item.get("notes") or ())
    song = replace(song, written_notes=said)
    measured = item.get("measured")
    if not isinstance(measured, Mapping):
        return song
    after = replace(
        song.after,
        estimated=False,
        loudness_lufs=measured.get("loudness_lufs"),
        true_peak_dbtp=measured.get("true_peak_dbtp"),
        range_lu=measured.get("range_lu"),
    )
    return replace(song, after=after, attenuation_db=float(measured.get("attenuation_db") or 0))


def _can_undo(song: SoundRow | None) -> bool:
    """What the plan said, for a write whose own answer was lost."""

    return song is None or song.can_undo


def _row(song: SoundRow, group: str) -> MeasureRow:
    done: Cell
    if group == _WRITTEN:
        done = labels.SOUND_SAVED()
    elif song.status == calls.READY:
        done = _done(song)
    elif song.status == calls.COPY:
        done = labels.SOUND_COPIED()
    elif song.status == calls.UNNEEDED:
        done = song.reason or labels.SOUND_CHIP_UNNEEDED()
    else:
        done = CellNote("left_out", song.reason)
    size = song.after.size_bytes
    new = song.after.format
    if new and size:
        new = labels.SOUND_NEW_SIZE(format=new, size=format_bytes(size))
    writes = song.writes and group != _WRITTEN
    return MeasureRow(
        song.path,
        group,
        (
            song.name,
            _format(song.before),
            done,
            new if song.writes else "",
            MARK_WORDS[song.mark][0]() if song.writes else "",
        ),
        writes=writes,
        data=song,
    )


def _step_name(kind: str, name: str = "") -> str:
    """The step's name in the language of the window."""

    known = next((words for step, words in STEP_WORDS.items() if step.value == kind), None)
    return known() if known is not None else name or kind


def _format(facts: SoundFacts) -> str:
    """ "FLAC, 24 bit, 96 kHz" or "MP3 320 kbps"."""

    if not facts.format:
        return ""
    if facts.bits and facts.sample_rate_hz and facts.lossless is not False:
        rate = number(facts.sample_rate_hz / 1000)
        return f"{facts.format}, {labels.SOUND_BITS_RATE(bits=facts.bits, rate=rate)}"
    if facts.bitrate_kbps:
        return labels.SOUND_FACT_KBPS(format=facts.format, rate=facts.bitrate_kbps)
    return facts.format


def _question_row(song: SoundRow, *, replaces: bool) -> ChangeRow:
    """The new file of a song, or what is done to the song itself. The other one is its
    tooltip. The original is only named as what was before where it goes."""

    done = _done(song) or labels.SOUND_COPIED()
    if song.target and song.target != song.path:
        before = path_end(song.path) if replaces else None
        whole = f"{done}\n{song.path} → {song.target}"
        return ChangeRow(
            song.name, labels.SOUND_FACT_FILE(), before, path_end(song.target), tooltip=whole
        )
    return ChangeRow(song.name, labels.SOUND_COLUMN_DONE(), None, done, song.path)


def _done(song: SoundRow) -> str:
    """What each step does to the song: Cut silence 1.6 s at the start · Same loudness +5.4 dB"""

    return " · ".join(
        " ".join(filter(None, (_step_name(step.kind, step.name), step_detail(step.detail))))
        for step in song.steps
    )


def _losses(ready: Sequence[SoundRow]) -> list[str]:
    """What a person should know before: songs that sound different, and what the songs' own
    notes say, such as tags that can't go along."""

    marks = Counter(song.mark for song in ready)
    said = []
    if adds := marks[SoundMark.ADDS]:
        said.append(labels.SOUND_ASK_ADDS(n=adds))
    if changes := marks[SoundMark.CHANGES]:
        said.append(labels.SOUND_ASK_CHANGES(n=changes))
    notes = Counter(note for song in ready for note in dict.fromkeys(song.notes))
    said += [
        labels.SOUND_ASK_NOTE(n=count, detail=note) for note, count in notes.most_common(_NOTES)
    ]
    if (more := len(notes) - _NOTES) > 0:
        said.append(labels.SOUND_ASK_MORE_NOTES(n=more))
    return said


def _room(estimate: SoundEstimate) -> list[str]:
    """What the new files and the backups take."""

    said = []
    if new := estimate.new_bytes:
        size = format_bytes(new)
        said.append(
            labels.SOUND_ASK_NEW(new=size)
            if estimate.free_bytes is None
            else labels.SOUND_ASK_ROOM(new=size, free=format_bytes(estimate.free_bytes))
        )
    if backups := estimate.backup_bytes:
        said.append(labels.SOUND_ASK_BACKUPS(size=format_bytes(backups)))
    return said


def _no_room(estimate: SoundEstimate) -> list[str]:
    new, free = estimate.new_bytes, estimate.free_bytes
    if new is None or free is None or new < free:
        return []
    return [labels.SOUND_ASK_NO_ROOM(need=format_bytes(new), free=format_bytes(free))]


__all__ = ["SOUND_WORDS", "SoundCount", "SoundSteps"]
