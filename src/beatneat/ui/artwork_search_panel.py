"""Compact graphical progress surface for live artwork discovery."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)


@dataclass(frozen=True, slots=True)
class ArtworkSearchStage:
    """One stable stage in the bounded artwork-search pipeline."""

    key: str
    label: str


ARTWORK_SEARCH_STAGES = (
    ArtworkSearchStage("prepare", "Prepare album query"),
    ArtworkSearchStage("providers", "Search trusted sources"),
    ArtworkSearchStage("previews", "Validate previews"),
    ArtworkSearchStage("ranking", "Rank best matches"),
)


class _StageRow(QFrame):
    """One color-independent stage row with a visual state marker."""

    def __init__(self, number: int, stage: ArtworkSearchStage, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("artworkSearchStageRow")
        self.setProperty("stageState", "waiting")
        self.setAccessibleName(f"Artwork search stage {number}: {stage.label}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(7, 3, 7, 3)
        layout.setSpacing(8)

        self.marker = QFrame(self)
        self.marker.setObjectName("artworkSearchStageMarker")
        self.marker.setProperty("stageState", "waiting")
        self.marker.setFixedSize(9, 9)
        layout.addWidget(self.marker)

        number_label = QLabel(str(number), self)
        number_label.setTextFormat(Qt.TextFormat.PlainText)
        number_label.setObjectName("artworkSearchStageNumber")
        number_label.setFixedWidth(14)
        layout.addWidget(number_label)

        label = QLabel(stage.label, self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setObjectName("artworkSearchStageLabel")
        layout.addWidget(label, 1)

        self.status = QLabel("Waiting", self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setObjectName("artworkSearchStageStatus")
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.status)

        # Dynamic-property repolishing can re-enter Qt's stylesheet engine when a
        # worker-finished signal updates every stage at once.  Defer and coalesce
        # that work so the signal handler can return before Qt recalculates styles.
        self._style_refresh = QTimer(self)
        self._style_refresh.setSingleShot(True)
        self._style_refresh.timeout.connect(self._refresh_style)

    def update_state(self, status: str, state: str) -> None:
        state_changed = self.property("stageState") != state
        self.status.setText(status)
        self.setProperty("stageState", state)
        self.marker.setProperty("stageState", state)
        self.setAccessibleDescription(f"{status}. State is {state}.")
        if state_changed and not self._style_refresh.isActive():
            self._style_refresh.start(0)

    def _refresh_style(self) -> None:
        for widget in (self, self.marker):
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)
            widget.update()


class ArtworkSearchProgressPanel(QFrame):
    """One modern live surface replacing separate queue and text-log widgets."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("artworkSearchProgressPanel")
        self.setAccessibleName("Live artwork search progress")
        self.setMinimumWidth(0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(6)

        heading = QHBoxLayout()
        heading.setSpacing(8)
        title = QLabel("Artwork search", self)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setObjectName("artworkSearchProgressTitle")
        heading.addWidget(title)
        heading.addStretch(1)
        self.candidate_count = QLabel("Idle", self)
        self.candidate_count.setTextFormat(Qt.TextFormat.PlainText)
        self.candidate_count.setObjectName("artworkSearchCandidateCount")
        heading.addWidget(self.candidate_count)
        self.elapsed = QLabel("0s", self)
        self.elapsed.setTextFormat(Qt.TextFormat.PlainText)
        self.elapsed.setObjectName("artworkSearchElapsed")
        self.elapsed.setAccessibleName("Artwork search elapsed time")
        heading.addWidget(self.elapsed)
        layout.addLayout(heading)

        self.progress = QProgressBar(self)
        self.progress.setObjectName("artworkSearchProgressBar")
        self.progress.setRange(0, len(ARTWORK_SEARCH_STAGES))
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        layout.addWidget(self.progress)

        self._rows = {
            stage.key: _StageRow(number, stage, self)
            for number, stage in enumerate(ARTWORK_SEARCH_STAGES, start=1)
        }
        for stage in ARTWORK_SEARCH_STAGES:
            layout.addWidget(self._rows[stage.key])

        self.detail = QLabel("Start a search to see source activity and validated previews.", self)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setObjectName("artworkSearchLiveDetail")
        self.detail.setAccessibleName("Current artwork search detail")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail)

        self._active_key: str | None = None
        self._candidate_total = 0

    @property
    def active_key(self) -> str | None:
        return self._active_key

    def begin(self, query: str) -> None:
        self._candidate_total = 0
        self.candidate_count.setText("Searching")
        self.elapsed.setText("0s")
        self.progress.setValue(0)
        for stage in ARTWORK_SEARCH_STAGES:
            self._rows[stage.key].update_state("Waiting", "waiting")
        self.set_stage("prepare", "Preparing", detail=f"Building an exact query for {query}.")

    def set_stage(self, key: str, status: str, *, detail: str | None = None) -> None:
        row = self._rows.get(key)
        if row is None:
            return
        normalized = status.casefold()
        state = (
            "complete"
            if normalized in {"completed", "succeeded", "found"}
            else "failed"
            if normalized == "failed"
            else "attention"
            if normalized in {"cancelled", "no match"}
            else "waiting"
            if normalized in {"waiting", "skipped"}
            else "active"
        )
        row.update_state(status, state)
        if state == "active":
            self._active_key = key
        elif self._active_key == key and state != "active":
            self._active_key = None
        completed = sum(
            self._rows[stage.key].property("stageState") == "complete"
            for stage in ARTWORK_SEARCH_STAGES
        )
        self.progress.setValue(completed)
        if detail:
            self.set_detail(detail)

    def set_detail(self, detail: str) -> None:
        clean = " ".join(detail.split())
        if clean:
            self.detail.setText(clean)
            self.detail.setToolTip(clean)

    def source_result(self, source: str, state: str, summary: str) -> None:
        state_label = state.replace("_", " ").title()
        self.set_detail(f"{source} · {state_label} · {summary}")

    def preview_discovered(self, count: int, source: str) -> None:
        self._candidate_total = max(0, count)
        label = "preview" if count == 1 else "previews"
        self.candidate_count.setText(f"{count} {label}")
        self.set_stage(
            "previews",
            "Validating",
            detail=(
                f"Validated {count} ranked {label}; the current leading result is from {source}."
            ),
        )

    def update_elapsed(self, seconds: int) -> None:
        self.elapsed.setText(f"{max(0, seconds)}s")
        active = self._active_key
        if active is None:
            return
        row = self._rows[active]
        base = {
            "prepare": "Preparing",
            "providers": "Searching",
            "previews": "Validating",
            "ranking": "Ranking",
        }[active]
        row.update_state(f"{base} · {max(0, seconds)}s", "active")

    def finish(self, status: str, *, candidate_count: int | None = None) -> None:
        if candidate_count is not None:
            self._candidate_total = max(0, candidate_count)
        if status == "Completed":
            for stage in ARTWORK_SEARCH_STAGES:
                self._rows[stage.key].update_state("Completed", "complete")
            self.progress.setValue(len(ARTWORK_SEARCH_STAGES))
            label = "candidate" if self._candidate_total == 1 else "candidates"
            self.candidate_count.setText(f"{self._candidate_total} {label}")
        elif self._active_key is not None:
            state = "failed" if status == "Failed" else "attention"
            self._rows[self._active_key].update_state(status, state)
        self._active_key = None
