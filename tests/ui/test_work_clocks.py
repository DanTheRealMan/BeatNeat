"""A slow step must still explain itself on its own page."""

from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace

from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from beatneat.ui.home_running import JobView, count_line, local_view
from beatneat.ui.operation_run_job import OperationRunJob
from beatneat.ui.review_progress import ReviewProgressLine
from beatneat.ui.window_jobs import WindowJob


def test_review_and_home_hold_the_last_count_while_the_service_is_quiet(qtbot: QtBot):
    review = ReviewProgressLine()
    qtbot.addWidget(review)
    review.start("Approving", "Saving decisions")
    review.set_progress(1, 4)
    before = review.text()
    qtbot.waitUntil(lambda: review.text() != before, timeout=2900)
    assert "1 of 4" in review.text() and "25%" in review.text()
    assert "Saving decisions" in review.text()
    review.finish()
    assert not review.text()
    job = WindowJob("identification", label="Looking up songs")
    job.progress.clock = lambda: 0.0
    job.begin(None)
    job.progress.report("Example")
    job.progress.clock = lambda: 19.0
    view = local_view(job)
    assert "Example" in view.detail and "19 seconds" in view.detail


def test_home_card_drops_a_stale_server_estimate():
    now = datetime.now(UTC)
    card = JobView(
        "run:one",
        "Library check",
        "running",
        where="server",
        done=3,
        total=8,
        eta_seconds=50,
        since=now,
    )
    line = count_line(card, now + timedelta(seconds=18))
    assert "3 of 8" in line and "18 seconds" in line and "left" not in line


def test_a_hung_status_read_cannot_hold_up_cancel(qtbot: QtBot):
    parent = QWidget()
    qtbot.addWidget(parent)
    entered, release, cancelled, ended = Event(), Event(), Event(), Event()

    class Service:
        operation_runs = SimpleNamespace(background=True, stop=lambda: None)

        def derived_writes_allowed(self):
            return True

        def get_operation_run(self, run_id, **options):
            if entered.is_set():
                release.wait(10)
                ended.set()
            entered.set()
            return {"run_id": run_id, "status": "running", "progress": {"done": 1, "total": 3}}

        def cancel_operation_run(self, run_id):
            cancelled.set()
            return {"run_id": run_id, "status": "cancelled"}

    follower = OperationRunJob(
        parent,
        Service,
        "plex.artists.audit",
        key="artists",
        label="Checking artists",
        poll_milliseconds=100,
    )
    try:
        assert follower.attach("a" * 32)
        qtbot.waitUntil(lambda: bool(follower.run) and follower._runner.busy)
        follower.cancel()
        qtbot.waitUntil(cancelled.is_set, timeout=1900)
        qtbot.waitUntil(lambda: follower.run.get("status") == "cancelled", timeout=1900)
    finally:
        release.set()
        qtbot.waitUntil(ended.is_set)
        qtbot.wait(100)
        follower.shutdown()
    assert follower.run["status"] == "cancelled"
