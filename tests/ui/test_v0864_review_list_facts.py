"""0.8.64: Review counts its lists off the GUI thread, beside the queue's read, never inside it.

Review's list facts are the Kept count and the tracks a hold you recorded keeps waiting, read with
your approval paces. After a scan of a 190,660-track synthetic library, the queue read that
refreshed Review spent 1.1 to 1.4 s counting kept tracks and 0.3 s on the paces. Review's
decisions wait until rows read after a change are shown, so they waited for that count too.

The desktop application now reads the list facts on their own background read. The figures shown
stay until it lands. A read that an older request started never replaces a newer one's. A read
still running when the window closes reports nowhere. Everything here is synthetic; the reads
are fakes that record the thread they ran on.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0775_background_reloads import _item, _QueueReads, _settle, _window

import beatneat.ui.review_queue_controller as review_queue_controller_module
from beatneat.application.review_lists import ReviewListFacts
from beatneat.application.review_pace import ReviewPace, ReviewPaces
from beatneat.application.scan_service import ScanResult
from beatneat.ui.main_window import MainWindow

_WAIT_MS = 30_000
# A gated read waits at most this long: longer than any wait below, so a refresh that waited
# for it could not pass by the gate timing out.
_GATE_SECONDS = 120
_MAIN = threading.main_thread()


class _ListFacts:
    """``read_review_list_facts`` and ``recent_review_paces`` replaced: the figures are taken
    when a read starts (as a database read sees the library then); each read records its
    thread and waits while ``release`` is clear."""

    def __init__(self, kept: int, pace: float) -> None:
        self.kept = kept
        self.pace = pace
        self.calls: list[tuple[threading.Thread, int]] = []
        self.release = threading.Event()
        self.release.set()

    def install(self, monkeypatch: pytest.MonkeyPatch) -> _ListFacts:
        facts = self

        def read(_session: object) -> ReviewListFacts:
            kept = facts.kept
            facts.calls.append((threading.current_thread(), kept))
            facts.release.wait(_GATE_SECONDS)
            return ReviewListFacts(kept, frozenset())

        def paces(_session: object, **_options: object) -> ReviewPaces:
            return ReviewPaces(ReviewPace(facts.pace, 60), None)

        monkeypatch.setattr(review_queue_controller_module, "read_review_list_facts", read)
        monkeypatch.setattr(review_queue_controller_module, "recent_review_paces", paces)
        return self


@pytest.fixture
def gates() -> Iterator[list[threading.Event]]:
    """Every gate a test closes is opened when it ends: no fake read outlives its test."""

    opened: list[threading.Event] = []
    yield opened
    for gate in opened:
        gate.set()


def _kept(window: MainWindow) -> str:
    return window.review_workspace.state_segment.buttons["kept"].text()


def _pace(window: MainWindow) -> float | None:
    pace = window.review_queue_controller._pace
    return None if pace is None else pace.seconds_per_decision


def test_after_a_scan_review_counts_its_lists_off_the_gui_thread_and_its_rows_do_not_wait(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gates: list[threading.Event]
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(3)]).install(monkeypatch)
    facts = _ListFacts(kept=2, pace=30.0).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=3)
    qtbot.waitUntil(lambda: _kept(window) == "Kept 2", timeout=_WAIT_MS)
    assert _pace(window) == 30.0
    controller = window.review_queue_controller

    # The scan found a track and another was kept meanwhile; the count is slow to read.
    gates.append(facts.release)
    facts.release.clear()
    facts.kept, facts.pace = 5, 12.0
    reads.items = [_item(tmp_path, index) for index in range(4)]
    counted, queued = len(facts.calls), len(reads.threads)
    window.scan_controller._on_scan_finished(ScanResult(4, 0, "synthetic-scan"))

    # The count is read off the GUI thread, on its own read: not the queue's.
    qtbot.waitUntil(lambda: len(facts.calls) > counted, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: len(reads.threads) > queued, timeout=_WAIT_MS)
    count_thread = facts.calls[-1][0]
    assert count_thread is not _MAIN
    assert count_thread is not reads.threads[-1]
    # The rows arrive and Review's decisions are no longer held while the count is still read.
    qtbot.waitUntil(
        lambda: (
            window.review_page.review_model.rowCount() == 4
            and not controller._review_rows_predate_write
        ),
        timeout=_WAIT_MS,
    )
    assert not facts.release.is_set()
    assert window.review_page.review_filter_count.text() == "4 proposals"
    # Meanwhile the figures shown are the ones read before.
    assert _kept(window) == "Kept 2"
    assert _pace(window) == 30.0

    facts.release.set()
    qtbot.waitUntil(lambda: _kept(window) == "Kept 5", timeout=_WAIT_MS)
    assert _pace(window) == 12.0
    assert all(thread is not _MAIN for thread, _kept_count in facts.calls)


def test_a_count_an_older_refresh_started_never_replaces_a_newer_one(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gates: list[threading.Event]
) -> None:
    _QueueReads([_item(tmp_path, index) for index in range(3)]).install(monkeypatch)
    facts = _ListFacts(kept=1, pace=30.0).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=3)
    qtbot.waitUntil(lambda: _kept(window) == "Kept 1", timeout=_WAIT_MS)
    controller = window.review_queue_controller
    shown: list[int] = []
    chips = window.review_workspace.filter_chips
    real_set_counts = chips.set_counts

    def set_counts(counts: dict[str, int]) -> None:
        shown.append(counts.get("state:kept", -1))
        real_set_counts(counts)

    monkeypatch.setattr(chips, "set_counts", set_counts)

    # A change's refresh starts a count, which sees the library before the next change ...
    gates.append(facts.release)
    facts.release.clear()
    facts.kept = 7
    counted = len(facts.calls)
    controller.reload_review_queue()
    qtbot.waitUntil(lambda: len(facts.calls) == counted + 1, timeout=_WAIT_MS)
    # ... which comes before it ends, and asks for its own refresh.
    facts.kept = 9
    controller.reload_review_queue()
    facts.release.set()

    qtbot.waitUntil(lambda: _kept(window) == "Kept 9", timeout=_WAIT_MS)
    _settle(qtbot, window, rows=3)
    qtbot.waitUntil(lambda: not controller._list_facts_runner.busy, timeout=_WAIT_MS)
    assert 7 not in shown
    assert _kept(window) == "Kept 9"
    assert [kept for _thread, kept in facts.calls[counted:]] == [7, 9]


def test_a_count_still_read_when_the_window_closes_reports_nowhere(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gates: list[threading.Event]
) -> None:
    _QueueReads([_item(tmp_path, index) for index in range(2)]).install(monkeypatch)
    facts = _ListFacts(kept=3, pace=30.0).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=2)
    qtbot.waitUntil(lambda: _kept(window) == "Kept 3", timeout=_WAIT_MS)
    controller = window.review_queue_controller
    runner = controller._list_facts_runner

    gates.append(facts.release)
    facts.release.clear()
    facts.kept = 8
    counted = len(facts.calls)
    controller.reload_review_queue()
    qtbot.waitUntil(lambda: len(facts.calls) == counted + 1, timeout=_WAIT_MS)
    assert runner.busy

    window.close()
    facts.release.set()
    # Its thread ends and lets go of the read; its figures go nowhere.
    qtbot.waitUntil(lambda: not runner.busy, timeout=_WAIT_MS)
    qtbot.wait(50)
    assert _kept(window) == "Kept 3"
    assert controller._list_facts.kept == 3


def test_the_synchronous_window_still_counts_its_lists_at_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tests and embedders (no ``defer_startup_work``) read the queue and its list facts at
    once, as before; no background count is left running."""

    _QueueReads([_item(tmp_path, index) for index in range(2)]).install(monkeypatch)
    facts = _ListFacts(kept=4, pace=30.0).install(monkeypatch)
    window = _window(qtbot, tmp_path, defer=False)
    controller = window.review_queue_controller
    assert _kept(window) == "Kept 4"
    facts.kept = 6
    controller.reload_review_queue()
    assert _kept(window) == "Kept 6"
    assert facts.calls[-1][0] is _MAIN
    assert not controller._list_facts_runner.busy


