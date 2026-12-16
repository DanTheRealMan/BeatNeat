"""Library workspace and pipeline-ribbon behavior tests."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QCoreApplication, QRect
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from beatneat.ui.library_workspace import PipelineCounts, PipelineRibbon
from beatneat.ui.pipeline_ribbon import COMPACT_BELOW, FULL_FROM


@pytest.mark.parametrize(
    ("counts", "current_stage", "button_text"),
    (
        (PipelineCounts(0, 0, 0, 0, 0, 0), 1, "Add folder"),
        (PipelineCounts(0, 0, 0, 0, 0, 2), 1, "Scan scope"),
        (PipelineCounts(12, 3, 0, 0, 0, 2), 2, "Fingerprint queue"),
        (PipelineCounts(12, 0, 4, 0, 0, 2), 3, "Identify queue"),
        (PipelineCounts(12, 0, 0, 2, 0, 2), 4, "Open Review"),
        (PipelineCounts(12, 0, 0, 0, 3, 2), 5, "Open approvals"),
        (PipelineCounts(12, 0, 0, 0, 0, 2, 4), 6, "View applied"),
        (PipelineCounts(12, 0, 0, 0, 0, 2), 1, "Scan changes"),
    ),
)
def test_pipeline_ribbon_derives_current_stage_and_next_action(
    qtbot: object,
    counts: PipelineCounts,
    current_stage: int,
    button_text: str,
) -> None:
    ribbon = PipelineRibbon()
    qtbot.addWidget(ribbon)

    ribbon.update_counts(counts)

    stages = [ribbon.findChild(QWidget, f"pipelineStage{number}") for number in range(1, 7)]
    assert all(stage is not None for stage in stages)
    active_states = [stage.property("stageState") for stage in stages]
    assert sum(state in {"current", "danger"} for state in active_states) == 1
    expected_state = "danger" if current_stage == 5 else "current"
    assert stages[current_stage - 1].property("stageState") == expected_state
    assert ribbon.findChild(QPushButton, "pipelineNextActionButton").text() == button_text


def test_pipeline_ribbon_emits_a_navigation_action_without_writing(qtbot: object) -> None:
    ribbon = PipelineRibbon()
    qtbot.addWidget(ribbon)
    ribbon.update_counts(PipelineCounts(8, 0, 0, 2, 0, 1))

    with qtbot.waitSignal(ribbon.action_requested, timeout=1000) as signal:
        ribbon.findChild(QPushButton, "pipelineNextActionButton").click()

    assert signal.args == ["open_review"]


def test_pipeline_ribbon_uses_one_compact_equal_height_for_every_card(
    qtbot: object,
) -> None:
    ribbon = PipelineRibbon()
    qtbot.addWidget(ribbon)
    # 0.8.36 (1A): the full ribbon from FULL_FROM wide (it is compact below COMPACT_BELOW).
    ribbon.resize(1400, 104)
    ribbon.show()
    qtbot.wait(0)

    cards = [ribbon.findChild(QWidget, f"pipelineStage{number}") for number in range(1, 7)]
    action = ribbon.findChild(QWidget, "pipelineNextActionPanel")

    assert all(card is not None for card in cards)
    assert action is not None
    stage_heights = {card.height() for card in cards}
    assert len(stage_heights) == 1
    assert next(iter(stage_heights)) <= 72
    library_group = ribbon.findChild(QWidget, "pipelineLibraryGroup")
    review_group = ribbon.findChild(QWidget, "pipelineReviewGroup")
    assert library_group is not None and review_group is not None
    assert action.height() == library_group.height() == review_group.height()
    captions = ribbon.findChildren(QLabel)
    group_captions = [label for label in captions if label.property("pipelineGroupCaption")]
    assert {label.text() for label in group_captions} == {
        "Library · Prepare",
        "Review · Decide & Apply",
    }
    assert all(label.height() <= 13 for label in group_captions)
    assert next(iter(stage_heights)) >= 68
    assert ribbon.height() == 104


def test_pipeline_ribbon_names_decision_stages_and_shows_direction_arrows(
    qtbot: object,
) -> None:
    ribbon = PipelineRibbon()
    qtbot.addWidget(ribbon)

    names = [
        ribbon.findChild(QLabel, f"pipelineStage{number}Name").text() for number in range(1, 7)
    ]
    arrows = [ribbon.findChild(QLabel, f"pipelineArrow{number}") for number in range(1, 6)]

    assert names == [
        "Scan",
        "Fingerprint",
        "Identify",
        "Review proposals",
        "Apply approved changes",
        "Applied",
    ]
    assert all(arrow is not None and not arrow.pixmap().isNull() for arrow in arrows)
    assert ribbon.findChild(QWidget, "pipelineLibraryGroup") is not None
    assert ribbon.findChild(QWidget, "pipelineReviewGroup") is not None
    assert all(
        not ribbon.findChild(QLabel, f"pipelineStage{number}Icon").pixmap().isNull()
        for number in range(1, 7)
    )


@pytest.mark.parametrize("stage", range(1, 7))
def test_each_pipeline_stage_is_a_clickable_navigation_button(qtbot: object, stage: int) -> None:
    ribbon = PipelineRibbon()
    qtbot.addWidget(ribbon)

    button = ribbon.findChild(QPushButton, f"pipelineStage{stage}")
    assert button is not None
    assert button.isEnabled()
    with qtbot.waitSignal(ribbon.stage_requested, timeout=1000) as signal:
        button.click()

    assert signal.args == [stage]
    assert button.property("stageState") == ("danger" if stage == 5 else "current")


def test_explicit_pipeline_stage_remains_highlighted_when_counts_refresh(qtbot: object) -> None:
    ribbon = PipelineRibbon()
    qtbot.addWidget(ribbon)
    apply_stage = ribbon.findChild(QPushButton, "pipelineStage5")

    apply_stage.click()
    ribbon.update_counts(PipelineCounts(20, 4, 0, 0, 0, 1))

    assert apply_stage.property("stageState") == "danger"
    assert ribbon.findChild(QPushButton, "pipelineStage2").property("stageState") not in {
        "current",
        "danger",
    }


@pytest.mark.parametrize("compact", (True, False))
def test_pipeline_ribbon_applies_all_form_changes_before_relaying_out_the_window(
    qtbot: object, compact: bool
) -> None:
    class RecordingLayout(QVBoxLayout):
        passes = 0

        def setGeometry(self, rect: QRect) -> None:
            self.passes += 1
            super().setGeometry(rect)

    window = QWidget()
    qtbot.addWidget(window)
    layout = RecordingLayout(window)
    ribbon = PipelineRibbon()
    layout.addWidget(ribbon)
    remaining_page = QWidget()
    layout.addWidget(remaining_page, 1)
    layout.setContentsMargins(0, 0, 0, 0)
    # Both forms are stable in the hysteresis band.
    window.resize((COMPACT_BELOW + FULL_FROM) // 2, 600)
    window.show()
    qtbot.waitExposed(window)
    ribbon.set_compact(not compact)
    QCoreApplication.sendPostedEvents()
    before = remaining_page.height()
    layout.passes = 0

    ribbon.set_compact(compact)
    QCoreApplication.sendPostedEvents()

    assert ribbon.compact is compact
    assert remaining_page.height() - before == (40 if compact else -40)
    assert layout.passes == 1
