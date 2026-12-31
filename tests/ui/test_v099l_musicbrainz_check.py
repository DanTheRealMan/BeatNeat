"""Check matched tracks against MusicBrainz, a page in Tools since 0.9.9: the Tools entry, the
counts and the estimate, how old a match must be, and a check that goes on when the page is left:
start, leave, come back, Pause, Continue and Start over; what it found and the way to Review; a
status poll never disables the controls. Over a fake service (no network, no file)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QStackedWidget, QWidget

from beatneat.automation.musicbrainz_recheck_runs import RECHECK_START
from beatneat.ui.musicbrainz_recheck_page import (
    MusicBrainzRecheckPage,
    age_text,
    overview_text,
    run_text,
)
from beatneat.ui.operation_run_job import OperationRunJob
from beatneat.ui.tool_catalog import TOOLS_BY_KEY, tool_steps
from beatneat.ui.tool_run import READ_ONLY_STEP_NAMES
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE

_RUN = "r" * 32
_LIBRARY = {
    "run_id": None,
    "status": None,
    "match_age": "90_days",
    "lookups_enabled": True,
    "destination": {"service": "musicbrainz.org", "requests_per_second": 1.0},
    "library": {"matched_count": 1234, "due_count": 456},
}
# A finished check: 23 proposals of which two are decided, and three recordings that are gone.
_FOUND = {
    **_LIBRARY,
    "run_id": _RUN,
    "status": "completed",
    "finished_at": "",  # _two_hours_ago
    "counts": {
        "matched_count": 1234,
        "due_count": 456,
        "checked_count": 456,
        "proposed_count": 23,
        "unchanged_count": 420,
        "outcomes": {
            "proposed": 23,
            "unchanged": 420,
            "offered_before": 1,
            "no_match_data": 4,
            "in_review": 2,
            "research_running": 1,
            "source_changed": 2,
            "recording_merged": 2,
            "not_found": 1,
        },
    },
    "waiting_count": 21,
    "changed_fields": [
        {
            "field": "title",
            "tracks": 15,
            "example": {
                "path": "C:/Library/a.mp3",
                "current": "Lantern song",
                "proposed": "Lantern Song",
            },
        },
        {
            "field": "date",
            "tracks": 9,
            "example": {
                "path": "C:/Library/b.mp3",
                "current": "2004",
                "proposed": "2004-03-08",
            },
        },
    ],
    "replaced_recordings": {
        "count": 3,
        "paths": ["C:/Library/x.mp3", "C:/Library/y.mp3", "C:/Library/z.mp3"],
    },
}


@pytest.fixture(autouse=True)
def _two_hours_ago(monkeypatch: pytest.MonkeyPatch) -> None:
    """Counted from the test, not from the loading of this file: a long run is an hour later."""

    ended = datetime.now(UTC) - timedelta(hours=2, minutes=5)
    monkeypatch.setitem(_FOUND, "finished_at", ended.isoformat())


class _Runs:
    background = False
    stops = 0

    def stop(self) -> None:
        self.stops += 1


class FakeService:
    """The run calls of ``OperationRunJob``: one check that runs until it is paused."""

    def __init__(self) -> None:
        self.operation_runs = _Runs()
        self.calls: list[str] = []
        self.run: dict[str, Any] = {}

    def derived_writes_allowed(self) -> bool:
        return True

    def set_run(self, status: str, **controls: bool) -> dict[str, Any]:
        self.run = {
            "run_id": _RUN,
            "operation": RECHECK_START,
            "status": status,
            "progress": {"done": 45, "total": 456, "percent": 10.0, "eta_seconds": 120.0},
            "controls": {"pause": False, "cancel": False, "resume": False, **controls},
        }
        return dict(self.run)

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        self.calls.append(f"submit {operation} {arguments}")
        return self.set_run("running", pause=True, cancel=True)

    def get_operation_run(self, run_id: str, *, items_limit: int) -> dict[str, Any]:
        self.calls.append("get")
        return dict(self.run)

    def pause_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append("pause")
        return self.set_run("paused", cancel=True, resume=True)

    def resume_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append("resume")
        return self.set_run("running", pause=True, cancel=True)

    def cancel_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append("cancel")
        return self.set_run("cancelled", resume=True)


class _Call(QObject):
    """``OperationCall`` with canned status answers, delivered at once."""

    succeeded = Signal(str, object)
    failed = Signal(str, str)
    busy_changed = Signal(bool)

    def __init__(self, answer: dict[str, Any]) -> None:
        super().__init__()
        self.answer = answer
        self.calls: list[dict[str, Any]] = []
        self.busy = False

    def call(self, operation: str, arguments: dict[str, Any]) -> bool:
        self.calls.append(dict(arguments))
        self.succeeded.emit(operation, dict(self.answer))
        return True


def _page(
    qtbot: Any, job: OperationRunJob, counts: _Call, proposals: _Call, **choices: Any
) -> MusicBrainzRecheckPage:
    page = MusicBrainzRecheckPage(
        job,
        counts,  # type: ignore[arg-type]
        proposals,  # type: ignore[arg-type]
        choices.pop("paths", _Call({})),
        **choices,
    )
    qtbot.addWidget(page)
    page.resize(1000, 700)
    return page


def _job(service: FakeService) -> OperationRunJob:
    return OperationRunJob(
        None,  # type: ignore[arg-type]
        lambda: service,  # type: ignore[arg-type,return-value]
        RECHECK_START,
        key="musicbrainz_recheck",
        label="Checking matched tracks against MusicBrainz",
    )


def test_the_tool_is_listed_as_a_read_only_tag_tool_with_its_own_help() -> None:
    from beatneat.ui.help_topics import help_topic

    entry = TOOLS_BY_KEY["musicbrainz_recheck"]
    assert entry.name == "Check matched tracks against MusicBrainz"
    assert entry.group == "tags" and entry.opens == "page" and entry.writes is False
    assert tool_steps("musicbrainz_recheck") == READ_ONLY_STEP_NAMES
    assert help_topic(entry.help_topic).topic_id == "musicbrainz-recheck"


def test_the_overview_estimate_and_run_sentences_are_plain() -> None:
    assert overview_text(_LIBRARY) == (
        "1,234 tracks are matched to MusicBrainz; 456 are due (matches older than 90 days). "
        "Requests go to musicbrainz.org at 1 request per second: about 8 min."
    )
    mirror = {**_LIBRARY, "destination": {"service": "mirror", "requests_per_second": 10}}
    assert "your MusicBrainz mirror at 10 requests per second: less than a minute" in (
        overview_text(mirror)
    )
    assert run_text({"status": None}) == "No check has run yet."
    assert run_text(
        {
            "status": "paused",
            "stop_reason": "musicbrainz_unavailable",
            "result": {"checked_count": 3, "due_count": 9, "proposed_count": 1},
        }
    ) == (
        "MusicBrainz is not answering, so the check paused. Continue when it answers again. "
        "Checked 3 of 9; 1 proposal waits in Review."
    )
    # Stop keeps the run for Continue (paused, stop_reason stopped): it says stopped.
    assert run_text({"status": "paused", "stop_reason": "stopped"}) == (
        "The check was stopped. Continue checks the tracks left."
    )
    # The run paused itself because its writer went (a closing window, a writer change).
    assert run_text({"status": "paused", "stop_reason": "writer_unavailable"}) == (
        "The check paused because the write access changed. Continue goes on with the tracks left."
    )


@pytest.mark.parametrize(
    ("matched", "title"),
    [
        (0, "None of the selected tracks has a match to check"),
        (2, "No match is old enough to check now. To check anyway, choose newer matches above."),
    ],
)
def test_check_explains_an_empty_selection_result(qtbot: Any, matched: int, title: str) -> None:
    paths = (Path("M:/Music/First.mp3"), Path("M:/Music/Third.mp3"))
    counts = _Call(_LIBRARY)

    class NothingDue(FakeService):
        def submit_operation_run(
            self, operation: str, arguments: dict[str, Any], *, transport: str
        ) -> dict[str, Any]:
            self.set_run("completed")
            self.run.update(arguments=arguments, progress={"done": 0, "total": 0})
            return self.run

    job = _job(NothingDue())
    page = _page(qtbot, job, counts, _Call({"run_id": _RUN, "items": []}))
    page.open_selection(paths)
    page.show()
    qtbot.waitUntil(lambda: page.start_button.isEnabled())
    counts.answer = {
        **_LIBRARY,
        "run_id": _RUN,
        "status": "completed",
        "counts": {"checked_count": 0, "matched_count": matched, "due_count": 0},
    }
    with qtbot.waitSignal(job.finished):
        qtbot.mouseClick(page.start_button, Qt.MouseButton.LeftButton)
    assert job.run["arguments"]["scope"] == {"paths": [str(path) for path in paths]}
    assert page.card.isVisible()
    assert page.card.title_label.text() == title
    assert page.steps.partial == {PAGE_CHECK}
    assert not page.card.open_button.isVisible()
    page.open_selection(paths[:1])
    assert not page.card.isVisible()


def test_the_check_goes_on_when_the_page_is_left_and_coming_back_shows_it(qtbot: Any) -> None:
    service = FakeService()
    job = _job(service)
    counts = _Call(_LIBRARY)
    proposals = _Call({"run_id": _RUN, "items": [{"path": "C:/Library/a.mp3"}]})
    pages = QStackedWidget()
    qtbot.addWidget(pages)
    page = _page(qtbot, job, counts, proposals)
    pages.addWidget(page)
    page.pages = pages  # type: ignore[attr-defined]  # its owner stays as long as the page
    pages.addWidget(QWidget())
    pages.show()
    qtbot.waitUntil(lambda: page.start_button.isEnabled(), timeout=5_000)
    assert "1,234 tracks are matched" in page.summary.note_label.text()
    assert page.summary.headline_label.text() == "456 tracks are due for a check"
    assert page.start_button.text() == "Check 456 tracks"
    assert page.steps.current == PAGE_SCOPE
    assert page.steps.names == ("Scope", "Check", "Review")
    assert page.run_line.isHidden() and page.card.isHidden() and page.outcome.isHidden()

    page.start_button.click()
    qtbot.waitUntil(lambda: page.pause_button.isEnabled(), timeout=5_000)
    assert service.calls[0] == f"submit {RECHECK_START} {{'scope': {{'library': True}}}}"
    assert page.steps.current == PAGE_CHECK
    assert page.run_line.progress_bar.value() == 10
    assert page.summary.isHidden() and not page.age.isEnabled()
    # It says where the check runs and that leaving is fine.
    assert page.run_line.note_label.text() == (
        "It runs in this window. You can leave this page; the check goes on. Closing BeatNeat "
        "pauses it."
    )

    # Another page: the check (its job, which Home lists) runs on.
    pages.setCurrentIndex(1)
    assert job.active and job.run["status"] == "running"
    qtbot.waitUntil(lambda: "get" in service.calls, timeout=5_000)

    # Back again it shows the running check; a status poll never disables Pause.
    pages.setCurrentIndex(0)
    assert page.pause_button.isEnabled() and page.run_line.isVisible()
    job.poll()
    assert not job.command_pending
    assert page.pause_button.isEnabled()
    changed: list[object] = []
    page.proposals_changed.connect(changed.append)
    page.pause_button.click()
    qtbot.waitUntil(lambda: page.continue_button.isEnabled(), timeout=5_000)
    assert "pause" in service.calls
    assert job.run["status"] == "paused"
    assert page.run_line.title_label.text() == "Paused at 45 of 456"
    # The pause ended the segment: Review gets the new proposals, and the counts are read again.
    assert proposals.calls[-1]["proposed_only"] is True
    assert proposals.calls[-1]["include_library"] is False
    assert changed and str(changed[-1][0]).endswith("a.mp3")  # type: ignore[index]
    # A paused check can also start over, beside Continue.
    assert page.start_button.text() == "Start over…" and page.start_button.isVisible()
    assert page.start_button.property("kind") != "primary"

    def resume_with_empty_poll(run_id: str) -> dict[str, Any]:
        service.calls.append("resume")
        return {
            **service.set_run("running", pause=True, cancel=True),
            "progress": {"done": 0, "total": 456, "percent": 0},
        }

    service.resume_operation_run = resume_with_empty_poll
    page.continue_button.click()
    qtbot.waitUntil(lambda: page.pause_button.isEnabled(), timeout=5_000)
    assert service.calls.count("resume") == 1
    assert page.run_line.progress_bar.value() == 10
    job.shutdown()
    page.shutdown()


def test_a_check_an_earlier_session_left_paused_is_followed_and_continued(qtbot: Any) -> None:
    service = FakeService()
    service.set_run("paused", cancel=True, resume=True)
    service.run["stop_reason"] = "musicbrainz_unavailable"
    job = _job(service)
    counts = _Call(
        {
            **_LIBRARY,
            "run_id": _RUN,
            "status": "paused",
            "counts": {"checked_count": 45, "due_count": 456, "proposed_count": 3},
            "waiting_count": 3,
        }
    )
    page = _page(qtbot, job, counts, _Call({"run_id": _RUN, "items": []}))
    page.show()
    qtbot.waitUntil(lambda: page.continue_button.isEnabled(), timeout=5_000)
    assert job.run["run_id"] == _RUN
    assert "MusicBrainz is not answering" in page.run_line.note_label.text()
    assert page.card.title_label.text() == "3 proposals wait in Review"
    page.continue_button.click()
    qtbot.waitUntil(lambda: "resume" in service.calls, timeout=5_000)
    job.shutdown()
    page.shutdown()


def test_a_paused_check_says_which_age_it_goes_on_with(qtbot: Any) -> None:
    """The tracks of a check are chosen when it starts: a new choice of the age is for the next
    one, and Continue must not look as if it used it."""

    service = FakeService()
    service.set_run("paused", cancel=True, resume=True)
    service.run["arguments"] = {"scope": {"library": True}, "_match_age": "90_days"}
    job = _job(service)
    counts = _Call({**_LIBRARY, "run_id": _RUN, "status": "paused"})
    page = _page(qtbot, job, counts, _Call({}))
    page.show()
    qtbot.waitUntil(page.continue_button.isEnabled, timeout=5_000)
    assert "started with" not in page.run_line.note_label.text()
    counts.answer = {**counts.answer, "match_age": "30_days"}
    page.refresh_counts()
    assert (
        "Continue goes on with the choice it was started with (matches older than 90 days); "
        "Start over uses the new one."
    ) in page.run_line.note_label.text()
    assert page.steps.fact(PAGE_SCOPE) == "Matches older than 90 days"
    assert page.age.currentText() == "Matches older than 30 days"
    job.shutdown()
    page.shutdown()


@pytest.mark.parametrize("answer", ["start_over", None])
def test_start_over_asks_first_then_cancels_and_starts_anew(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, answer: str | None
) -> None:
    service = FakeService()
    service.set_run("paused", cancel=True, resume=True)
    job = _job(service)
    page = _page(qtbot, job, _Call({**_LIBRARY, "run_id": _RUN, "status": "paused"}), _Call({}))
    page.show()
    qtbot.waitUntil(lambda: page.start_button.text() == "Start over…", timeout=5_000)
    qtbot.waitUntil(page.start_button.isEnabled, timeout=5_000)
    monkeypatch.setattr("beatneat.ui.job_choices.start_choice", lambda *_a, **_k: answer)

    def cancelled(run_id: str) -> dict[str, Any]:
        service.calls.append("cancel")
        return service.set_run("cancelled")

    monkeypatch.setattr(service, "cancel_operation_run", cancelled)
    page.start_button.click()
    if answer is None:
        qtbot.wait(50)
        assert not {"cancel", "resume"} & set(service.calls)
    else:
        qtbot.waitUntil(
            lambda: any(call.startswith("submit") for call in service.calls), timeout=5_000
        )
        assert service.calls.index("cancel") < len(service.calls) - 1
        qtbot.waitUntil(page.pause_button.isEnabled, timeout=5_000)
    job.shutdown()
    page.shutdown()


def test_every_match_after_a_run_says_what_another_check_would_cover(qtbot: Any) -> None:
    data = {
        **_FOUND,
        "match_age": "every_match",
        "library": {**_FOUND["library"], "due_count": 1234},
    }
    page = _page(qtbot, _job(FakeService()), _Call(data), _Call({}))
    page.show()
    assert "again" in page.summary.headline_label.text().lower()
    assert "447" in page.card.note_label.text() and "447" in page.steps.facts[PAGE_CHECK].text()
    page.shutdown()


def test_existing_proposals_wait_separately_from_new_ones(qtbot: Any) -> None:
    status = {
        **_FOUND,
        "counts": {**_FOUND["counts"], "proposed_count": 0},
        "waiting_count": 2,
    }
    items = [{"path": f"M:/Songs/{i}.mp3", "waiting": True} for i in range(2)]
    paths = _Call({"run_id": _RUN, "items": items})
    page = _page(qtbot, _job(FakeService()), _Call(status), _Call({}), paths=paths)
    page.show()
    opened = []
    page.open_review.connect(opened.append)
    page.card.open_button.click()
    assert len(opened[0]) == 2
    assert page.card.title_label.text() == "2 proposals wait in Review"
    assert page.steps.fact(PAGE_REVIEW) == "0 new proposals"


def test_the_result_says_what_waits_in_review_and_opens_exactly_that(qtbot: Any) -> None:
    # Two of the 23 proposals are decided: Review opens the 21 that wait.
    items = [{"path": f"C:/Library/{i}.mp3", "waiting": i not in {3, 8}} for i in range(23)]
    paths = _Call({"run_id": _RUN, "items": items})
    page = _page(qtbot, _job(FakeService()), _Call(_FOUND), _Call({}), paths=paths)
    page.show()
    card = page.card
    # Some of the tracks could not be compared: the Check step is not a finished one.
    assert card.isVisible() and page.steps.current == PAGE_REVIEW
    assert page.steps.partial == {PAGE_CHECK}
    assert card.title_label.text() == "21 proposals wait in Review"
    # Nine reached the job but not a comparison, including the three already in Review.
    assert card.note_label.text() == (
        "Checked 447 of 1,234 matched tracks · 2 h ago · 420 unchanged · no file changed"
    )
    assert card.table_text() == [
        ["What changed", "Tracks", "For example"],
        ["Titles", "15", "Lantern song → Lantern Song"],
        ["Release dates", "9", "2004 → 2004-03-08"],
    ]
    # Every other track is accounted for: 23 + 420 + 1 + 4 + 3 + 2 + 3 = 456.
    assert card.left_label.text() == (
        "1 has only changes that were proposed before. "
        "4 were read for the first time; the next check compares them. "
        "3 already wait in Review or are being researched. "
        "2 changed or were not available during the check."
    )
    assert "3 recordings were merged or removed" in page.replaced.message_label.text()
    researched: list[object] = []
    page.research_requested.connect(researched.append)
    assert page.replaced.buttons[0].text() == "Research 3 tracks"
    page.replaced.buttons[0].click()
    assert [path.name for path in researched[0]] == ["x.mp3", "y.mp3", "z.mp3"]  # type: ignore[attr-defined]

    # One main button: the proposals. A new check stays possible.
    assert card.open_button.text() == "Open 21 in Review"
    assert card.open_button.property("kind") == "primary"
    assert page.start_button.isVisible() and page.start_button.property("kind") != "primary"
    opened: list[object] = []
    page.open_review.connect(opened.append)
    card.open_button.click()
    assert len(opened[0]) == 21  # type: ignore[arg-type]
    assert not {Path("C:/Library/3.mp3"), Path("C:/Library/8.mp3")} & set(opened[0])  # type: ignore[call-overload]
    assert paths.calls == [
        {
            "run_id": _RUN,
            "proposed_only": True,
            "include_library": False,
            "offset": 0,
            "limit": 256,
        }
    ]
    page.shutdown()


@pytest.mark.parametrize(
    ("proposed", "unchanged", "title"),
    [
        (23, 420, "All 23 proposals are decided"),
        (0, 456, "MusicBrainz has nothing new for these tracks"),
        # Some could not be compared (read for the first time, no usable answer).
        (0, 420, "No new proposals"),
        (0, 0, "No new proposals"),
    ],
)
def test_nothing_left_to_decide_offers_the_next_check(
    qtbot: Any, proposed: int, unchanged: int, title: str
) -> None:
    counts: Any = _FOUND["counts"]
    outcomes = {"unchanged": 456} if unchanged == 456 else counts["outcomes"]
    status = {
        **_FOUND,
        "waiting_count": 0,
        "counts": {
            **counts,
            "proposed_count": proposed,
            "unchanged_count": unchanged,
            "outcomes": outcomes,
        },
        "replaced_recordings": {"count": 0, "paths": []},
    }
    page = _page(qtbot, _job(FakeService()), _Call(status), _Call({}))
    page.show()
    assert page.card.title_label.text() == title
    assert page.steps.current == PAGE_REVIEW
    assert page.steps.partial == (set() if unchanged == 456 else {PAGE_CHECK})
    assert page.card.open_button.isHidden() and page.replaced.isHidden()
    assert page.start_button.property("kind") == "primary"
    page.shutdown()


def test_more_proposals_than_a_page_are_all_opened(qtbot: Any) -> None:
    class Pages(_Call):
        def call(self, operation: str, arguments: dict[str, Any]) -> bool:
            first = arguments["offset"]
            self.answer = {
                "run_id": _RUN,
                "items": [
                    {"path": f"C:/Library/{i}.mp3", "waiting": i % 2 == 0}
                    for i in range(first, min(first + 256, 600))
                ],
            }
            return super().call(operation, arguments)

    pages = Pages({})
    page = _page(qtbot, _job(FakeService()), _Call(_FOUND), _Call({}), paths=pages)
    page.show()
    opened: list[Any] = []
    page.open_review.connect(opened.append)
    page.card.open_button.click()
    qtbot.waitUntil(lambda: bool(opened), timeout=5_000)
    assert [call["offset"] for call in pages.calls] == [0, 256, 512]
    assert len(set(opened[0])) == 300
    page.shutdown()


def test_proposals_decided_meanwhile_open_nothing_and_are_counted_again(qtbot: Any) -> None:
    paths = _Call({"run_id": _RUN, "items": [{"path": "C:/Library/a.mp3", "waiting": False}]})
    counts = _Call(_FOUND)
    page = _page(qtbot, _job(FakeService()), counts, _Call({}), paths=paths)
    page.show()
    opened: list[Any] = []
    page.open_review.connect(opened.append)
    counts.answer = {**_FOUND, "waiting_count": 0}
    page.card.open_button.click()
    assert opened == []
    assert page.card.title_label.text() == "All 23 proposals are decided"
    page.shutdown()


def test_a_newer_check_that_ended_elsewhere_shows_its_result(qtbot: Any) -> None:
    job = _job(FakeService())
    counts = _Call(_LIBRARY)
    page = _page(qtbot, job, counts, _Call({}))
    page.show()
    job.run = {"run_id": "a" * 32, "status": "completed"}
    page._show_job()
    # Its own check ended a moment ago: the counts of the one before are no result.
    page._status = {**_FOUND, "run_id": "0" * 32}
    page._show_job()
    assert page.card.isHidden()
    counts.answer = {**_FOUND, "run_id": "b" * 32}
    page.refresh_counts()
    assert page.card.isVisible()
    assert page.card.title_label.text() == "21 proposals wait in Review"
    page.shutdown()


def test_a_server_that_stopped_leaves_its_check_to_continue(qtbot: Any) -> None:
    """ "Try again" started a new check over the same tracks."""

    service = FakeService()
    job = _job(service)
    job._timer.setInterval(20)
    counts = _Call(_LIBRARY)
    page = _page(qtbot, job, counts, _Call({}))
    page.show()
    page.start_button.click()
    qtbot.waitUntil(lambda: job.run.get("status") == "running", timeout=5_000)
    answer = service.get_operation_run
    broken = [True]

    def get(run_id: str, *, items_limit: int) -> dict[str, Any]:
        if broken[0]:
            raise RuntimeError("The local background server stopped answering.")
        return answer(run_id, items_limit=items_limit)

    service.get_operation_run = get  # type: ignore[method-assign]
    qtbot.waitUntil(lambda: bool(job.error), timeout=5_000)
    assert page.outcome.buttons[0].text() == "Try again"
    # Still away: the check is not forgotten.
    page.outcome.buttons[0].click()
    qtbot.waitUntil(lambda: bool(job.error) and not job.active, timeout=5_000)
    broken[0] = False
    service.set_run("interrupted", resume=True)
    service.calls.clear()
    page.outcome.buttons[0].click()
    qtbot.waitUntil(page.continue_button.isEnabled, timeout=5_000)
    assert service.calls == ["get"]
    assert page.outcome.isHidden()
    assert page.start_button.text() == "Start over…"
    page.continue_button.click()
    qtbot.waitUntil(lambda: "resume" in service.calls, timeout=5_000)
    job.shutdown()
    page.shutdown()


def test_proposals_that_could_not_be_read_are_said_not_opened_as_none(qtbot: Any) -> None:
    class Silent(_Call):
        def call(self, operation: str, arguments: dict[str, Any]) -> bool:
            self.calls.append(dict(arguments))
            self.failed.emit(operation, "The background server does not answer.")
            return True

    paths = Silent({})
    page = _page(qtbot, _job(FakeService()), _Call(_FOUND), _Call({}), paths=paths)
    page.show()
    opened: list[Any] = []
    page.open_review.connect(opened.append)
    page.card.open_button.click()
    assert opened == []
    assert page.outcome.message_label.text() == (
        "The results could not be read. The background server does not answer."
    )
    assert page.card.open_button.isEnabled()
    page.outcome.buttons[0].click()
    assert len(paths.calls) == 2
    page.shutdown()


def test_the_age_is_saved_and_the_tracks_are_counted_again(qtbot: Any) -> None:
    saved: list[str] = []
    counts = _Call(_LIBRARY)

    def save(value: str, answer: Any) -> None:
        saved.append(value)
        counts.answer = {
            **_LIBRARY,
            "match_age": value,
            "library": {"matched_count": 1234, "due_count": 1200},
        }
        answer(None)

    page = _page(qtbot, _job(FakeService()), counts, _Call({}), save_age=save)
    page.show()
    assert page.age.currentText() == "Matches older than 90 days"
    assert page.steps.fact(PAGE_SCOPE) == "Matches older than 90 days"
    # By keyboard: the drop-down has the focus and Down chooses the next one.
    page.age.setFocus()
    qtbot.keyClick(page.age, Qt.Key.Key_Down)
    page.age.activated.emit(page.age.currentIndex())
    assert saved == ["180_days"]
    assert page.age.currentText() == "Matches older than 180 days"
    assert page.start_button.text() == "Check 1,200 tracks"
    assert age_text("every_match") == "Every match"
    page.shutdown()


@pytest.mark.parametrize("problem", ["", "The Library database is busy."])
def test_an_age_that_was_not_saved_goes_back(qtbot: Any, problem: str) -> None:
    page = _page(
        qtbot,
        _job(FakeService()),
        _Call(_LIBRARY),
        _Call({}),
        save_age=lambda _value, answer: answer(problem),
    )
    page.show()
    page.choose_age("30_days")
    assert page.age.currentData() == "90_days"
    # Refused with a question (""): the question said it. Else the card says why.
    assert page.outcome.isVisible() is bool(problem)
    assert problem in page.outcome.message_label.text()
    page.shutdown()


@pytest.mark.parametrize(
    ("change", "headline"),
    [
        (
            {"library": {"matched_count": 0, "due_count": 0}},
            "No track is matched to MusicBrainz yet",
        ),
        (
            {"library": {"matched_count": 9, "due_count": 0}},
            "No match is old enough to check now. To check anyway, choose newer matches above.",
        ),
    ],
)
def test_nothing_to_check_says_why(qtbot: Any, change: dict[str, Any], headline: str) -> None:
    page = _page(qtbot, _job(FakeService()), _Call({**_LIBRARY, **change}), _Call({}))
    page.show()
    assert page.summary.headline_label.text() == headline
    assert not page.start_button.isEnabled()
    page.shutdown()


def test_lookups_that_are_off_lead_to_settings(qtbot: Any) -> None:
    page = _page(
        qtbot, _job(FakeService()), _Call({**_LIBRARY, "lookups_enabled": False}), _Call({})
    )
    page.show()
    assert not page.start_button.isEnabled()
    assert page.outcome.message_label.text().startswith("Turn on online lookups")
    asked: list[bool] = []
    page.settings_requested.connect(lambda: asked.append(True))
    page.outcome.buttons[0].click()
    assert asked == [True]
    page.shutdown()


def test_counts_that_cannot_be_read_can_be_tried_again(qtbot: Any) -> None:
    class Failing(_Call):
        def call(self, operation: str, arguments: dict[str, Any]) -> bool:
            if len(self.calls) == 0:
                self.calls.append(dict(arguments))
                self.failed.emit(operation, "The Library database is busy.")
                return True
            return super().call(operation, arguments)

    counts = Failing(_LIBRARY)
    page = _page(qtbot, _job(FakeService()), counts, _Call({}))
    page.show()
    assert page.outcome.tone == "danger"
    assert page.outcome.message_label.text() == (
        "The matched tracks could not be counted: The Library database is busy. "
        "Trying again in 15 seconds."
    )
    assert page.summary.isHidden() and page.age.currentText() == ""
    page.outcome.buttons[0].click()
    assert page.outcome.isHidden() and page.start_button.isEnabled()
    page.shutdown()


def test_a_cancelled_check_says_what_stays_and_never_offers_continue(qtbot: Any) -> None:
    assert run_text({"status": "cancelled", "stop_reason": "cancelled"}) == (
        "The check was cancelled. Its proposals stay in Review."
    )
    service = FakeService()
    service.set_run("cancelled")
    job = _job(service)
    page = _page(qtbot, job, _Call({**_FOUND, "status": "cancelled"}), _Call({}))
    page.show()
    qtbot.waitUntil(lambda: job.run.get("status") == "cancelled", timeout=5_000)
    assert page.outcome.message_label.text() == (
        "The check was cancelled. Its proposals stay in Review."
    )
    assert page.card.isVisible() and page.run_line.isHidden()
    # Closed once, it stays closed while the page follows the check.
    page.outcome.close_button.click()
    page._show_job()
    assert page.outcome.isHidden()
    job.shutdown()
    page.shutdown()


def test_a_check_that_failed_marks_its_step_and_can_start_again(qtbot: Any) -> None:
    service = FakeService()
    job = _job(service)
    page = _page(qtbot, job, _Call(_LIBRARY), _Call({}))
    page.show()

    def failed(operation: str, arguments: dict[str, Any], *, transport: str) -> dict[str, Any]:
        document = service.set_run("failed")
        return {**document, "error": {"message": "The list of tracks is incomplete."}}

    service.submit_operation_run = failed  # type: ignore[method-assign]
    page.start_button.click()
    qtbot.waitUntil(lambda: page.outcome.isVisible(), timeout=5_000)
    assert page.outcome.tone == "danger"
    assert page.outcome.message_label.text() == "The list of tracks is incomplete."
    assert page.steps.current == PAGE_CHECK and page.steps.stopped
    assert page.start_button.isEnabled()
    job.shutdown()
    page.shutdown()


def test_a_window_that_only_reads_says_so_and_asks_at_the_click(qtbot: Any) -> None:
    service = FakeService()
    job = _job(service)
    page = _page(qtbot, job, _Call(_LIBRARY), _Call({}))
    asked: list[tuple[str, Any]] = []

    def blocker(action: str, retry: Any) -> str | None:
        asked.append((action, retry))
        return "This window can't check matched tracks now."

    page.write_blocker = blocker
    page.refresh_write_access()
    page.show()
    # It opens and counts; the notice is there before anything is chosen.
    assert page.notice.isVisible() and page.start_button.isEnabled()
    asked.clear()
    page.start_button.click()
    assert [action for action, _retry in asked] == ["check matched tracks"]
    assert not any(call.startswith("submit") for call in service.calls)
    assert page.outcome.tone == "danger"

    # The window writes now: the same click starts the check, and the refusal is gone.
    page.write_blocker = None
    asked[0][1]()
    qtbot.waitUntil(lambda: page.pause_button.isEnabled(), timeout=5_000)
    assert page.outcome.isHidden()
    job.shutdown()
    page.shutdown()


def test_the_page_works_with_the_keyboard_alone(qtbot: Any) -> None:
    service = FakeService()
    job = _job(service)
    page = _page(qtbot, job, _Call(_LIBRARY), _Call({}))
    page.show()
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    page.header.back_button.setFocus()
    reached: list[QWidget] = []
    current: QWidget | None = page.header.back_button
    for _ in range(12):
        assert current is not None
        reached.append(current)
        current = current.nextInFocusChain()
        while current is not None and not (
            current.isVisibleTo(page)
            and current.isEnabled()
            and current.focusPolicy() & Qt.FocusPolicy.TabFocus
        ):
            current = current.nextInFocusChain()
    assert page.age in reached and page.start_button in reached
    assert reached.index(page.age) < reached.index(page.start_button)
    page.start_button.setFocus()
    qtbot.keyClick(page.start_button, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: page.pause_button.isEnabled(), timeout=5_000)
    qtbot.keyClick(page.pause_button, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: page.continue_button.isEnabled(), timeout=5_000)
    # Escape leaves the page: the check has its place on Home.
    left: list[bool] = []
    page.back_requested.connect(lambda: left.append(True))
    page._escape()
    assert left == [True]
    job.shutdown()
    page.shutdown()


class _LiveRuns(_Runs):
    """A run of this window's own service (``pause_live`` / ``wait_live``)."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def pause_live(self, run_id: str) -> bool:
        self.asked.append(f"pause {run_id}")
        return True

    def wait_live(self, run_id: str, seconds: float) -> bool:
        self.asked.append(f"wait {run_id} {seconds}")
        return True