def test_a_late_kept_count_shows_when_every_proposal_left_the_queue(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T1017: every proposal kept as is leaves Review's queue empty, and Kept counts tracks
    outside the queue. The count landed after the empty queue was shown and was stored, but
    the Kept button kept saying 0: an empty queue skipped showing it."""

    from tests.ui.test_v0828x_read_only_review import _seed_proposals

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.review_repository import IdentificationReviewRepository

    started = threading.Event()
    release = threading.Event()
    read_facts = review_queue_controller_module.read_review_list_facts

    def held_facts(session: Any) -> ReviewListFacts:
        started.set()
        release.wait(_GATE_SECONDS)
        return read_facts(session)

    monkeypatch.setattr(review_queue_controller_module, "read_review_list_facts", held_facts)
    factory = create_session_factory(create_database(tmp_path / "review.sqlite3"))
    _seed_proposals(factory, tmp_path, count=3)
    with factory.begin() as session:
        repository = IdentificationReviewRepository(session)
        proposals = repository.list_full_queue()
        assert len(proposals) == 3
        for proposal in proposals:
            assert proposal.top_candidate_id is not None
            repository.keep_unresolved(
                Path(proposal.path), proposal.top_candidate_id, reason="Synthetic decision"
            )
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    controller = window.review_queue_controller
    try:
        qtbot.waitUntil(started.is_set, timeout=_WAIT_MS)
        qtbot.waitUntil(
            lambda: controller._index is not None and not controller._review_queue_runner.busy,
            timeout=_WAIT_MS,
        )
        assert not window._review_items
        release.set()
        qtbot.waitUntil(lambda: not controller._list_facts_runner.busy, timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: controller._list_facts.kept == 3, timeout=_WAIT_MS)
        assert not window._review_items
        assert window.review_workspace.state_segment.buttons["kept"].text() == "Kept 3"
    finally:
        release.set()
        window.close()
