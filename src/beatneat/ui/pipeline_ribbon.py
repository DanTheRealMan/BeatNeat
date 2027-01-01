"""The pipeline ribbon: six stages and the one next action (Review's overview).

``PipelineRibbon`` (moved from ``ui/library_workspace.py`` in 0.8.36, which re-exports it) shows
the six stages in two groups and one context-sensitive, non-writing next action.

0.8.36 (part RD): **the compact ribbon**. Below about a 1,500 px window (the
ribbon narrower than ``COMPACT_BELOW``) each stage shows its number, a short name and its count
on one line ("3 Identify 12"), the group captions shorten, the next action shows only its
button, and the full sentences move to tool tips: same order, same colours, a shorter ribbon. It
returns to the full ribbon from ``FULL_FROM`` (hysteresis, so a width at the edge never flickers).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_workspace import DocumentationLinkButton

_PIPELINE_CARD_HEIGHT = 70
_PIPELINE_RIBBON_HEIGHT = 104
_PIPELINE_GROUP_HEIGHT = 90
# 1A: the compact ribbon's heights (a card is one line).
_COMPACT_CARD_HEIGHT = 30
_COMPACT_GROUP_HEIGHT = 48
_COMPACT_RIBBON_HEIGHT = 64
# The ribbon's width below which it is compact (about a 1,500 px window with the rail open), and
# the width from which it is full again.
COMPACT_BELOW: Final = 1280
FULL_FROM: Final = 1310

# Each stage: its full name, its short name (compact) and its icon.
_STAGES: Final = (
    ("Scan", "Scan", "scan"),
    ("Fingerprint", "Fingerprint", "fingerprint"),
    ("Identify", "Identify", "identify"),
    ("Review proposals", "Review", "approve"),
    ("Apply approved changes", "Apply", "rename"),
    ("Applied", "Applied", "shield"),
)
_GROUP_CAPTIONS: Final = (
    ("Library · Prepare", "Library"),
    ("Review · Decide & Apply", "Review"),
)


@dataclass(frozen=True, slots=True)
class PipelineCounts:
    """Counts required to render an honest Library pipeline overview."""

    indexed: int
    not_fingerprinted: int
    ready_to_identify: int
    awaiting_review: int
    approved: int
    scope_items: int
    applied: int = 0
    fingerprint_ready: int | None = None
    fingerprint_attention: int = 0
    review_total: int | None = None
    attention: int = 0
    preparing: int = 0
    no_changes: int = 0
    outcome_total: int | None = None
    # 0.8.10: the identified tracks (the Library header's "N identified").
    identified: int | None = None


class PipelineStageCard(QPushButton):
    """One keyboard- and pointer-operable stage in the Library pipeline ribbon."""

    def __init__(self, number: int, name: str, icon_key: str, short_name: str = "") -> None:
        super().__init__()
        self.setObjectName(f"pipelineStage{number}")
        self.setProperty("stageState", "next")
        self.setAccessibleName(f"Pipeline stage {number}: {name}")
        self.setToolTip(f"Open the {name} stage")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFlat(True)
        self.setFixedHeight(_PIPELINE_CARD_HEIGHT)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._name = name
        self._short_name = short_name or name
        self._compact = False
        self._detail = ""
        self._count = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 6, 9, 6)
        layout.setSpacing(4)
        self._layout = layout

        heading = QHBoxLayout()
        heading.setSpacing(8)
        number_label = QLabel(str(number))
        number_label.setObjectName("pipelineStageNumber")
        self.number_label = number_label
        self.icon_label = QLabel()
        self.icon_label.setObjectName(f"pipelineStage{number}Icon")
        set_action_icon(self.icon_label, icon_key, size=18)
        self.icon_label.setAccessibleName(f"{name} icon")
        self.name_label = QLabel(name)
        self.name_label.setObjectName(f"pipelineStage{number}Name")
        self.name_label.setProperty("pipelineStageName", True)
        self.name_label.setMinimumWidth(0)
        # 1A: the count beside the short name, shown only in the compact ribbon.
        self.count_label = QLabel()
        self.count_label.setObjectName(f"pipelineStage{number}Count")
        self.count_label.setProperty("pipelineStageCount", True)
        self.count_label.hide()
        heading.addWidget(number_label)
        heading.addWidget(self.icon_label)
        heading.addWidget(self.name_label)
        heading.addWidget(self.count_label)
        heading.addStretch(1)
        layout.addLayout(heading)

        self.detail_label = QLabel()
        self.detail_label.setObjectName(f"pipelineStage{number}Detail")
        self.detail_label.setAccessibleName(f"{name} stage count")
        self.detail_label.setMinimumWidth(0)
        layout.addWidget(self.detail_label)

    def update_stage(self, *, detail: str, state: str, count: str = "") -> None:
        """Update visible count and colour-independent stage vocabulary."""

        self._detail = detail
        self._count = count or detail
        self.detail_label.setText(detail)
        self.count_label.setText(self._count)
        self.setToolTip(f"{self._name}: {detail}. Open this stage.")
        changed = self.property("stageState") != state
        self.setProperty("stageState", state)
        self.setAccessibleDescription(f"{detail}. Stage is {state}.")
        style = self.style()
        style.unpolish(self)
        style.polish(self)
        if changed:
            # The number's colour follows the card's state (a done stage's number is ``ok``).
            style.unpolish(self.number_label)
            style.polish(self.number_label)

    def set_compact(self, compact: bool) -> None:
        """1A: number, short name and count on one line; the full words in the tool tip."""

        if compact == self._compact:
            return
        self._compact = compact
        self.name_label.setText(self._short_name if compact else self._name)
        self.icon_label.setVisible(not compact)
        self.detail_label.setVisible(not compact)
        self.count_label.setVisible(compact)
        self._layout.setContentsMargins(*((8, 4, 8, 4) if compact else (9, 6, 9, 6)))
        self.setFixedHeight(_COMPACT_CARD_HEIGHT if compact else _PIPELINE_CARD_HEIGHT)


class PipelineRibbon(QFrame):
    """Six-stage overview with one context-sensitive, non-writing next action."""

    action_requested = Signal(str)
    stage_requested = Signal(int)
    documentation_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("pipelineRibbon")
        self.setAccessibleName("Library pipeline overview")
        self.setFixedHeight(_PIPELINE_RIBBON_HEIGHT)
        self._compact = False
        self._width_timer = deferred_layout_timer(self, self._fit_form)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self._stages = tuple(
            PipelineStageCard(number, name, icon_key, short_name)
            for number, (name, short_name, icon_key) in enumerate(_STAGES, start=1)
        )
        for number, stage in enumerate(self._stages, start=1):
            stage.clicked.connect(
                lambda _checked=False, selected=number: self._request_stage(selected)
            )

        self._captions: list[QLabel] = []
        library_group = self._stage_group(
            _GROUP_CAPTIONS[0][0], "pipelineLibraryGroup", self._stages[:3], start_number=1
        )
        review_group = self._stage_group(
            _GROUP_CAPTIONS[1][0], "pipelineReviewGroup", self._stages[3:], start_number=4
        )
        layout.addWidget(library_group, 3)
        transition = QLabel()
        transition.setObjectName("pipelineArrow3")
        set_action_icon(transition, "forward", size=18)
        transition.setAccessibleName("Continue from Library preparation to Review")
        transition.setFixedWidth(20)
        transition.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(transition)
        layout.addWidget(review_group, 3)

        action_panel = QFrame()
        action_panel.setObjectName("pipelineNextActionPanel")
        action_panel.setFixedHeight(_PIPELINE_GROUP_HEIGHT)
        action_panel.setMinimumWidth(0)
        action_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._action_panel = action_panel
        action_layout = QHBoxLayout(action_panel)
        action_layout.setContentsMargins(12, 8, 12, 8)
        action_layout.setSpacing(12)
        action_copy = QVBoxLayout()
        action_copy.setSpacing(4)
        caption_row = QHBoxLayout()
        self.action_caption = QLabel("NEXT BEST ACTION")
        self.action_caption.setObjectName("pipelineActionCaption")
        caption_row.addWidget(self.action_caption)
        self.action_help = DocumentationLinkButton(
            "overview", lambda section: self.documentation_requested.emit(section)
        )
        caption_row.addWidget(self.action_help)
        caption_row.addStretch(1)
        action_copy.addLayout(caption_row)
        self.action_context = QLabel("Choose a scan scope to begin.")
        self.action_context.setObjectName("pipelineActionContext")
        self.action_context.setWordWrap(True)
        self.action_context.setMinimumWidth(0)
        action_copy.addWidget(self.action_context)
        action_layout.addLayout(action_copy, 1)
        self.action_button = QPushButton("Add folder")
        self.action_button.setObjectName("pipelineNextActionButton")
        self.action_button.setAccessibleName("Library next best action")
        self.action_button.clicked.connect(self._emit_action)
        action_layout.addWidget(self.action_button)
        layout.addWidget(action_panel, 2)

        self._action_key = "add_folder"
        self._selected_stage: int | None = None
        self._stage_details: tuple[str, ...] = ("",) * 6
        self._stage_counts: tuple[str, ...] = ("",) * 6
        self._derived_current_stage = 0
        self.update_counts(PipelineCounts(0, 0, 0, 0, 0, 0))
        QTimer.singleShot(0, self, self._enforce_compact_geometry)

    def _stage_group(
        self,
        caption: str,
        object_name: str,
        stages: tuple[PipelineStageCard, ...],
        *,
        start_number: int,
    ) -> QFrame:
        group = QFrame()
        group.setObjectName(object_name)
        group.setAccessibleName(caption.replace("·", ""))
        group.setFixedHeight(_PIPELINE_GROUP_HEIGHT)
        group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        group_layout = QVBoxLayout(group)
        group_layout.setContentsMargins(4, 0, 4, 4)
        group_layout.setSpacing(0)
        caption_label = QLabel(caption)
        caption_label.setProperty("pipelineGroupCaption", True)
        caption_label.setFixedHeight(13)
        caption_label.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        group_layout.addWidget(caption_label)
        self._captions.append(caption_label)
        cards = QHBoxLayout()
        cards.setSpacing(4)
        for offset, stage in enumerate(stages):
            cards.addWidget(stage, 1)
            absolute_number = start_number + offset
            if offset < len(stages) - 1:
                connector = QLabel()
                connector.setObjectName(f"pipelineArrow{absolute_number}")
                set_action_icon(connector, "forward", size=12)
                connector.setAccessibleName(
                    f"Then continue to workflow stage {absolute_number + 1}"
                )
                connector.setFixedWidth(12)
                connector.setAlignment(Qt.AlignmentFlag.AlignCenter)
                cards.addWidget(connector)
        group_layout.addLayout(cards)
        return group

    # -- 1A: the compact ribbon -----------------------------------------------------------

    @property
    def compact(self) -> bool:
        """Whether the ribbon shows its compact form (short names and numbers)."""

        return self._compact

    def set_compact(self, compact: bool) -> None:
        """Show the compact ribbon (short names and numbers, sentences in tool tips) or the
        full one. The window chooses by width (``resizeEvent``); tests and captures may force
        either."""

        if compact == self._compact:
            return
        self._compact = compact
        with self._batch_form_layout():
            self.setProperty("compact", compact)
            for stage in self._stages:
                stage.set_compact(compact)
            for label, (full, short) in zip(self._captions, _GROUP_CAPTIONS, strict=True):
                label.setText(short if compact else full)
            self.action_caption.setVisible(not compact)
            self.action_help.setVisible(not compact)
            self.action_context.setVisible(not compact)
            # Compact, the next action takes its button's width and the stages the rest.
            ribbon_layout = self.layout()
            if isinstance(ribbon_layout, QHBoxLayout):
                ribbon_layout.setStretchFactor(self._action_panel, 0 if compact else 2)
                self._action_panel.setSizePolicy(
                    QSizePolicy.Policy.Maximum if compact else QSizePolicy.Policy.Ignored,
                    QSizePolicy.Policy.Fixed,
                )
            self._enforce_compact_geometry()

    @contextmanager
    def _batch_form_layout(self) -> Iterator[None]:
        # Showing a child activates its ancestor layouts synchronously. Let Qt process the
        # invalidated layouts after all the cards and the action panel have changed form.
        layouts: list[QLayout] = []
        widget: QWidget | None = self
        while widget is not None and (layout := widget.layout()) is not None:
            if layout.isEnabled():
                layouts.append(layout)
                layout.setEnabled(False)
            widget = None if widget.isWindow() else widget.parentWidget()
        try:
            yield
        finally:
            for layout in layouts:
                layout.setEnabled(True)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        # A ribbon sized while its page was hidden chooses its form when it is first seen.
        self._width_timer.start()

    def _fit_form(self) -> None:
        """The compact form below ``COMPACT_BELOW``, the full one from ``FULL_FROM``; a ribbon
        never laid out (no width yet, or not yet shown) keeps the full form."""

        width = self.width()
        if width <= 0 or not self.testAttribute(Qt.WidgetAttribute.WA_WState_Polished):
            return
        if self._compact and width >= FULL_FROM:
            self.set_compact(False)
        elif not self._compact and width < COMPACT_BELOW:
            self.set_compact(True)

    def _request_stage(self, stage: int) -> None:
        self.select_stage(stage)
        self.stage_requested.emit(stage)

    def select_stage(self, stage: int | None) -> None:
        """Keep an explicitly opened workflow phase visibly selected."""

        if stage is not None and not 1 <= stage <= len(self._stages):
            raise ValueError("Pipeline stage must be between 1 and 6.")
        self._selected_stage = stage
        self._render_stage_states()

    def _render_stage_states(self) -> None:
        current = (
            self._derived_current_stage
            if self._selected_stage is None
            else self._selected_stage - 1
        )
        for index, (stage, detail, count) in enumerate(
            zip(self._stages, self._stage_details, self._stage_counts, strict=True)
        ):
            if index == current:
                state = "danger" if index == 4 else "current"
            else:
                state = "done" if index < current else "next"
            stage.update_stage(detail=detail, state=state, count=count)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.StyleChange, QEvent.Type.FontChange}:
            QTimer.singleShot(0, self, self._enforce_compact_geometry)

    def _enforce_compact_geometry(self) -> None:
        """Keep theme box metrics from changing the ribbon's promised outer height."""

        compact = self._compact
        self.setFixedHeight(_COMPACT_RIBBON_HEIGHT if compact else _PIPELINE_RIBBON_HEIGHT)
        for stage in self._stages:
            stage.setFixedHeight(_COMPACT_CARD_HEIGHT if compact else _PIPELINE_CARD_HEIGHT)
        group_height = _COMPACT_GROUP_HEIGHT if compact else _PIPELINE_GROUP_HEIGHT
        self._action_panel.setFixedHeight(group_height)
        for object_name in ("pipelineLibraryGroup", "pipelineReviewGroup"):
            group = self.findChild(QFrame, object_name)
            if group is not None:
                group.setFixedHeight(group_height)

    def update_counts(self, counts: PipelineCounts) -> None:
        """Derive the current stage and next action from persisted counts."""

        fingerprinted = (
            max(0, counts.indexed - counts.not_fingerprinted)
            if counts.fingerprint_ready is None
            else counts.fingerprint_ready
        )
        fingerprint_detail = f"{fingerprinted:,} / {counts.indexed:,} done"
        if counts.fingerprint_attention:
            fingerprint_detail += f" · {counts.fingerprint_attention:,} blocked"
        review_total = (
            counts.awaiting_review if counts.review_total is None else counts.review_total
        )
        review_detail = f"{counts.awaiting_review:,} waiting"
        if review_total != counts.awaiting_review:
            review_detail += f" · {review_total:,} total"
        details = (
            f"{counts.indexed:,} indexed",
            fingerprint_detail,
            (
                f"{counts.ready_to_identify:,} ready · {counts.attention:,} attention"
                if counts.attention
                else f"{counts.ready_to_identify:,} ready"
            ),
            review_detail,
            f"{counts.approved:,} approved",
            f"{counts.applied:,} files",
        )
        # 1A: the numbers alone ("Identify 12"); the sentences above are the tool tips.
        self._stage_counts = (
            f"{counts.indexed:,}",
            f"{fingerprinted:,}",
            f"{counts.ready_to_identify:,}",
            f"{counts.awaiting_review:,}",
            f"{counts.approved:,}",
            f"{counts.applied:,}",
        )
        self._stage_details = details
        self._derived_current_stage = self._current_stage(counts)
        self._render_stage_states()

        self._action_key, button_text, context = self._next_action(counts)
        self.action_button.setText(button_text)
        set_action_icon(self.action_button, button_text)
        outcome_summary = ""
        if counts.outcome_total is not None:
            outcome_summary = (
                f"{counts.outcome_total:,} total = {counts.applied:,} applied + "
                f"{counts.approved:,} approved + {review_total:,} review + "
                f"{counts.attention:,} attention + {counts.preparing:,} preparing + "
                f"{counts.no_changes:,} no changes"
            )
        sentence = f"{context}\n{outcome_summary}" if outcome_summary else context
        self.action_button.setToolTip(sentence)
        # The reason on the panel; the outcome sum in the tool tip (it cut the panel's words).
        self.action_context.setText(context)
        self.action_context.setToolTip(sentence)

    @staticmethod
    def _current_stage(counts: PipelineCounts) -> int:
        if counts.indexed == 0:
            return 0
        if counts.not_fingerprinted:
            return 1
        if counts.ready_to_identify:
            return 2
        if counts.awaiting_review:
            return 3
        if counts.approved:
            return 4
        if counts.applied:
            return 5
        return 0

    @staticmethod
    def _next_action(counts: PipelineCounts) -> tuple[str, str, str]:
        # 0.8.36 (V-13): sentence-case labels ("Identify queue", not "Identify Queue").
        if counts.indexed == 0 and counts.scope_items == 0:
            return "add_folder", "Add folder", "Choose a read-only scan scope."
        if counts.indexed == 0:
            return "scan", "Scan scope", "Read the files in the chosen folders."
        if counts.not_fingerprinted:
            return (
                "filter_not_fingerprinted",
                "Fingerprint queue",
                f"{counts.not_fingerprinted:,} tracks need fingerprints.",
            )
        if counts.ready_to_identify:
            return (
                "filter_ready_to_identify",
                "Identify queue",
                f"{counts.ready_to_identify:,} tracks are ready for provider lookup.",
            )
        if counts.awaiting_review:
            return (
                "open_review",
                "Open Review",
                f"{counts.awaiting_review:,} proposals await a human decision.",
            )
        if counts.approved:
            return (
                "open_review",
                "Open approvals",
                f"{counts.approved:,} {'approval' if counts.approved == 1 else 'approvals'}. "
                "Apply uses your confirmation setting.",
            )
        if counts.applied:
            return (
                "open_applied",
                "View applied",
                f"See applied files ({counts.applied:,}) in Activity. Undo needs saved backups.",
            )
        return "scan", "Scan changes", "No pipeline work is currently pending."

    def _emit_action(self) -> None:
        self.action_requested.emit(self._action_key)


def next_pipeline_action(counts: PipelineCounts) -> tuple[str, str, str]:
    """The one next best action: its key, the ribbon's button label and the reason (0.8.4).

    A new library's first step on Home (``home_workspace.first_step_for``) follows this rule.
    """

    return PipelineRibbon._next_action(counts)


__all__ = [
    "COMPACT_BELOW",
    "FULL_FROM",
    "PipelineCounts",
    "PipelineRibbon",
    "PipelineStageCard",
    "next_pipeline_action",
]