def test_closing_pauses_a_check_of_the_window_s_own_service_and_waits_for_it(qtbot: Any) -> None:
    service = FakeService()
    service.operation_runs = _LiveRuns()
    job = _job(service)
    job.start({"scope": {"library": True}})
    qtbot.waitUntil(lambda: job.run.get("status") == "running", timeout=5_000)
    assert job.pause_for_close(3.0) is True
    assert service.operation_runs.asked == [f"pause {_RUN}", f"wait {_RUN} 3.0"]
    job.shutdown()


def test_controls_go_where_the_writer_is_now() -> None:
    from beatneat.automation.desktop_server import DesktopServer
    from beatneat.ui.operation_run_job import _where_now
    from beatneat.ui.tool_server_service import ServerRuns

    local = FakeService()
    server = object.__new__(DesktopServer)
    there = ServerRuns(local, server)  # type: ignore[arg-type]
    # This window writes again (Take over writing): Continue goes to its own service.
    assert _where_now(there, lambda: local, lambda: server) is local  # type: ignore[arg-type]
    # This window lost the writer to the server: its controls go to the server.
    reader = FakeService()
    reader.derived_writes_allowed = lambda: False  # type: ignore[method-assign]
    routed = _where_now(reader, lambda: reader, lambda: server)  # type: ignore[arg-type]
    assert isinstance(routed, ServerRuns) and routed._server is server
    # A writer nowhere: the run's own service keeps the call (and its refusal).
    assert _where_now(reader, lambda: reader, lambda: None) is reader  # type: ignore[arg-type]


