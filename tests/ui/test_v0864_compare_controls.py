"""0.8.64 (T1017): Duplicates' comparison controls while the library is still being read.

A real automation service compares a synthetic library; the comparison's library read is held
(its look-alike groups wait) while the window is used:

* Cancel and then closing the window still discards the cancelled comparison's progress. The
  window's shutdown dropped the worker's report that would have discarded it, so the cancelled
  checkpoint stayed as work to continue.
* Closing alone pauses at once: the comparison keeps its checkpoint where it was. On four lanes
  the parallel read started eight more groups after the pause (checkpoint 2 -> 10).
* The comparison a scan asks for while another one runs still runs when a search is entered in
  Duplicates: the search's page read was queued in the same place and replaced it.
"""

from __future__ import annotations

import shutil
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0861_compare_continue_ui import _Answers, _use
from tests.ui.test_v0861_compare_continue_ui import _window as _duplicates_window
from tests.unit.automation.test_v0861_compare_continue import _groups, _library, _mp3, _open

from beatneat.application.video_tracks import clear_video_track_memory
from beatneat.automation import duplicate_copy_operations as operations
from beatneat.automation.duplicate_audit_memory import AUDIT_MEMORY

_WAIT_MS = 20_000


@pytest.fixture
def copies_library(tmp_path: Path) -> Iterator[tuple[Any, Path]]:
    paths, music = _library(tmp_path / "compare")
    service = _open(paths, music, scan=True)
    AUDIT_MEMORY.clear()
    clear_video_track_memory()
    try:
        yield service, music
    finally:
        service.close()
        AUDIT_MEMORY.clear()
        clear_video_track_memory()


def _hold_the_library_read(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[threading.Event, threading.Event]:
    """The next comparison waits in its library read (before its look-alike groups) until the
    second event is set; the first is set when it gets there."""

    entered = threading.Event()
    release = threading.Event()
    real = operations.candidate_clusters

    def held(*args: Any, **kwargs: Any) -> Any:
        if not entered.is_set():
            entered.set()
            assert release.wait(_WAIT_MS / 1000), "the held read was never released"
        return real(*args, **kwargs)

    monkeypatch.setattr(operations, "candidate_clusters", held)
    AUDIT_MEMORY.clear()  # the library is read again, not remembered
    return entered, release


def _finished(qtbot: Any, controller: Any) -> None:
    qtbot.waitUntil(lambda: not controller.busy(), timeout=_WAIT_MS)


@pytest.mark.parametrize("action", ["cancel", "close", "cancel and close"])
def test_cancel_and_close_while_a_continued_comparison_reads_the_library(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Path],
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    service, _music = copies_library
    service.audit_duplicate_copies(patterns="compare")
    previous = _groups(service)
    checkpoint = service.audit_duplicate_copies(patterns="compare", max_groups=2)["checkpoint"]
    assert checkpoint["can_continue"] and checkpoint["groups_done"] == 2
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    entered, release = _hold_the_library_read(monkeypatch)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
        if action.startswith("cancel"):
            controller.cancel_compare(ask=False)
        if action.endswith("close"):
            assert window.close()
        release.set()
        _finished(qtbot, controller)
        after = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
        assert _groups(service) == previous  # the last finished comparison stays
        if action.startswith("cancel"):
            assert not after["exists"], after  # Cancel discarded the progress, window or not
        else:
            # Paused where it was: no group started after the close.
            assert after["can_continue"] and after["groups_done"] == 2, after
            continued = service.audit_duplicate_copies(
                patterns="compare", from_checkpoint="continue"
            )
            assert continued["compared"] and _groups(service) == previous
    finally:
        release.set()
        _finished(qtbot, controller)
        window.close()


@pytest.mark.parametrize("searching", [False, True])
def test_a_scan_during_a_comparison_runs_the_comparison_it_asks_for(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Path],
    monkeypatch: pytest.MonkeyPatch,
    searching: bool,
) -> None:
    service, music = copies_library
    calls: list[object] = []
    original = service.audit_duplicate_copies

    def audit(**options: Any) -> Any:
        calls.append(options.get("patterns"))
        return original(**options)

    monkeypatch.setattr(service, "audit_duplicate_copies", audit)
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    filters = window.duplicates_workspace.patterns
    if searching:
        filters.search.setText("First song")
        qtbot.waitUntil(lambda: not filters._filter_timer.isActive(), timeout=_WAIT_MS)
        _finished(qtbot, controller)
    entered, release = _hold_the_library_read(monkeypatch)
    try:
        controller.refresh_after_scan()
        qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
        added = _mp3(music / "New" / "Added.mp3", title="Added", frames=985, album="New")
        other = music / "New copy" / "Added.mp3"
        other.parent.mkdir()
        shutil.copyfile(added, other)
        service.scan(roots=[music])
        controller.refresh_after_scan()  # asked while the first comparison runs: queued
        release.set()
        _finished(qtbot, controller)
        state = original(patterns="saved")
        assert (calls.count("compare"), state["stale"]) == (2, False), calls
    finally:
        release.set()
        _finished(qtbot, controller)
        window.close()


