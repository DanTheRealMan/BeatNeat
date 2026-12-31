"""Home and Library use the same facts, including when a trend read arrives late."""

from datetime import UTC, datetime
from time import perf_counter

import pytest

from beatneat.application.home_overview import HomeOverview
from beatneat.application.library_analytics import HealthShare, HomeHealth
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.ui.home_workspace import HomeWorkspace, RunningJob, next_step_for
from beatneat.ui.pipeline_ribbon import PipelineCounts


@pytest.mark.parametrize("size", [161, 300_000])
def test_late_snapshot_cannot_replace_current_pipeline_counts(qtbot, size):
    home = HomeWorkspace()
    qtbot.addWidget(home)
    then = HomeHealth(
        datetime.now(UTC),
        size,
        (
            HealthShare("identified", "Identified", 0, size),
            HealthShare("fingerprinted", "Fingerprinted", 2, size),
        ),
        (),
        (),
    )
    for total, ready, found, approved, applied in (
        (size, 0, 0, 0, 0),
        (size, size - 10, 0, 0, 0),
        (size, size - 10, size - 83, 1, 0),
        (size, size - 10, size - 83, 0, 1),
        (size, size - 10, size - 83, 1, 0),
        (size - 1, size - 11, size - 84, 0, 0),
    ):
        start = perf_counter()
        home.set_pipeline_counts(
            PipelineCounts(
                total,
                total - ready,
                ready - found,
                0,
                approved,
                1,
                applied=applied,
                fingerprint_ready=ready,
                identified=found,
            )
        )
        now = datetime.now(UTC)
        home.set_library_status(HomeOverview(LibraryStatusCounts(size, 2, 1, now), (), now))
        home._figures.set_health(then)
        assert home._figures._cards["library"].figure.text() == f"{total:,}"
        assert f"{total:,} tracks" in home.status_label.text()
        home.health_panel.set_health(then)
        table = home.health_panel.table
        rows = {table.item(i, 0).text(): table.item(i, 1).text() for i in range(table.rowCount())}
        assert f"({ready:,} of {total:,})" in rows["Fingerprinted"]
        assert f"({found:,} of {total:,})" in rows["Identified"]
        for name, n in (("fingerprinted", ready), ("identified", found)):
            card = home._figures._cards[name]
            assert card.bar.value() == round(n * 1000 / total)
            assert card.detail.text() == f"{n:,} of {total:,}"
        assert perf_counter() - start < 2


def test_home_keeps_one_action_while_busy_and_prioritises_review(qtbot):
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.set_pipeline_counts(PipelineCounts(161, 10, 73, 69, 0, 1))
    assert home.next_step.action == "open_review"
    assert not home._first_steps.isHidden()
    assert home.running_panel.step_card.isHidden()
    home.set_running_jobs([RunningJob("Scanning", "5 of 161", key="scan")])
    assert home.next_step.action == "progress"
    assert "5 of 161" in home.next_step_detail.text()
    home.set_running_jobs([RunningJob("Processing", key="library_processing")])
    home.set_processing_detail("Deep Research · 0:35 for this step")
    assert "0:35 for this step" in home.next_step_detail.text()
    home.set_running_jobs([])
    assert home.next_step.action == "open_review"
    assert next_step_for(PipelineCounts(161, 0, 0, 0, 0, 1, attention=4)).action != "done"