class _SlowCall(_Call):
    """A call still running when the next one is asked for."""

    def __init__(self, answer: dict[str, Any]) -> None:
        super().__init__(answer)
        self.waiting: list[str] = []

    def call(self, operation: str, arguments: dict[str, Any]) -> bool:
        if self.busy:
            return False
        self.calls.append(dict(arguments))
        self.busy = True
        self.waiting.append(operation)
        return True

    def finish(self) -> None:
        self.busy = False
        self.succeeded.emit(self.waiting.pop(0), dict(self.answer))


def test_a_read_asked_for_during_one_is_queued_not_dropped(qtbot: Any) -> None:
    service = FakeService()
    service.set_run("running", pause=True, cancel=True)
    job = _job(service)
    job.run = dict(service.run)
    counts = _SlowCall(_LIBRARY)
    proposals = _SlowCall({"run_id": _RUN, "items": [{"path": "C:/Library/a.mp3"}]})
    page = _page(qtbot, job, counts, proposals)
    page.refresh_counts()
    page.refresh_counts()  # while the first runs
    page._read_proposals()
    page._read_proposals()  # the check ended during the read
    assert len(counts.calls) == 1 and len(proposals.calls) == 1
    counts.finish()
    proposals.finish()
    qtbot.waitUntil(lambda: len(counts.calls) == 2 and len(proposals.calls) == 2, timeout=5_000)
    # The follow-up read starts after the first one's proposals.
    assert proposals.calls[1]["offset"] == 1
    job.shutdown()
    page.shutdown()


