"""0.8.64 (T1017c): Duplicates' Cancel acts on the comparison it was asked about, and wins.

A real automation service compares a synthetic library while the window is used:

* A Cancel confirmed while the comparison writes its pause still discards its progress (the
  comparison's last look at the Cancel came before the pause).
* A Cancel confirmed while the finished comparison is saved: saved, it is shown; when saving
  fails, the Cancel stands and its progress is discarded (it stayed as an interrupted one).
* A Cancel confirmed for the paused comparison shown leaves the one that replaced it while the
  question was open (another process finished it and paused a new one).
* A Cancel confirmed for a comparison that finished while its question was open leaves the one
  a scan started meanwhile.
* A search whose page was read but not shown (the search changed meanwhile) is read again when
  it is typed again; the page shown after a comparison was the unfiltered one.
* The cancellation's words are not put in front of a later search's page after a page read
  failed in between.
* (T1017d) A Cancel confirmed for the paused comparison shown leaves one that is starting over
  meanwhile (it had taken the comparison and not yet set the paused one aside).
* (T1017d) A Cancel confirmed while the paused comparison waits for the control lock to let go
  of the comparison discards its progress; so does one confirmed after it let go, before the
  window heard (the window discards the paused comparison it reports, by its id).
* (T1017d) A Cancel answered after the only comparison finished says nothing was cancelled.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0861_compare_continue_ui import _Answers, _use
from tests.ui.test_v0861_compare_continue_ui import _window as _duplicates_window
from tests.unit.automation.test_v0861_compare_continue import _groups, _library, _open

from beatneat.application.video_tracks import clear_video_track_memory
from beatneat.automation import duplicate_pattern_snapshot as snapshots
from beatneat.automation.duplicate_audit_memory import AUDIT_MEMORY
from beatneat.automation.duplicate_compare_checkpoint import CheckpointSession
from beatneat.ui import job_choices

_WAIT_MS = 20_000


@pytest.fixture
def copies_library(tmp_path: Path) -> Iterator[tuple[Any, Any, Path]]:
    paths, music = _library(tmp_path / "compare")
    service = _open(paths, music, scan=True)
    AUDIT_MEMORY.clear()
    clear_video_track_memory()
    try:
        service.audit_duplicate_copies(patterns="compare")
        yield service, paths, music
    finally:
        service.close()
        AUDIT_MEMORY.clear()
        clear_video_track_memory()


def _wait(event: threading.Event) -> None:
    assert event.wait(_WAIT_MS / 1000), "the held step was never released"


def _finished(qtbot: Any, controller: Any) -> None:
    qtbot.waitUntil(lambda: not controller.busy(), timeout=_WAIT_MS)


def _window(qtbot: Any, tmp_path: Path, service: Any) -> tuple[Any, Any]:
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    return window, controller


def _press_cancel(controller: Any) -> bool:
    """The shared Cancel under Duplicates' status line (it asks first)."""

    bar = controller.compare_job.bar
    bar.refresh()
    assert bar.cancel_button.isEnabled()
    return bool(bar.cancel())


@pytest.mark.parametrize("close", [False, True])
def test_a_cancel_while_the_pause_is_written_discards_the_progress(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
    close: bool,
) -> None:
    """The continued comparison compared its one more group and decided to pause; Cancel was
    confirmed while it wrote that pause. Its progress (three groups) stayed for Continue, with
    the window closed or not. It is discarded, and the last finished comparison stays."""

    service, _paths, _music = copies_library
    audit = service.audit_duplicate_copies
    finished = _groups(service)
    assert audit(patterns="compare", max_groups=2)["paused"]
    at_pause = threading.Event()
    resume = threading.Event()
    real_pause = CheckpointSession.pause

    def held_pause(session: CheckpointSession) -> None:
        at_pause.set()
        _wait(resume)
        real_pause(session)

    def one_more_group(**options: Any) -> Any:
        if options.get("patterns") == "compare":
            options["max_groups"] = 1
        return audit(**options)

    monkeypatch.setattr(CheckpointSession, "pause", held_pause)
    monkeypatch.setattr(service, "audit_duplicate_copies", one_more_group)
    window, controller = _window(qtbot, tmp_path, service)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(at_pause.is_set, timeout=_WAIT_MS)
        with job_choices.answer_with(cancel=True):
            assert _press_cancel(controller)
        if close:
            assert window.close()
        resume.set()
        _finished(qtbot, controller)
        assert not audit(patterns="checkpoint")["checkpoint"]["exists"]
        assert _groups(service) == finished
    finally:
        resume.set()
        _finished(qtbot, controller)
        window.close()


