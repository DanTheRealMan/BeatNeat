"""The same sample size, real prior work and no implicit change in what will run."""

from datetime import UTC, datetime, timedelta

import pytest
from PySide6.QtWidgets import QPushButton, QSpinBox, QTableWidget

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.main_window import MainWindow
from beatneat.ui.mood_page import MoodPage
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench


@pytest.mark.parametrize("page_type", [TempoKeyWorkbench, SoundSteps, LevelingWorkbench, MoodPage])
def test_large_write_preview_uses_the_first_fifty_only_when_chosen(qtbot, page_type):
    opts = {"title": "Mood", "help_topic": "mood"} if page_type is MoodPage else {}
    page = page_type(lambda: None, **opts)
    qtbot.addWidget(page)
    try:
        assert page._offers_pilot(1001)
        assert not page._offers_pilot(1000)
        assert page.pilot_box.isChecked() == (page_type is TempoKeyWorkbench)
        if page_type is TempoKeyWorkbench:
            for preference in (False, True):
                page.show_settings(UserSettings(tools_write_pilot_first=preference))
                assert page.pilot_box.isChecked() == preference
        choices = tuple(range(1001))
        page.pilot_box.setChecked(True)
        assert page._now(choices) == choices[:50]
        assert page._now(choices[:1000]) == choices[:1000]
        page.pilot_box.setChecked(False)
        assert page._now(choices) == choices
    finally:
        page.shutdown()


def record(sessions, key, index, count, seconds, **arguments):
    start = datetime(2026, 1, index, tzinfo=UTC)
    with sessions.begin() as session:
        repo = OperationRunRepository(session.connection())
        run_id = f"{index:032x}"
        repo.insert(
            run_id=run_id,
            operation=key,
            status="running",
            lane=None,
            transport="gui",
            arguments=arguments,
            items=[],
            owner=None,
            owner_process_id=None,
            now=start.isoformat(),
        )
        end = (start + timedelta(seconds=seconds)).isoformat()
        repo.update(
            run_id,
            now=end,
            status="completed",
            finished_at=end,
            progress={
                "done": count,
                "total": count,
                "elapsed_seconds": seconds,
                "unit": "position",
            },
        )


def test_settings_previews_six_tools_using_only_matching_completed_runs(qtbot, tmp_path):
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    sessions = service.session_factory
    try:
        record(sessions, "library.tempo_key.batch.measure", 1, 7, 15)
        record(sessions, "library.tempo_key.batch.measure", 2, 14, 60)
        record(
            sessions,
            "library.sound.check",
            3,
            26,
            90,
            request={"chain": {"steps": [{"step": "save"}]}},
        )
        record(
            sessions,
            "library.sound.check",
            4,
            98,
            19,
            request={"chain": {"steps": [{"step": "cut"}]}},
        )
        record(sessions, "library.leveling.measure", 5, 37, 42)
        record(sessions, "library.decode_verify.audit", 6, 61, 19, mode="all")
        record(sessions, "library.decode_verify.audit", 7, 73, 30, mode="stream_only")
        store = WorkflowActivityEventStore(sessions)
        for event, seconds in [("STARTED", 0), ("COMPLETED", 24)]:
            store.append(
                operation_id="a" * 32,
                operation_kind="research",
                event_type=event,
                source_path="52 selected Library files",
                message="Fingerprinting started" if not seconds else "Done",
                occurred_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds),
            )
        settings = UserSettings(nas_read_lanes=1)
        window = MainWindow(sessions, user_settings=settings)
        qtbot.addWidget(window)
        window.findChild(QPushButton, "batchPreview").click()
        table = window.findChild(QTableWidget, "batchComparison")
        count = window.findChild(QSpinBox, "batchTracks")
        count.setValue(300_000)
        assert table.rowCount() == 6
        qtbot.waitUntil(lambda: table.item(0, 3) is not None and "14" in table.item(0, 3).text())
        for row, done in enumerate([14, 26, 37, None, 52, 61]):
            assert table.item(row, 0).text() == "1"
            assert table.item(row, 1).text() == "50"
            assert table.item(row, 2).text().replace(",", "") == "299950"
            last = table.item(row, 3).text()
            if done is None:
                assert last.casefold() == "not measured yet"
            else:
                assert str(done) in last
            assert (table.item(row, 4).text().casefold() == "not measured yet") == (done is None)
        assert table.item(0, 3).text() == "14 · 0:01:00"
        count.setValue(1400)
        assert table.item(0, 4).text() == "1:40:00"
        count.setValue(1000)
        assert table.item(1, 1).text().replace(",", "") == "1000"
        assert table.item(1, 2).text() == "0"
        assert window.settings_form.settings_from_controls() == settings
        window.close()
    finally:
        service.close()


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_sample_and_explanation_are_in_the_chosen_language(language):
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import messages_settings as words
    from beatneat.ui import messages_tools_audio as audio
    from beatneat.ui.setting_details.appearance import batch_details

    english = audio.TOOL_MEASURE_PILOT(n=50)
    with using_catalog(load_catalog(language)):
        for key, message in vars(words).items():
            if key.startswith("BATCH_"):
                assert message() != message.text
        assert audio.TOOL_MEASURE_PILOT(n=50) != english
        assert words.BATCH_SCOPE() in batch_details(display=True).interactions


def test_local_decode_retains_only_the_timing_of_a_complete_check(qtbot):
    from tests.ui.test_v099k_decode_check import _idle, _page, _Service

    class Timed(_Service):
        def audit_decodes(self, **options):
            answer = super().audit_decodes(**options)
            return {**answer, "processed": 3, "elapsed_seconds": 6.5}

    service = Timed()
    page = _page(qtbot, service)
    service.release.set()
    assert page.last_batch is None
    page.start_button.click()
    _idle(qtbot, page)
    timing = page.last_batch
    assert timing and (timing.tracks, timing.seconds) == (3, 6.5)
    page.mode.set_value("stream_only")
    page.start_button.click()
    _idle(qtbot, page)
    assert page.last_batch is timing
    page.shutdown()