def test_a_paused_check_of_an_earlier_session_is_followed_at_start(
    qtbot: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    import socket

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.operation_run_repository import OperationRunRepository
    from beatneat.ui.main_window import MainWindow

    stored = "c" * 32  # an operation run id is 32 hex digits
    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with sessions.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=stored,
            operation=RECHECK_START,
            lane="research",
            status="running",
            transport="desktop",
            arguments={"scope": {"library": True}},
            items=[],
            owner=f"{socket.gethostname()}:4194300:ended",
            owner_process_id=4194300,
        )
    attached: list[str] = []
    monkeypatch.setattr(
        OperationRunJob, "attach", lambda job, run_id: attached.append(run_id) or True
    )
    window = MainWindow(sessions)
    qtbot.addWidget(window)
    try:
        window.tools_wiring.follow_paused_musicbrainz_check()
        qtbot.waitUntil(lambda: attached == [stored], timeout=10_000)
        # The window's job is registered, so Home and the activity strip list the check.
        assert "musicbrainz_recheck" in {job.key for job in window.tool_jobs()}
    finally:
        window.close()


def test_draft_check_uses_document_counts_and_leaves_the_mirror_unnamed(qtbot: Any) -> None:
    from beatneat.messages import display_number, load_catalog, using_catalog

    service = FakeService()
    status = {
        **_LIBRARY,
        "destination": {"service": "mirror", "requests_per_second": 2.5},
        "lookups_enabled": False,
    }
    for language in ("de", "fr", "es"):
        with using_catalog(load_catalog(language)):
            page = _page(qtbot, _job(service), _Call(status), _Call({}))
            page.show()
            note = page.summary.note_label
            qtbot.waitUntil(lambda note=note: "456" in note.text())
            assert page.accessibleName() != TOOLS_BY_KEY["musicbrainz_recheck"].name
            assert "musicbrainz.org" not in note.text()
            assert "MusicBrainz" in note.text()
            assert display_number(1234) in note.text()
            assert "2,5" in note.text() and "3 min" in note.text()
            assert page.start_button.accessibleName() == page.start_button.text()
            assert not page.start_button.isEnabled()
            assert page.continue_button.text() != "Continue"
            for reason in ("stopped", "musicbrainz_unavailable", "writer_unavailable"):
                run = {
                    "status": "paused",
                    "stop_reason": reason,
                    "counts": {"checked_count": 100, "due_count": 456, "proposed_count": 1},
                }
                text = run_text(run)
                assert "100" in text and "456" in text and "1" in text
                assert "proposal waits" not in text and "Continue checks" not in text
            page.shutdown()
            page.close()
    assert not service.calls