@pytest.mark.parametrize("saving_fails", [False, True])
def test_a_cancel_while_the_finished_comparison_is_saved(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
    saving_fails: bool,
) -> None:
    service, _paths, _music = copies_library
    audit = service.audit_duplicate_copies
    previous = audit(patterns="saved")["comparison_id"]
    assert audit(patterns="compare", max_groups=2)["paused"]
    saving = threading.Event()
    release = threading.Event()
    real_replace = snapshots._replace

    def held(source: Path, target: Path) -> None:
        saving.set()  # the last report was made; the older saved comparison is still there
        _wait(release)
        if saving_fails:
            raise PermissionError("synthetic: the saved comparison is still open elsewhere")
        real_replace(source, target)

    monkeypatch.setattr(snapshots, "_replace", held)
    window, controller = _window(qtbot, tmp_path, service)
    status = window.duplicates_workspace.status_label
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(saving.is_set, timeout=_WAIT_MS)
        with job_choices.answer_with(cancel=True):
            assert _press_cancel(controller)
        release.set()
        _finished(qtbot, controller)
        assert not audit(patterns="checkpoint")["checkpoint"]["exists"]
        current = audit(patterns="saved")["comparison_id"]
        if saving_fails:
            assert current == previous
            assert "cancelled" in status.text()
        else:
            assert current != previous and controller._comparison_id == current
            assert controller.compare_job.state == "finished"
    finally:
        release.set()
        _finished(qtbot, controller)
        window.close()


