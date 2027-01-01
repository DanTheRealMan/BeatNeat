"""Cutting silence alone, inside the Sound workshop (0.9.11).

Songs that are only cut keep their sound: MP3, FLAC, WAV and AIFF are cut without encoding them
again. That is the work of the Trim page, where a person listens to each end and moves the cut.
Here it stands under the workshop's head, for the same choice of songs as the other pages.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QCheckBox, QLabel, QWidget

from beatneat.automation.audio_trim_find_operations import silence_choices
from beatneat.config import UserSettings
from beatneat.domain.sound_chain import CutStep, SoundChain, SoundPlace, SoundStep, to_document
from beatneat.domain.trim_plan import SilenceChoices
from beatneat.ui import review_messages as labels
from beatneat.ui import sound_calls as calls
from beatneat.ui.audio_trim_page import AudioTrimPage
from beatneat.ui.measuring_parts import MeasureScope
from beatneat.ui.sound_head import SoundHead
from beatneat.ui.sound_words import number
from beatneat.ui.tool_server_service import ToolService

_CUT_ALONE = to_document(SoundChain(steps=(CutStep(),), place=SoundPlace.REPLACE))


class SoundTrim(AudioTrimPage):
    """Trim song starts and ends, with the workshop's head and its choice of songs."""

    stage_changed = Signal(str)
    # The songs to decide are BeatNeat's own list: they need no check of these steps first.
    has_readings = False

    def _build_scope(self) -> None:
        self._told_stage = "setup"
        self._lengths = SilenceChoices()
        self.tracks = MeasureScope()
        self.only_unread = QCheckBox()
        self.only_unread.setObjectName("soundTrimUnread")
        self.only_unread.setMinimumHeight(24)
        self.only_unread.setToolTip(labels.TRIM_UNREADABLE_NOTE())
        self.lengths_label = QLabel()
        self.lengths_label.setObjectName("toolPageNote")
        self.lengths_label.setWordWrap(True)
        self.add_scope(self.tracks, self.only_unread)
        super()._build_scope()
        # The choice of songs says it in place of the cards.
        self.scope_cards.hide()
        self.add_scope(self.lengths_label)
        self.tracks.changed.connect(self._tracks_chosen)
        self.only_unread.toggled.connect(lambda _on: self._tracks_chosen())
        self.show_step(CutStep())

    def add_scope(self, *widgets: QWidget) -> None:
        super().add_scope(*widgets)
        for head in widgets:
            if isinstance(head, SoundHead):
                self._scope_column.insertWidget(0, head)

    def _show_scopes(self) -> None:
        super()._show_scopes()
        count = self._unreadable
        self.only_unread.setText(labels.SOUND_TRIM_UNREAD(n=count))
        if not count and self.only_unread.isChecked():
            self.only_unread.setChecked(False)
        self.only_unread.setVisible(count > 0)

    # What the workshop asks -----------------------------------------------------------------------

    @property
    def stage(self) -> str:
        """ "setup", or "working" while the steps have to keep still."""

        stopped = self._trimming and self._working()
        return "working" if stopped or self._runs_now() or self._writes_now() else "setup"

    def show_step(self, step: SoundStep) -> None:
        """What counts as silence here comes from Settings. Say so when the step has other
        values, such as those of a recipe."""

        own = self._lengths
        text = labels.SOUND_TRIM_LENGTHS(
            least=number(own.least_seconds),
            keep=number(own.keep_seconds),
            level=number(own.level_db),
        )
        if isinstance(step, CutStep) and step.choices() != own:
            text = f"{text} {labels.SOUND_TRIM_OTHER_LENGTHS()}"
        self.lengths_label.setText(text)

    def open_selection(
        self,
        selected: Sequence[Path],
        settings: UserSettings,
        *,
        selection_count: int | None = None,
        explicit: bool = False,
    ) -> None:
        self._lengths = silence_choices(settings)
        if not self._working():
            count = len(selected) if selection_count is None else selection_count
            self.tracks.open_with(selected, count, settings.default_library_location or "")
        super().open_selection(
            selected, settings, selection_count=selection_count, explicit=explicit
        )
        self._tracks_chosen()

    # The songs ------------------------------------------------------------------------------------

    def _tracks_chosen(self) -> None:
        """What stands under Which songs, as the look takes it."""

        self._selected, self._selection_count = self.tracks.selected, self.tracks.selected_count
        where = "library" if self.tracks.value == "library" else "paths"
        with QSignalBlocker(self.scope_cards):
            self._show_scopes()
            self.scope_cards.set_value("unreadable" if self.only_unread.isChecked() else where)
        self.tracks.setEnabled(not self.only_unread.isChecked())
        self._update()
        self._count_away()

    def _by_name(self) -> bool:
        """An album or a folder: the Library says which songs these are."""

        return self.tracks.value in {"album", "folder"} and not self.only_unread.isChecked()

    def _count_away(self, *args: object) -> None:
        if self._by_name():
            self._say_away(self.scope_cards.value(), {})
        else:
            super()._count_away(*args)

    def _find(self) -> None:
        if not self._by_name():
            super()._find()
            return
        try:
            scope = self.tracks.scope()
        except ValueError as error:
            self.say(str(error))
            return
        self._look(_songs_of(scope, again=self.read_again.isChecked()))

    def _update(self, *args: object) -> None:
        super()._update(*args)
        if (stage := self.stage) != self._told_stage:
            self._told_stage = stage
            self.stage_changed.emit(stage)


def _songs_of(
    scope: Mapping[str, object], *, again: bool
) -> Callable[[ToolService], dict[str, Any]]:
    """The songs of an album or a folder that can be cut, asked off the window's thread."""

    request = {"scope": dict(scope), "chain": _CUT_ALONE}

    def songs(service: ToolService) -> dict[str, Any]:
        found = service.invoke(calls.PLAN, {"request": request})
        paths = ((found.get("pass_on") or {}).get("arguments") or {}).get("paths")
        if not paths:
            raise ValueError(labels.SOUND_TRIM_NONE())
        return {"paths": paths, **({"again": True} if again else {})}

    return songs


__all__ = ["SoundTrim"]
