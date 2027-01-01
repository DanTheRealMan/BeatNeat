"""Tools > Audio files > Mood (0.9.10): measure energy and feel, confirm them, fill mood tags.

The page is a measuring workbench (``measuring_page.py``) with two views of the same readings:

* the list with its groups (Suggested, To confirm, Confirmed, Unknown, Has a tag), and
* the map (``mood_map_view.py``): energy up, feel across. Pick a corner or drag around dots. Its
  table does all the map does.

The page remembers the view (``ui-mood-view-v1``) and carries explicit choices between views.
Both write in the same way: the plan reads the saved suggestion of every chosen
track again, one question names what is written, and one Undo puts it all back.

Readings are saved, so the page also lists them all without a measurement (``open_saved``). To
confirm bands for playlists changes no file, but it needs this window to write.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Event
from typing import Any, Final, NamedTuple, Self, cast

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QBoxLayout, QPushButton, QVBoxLayout, QWidget

from beatneat.audio.mood_signal import mood_addon_available
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.ui_state_repository import MoodViewRepository, MoodViewState
from beatneat.ui import review_messages as words
from beatneat.ui.audio_problems import audio_problem
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.measuring_fills import (
    NO_ANSWER,
    FillKind,
    FillsPage,
    left_sentence,
    left_text,
)
from beatneat.ui.measuring_page import (
    Document,
    MeasureCount,
    MeasurePlan,
    MeasureReached,
    MeasureRows,
    MeasureSteps,
    MeasureWritten,
    Stage,
    beside_the_tags,
    gone_words,
    run_items,
    writer,
)
from beatneat.ui.measuring_parts import MeasureColumn, MeasureRow
from beatneat.ui.mood_map_view import MoodMapView
from beatneat.ui.mood_pane import Bands, MoodPane, caption
from beatneat.ui.mood_songs import (
    OPEN_WORDS,
    REASONS_BEFORE,
    UNKNOWN,
    MoodPick,
    MoodSong,
    MoodSongs,
    PickedPart,
    moods_text,
    open_of,
    row_of,
    song_of,
    word,
)
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_chips import CountChip
from beatneat.ui.tool_left_open import UNREACHABLE, LeftOpen
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

READINGS: Final = "library.mood.readings"
_CONFIRM: Final = "review.mood.confirm"
_CONFIRMED_NOW: Final = "review.mood.get"
_PREVIEW: Final = "library.mood.batch.preview"
# Every saved reading of the Library, shown in place of the readings of one measurement.
SAVED: Final = "saved"
_MAP_PAGE: Final = 5_000
_LOOK_SECONDS: Final = 0.5


@dataclass(frozen=True, slots=True)
class Confirmed:
    """The bands that were saved: each track as it is now, and with the bands from before."""

    songs: Mapping[str, MoodSong]
    before: tuple[tuple[MoodSong, Bands], ...]
    left_out: Mapping[str, str]
    stopped: bool
    undoing: bool
    # Nobody said what became of these many.
    unknown: int = 0
    # The names of the tracks that are left out.
    names: Mapping[str, str] = field(default_factory=dict)


def _fill_row(song: MoodSong) -> MeasureRow:
    # Nobody sees these rows: the plan needs the path and the reading, not the words.
    return MeasureRow(song.path, song.group, (), writes=True, data=song)


class MoodPage(FillsPage):
    """See the module."""

    # A file, the second to start at and how many seconds to play (0: all of it).
    play_requested = Signal(object, float, float)

    key = "mood"
    pilot_default = False
    measure_operation = "library.mood.batch.measure"
    write_operation = "library.mood.batch.execute"
    fill_kind = FillKind(
        "library.mood.batch.writes", "library.mood.batch.undo", words.TOOL_MOOD_UNDO_TITLE
    )
    measure_action = "measure mood"
    write_action = "fill mood tags"
    undo_action = "undo these mood tags"
    confirm_action = "confirm moods for playlists"
    # Only an empty tag is filled and one Undo restores the files, so every suggestion is ticked.
    starts_ticked = True
    reason_words = OPEN_WORDS
    page_rows = 1_000

    # The base class builds its parts first and asks these meanwhile.
    _map_view: MoodMapView | None = None
    _pane: MoodPane | None = None

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        title: str,
        help_topic: str,
        description: str = "",
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        addon_available: Callable[[], bool] | None = None,
    ) -> None:
        self._addon_available = addon_available or mood_addon_available
        self._on_map = False
        self._list_changed = False
        # The map holds the readings that count now. False: read them (again) when it is shown.
        self._map_read = False
        # A confirmed track changed its group: read the groups again when another one is shown.
        self._regroup = False
        self._confirming = 0
        self._places: dict[tuple[str, str], tuple[int, int]] = {}
        # What each measurement left open, as the service counts it.
        self._left_open: dict[str, Mapping[str, Any]] = {}
        super().__init__(
            service_factory,
            title=title,
            help_topic=help_topic,
            description=description or words.TOOL_MOOD_DESCRIPTION(),
            confirm=confirm,
            session_factory=session_factory,
        )
        self._songs_reader = TaskRunner(self, asked=False)
        self._songs_reader.succeeded.connect(self._songs_arrived)
        self._songs_reader.failed.connect(self._songs_failed)

        pane = self.pane = MoodPane()
        pane.play.connect(self.play_track)
        pane.undo_one.connect(self._undo_one)
        pane.corner.connect(self._pick_corner)
        pane.pick_wanted.connect(self._show_pick)
        self.on_write(
            pane.confirm_button, self.confirm_action, self.confirm_song, self._confirm_targets
        )
        self.on_write(
            pane.confirm_pick_button, self.confirm_action, self.confirm_pick, self._confirm_targets
        )
        self._pane = pane
        self.set_inspector(pane)

        view = self.map_view = MoodMapView(
            locked=lambda: self.stage != "review", session_factory=session_factory
        )
        view.picked.connect(self._map_chosen)
        self.model.ticks_changed.connect(self._list_chosen)
        view.selected.connect(self._map_row_selected)
        view.play.connect(self.play_track)
        view.hide()
        self._map_view = view

        self.view_switch = Segmented(
            "moodView",
            words.TOOL_MOOD_VIEW(),
            (("list", words.TOOL_MOOD_VIEW_LIST()), ("map", words.TOOL_MOOD_ENERGY_FEEL())),
        )
        row = self.summary.layout()
        if isinstance(row, QBoxLayout):
            row.insertWidget(1, self.view_switch)
        self._memory = MoodViewMemory(self, session_factory)
        self._memory.read.connect(self._show_remembered)
        self.view_switch.changed.connect(self._view_chosen)
        view.switch.changed.connect(lambda _which: self._remember_view())
        self._memory.load()
        self._update()

    # What the list shows ----------------------------------------------------------------------

    def columns(self) -> Sequence[MeasureColumn]:
        return (
            MeasureColumn("track", words.AUDIO_LEVEL_TRACK(), 220),
            # Wide enough for "Unknown · 67%" in Large text.
            MeasureColumn("energy", words.MOOD_ENERGY(), 150),
            MeasureColumn("feel", words.TOOL_MOOD_FEEL(), 150),
            MeasureColumn("tag", words.TOOL_MOOD_TAG(), 180, reason=True),
        )

    def chips(self) -> Sequence[CountChip]:
        return (
            CountChip("suggested", words.TOOL_MOOD_SUGGESTED(), words.TOOL_MOOD_SUGGESTED_TIP()),
            CountChip("to_confirm", words.TOOL_MOOD_TO_CONFIRM(), words.TOOL_MOOD_TO_CONFIRM_TIP()),
            CountChip("confirmed", words.TOOL_MOOD_CONFIRMED(), words.TOOL_MOOD_CONFIRMED_TIP()),
            CountChip("unknown", words.TOOL_MOOD_UNKNOWN(), words.TOOL_MOOD_UNKNOWN_TIP()),
            CountChip("tagged", words.TOOL_MOOD_TAGGED(), words.TOOL_MOOD_TAGGED_TIP()),
        )

    def build_settings(self, column: QVBoxLayout) -> None:
        self.saved_button = QPushButton(words.TOOL_MOOD_SAVED())
        self.saved_button.setObjectName("moodSavedButton")
        self.saved_button.setProperty("actionIcon", "none")
        self.saved_button.setToolTip(words.TOOL_MOOD_SAVED_TIP())
        self.saved_button.clicked.connect(lambda _checked=False: self.open_saved())
        column.addWidget(self.saved_button)
        column.addWidget(caption(words.TOOL_MOOD_ACCURACY()))
        self.addon_button = QPushButton(words.AUDIO_TEMPO_ADDONS())
        self.addon_button.setObjectName("moodAddonButton")
        self.addon_button.setProperty("actionIcon", "none")
        self.addon_button.clicked.connect(lambda _checked=False: self.addons_requested.emit())
        column.addWidget(self.addon_button)

    def missing_addon(self) -> str:
        return "" if self._addon_available() else words.TOOL_MOOD_ADDON()

    def request(self) -> Document:
        return {"scope": dict(self.tracks.scope())}

    def show_measured(self, run: Document) -> None:
        # The service saves the scope with every field and the settings beside it. Only what
        # the page itself would ask for tells whether the choice is still the same.
        scope = self.request_scope(run.get("arguments") or {})
        self._measured = {"scope": {key: value for key, value in scope.items() if value}}

    def count(self, service: ToolService, request: Document) -> MeasureCount:
        plan = service.invoke("library.mood.batch.plan", request)
        tracks = int(plan["total"])
        note = " ".join(part for part in (_left_before(plan), words.TOOL_MOOD_COUNT_NOTE()) if part)
        left = _LeftOut.of(plan)
        return MeasureCount(
            tracks, words.TOOL_MOOD_COUNT(n=tracks), note=note, away=left.away, gone=left.gone
        )

    def view_facts(self) -> Sequence[str]:
        return (words.TOOL_MOOD_ACCURACY_SHORT(),)

    def read_rows(
        self, service: ToolService, run_id: str, options: Document, group: str, offset: int
    ) -> MeasureRows:
        # The service pages by place, not by number: a row that moved to another group in the
        # meantime makes it skip none.
        after, total = self._places.get((run_id, group), (0, 0)) if offset else (0, 0)
        page = service.invoke(
            READINGS,
            _readings_of(run_id)
            | ({"group": group} if group else {})
            | {"after": after, "limit": self.page_rows, "include_counts": not offset},
        )
        rows = [row_of(song_of(item)) for item in page["items"]]
        counts = page["counts"] or {}
        if not offset:
            total = int(counts.get(group, sum(counts.values())))
            self._left_open[run_id] = page["left_open"] or {}
        if page["next_after"] is None:
            total = offset + len(rows)
        else:
            self._places[run_id, group] = (int(page["next_after"]), total)
        return MeasureRows(rows, total, counts if group else {})

    def out_of_reach(self) -> int | None:
        # The saved readings of the Library count theirs, and the chosen files are named.
        if self._all_saved:
            return 0
        known = super().out_of_reach() is not None
        return _LeftOut.of(self.run["result"]).away if known else None

    def how_far(self) -> MeasureReached:
        """How many tracks have a reading, and why the others have none or no clear mood. The
        same numbers count for the list and for the map."""

        found = self._left_open.get(str(self.run.get("run_id") or ""))
        if not found:
            # The first readings are on their way: nobody knows yet what is left.
            return replace(super().how_far(), total=None)
        result = self.run.get("result") or {}
        left = open_of(found, result.get("not_measured") or (), _other_formats(result))
        return MeasureReached(int(found["read"]), left, int(found["read"]) + left.unread)

    def left_words(self) -> str:
        """The files that the person chose are named, each with its reason. The rest is counted."""

        found = self._left_open.get(str(self.run.get("run_id") or ""), {})
        result = self.run.get("result") or {}
        named = Counter(str(item["status"]) for item in result.get("not_measured") or ())
        others = _other_formats(result) - named["unsupported_format"]
        away = self.out_of_reach() or 0
        counted = open_of(found, other_formats=others).plus(
            LeftOpen(away, unread_reasons={UNREACHABLE: away})
        )
        said = (
            counted.words(self.reason_words),
            _left_before(result).rstrip("."),
            gone_words(_LeftOut.of(result).gone),
        )
        return " · ".join(part for part in said if part)

    def idle_text(self) -> str:
        return words.TOOL_MOOD_IDLE()

    @property
    def _all_saved(self) -> bool:
        return self.run.get("run_id") == SAVED

    def scope_text(self) -> str:
        return words.TOOL_MOOD_SAVED_SCOPE() if self._all_saved else super().scope_text()

    def measured_text(self, tracks: int) -> str:
        if self._all_saved:
            return words.TOOL_MOOD_SAVED_COUNT(n=tracks)
        return super().measured_text(tracks)

    def apply_text(self, tracks: int) -> str:
        return words.TOOL_MOOD_FILL(n=tracks)

    def apply_note(self) -> str:
        return words.TOOL_MOOD_FILL_NOTE()

    # Opening ----------------------------------------------------------------------------------

    def open_saved(self) -> None:
        """List the saved readings of the whole Library. Nothing is measured."""

        if self._closed:
            return
        if self.stage not in {"setup", "review"}:
            self.outcome.show_outcome(words.TOOL_MOOD_BUSY())
            return
        self._open(
            lambda _service: {
                "run_id": SAVED,
                "status": "completed",
                "arguments": {"scope": {"library": True}},
            }
        )

    def show_settings(self, settings: UserSettings) -> None:
        """The Library may have changed since the map was read."""

        self._map_read = False

    # The two views ----------------------------------------------------------------------------

    @property
    def on_map(self) -> bool:
        return self._on_map

    def play_track(self, path: str) -> None:
        self.play_requested.emit(Path(path), 0.0, 0.0)

    def show_view(self, view: str) -> None:
        """Carry explicit choices across views, including an empty selection."""

        self.view_switch.set_value(view, quiet=True)
        on_map = view == "map"
        if on_map == self._on_map:
            return
        self._on_map = on_map
        self.set_results(self.map_view if on_map else self.table)
        if on_map:
            self._refresh_map()
            if self._map_current:
                self._carry_list_choice()
        elif self.has_readings:
            # Whatever the list has not read yet.
            self._read(self.ready_group)
            self._read(self.group)
        self._show_chosen()
        self._update()

    def _view_chosen(self, view: str) -> None:
        self.show_view(view)
        self._remember_view()

    def _remember_view(self) -> None:
        self._memory.save(MoodViewState("map" if self._on_map else "list", self.map_view.as_table))

    @Slot(object)
    def _show_remembered(self, state: object) -> None:
        if isinstance(state, MoodViewState) and not self._closed:
            self.map_view.show_as("table" if state.as_table else "map")
            self.show_view(state.view)

    def _refresh_map(self) -> None:
        """Read the tracks of the map when it does not hold them, or say why it is empty."""

        if not self.has_readings:
            if len(self.map_view.songs):
                self.map_view.set_songs(MoodSongs(()))
            self.map_view.set_message(
                words.TOOL_MOOD_MAP_WAIT()
                if self.stage in {"measuring", "paused"}
                else words.TOOL_MOOD_MAP_IDLE()
            )
        elif not self._map_read:
            self._read_songs()

    def _read_songs(self) -> None:
        run_id = str(self.run.get("run_id") or "")
        if self._closed or not run_id or self._songs_reader.busy:
            return  # ``_songs_arrived`` reads again when they are out of date
        generation = self._generation

        def read(service: ToolService) -> object:
            songs: list[MoodSong] = []
            counts: Mapping[str, int] = {}
            left_open: Mapping[str, Any] = {}
            after: int | None = 0
            # A whole Library: a full garbage collection on the way would stop the window.
            with long_lived_build():
                while after is not None and not self._closed and generation == self._generation:
                    page = service.invoke(
                        READINGS,
                        _readings_of(run_id)
                        | {"after": after, "limit": _MAP_PAGE, "include_counts": not after},
                    )
                    songs.extend(map(song_of, page["items"]))
                    counts = counts or page["counts"] or {}
                    left_open = left_open or page["left_open"] or {}
                    after = page["next_after"]
                self._left_open[run_id] = left_open
                return generation, MoodSongs(songs, counts)

        if not len(self.map_view.songs):
            self.map_view.set_message(words.TOOL_MOOD_MAP_READING())
        self._map_read = True
        self._songs_reader.start("songs", self._with_service(read))

    @Slot(str, object)
    def _songs_arrived(self, _phase: str, outcome: object) -> None:
        if self._closed or not isinstance(outcome, tuple):
            return
        generation, songs = outcome[1]
        if generation != self._generation:
            self._map_read = False
            if self._on_map:
                self._refresh_map()
            return
        self.group_chips.set_counts(songs.counts)
        self.map_view.set_songs(songs)
        still, self._still_picked = self._still_picked, frozenset()
        if still:
            self.map_view.pick_tracks(still)
        self._carry_list_choice()
        self.map_view.table.tracks.set_left_out(self.model.left_out)
        self.map_view.set_message("" if songs.drawn else words.TOOL_MOOD_MAP_NONE())
        if self._on_map:
            self._show_chosen()
        self._update()

    @Slot(str, str)
    def _songs_failed(self, _phase: str, message: str) -> None:
        self._map_read = False
        self._rows_failed("rows", message)
        if not self._closed:
            self.map_view.set_message(words.TOOL_MEASURE_NOT_LISTED(detail=message))

    def _drop_rows(self) -> None:
        self._map_read = False
        self._regroup = False
        super()._drop_rows()

    def _forget(self) -> None:
        super()._forget()
        self.starts_ticked = True
        self._list_changed = False
        self._still_picked = frozenset()
        if self._map_view is not None:
            self._map_view.set_songs(MoodSongs(()))

    def _read(self, group: str, **options: bool) -> None:
        # On the map the readings come as a whole. The list reads its groups when it is shown.
        if self._on_map and self.has_readings:
            self._refresh_map()
        else:
            super()._read(group, **options)

    def _show_group(self, group: str) -> None:
        if self._regroup:
            self.model.replace(())
            self._reread()
        super()._show_group(group)

    # What is chosen ---------------------------------------------------------------------------

    @property
    def ready_rows(self) -> Sequence[MeasureRow]:
        if not self._on_map:
            return super().ready_rows
        return self._map_rows if self._map_current else ()

    @property
    def listing(self) -> bool:
        if not self._on_map:
            return super().listing
        return self.has_readings and not self._map_current

    @property
    def _map_current(self) -> bool:
        """The map shows the readings that count now, not some that are read again."""

        return self.has_readings and self._map_read and not self._songs_reader.busy

    @property
    def chosen(self) -> Sequence[MeasureRow]:
        return self.ready_rows if self._on_map else super().chosen

    def _tick_counts(self) -> tuple[int, int]:
        if not self._on_map:
            return super()._tick_counts()
        return len(self.ready_rows), len(self.ready_rows)

    def _apply_targets(self) -> object:
        if not self._on_map:
            return super()._apply_targets()
        return (self.run.get("run_id"), self._map_rows, self.pilot_box.isChecked())

    # Counted at each pick, and made into rows when Apply plans them.
    _map_rows = PickedPart(MoodPick(MoodSongs(()), frozenset()), lambda song: song.fills, _fill_row)
    # What the person picked for a write that did not reach it: picked again on the new map.
    _still_picked: frozenset[str] = frozenset()
    _others = 0

    def _list_chosen(self) -> None:
        if not self._on_map:
            self._list_changed = True
            self.starts_ticked = False

    def _carry_list_choice(self) -> None:
        if self._list_changed:
            self.map_view.pick_tracks(self.model.ticked)
            self._list_changed = False

    def _map_chosen(self) -> None:
        self._pick_moved()
        # Later pages of the list must not widen a choice made on the map.
        self.starts_ticked = False
        self._list_changed = False
        self.model.set_ticks(self._map_rows.paths())

    def _pick_moved(self) -> None:
        """Another pick: these of its tracks can be filled. In a corner only those whose own
        suggestion is that mood, because the button names it."""

        picked, mood = self.map_view.picked_now(), self.map_view.mood
        self._map_rows = PickedPart(
            picked, lambda song: song.fills and (not mood or song.mood == mood), _fill_row
        )
        self._others = picked.count(lambda song: song.fills) - len(self._map_rows)
        self._show_pick()
        self._update()

    def _pick_corner(self, mood: str) -> None:
        self.map_view.pick_corner(mood)

    def _tick_all(self) -> None:
        if self._on_map:
            self.map_view.clear_pick()
        else:
            super()._tick_all()

    # The pane ---------------------------------------------------------------------------------

    def show_row(self, row: MeasureRow | None) -> None:
        if self._pane is not None and not self._on_map:
            self._show_song(row.data if row is not None else None)

    def _map_row_selected(self) -> None:
        if (song := self.map_view.table.current_song()) is not None:
            self._show_song(song)

    def _show_song(self, song: MoodSong | None) -> None:
        if song is None:
            self.pane.show_nothing()
            return
        picked = len(self.map_view.pick) if self._on_map else 0
        self.pane.show_song(
            song,
            left_out=self.model.left_out.get(song.path, ""),
            undo=song.path in self.changes and self.stage == "review",
            picked=picked,
        )

    def _show_pick(self) -> None:
        """The pane follows the pick: the four moods, one track, or several."""

        picked = self.map_view.picked_now()
        if not len(picked):
            self.pane.show_start(self.map_view.songs)
        elif len(picked) == 1 and not self.map_view.mood:
            self._show_song(picked.first(1)[0])
            self.pane.pick_button.hide()
        else:
            self.pane.show_pick(picked, self.map_view.mood, self.model.left_out)

    def _show_chosen(self) -> None:
        if self._on_map:
            self._pick_moved()
        else:
            self._row_selected()

    # Writing ----------------------------------------------------------------------------------

    def plan(
        self,
        service: ToolService,
        run_id: str,
        options: Document,
        rows: Sequence[MeasureRow],
        steps: MeasureSteps,
    ) -> MeasurePlan:
        shown = {row.key: str(row.data.mood) for row in rows}
        names = {row.key: str(row.data.name) for row in rows}
        left_out: dict[str, str] = {}
        plan = steps.follow_run(service, _PREVIEW, {"paths": list(shown)})
        ready, changed = _compare(plan, shown, left_out)
        if changed and ready:
            # One confirmation covers exactly one plan: plan again without what changed.
            shown = {path: shown[path] for path in ready}
            plan = steps.follow_run(service, _PREVIEW, {"paths": ready})
            ready, changed = _compare(plan, shown, left_out)
        if changed or not ready:
            why = left_sentence(left_out, names)
            return MeasurePlan(left_out=left_out, nothing=words.TOOL_MOOD_NOTHING_LEFT(reason=why))
        songs = {row.key: row.data for row in rows}
        return MeasurePlan(
            {"confirmation_id": plan["confirmation_id"]},
            _question([songs[path] for path in ready], left_text(left_out, names), len(left_out)),
            left_out,
        )

    def written(self, run: Document) -> MeasureWritten:
        items = run_items(run)
        changes = {
            str(item["path"]): str(item["operation_id"])
            for item in items
            if item["status"] == "written"
        }
        left_out = {
            str(item["path"]): audio_problem(str(item.get("message") or ""))
            for item in items
            if item["status"] != "written"
        }
        text = [words.TOOL_MOOD_FILLED(n=len(changes))] if changes else []
        # With those the plan left out: the question named them, and they stay untouched.
        if others := {**self.model.left_out, **left_out}:
            names = {row.key: str(row.data.name) for row in self._planned}
            text.append(words.TOOL_APPLIED_STAY(n=len(others), tracks=left_sentence(others, names)))
        return MeasureWritten(" ".join(text), changes, left_out, tone="ok" if changes else "danger")

    def _write_ended(self) -> None:
        picked = self._map_rows.paths() if self._on_map else frozenset()
        before = dict(self.changes)
        super()._write_ended()
        written = {path for path, change in self.changes.items() if before.get(path) != change}
        # More than one Apply takes, or it ended early: what it never reached stays picked. A
        # track that was left out waits for the person.
        self._still_picked = picked.difference(written, self.model.left_out)

    # Confirming for playlists -----------------------------------------------------------------

    def _confirm_targets(self) -> object:
        song = self.pane.song
        if song is not None:
            return (song.path, song.review_id, self.pane.chosen_bands())
        return (self.map_view.pick, self.pane.confirm_as.currentData())

    def confirm_song(self) -> None:
        """Save the chosen bands of the shown track."""

        if (song := self.pane.song) is not None and any(bands := self.pane.chosen_bands()):
            self._confirm_songs([(song, bands)])

    def confirm_pick(self) -> None:
        """Confirm the picked tracks, each as it was measured or all as one mood."""

        self._confirm_songs(self.pane.waiting())

    def _confirm_songs(
        self, choices: Sequence[tuple[MoodSong, Bands]], *, undoing: bool = False
    ) -> None:
        if self._runner.busy or not choices or self.stage != "review":
            return
        stop = Event()
        self._stop = stop
        self._confirming = len(choices)
        self.outcome.show_outcome("")

        def confirm(service: ToolService, progress: Progress) -> Confirmed:
            steps = MeasureSteps(progress, stop)
            return _confirm_all(writer(service), choices, steps, undoing, self._pause)

        self._start_with_progress("confirm", confirm)

    def _confirm_ended(self, result: Confirmed) -> None:
        text = []
        if result.songs:
            done = (
                words.TOOL_MOOD_CONFIRM_UNDONE if result.undoing else words.TOOL_MOOD_CONFIRM_DONE
            )
            text.append(done(n=len(result.songs)))
        if result.stopped:
            text.append(words.TOOL_MOOD_CONFIRM_STOPPED())
        if result.left_out:
            why = left_sentence(result.left_out, result.names)
            text.append(words.TOOL_MOOD_CONFIRM_LEFT(n=len(result.left_out), tracks=why))
        if result.unknown:
            text.append(words.TOOL_MOOD_CONFIRM_UNKNOWN(n=result.unknown))
        before = result.before
        undo = (
            ((words.TOOL_MOOD_CONFIRM_UNDO(), lambda: self._undo_confirming(before)),)
            if result.songs and not result.undoing
            else ()
        )
        self.outcome.show_outcome(
            " ".join(text),
            "ok" if result.songs and not (result.left_out or result.unknown) else "danger",
            undo,
        )
        self._show_confirmed(result.songs)
        if result.unknown:
            self._reread()

    def _undo_confirming(self, before: Sequence[tuple[MoodSong, Bands]]) -> None:
        if not self.write_refused(
            self.confirm_action,
            lambda: self._undo_confirming(before),
            words.TOOL_MOOD_CONFIRM_UNDO(),
        ):
            self._confirm_songs(before, undoing=True)

    def _show_confirmed(self, songs: Mapping[str, MoodSong]) -> None:
        """The tracks stay where they are listed, with their new bands. Their groups are read
        again when the person looks at another group."""

        if not songs:
            return
        self._regroup = True
        rows = {path: row_of(song) for path, song in songs.items()}
        self.model.rows = [rows.get(row.key, row) for row in self.model.rows]
        for group in self._groups.values():
            group.show_changed(rows)
        self.model.repaint_rows()
        self.map_view.replace_songs(songs)
        shown = self.pane.song
        if shown is not None and shown.path in songs:
            self._show_song(songs[shown.path])
        elif self._on_map:
            self._pick_moved()

    # Steps ------------------------------------------------------------------------------------

    @property
    def stage(self) -> Stage:
        # One track is confirmed at once. For many it is a step with progress and Cancel.
        if self._runner.phase == "confirm" and self._confirming > 1:
            return "planning"
        return super().stage

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        super()._finished(phase, outcome)
        if phase == "confirm" and not self._closed and isinstance(outcome, tuple):
            self._confirm_ended(outcome[1])
            self._update()

    @Slot(str, int, int, str)
    def _show_progress(self, phase: str, done: int, total: int, text: str) -> None:
        super()._show_progress("plan" if phase == "confirm" else phase, done, total, text)

    def _update(self) -> None:
        super()._update()
        if self._map_view is None or self._pane is None or self._closed:
            return
        self.saved_button.setVisible(self.stage == "setup" or self._changing)
        self.addon_button.setVisible(bool(self.missing_addon()))
        self.view_switch.setEnabled(self.stage not in {"planning", "undoing"})
        self._pane.set_locked(self.stage != "review" or self._runner.phase == "confirm")
        self._map_view.map.locked = self.stage != "review"
        if self._on_map:
            self.group_chips.hide()
            if not self.has_readings:
                self._refresh_map()

    def _update_run_line(self, stage: Stage) -> None:
        super()._update_run_line(stage)
        if self._runner.phase == "confirm":
            self.run_line.set_step(
                words.TOOL_MOOD_CONFIRMING(n=self._confirming),
                words.TOOL_MOOD_CONFIRM_NOTE(),
                writes=False,
            )

    def _update_bar(self, stage: Stage, busy: bool) -> None:
        super()._update_bar(stage, busy)
        if not self._on_map or not self.has_readings:
            return
        bar, view = self.bar, self.map_view
        rows, picked = len(self.ready_rows), len(view.pick)
        now, outdated = self._now_count(rows), self._outdated()
        bar.set_selection(words.TOOL_MOOD_PICK_FILL(n=rows, total=picked) if picked else "")
        if stage == "write_paused":
            why = words.TOOL_PAGE_WHY_PAUSED()
        elif outdated:
            why = outdated
        elif self.listing:
            why = "" if self._list_failed else words.TOOL_MEASURE_LISTING()
        elif not picked:
            why = words.TOOL_MOOD_PICK_FIRST()
        elif not rows:
            why = words.TOOL_MOOD_PICK_NO_FILL()
        elif rows > now and not self._pilot(rows):
            why = words.TOOL_MOOD_PICK_LIMIT(limit=self.most_written)
        elif self._others:
            why = words.TOOL_MOOD_PICK_OTHERS(n=self._others)
        else:
            why = self.apply_note()
        if now and view.mood:
            text = words.TOOL_MOOD_FILL_ONE_MOOD(n=now, mood=word(view.mood))
        else:
            text = self.apply_text(now) if now else words.TOOL_PAGE_APPLY_BUTTON()
        ready = stage == "review" and not outdated and not self.listing
        bar.set_apply(text, why, enabled=ready and bool(now))
        bar.all_button.setText(words.TOOL_MOOD_CLEAR_PICK())
        bar.all_button.setVisible(bool(picked))

    def shutdown(self) -> None:
        self._memory.close()
        self._songs_reader.close()
        super().shutdown()


def _readings_of(run_id: str) -> Document:
    return {} if run_id == SAVED else {"run_id": run_id}


def _other_formats(result: Mapping[str, Any]) -> int:
    """How many tracks a measurement did not read because of their file format."""

    return max(0, int(result.get("total") or 0) - int(result.get("potential_count") or 0))


class _LeftOut(NamedTuple):
    """The tracks of a count or a measurement that the last scan could not reach, and those that
    are gone. Without the chosen files, which ``_left_before`` names."""

    away: int
    gone: int

    @classmethod
    def of(cls, document: Mapping[str, Any]) -> Self:
        named = Counter(str(item["status"]) for item in document.get("not_measured") or ())
        away, gone = document.get("out_of_reach_count"), document.get("gone_count")
        return cls(
            max(0, int(away or 0) - named["unavailable"]), max(0, int(gone or 0) - named["gone"])
        )


def _left_before(document: Mapping[str, Any]) -> str:
    """The chosen files that no measurement read, by name and with the reason."""

    left = {
        str(item["path"]): REASONS_BEFORE[item["status"]]()
        for item in document.get("not_measured") or ()
    }
    return words.TOOL_MOOD_COUNT_LEFT(n=len(left), tracks=left_sentence(left, {})) if left else ""


def _compare(
    plan: Mapping[str, Any], shown: Mapping[str, str], left_out: dict[str, str]
) -> tuple[list[str], bool]:
    """The tracks whose plan is still the mood they showed, and whether the plan would also write
    one that is not. What is blocked or changed goes to ``left_out`` with its reason."""

    ready, changed = [], False
    # The plan answers in the order of the question, and may spell a path in another way.
    for path, item in zip(shown, plan["items"], strict=True):
        if item["status"] != "ready":
            left_out[path] = audio_problem(str(item["message"]))
        elif item["proposed"].get("mood") != shown[path]:
            left_out[path] = words.TOOL_MOOD_OTHER_NOW()
            changed = True
        else:
            ready.append(path)
    return ready, changed


def _question(songs: Sequence[MoodSong], left: Sequence[str], n_left: int) -> WriteConfirmationSpec:
    """``left`` names the first of the ``n_left`` tracks that are left out."""

    moods = MoodSongs(songs).moods(range(len(songs)))
    n = len(songs)
    return WriteConfirmationSpec(
        words.TOOL_MOOD_QUESTION(n=n),
        f"{words.TOOL_MOOD_QUESTION_SUMMARY(moods=moods_text(moods))} {words.TOOL_MOOD_ACCURACY()}",
        tuple(
            ChangeRow(
                song.name,
                words.TOOL_MOOD_TAG(),
                None,
                word(str(song.mood)),
                tooltip=song.path,
                kind="tags",
                file=song.path,
            )
            for song in songs
        ),
        (words.AUDIO_TEMPO_BACKUP_ALL(), words.AUDIO_TEMPO_VERIFY_ALL()),
        confirm_label=words.TOOL_MOOD_QUESTION_CONFIRM(n=n),
        unchanged=(
            *beside_the_tags(),
            *((words.TOOL_MOOD_QUESTION_LEFT(n=n_left), *left) if left else ()),
        ),
        reversibility=words.TOOL_MOOD_QUESTION_UNDO(),
        can_undo=True,
    ).for_files(song.path for song in songs)


def _confirm_all(
    service: ToolService,
    choices: Sequence[tuple[MoodSong, Bands]],
    steps: MeasureSteps,
    undoing: bool,
    waiting: Event,
) -> Confirmed:
    """Save the bands of each track in a request of its own. One that fails stops no other. After
    a lost answer the saved bands are read: they say whether the request arrived."""

    songs: dict[str, MoodSong] = {}
    before: list[tuple[MoodSong, Bands]] = []
    left_out: dict[str, str] = {}
    names: dict[str, str] = {}
    stopped = False
    unknown = 0
    for done, (song, (energy, feel)) in enumerate(choices):
        steps.report(done, len(choices), song.path)
        if stopped := steps.stopped:
            break
        try:
            reply = service.invoke(
                _CONFIRM,
                {"track_id": song.track_id, "review_id": song.review_id}
                | ({"energy": energy} if energy else {})
                | ({"valence": feel} if feel else {}),
            )
        except NO_ANSWER:
            saved = _confirmed_now(service, song, energy, feel, waiting)
            if saved is None:
                unknown += 1
                continue
            reply = dict(saved)
        except Exception as error:
            left_out[song.path] = audio_problem(str(error) or type(error).__name__)
            names[song.path] = song.name
            continue
        now = songs[song.path] = song.confirmed(reply["review_id"], energy, feel)
        before.append(
            (
                now,
                (
                    (song.energy.confirmed or UNKNOWN) if energy else None,
                    (song.feel.confirmed or UNKNOWN) if feel else None,
                ),
            )
        )
    return Confirmed(songs, tuple(before), left_out, stopped, undoing, unknown, names)


def _confirmed_now(
    service: ToolService, song: MoodSong, energy: str | None, feel: str | None, waiting: Event
) -> Mapping[str, Any] | None:
    """The saved reading when it holds these bands, or None: then nobody knows yet."""

    for look in range(3):
        if look:
            waiting.wait(_LOOK_SECONDS)
        with suppress(Exception):
            saved = service.invoke(_CONFIRMED_NOW, {"track_id": song.track_id})
            if all(
                choice is None or (saved[f"confirmed_{axis}"] or UNKNOWN) == choice
                for axis, choice in (("energy", energy), ("valence", feel))
            ):
                return cast("Mapping[str, Any]", saved)
    return None


class MoodViewMemory(QObject):
    """Reads the remembered view once, beside the window's thread, and saves each choice. Without
    a database (or in a window that can't save) the choice lasts until the window closes."""

    read = Signal(object)

    def __init__(self, page: QObject, factory: SessionFactory | None) -> None:
        super().__init__(page)
        self._factory = factory
        self._runner = TaskRunner(self, asked=False)
        self._runner.succeeded.connect(self._done)
        self._chosen = False
        self._waiting: MoodViewState | None = None

    def load(self) -> None:
        if (factory := self._factory) is None:
            return

        def work(_progress: Progress) -> object:
            with factory() as session:
                return MoodViewRepository(session).load()

        self._runner.start("read", work)

    def save(self, state: MoodViewState) -> None:
        self._chosen = True
        if (factory := self._factory) is None:
            return

        def work(_progress: Progress) -> object:
            # Another program may hold the writing: this window keeps the choice.
            with suppress(Exception), factory.begin() as session:
                MoodViewRepository(session).save(state)
            return None

        if not self._runner.start("save", work):
            self._waiting = state

    @Slot(str, object)
    def _done(self, phase: str, result: object) -> None:
        # What the person chose before the answer came wins over the remembered view.
        if phase == "read" and not self._chosen:
            self.read.emit(result)
        if (waiting := self._waiting) is not None:
            self._waiting = None
            self.save(waiting)

    def close(self) -> None:
        self._waiting = None
        self._runner.close()


__all__ = ["READINGS", "SAVED", "Confirmed", "MoodPage", "MoodViewMemory"]