# -- T1017b: Cancel belongs to the comparison it was pressed for ------------------------------

_CANCEL = ("checkpoint", "cancel")


def _recording(service: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[Any]]:
    """The service's own ``audit_duplicate_copies`` (unrecorded) and the calls the window and
    its workers make (each ``(patterns, control)``)."""

    audit = service.audit_duplicate_copies
    calls: list[Any] = []

    def recorded(**options: Any) -> Any:
        calls.append((options.get("patterns"), options.get("control")))
        return audit(**options)

    monkeypatch.setattr(service, "audit_duplicate_copies", recorded)
    return audit, calls


@pytest.mark.parametrize("close_before_delivery", [False, True])
def test_a_late_cancel_keeps_the_next_comparisons_progress(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Path],
    monkeypatch: pytest.MonkeyPatch,
    close_before_delivery: bool,
) -> None:
    """The window's comparison finished and let go of the comparison; before the window heard,
    the automation server paused another one after two groups, and Cancel was pressed. Cancel
    discarded the server's progress (the worker's discard, then the window's), with the window
    closed too. The comparison that finished stays shown and the server's progress stays."""

    service, _music = copies_library
    audit = service.audit_duplicate_copies
    completed = threading.Event()
    deliver = threading.Event()

    def delivered_later(**options: Any) -> Any:
        result = audit(**options)
        if (options.get("patterns"), options.get("control")) == ("compare", None):
            assert result["compared"] and not result["paused"]
            completed.set()
            assert deliver.wait(_WAIT_MS / 1000)
        return result

    monkeypatch.setattr(service, "audit_duplicate_copies", delivered_later)
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    try:
        controller._start_compare("start_over")
        qtbot.waitUntil(completed.is_set, timeout=_WAIT_MS)
        finished_groups = _groups(service)
        assert finished_groups
        server = audit(patterns="compare", from_checkpoint="start_over", max_groups=2)
        assert server["paused"] and server["checkpoint"]["groups_done"] == 2
        controller.cancel_compare(ask=False)
        if close_before_delivery:
            assert window.close()
        deliver.set()
        _finished(qtbot, controller)
        assert _groups(service) == finished_groups
        checkpoint = audit(patterns="checkpoint")["checkpoint"]
        assert checkpoint["can_continue"] and checkpoint["groups_done"] == 2, checkpoint
    finally:
        deliver.set()
        _finished(qtbot, controller)
        window.close()


@pytest.mark.parametrize("action", ["pause", "cancel"])
def test_the_comparison_itself_discards_its_progress_on_cancel(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Path],
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    """Cancel is honoured by the running comparison itself, which discards its own progress
    while it still holds the comparison: no discard is asked for after it (the worker and
    the window each asked one, unbound to any comparison). Pause keeps the progress."""

    service, _music = copies_library
    audit = service.audit_duplicate_copies
    assert audit(patterns="compare", max_groups=2)["paused"]
    entered = threading.Event()
    release = threading.Event()
    calls: list[Any] = []

    def held(**options: Any) -> Any:
        call = (options.get("patterns"), options.get("control"))
        calls.append(call)
        if call == ("compare", None):
            entered.set()
            assert release.wait(_WAIT_MS / 1000)
        return audit(**options)

    monkeypatch.setattr(service, "audit_duplicate_copies", held)
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
        if action == "cancel":
            controller.cancel_compare(ask=False)
        else:
            controller.pause_compare()
        release.set()
        _finished(qtbot, controller)
        checkpoint = audit(patterns="checkpoint")["checkpoint"]
        if action == "pause":
            assert checkpoint["can_continue"] and checkpoint["groups_done"] == 2
            assert controller.continue_compare()
            _finished(qtbot, controller)
            assert controller.compare_job.state == "finished"
            assert not audit(patterns="checkpoint")["checkpoint"]["exists"]
        else:
            assert not checkpoint["exists"]
            assert "cancelled" in window.duplicates_workspace.status_label.text()
        # T1017e: one Cancel is sent, as it is confirmed, naming the running segment.
        assert calls.count(_CANCEL) == (1 if action == "cancel" else 0), calls
    finally:
        release.set()
        _finished(qtbot, controller)
        window.close()