def test_the_links_that_opened_the_window_open_the_page(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.desktop_server import DesktopServer
    from beatneat.automation.service import AutomationService
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(sessions)
    qtbot.addWidget(window)
    window.show()
    lease, server = window.writer_lease_controller, object.__new__(DesktopServer)
    monkeypatch.setattr(lease, "connect_tool_server", lambda: server)
    try:
        wiring = window.tools_wiring
        window.navigation.setCurrentRow(Workspace.HOME)
        # Home's row of a check whose page was not open yet (an earlier session's).
        window.shell._open_home_job(wiring.musicbrainz_recheck_job().job)
        page = wiring._musicbrainz_recheck_dialog
        assert isinstance(page, MusicBrainzRecheckPage)
        assert window.navigation.currentRow() == Workspace.TOOLS
        assert window.tools_workspace.pages.currentWidget() is page
        assert "Home" in page.header.back_button.text()
        page.header.back_button.click()
        assert window.navigation.currentRow() == Workspace.HOME

        # The catalog and saved places open the same page.
        wiring.open_tool_window("musicbrainz_recheck")
        assert window.tools_workspace.pages.currentWidget() is page
        shown: list[Any] = []
        monkeypatch.setattr(
            window.library_page,
            "show_paths_in_review",
            lambda paths, *, proposals_wait, research: shown.append(
                (paths, proposals_wait, research)
            ),
        )
        page.open_review.emit((Path("C:/Library/a.mp3"),))
        assert shown == [((Path("C:/Library/a.mp3"),), True, True)]
        page.open_review.emit(())
        assert window.navigation.currentRow() == Workspace.REVIEW

        # The age is the setting's: chosen here, it is saved and Settings shows it.
        qtbot.waitUntil(lambda: page.age.isEnabled(), timeout=30_000)
        page.choose_age("30_days")
        assert window._user_settings.musicbrainz_recheck_age == "30_days"
        combo = window.settings_workspace.find_control("musicbrainzRecheckAgeComboBox")
        assert combo.currentData() == "30_days"

        # While the background server writes, it saves the choice; nothing asks to take over.
        sent: list[Any] = []

        def call(operation: str, arguments: Any, **_options: Any) -> dict[str, Any]:
            sent.append((operation, arguments))
            return {}

        server.call = call  # type: ignore[method-assign]
        holder = SimpleNamespace(holder="the background server")
        monkeypatch.setattr(lease, "tool_server_holder", lambda: holder)
        monkeypatch.setattr(lease, "ask_to_write", lambda *_a, **_k: pytest.fail("It asked."))
        monkeypatch.setattr(AutomationService, "derived_writes_allowed", lambda _service: False)
        page._save_age("365_days", shown.append)
        qtbot.waitUntil(lambda: len(shown) == 2, timeout=30_000)
        assert shown[-1] is None
        assert sent == [("settings.update", {"changes": {"musicbrainz_recheck_age": "365_days"}})]
        assert window._user_settings.musicbrainz_recheck_age == "365_days"
        assert combo.currentData() == "365_days"
    finally:
        window.close()