def test_a_cancel_for_the_paused_comparison_shown_leaves_its_replacement(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancel's question showed the paused comparison (two groups done). While it was open the
    automation server finished that comparison and paused a new one after three groups;
    confirming discarded the new one (the window's Cancel named no comparison). It names the
    one shown now, and the new one stays, shown in its place."""

    service, paths, music = copies_library
    audit = service.audit_duplicate_copies
    assert audit(patterns="compare", max_groups=2)["paused"]
    server = _open(paths, music)

    def replaced_meanwhile(_parent: Any, question: Any) -> bool:
        assert "2 of" in f"{question.text} {question.detail}"
        assert server.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")[
            "compared"
        ]
        replacement = server.audit_duplicate_copies(
            patterns="compare", from_checkpoint="start_over", max_groups=3
        )
        assert replacement["paused"] and replacement["checkpoint"]["groups_done"] == 3
        return True

    monkeypatch.setattr(job_choices, "_cancel_answer", replaced_meanwhile)
    window, controller = _window(qtbot, tmp_path, service)
    try:
        assert controller._paused is not None and controller._paused["groups_done"] == 2
        _press_cancel(controller)
        _finished(qtbot, controller)
        kept = audit(patterns="checkpoint")["checkpoint"]
        assert kept["groups_done"] == 3 and kept["can_continue"], kept
        assert "nothing was cancelled" in window.duplicates_workspace.status_label.text()
        assert controller._paused is not None and controller._paused["groups_done"] == 3
    finally:
        window.close()
        server.close()


def test_a_cancel_for_a_finished_comparison_leaves_the_next_one(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancel's question was asked about the comparison running then. While it was open that
    comparison finished and the comparison a scan queued meanwhile started; confirming
    cancelled the new one (the question held the shared job, and Cancel set the controller's
    current Cancel). The new one finishes and is shown, and the status says nothing was
    cancelled."""

    service, _paths, _music = copies_library
    audit = service.audit_duplicate_copies
    first_compared = threading.Event()
    deliver_first = threading.Event()
    second_started = threading.Event()
    release_second = threading.Event()
    replies: list[Any] = []
    said: list[str] = []

    def gated(**options: Any) -> Any:
        if options.get("patterns") != "compare":
            return audit(**options)
        if first_compared.is_set():
            second_started.set()
            _wait(release_second)
            reply = audit(**options)
            replies.append(reply)
            return reply
        reply = audit(**options)
        first_compared.set()
        _wait(deliver_first)
        return reply

    window, controller = _window(qtbot, tmp_path, service)
    status = window.duplicates_workspace.status_label

    def answered_late(_parent: Any, _question: Any) -> bool:
        deliver_first.set()
        qtbot.waitUntil(second_started.is_set, timeout=_WAIT_MS)
        return True

    monkeypatch.setattr(service, "audit_duplicate_copies", gated)
    monkeypatch.setattr(job_choices, "_cancel_answer", answered_late)
    try:
        controller.refresh_after_scan()
        qtbot.waitUntil(first_compared.is_set, timeout=_WAIT_MS)
        controller.refresh_after_scan()  # a scan's comparison, queued behind the first
        _press_cancel(controller)
        said.append(status.text())
        release_second.set()
        _finished(qtbot, controller)
        assert len(replies) == 1
        assert replies[0]["checkpoint"]["set_aside"] is None
        assert controller._comparison_id == replies[0]["comparison_id"]
        assert controller.compare_job.state == "finished"
        assert "nothing was cancelled" in said[0], said
    finally:
        deliver_first.set()
        release_second.set()
        _finished(qtbot, controller)
        window.close()


def test_a_search_typed_again_after_its_page_was_dropped_is_read(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A search typed during a comparison (A) is read when it ends; while that read ran another
    search (B) was typed, so A's page was dropped. Back to A before B's pause-before-reading
    ended: A was taken as read already, and the unfiltered page stayed shown."""

    service, _paths, _music = copies_library
    audit = service.audit_duplicate_copies
    comparing = threading.Event()
    release_compare = threading.Event()
    reading_a = threading.Event()
    release_a = threading.Event()
    queries: list[str] = []

    def gated(**options: Any) -> Any:
        if options.get("patterns") == "compare":
            comparing.set()
            _wait(release_compare)
        if options.get("patterns") == "saved":
            search = options.get("search") or ""
            queries.append(search)
            if search == "First song" and not reading_a.is_set():
                reading_a.set()
                _wait(release_a)
        return audit(**options)

    expected = audit(patterns="saved", search="First song")["items"]
    assert 0 < len(expected) < len(audit(patterns="saved")["items"])
    monkeypatch.setattr(service, "audit_duplicate_copies", gated)
    window, controller = _window(qtbot, tmp_path, service)
    filters = window.duplicates_workspace.patterns
    timer = filters._filter_timer
    timer.setInterval(_WAIT_MS * 2)  # it ends only when the test says

    def pause_ends() -> None:
        assert timer.isActive()
        timer.stop()
        timer.timeout.emit()

    try:
        controller.refresh_after_scan()
        qtbot.waitUntil(comparing.is_set, timeout=_WAIT_MS)
        filters.search.setText("First song")
        release_compare.set()
        qtbot.waitUntil(reading_a.is_set, timeout=_WAIT_MS)
        filters.search.setText("Second song")
        release_a.set()
        _finished(qtbot, controller)
        filters.search.setText("First song")
        pause_ends()
        _finished(qtbot, controller)
        shown = [item["group_id"] for item in controller._items]
        assert shown == [item["group_id"] for item in expected], queries
    finally:
        release_compare.set()
        release_a.set()
        timer.stop()
        _finished(qtbot, controller)
        window.close()


def test_the_cancellation_is_not_said_again_after_a_page_read_failed(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancel with a search waiting; the search's page read failed. A later search's page put
    the cancellation's words in front of its own."""

    service, _paths, _music = copies_library
    audit = service.audit_duplicate_copies
    assert audit(patterns="compare", max_groups=2)["paused"]
    comparing = threading.Event()
    release = threading.Event()

    def gated(**options: Any) -> Any:
        if options.get("patterns") == "compare":
            comparing.set()
            _wait(release)
        if options.get("patterns") == "saved" and options.get("search") == "First song":
            raise OSError("synthetic: the saved comparison could not be read")
        return audit(**options)

    monkeypatch.setattr(service, "audit_duplicate_copies", gated)
    window, controller = _window(qtbot, tmp_path, service)
    filters = window.duplicates_workspace.patterns
    status = window.duplicates_workspace.status_label
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(comparing.is_set, timeout=_WAIT_MS)
        filters.search.setText("First song")
        qtbot.waitUntil(lambda: not filters._filter_timer.isActive(), timeout=_WAIT_MS)
        with job_choices.answer_with(cancel=True):
            assert _press_cancel(controller)
        release.set()
        _finished(qtbot, controller)
        assert "could not be compared" in status.text().casefold()
        filters.search.setText("Second song")
        qtbot.waitUntil(lambda: not filters._filter_timer.isActive(), timeout=_WAIT_MS)
        _finished(qtbot, controller)
        assert controller._items == audit(patterns="saved", search="Second song")["items"]
        assert "cancelled" not in status.text().casefold()
    finally:
        release.set()
        _finished(qtbot, controller)
        window.close()


@pytest.mark.parametrize("written_before_ids", [False, True])
def test_a_cancel_for_the_paused_comparison_leaves_one_starting_over(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
    written_before_ids: bool,
) -> None:
    """Cancel's question showed the paused comparison (two groups). While it was open the
    automation server took the comparison to start over, and had not yet set the paused one
    aside. Confirming wrote the Cancel for the comparison running, which discarded its own
    progress. It goes on and pauses after three groups."""

    import json
    from concurrent.futures import ThreadPoolExecutor

    from beatneat.automation.duplicate_compare_checkpoint import JOURNAL_NAME
    from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations

    service, paths, music = copies_library
    audit = service.audit_duplicate_copies
    previous = audit(patterns="saved")["comparison_id"]
    assert audit(patterns="compare", max_groups=2)["paused"]
    if written_before_ids:
        journal = paths.cache_dir / JOURNAL_NAME
        first, newline, rest = journal.read_bytes().partition(b"\n")
        start = json.loads(first)
        start.pop("checkpoint_id", None)
        journal.write_bytes(json.dumps(start).encode("utf-8") + newline + rest)
    entered, onward = threading.Event(), threading.Event()
    real_session = DuplicateCopyOperations._comparison_session

    def held(operations: Any, store: Any, keys: Any, mode: str, *args: Any, **kw: Any) -> Any:
        if mode == "start_over":
            entered.set()
            _wait(onward)
        return real_session(operations, store, keys, mode, *args, **kw)

    monkeypatch.setattr(DuplicateCopyOperations, "_comparison_session", held)
    window, controller = _window(qtbot, tmp_path, service)
    server = _open(paths, music)
    replacement: list[Any] = []
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:

            def starts_over_meanwhile(_parent: Any, _question: Any) -> bool:
                replacement.append(
                    executor.submit(
                        server.audit_duplicate_copies,
                        patterns="compare",
                        from_checkpoint="start_over",
                        max_groups=3,
                    )
                )
                _wait(entered)
                return True

            monkeypatch.setattr(job_choices, "_cancel_answer", starts_over_meanwhile)
            try:
                assert controller._paused is not None
                _press_cancel(controller)
                _finished(qtbot, controller)
                said = window.duplicates_workspace.status_label.text()
            finally:
                onward.set()
            result = replacement[0].result(timeout=_WAIT_MS / 1000)
        assert result["paused"] and result["checkpoint"]["groups_done"] == 3, (said, result)
        assert audit(patterns="checkpoint")["checkpoint"]["can_continue"]
        assert audit(patterns="saved")["comparison_id"] == previous
        # T1017e: the segment named its new comparison as it took the comparison.
        assert "another one took its place" in said and "nothing was cancelled" in said
    finally:
        onward.set()
        window.close()
        server.close()


def test_a_cancel_while_the_pause_waits_for_the_control_lock(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """(T1017d) The continued comparison wrote its pause (three groups) and waits for the
    control file's lock to let go of the comparison; Cancel was confirmed during that wait. The
    window's Cancel had been looked at before the wait, and the three groups stayed for
    Continue. They are discarded."""

    from beatneat.automation import duplicate_compare_checkpoint as checkpoints
    from beatneat.automation.duplicate_compare_checkpoint import ComparisonCheckpoint

    service, paths, _music = copies_library
    audit = service.audit_duplicate_copies
    finished = _groups(service)
    assert audit(patterns="compare", max_groups=2)["paused"]
    writing, written, waiting = threading.Event(), threading.Event(), threading.Event()
    real_pause = CheckpointSession.pause
    real_wait = checkpoints._lock_wait

    def held_pause(session: CheckpointSession) -> None:
        writing.set()
        _wait(written)
        real_pause(session)

    def noted_wait(seconds: float) -> None:
        waiting.set()
        real_wait(seconds)

    def one_more_group(**options: Any) -> Any:
        if options.get("patterns") == "compare":
            options["max_groups"] = 1
        return audit(**options)

    monkeypatch.setattr(CheckpointSession, "pause", held_pause)
    monkeypatch.setattr(checkpoints, "_lock_wait", noted_wait)
    monkeypatch.setattr(service, "audit_duplicate_copies", one_more_group)
    window, controller = _window(qtbot, tmp_path, service)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(writing.is_set, timeout=_WAIT_MS)
        with ComparisonCheckpoint(paths.cache_dir)._control_lock():
            written.set()
            qtbot.waitUntil(waiting.is_set, timeout=_WAIT_MS)
            with job_choices.answer_with(cancel=True):
                assert _press_cancel(controller)
        _finished(qtbot, controller)
        assert not audit(patterns="checkpoint")["checkpoint"]["exists"]
        assert _groups(service) == finished
    finally:
        written.set()
        _finished(qtbot, controller)
        window.close()


def test_a_cancel_after_the_comparison_paused_discards_that_comparison(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """(T1017d) The comparison paused and let go of the comparison; Cancel was confirmed before
    the window heard. The pause was shown and the Cancel lost. The window now discards the
    paused comparison it was told about, by its id (one that replaced it would be left)."""

    service, _paths, _music = copies_library
    audit = service.audit_duplicate_copies
    finished = _groups(service)
    assert audit(patterns="compare", max_groups=2)["paused"]
    returned, deliver = threading.Event(), threading.Event()

    def paused_then_held(**options: Any) -> Any:
        if options.get("patterns") != "compare":
            return audit(**options)
        result = audit(**{**options, "max_groups": 1})
        assert result["paused"] and result["checkpoint"]["groups_done"] == 3
        returned.set()
        _wait(deliver)
        return result

    monkeypatch.setattr(service, "audit_duplicate_copies", paused_then_held)
    window, controller = _window(qtbot, tmp_path, service)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(returned.is_set, timeout=_WAIT_MS)
        with job_choices.answer_with(cancel=True):
            assert _press_cancel(controller)
        deliver.set()
        _finished(qtbot, controller)
        assert not audit(patterns="checkpoint")["checkpoint"]["exists"]
        assert _groups(service) == finished
        assert controller._paused is None
        assert "cancelled" in window.duplicates_workspace.status_label.text()
    finally:
        deliver.set()
        _finished(qtbot, controller)
        window.close()


def test_a_cancel_answered_after_the_only_comparison_finished_says_so(
    qtbot: Any,
    tmp_path: Path,
    copies_library: tuple[Any, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """(T1017d) The comparison finished and was shown while Cancel's question was open; no
    other comparison runs or is paused. Answering it said nothing. It says the comparison had
    already finished and nothing was cancelled, and the finished comparison stays shown."""

    service, _paths, _music = copies_library
    audit = service.audit_duplicate_copies
    compared, deliver = threading.Event(), threading.Event()

    def held(**options: Any) -> Any:
        result = audit(**options)
        if options.get("patterns") == "compare":
            compared.set()
            _wait(deliver)
        return result

    window, controller = _window(qtbot, tmp_path, service)

    def answered_late(_parent: Any, _question: Any) -> bool:
        deliver.set()
        _finished(qtbot, controller)
        assert controller.compare_job.state == "finished"
        return True

    monkeypatch.setattr(service, "audit_duplicate_copies", held)
    monkeypatch.setattr(job_choices, "_cancel_answer", answered_late)
    try:
        controller._start_compare("start_over")
        qtbot.waitUntil(compared.is_set, timeout=_WAIT_MS)
        assert not _press_cancel(controller)
        said = window.duplicates_workspace.status_label.text()
        assert "already finished" in said and "nothing was cancelled" in said, said
        assert controller._comparison_id == audit(patterns="saved")["comparison_id"]
    finally:
        deliver.set()
        _finished(qtbot, controller)
        window.close()