def test_a_cancel_after_the_comparison_finished_shows_the_comparison(
    qtbot: Any, tmp_path: Path, copies_library: tuple[Any, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancel pressed after the comparison finished (its result not delivered yet): the window
    kept the older comparison and said it cancelled, because the Cancel was set. The saved
    result decides: the new comparison is shown."""

    service, _music = copies_library
    audit = service.audit_duplicate_copies
    old = audit(patterns="compare")
    completed = threading.Event()
    deliver = threading.Event()
    published: list[str] = []

    def delivered_later(**options: Any) -> Any:
        result = audit(**options)
        if options.get("patterns") == "compare":
            assert result["compared"] and not result["paused"]
            published.append(result["comparison_id"])
            completed.set()
            assert deliver.wait(_WAIT_MS / 1000)
        return result

    monkeypatch.setattr(service, "audit_duplicate_copies", delivered_later)
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    assert controller._comparison_id == old["comparison_id"]
    try:
        controller._start_compare("start_over")
        qtbot.waitUntil(completed.is_set, timeout=_WAIT_MS)
        assert published[0] != old["comparison_id"]
        controller.cancel_compare(ask=False)
        deliver.set()
        _finished(qtbot, controller)
        assert audit(patterns="saved")["comparison_id"] == published[0]
        assert controller._comparison_id == published[0]
        said = window.duplicates_workspace.status_label.text()
        assert "cancelled and its progress discarded" not in said, said
        assert "nothing was cancelled" in said, said  # T1017e: the Cancel's answer, plainly
    finally:
        deliver.set()
        _finished(qtbot, controller)
        window.close()


def test_a_cancelled_comparison_leaves_alone_progress_made_after_it(
    qtbot: Any, tmp_path: Path, copies_library: tuple[Any, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cancelled comparison ends; before the window hears, the server pauses another one
    after two groups. The window's second discard removed that progress."""

    service, _music = copies_library
    audit = service.audit_duplicate_copies
    assert audit(patterns="compare", max_groups=2)["paused"]
    active = threading.Event()
    release = threading.Event()
    returned = threading.Event()
    deliver = threading.Event()

    def held(**options: Any) -> Any:
        compare = (options.get("patterns"), options.get("control")) == ("compare", None)
        if compare:
            active.set()
            assert release.wait(_WAIT_MS / 1000)
        result = audit(**options)
        if compare:
            returned.set()
            assert deliver.wait(_WAIT_MS / 1000)
        return result

    monkeypatch.setattr(service, "audit_duplicate_copies", held)
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(active.is_set, timeout=_WAIT_MS)
        controller.cancel_compare(ask=False)
        release.set()
        qtbot.waitUntil(returned.is_set, timeout=_WAIT_MS)
        assert not audit(patterns="checkpoint")["checkpoint"]["exists"]  # cancelled itself
        server = audit(patterns="compare", from_checkpoint="start_over", max_groups=2)
        assert server["paused"] and server["checkpoint"]["groups_done"] == 2
        deliver.set()
        _finished(qtbot, controller)
        checkpoint = audit(patterns="checkpoint")["checkpoint"]
        assert checkpoint["can_continue"] and checkpoint["groups_done"] == 2, checkpoint
    finally:
        release.set()
        deliver.set()
        _finished(qtbot, controller)
        window.close()


def test_a_search_during_a_cancel_keeps_the_cancellation_said(
    qtbot: Any, tmp_path: Path, copies_library: tuple[Any, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A search entered while a continued comparison runs, then Cancel: the progress goes and
    the filtered page is shown, but the page read after the cancellation wrote the comparison's
    time and count over the cancellation's words."""

    service, _music = copies_library
    audit = service.audit_duplicate_copies
    audit(patterns="compare")
    assert audit(patterns="compare", max_groups=2)["paused"]
    active = threading.Event()
    release = threading.Event()

    def held(**options: Any) -> Any:
        if options.get("patterns") == "compare":
            active.set()
            assert release.wait(_WAIT_MS / 1000)
        return audit(**options)

    monkeypatch.setattr(service, "audit_duplicate_copies", held)
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    filters = window.duplicates_workspace.patterns
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(active.is_set, timeout=_WAIT_MS)
        filters.search.setText("First song")
        qtbot.waitUntil(lambda: not filters._filter_timer.isActive(), timeout=_WAIT_MS)
        controller.cancel_compare(ask=False)
        release.set()
        _finished(qtbot, controller)
        assert not audit(patterns="checkpoint")["checkpoint"]["exists"]
        assert controller._items == audit(patterns="saved", search="First song")["items"]
        assert "cancelled" in window.duplicates_workspace.status_label.text()
    finally:
        release.set()
        _finished(qtbot, controller)
        window.close()


def test_choosing_another_pattern_during_a_comparison_still_finishes_its_job(
    qtbot: Any, tmp_path: Path, copies_library: tuple[Any, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another pattern chosen while a comparison runs: the new pattern's saved page is shown,
    but the comparison's job stayed Running (its end returned on the pattern change before
    the job was told)."""

    service, _music = copies_library
    audit = service.audit_duplicate_copies
    audit(patterns="compare")
    active = threading.Event()
    release = threading.Event()

    def held(**options: Any) -> Any:
        if options.get("patterns") == "compare":
            active.set()
            assert release.wait(_WAIT_MS / 1000)
        return audit(**options)

    monkeypatch.setattr(service, "audit_duplicate_copies", held)
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    rail = window.duplicates_workspace.patterns.rail
    assert rail.isEnabled() and rail.count() > 1 and rail.currentRow() == 0
    try:
        controller.refresh_after_scan()
        qtbot.waitUntil(active.is_set, timeout=_WAIT_MS)
        rail.setCurrentRow(1)
        assert controller._pattern
        release.set()
        _finished(qtbot, controller)
        assert controller._items == audit(patterns="saved", pattern=controller._pattern)["items"]
        assert controller.compare_job.state == "finished"
    finally:
        release.set()
        _finished(qtbot, controller)
        window.close()


def test_a_search_the_comparisons_end_read_is_not_read_again_by_its_timer(
    qtbot: Any, tmp_path: Path, copies_library: tuple[Any, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A search typed while a comparison runs, its pause-before-reading timer still running
    when the comparison ends: the comparison's end read that search's page, then the timer
    read the same page again."""

    service, _music = copies_library
    audit = service.audit_duplicate_copies
    audit(patterns="compare")
    active = threading.Event()
    release = threading.Event()
    saved_queries: list[object] = []

    def held(**options: Any) -> Any:
        mode = options.get("patterns")
        if mode == "compare":
            active.set()
            assert release.wait(_WAIT_MS / 1000)
        elif mode == "saved":
            saved_queries.append(options.get("search"))
        return audit(**options)

    monkeypatch.setattr(service, "audit_duplicate_copies", held)
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    filters = window.duplicates_workspace.patterns
    timer = filters._filter_timer
    timer.setInterval(_WAIT_MS * 2)
    try:
        saved_queries.clear()
        controller.refresh_after_scan()
        qtbot.waitUntil(active.is_set, timeout=_WAIT_MS)
        filters.search.setText("First song")
        assert timer.isActive()
        release.set()
        _finished(qtbot, controller)
        assert timer.isActive()
        timer.stop()
        timer.timeout.emit()  # the timer's signal, after the comparison's page is shown
        _finished(qtbot, controller)
        assert saved_queries == ["First song"]
    finally:
        release.set()
        timer.stop()
        _finished(qtbot, controller)
        window.close()


@pytest.mark.parametrize("queued_scan", [False, True])
def test_searches_typed_during_a_comparison_are_read_once_after_it(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Path],
    monkeypatch: pytest.MonkeyPatch,
    queued_scan: bool,
) -> None:
    """Two searches typed while a comparison runs (and a scan's comparison queued, or not):
    the latest search's page is read once, after every comparison."""

    service, _music = copies_library
    audit = service.audit_duplicate_copies
    audit(patterns="compare")
    active = threading.Event()
    release = threading.Event()
    calls: list[tuple[object, object]] = []

    def held(**options: Any) -> Any:
        mode = options.get("patterns")
        calls.append((mode, options.get("search")))
        if mode == "compare" and not active.is_set():
            active.set()
            assert release.wait(_WAIT_MS / 1000)
        return audit(**options)

    monkeypatch.setattr(service, "audit_duplicate_copies", held)
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    calls.clear()
    filters = window.duplicates_workspace.patterns
    try:
        controller.refresh_after_scan()
        qtbot.waitUntil(active.is_set, timeout=_WAIT_MS)
        if queued_scan:
            controller.refresh_after_scan()
        for query in ("Second song", "First song"):
            filters.search.setText(query)
            qtbot.waitUntil(lambda: not filters._filter_timer.isActive(), timeout=_WAIT_MS)
        release.set()
        _finished(qtbot, controller)
        compares = [("compare", None)] * (2 if queued_scan else 1)
        assert calls == [*compares, ("saved", "First song")]
        page = audit(patterns="saved", search="First song")
        assert 0 < page["matching"] < audit(patterns="saved")["matching"]
        assert controller._items == page["items"]
    finally:
        release.set()
        _finished(qtbot, controller)
        window.close()
