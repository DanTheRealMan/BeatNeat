"""0.8.64 (T1017b): this process's Cancel is the comparison's own.

``audit_duplicate_copies(patterns="compare", cancel_requested=...)`` ends the comparison at its
next progress report (reading the library) or group boundary, and the comparison discards its
own progress while it still holds the comparison (``set_aside: "cancelled"``), as another
process's Cancel does. The desktop used to discard it with an unbound control call after the
comparison had let go, which removed a comparison started meanwhile (the automation server's).
A synthetic library on a real service.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_compare_continue import _groups, _library, _open

from beatneat.automation.duplicate_audit_memory import AUDIT_MEMORY
from beatneat.automation.service import AutomationService


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    paths, music = _library(tmp_path)
    opened = _open(paths, music, scan=True)
    AUDIT_MEMORY.clear()
    try:
        yield opened
    finally:
        opened.close()
        AUDIT_MEMORY.clear()


def _paused_after_two(service: AutomationService) -> list[dict[str, object]]:
    service.audit_duplicate_copies(patterns="compare")
    finished = _groups(service)
    paused = service.audit_duplicate_copies(patterns="compare", max_groups=2)
    assert paused["paused"] and paused["checkpoint"]["groups_done"] == 2
    return finished


def test_a_cancel_asked_before_the_continue_discards_the_comparisons_own_progress(
    service: AutomationService,
) -> None:
    finished = _paused_after_two(service)

    result = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint="continue", cancel_requested=lambda: True
    )

    assert result["checkpoint"]["set_aside"] == "cancelled"
    assert not result["paused"] and not result["checkpoint"]["exists"]
    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]
    assert _groups(service) == finished  # the last finished comparison stays saved


def test_a_cancel_during_the_groups_ends_the_comparison_there(
    service: AutomationService,
) -> None:
    finished = _paused_after_two(service)
    reports: list[str] = []

    def progress(_done: int, _total: int | None, message: str) -> None:
        reports.append(message)

    def cancelled() -> bool:
        # Once the groups are being compared (the library read reported already).
        return any("compared" in message.casefold() for message in reports)

    result = service.audit_duplicate_copies(
        patterns="compare",
        from_checkpoint="continue",
        progress=progress,
        cancel_requested=cancelled,
    )

    assert result["checkpoint"]["set_aside"] == "cancelled"
    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]
    assert _groups(service) == finished


def test_a_cancel_never_asked_changes_nothing(service: AutomationService) -> None:
    _paused_after_two(service)

    result = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint="continue", cancel_requested=lambda: False
    )

    assert result["compared"] and not result["paused"]
    assert result["checkpoint"]["set_aside"] is None
    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]


def test_a_cancel_while_the_pause_is_written_still_discards_the_progress(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.64 (T1017c): the comparison decided to pause (one more group, ``max_groups``), and
    this process's Cancel came while it wrote that pause. The Cancel wins when it ends, as
    another process's does (``release``): its progress was kept for Continue."""

    from beatneat.automation.duplicate_compare_checkpoint import CheckpointSession

    finished = _paused_after_two(service)
    cancel = threading.Event()
    real_pause = CheckpointSession.pause

    def cancelled_meanwhile(session: CheckpointSession) -> None:
        cancel.set()  # the decision to pause is made; its record is still to be written
        real_pause(session)

    monkeypatch.setattr(CheckpointSession, "pause", cancelled_meanwhile)
    result = service.audit_duplicate_copies(
        patterns="compare",
        from_checkpoint="continue",
        max_groups=1,
        cancel_requested=cancel.is_set,
    )

    assert cancel.is_set()
    assert result["checkpoint"]["set_aside"] == "cancelled"
    assert not result["paused"] and not result["checkpoint"]["exists"]
    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]
    assert _groups(service) == finished


def test_a_pause_without_a_cancel_keeps_its_progress(
    service: AutomationService,
) -> None:
    _paused_after_two(service)

    result = service.audit_duplicate_copies(
        patterns="compare",
        from_checkpoint="continue",
        max_groups=1,
        cancel_requested=lambda: False,
    )

    assert result["paused"] and result["checkpoint"]["groups_done"] == 3
    assert result["checkpoint"]["set_aside"] is None
    assert service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["can_continue"]


def _saving_fails(monkeypatch: pytest.MonkeyPatch, then: Any = None) -> None:
    """Replacing the saved comparison fails (a handle stays open), after ``then()``."""

    from beatneat.automation import duplicate_pattern_snapshot as snapshots

    def refused(_source: Path, _target: Path) -> None:
        if then is not None:
            then()
        raise PermissionError("synthetic: the saved comparison is still open elsewhere")

    monkeypatch.setattr(snapshots, "_replace", refused)


def test_a_cancel_before_saving_fails_discards_the_progress(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.64 (T1017c): every group was compared and its last report made; Cancel came while
    the saved comparison was being replaced, and the replacement failed. The progress stayed as
    an interrupted comparison. The Cancel stands: it is discarded and the last finished
    comparison stays."""

    finished = _paused_after_two(service)
    previous = service.audit_duplicate_copies(patterns="saved")["comparison_id"]
    cancel = threading.Event()
    _saving_fails(monkeypatch, then=cancel.set)

    result = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint="continue", cancel_requested=cancel.is_set
    )

    assert result["checkpoint"]["set_aside"] == "cancelled"
    assert not result["paused"] and not result["checkpoint"]["exists"]
    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]
    assert service.audit_duplicate_copies(patterns="saved")["comparison_id"] == previous
    assert _groups(service) == finished


def test_saving_that_fails_without_a_cancel_keeps_the_progress(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a Cancel the failure is reported and the progress stays, to continue from."""

    _paused_after_two(service)
    _saving_fails(monkeypatch)

    with pytest.raises(PermissionError):
        service.audit_duplicate_copies(
            patterns="compare", from_checkpoint="continue", cancel_requested=lambda: False
        )

    checkpoint = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
    assert checkpoint["exists"] and checkpoint["interrupted"], checkpoint


def _shown(service: AutomationService) -> str:
    """The paused comparison's ``checkpoint_id``, as a window shows it."""

    checkpoint = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
    identity = checkpoint.get("checkpoint_id")
    assert isinstance(identity, str) and identity, checkpoint
    return identity


def _cancel(service: AutomationService, checkpoint_id: str) -> dict[str, Any]:
    return service.audit_duplicate_copies(
        patterns="checkpoint", control="cancel", checkpoint_id=checkpoint_id
    )


def test_a_cancel_for_a_replaced_paused_comparison_leaves_its_replacement(
    service: AutomationService,
) -> None:
    """0.8.64 (T1017c): the window asked to cancel the paused comparison it showed (two groups
    done). Meanwhile another process finished it and paused a new one after three groups. The
    Cancel, bound to the comparison shown, leaves the new one."""

    _paused_after_two(service)
    shown = _shown(service)
    assert service.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")[
        "compared"
    ]
    replacement = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint="start_over", max_groups=3
    )
    assert replacement["paused"] and replacement["checkpoint"]["checkpoint_id"] != shown

    answer = _cancel(service, shown)

    assert answer["outcome"] == "replaced" and not answer["discarded"], answer
    assert "nothing was cancelled" in answer["message"]
    kept = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
    assert kept["groups_done"] == 3 and kept["can_continue"], kept


def test_a_cancel_for_the_shown_paused_comparison_discards_it(
    service: AutomationService,
) -> None:
    """The same comparison, continued meanwhile and paused again (three groups), is still the
    one asked about: its progress is discarded."""

    _paused_after_two(service)
    shown = _shown(service)
    again = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint="continue", max_groups=1
    )
    assert again["paused"] and again["checkpoint"]["checkpoint_id"] == shown

    answer = _cancel(service, shown)

    assert answer["outcome"] == "cancelled" and answer["discarded"], answer
    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]


def test_a_cancel_for_a_paused_comparison_that_finished_meanwhile(
    service: AutomationService,
) -> None:
    _paused_after_two(service)
    shown = _shown(service)
    assert service.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")[
        "compared"
    ]

    answer = _cancel(service, shown)

    assert answer["outcome"] == "already_finished" and not answer["discarded"], answer


def test_a_checkpoint_id_needs_a_control(service: AutomationService) -> None:
    _paused_after_two(service)
    with pytest.raises(ValueError, match="checkpoint_id"):
        service.audit_duplicate_copies(patterns="checkpoint", checkpoint_id=_shown(service))


def _hold_the_start(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> tuple[threading.Event, threading.Event]:
    """A comparison started with ``from_checkpoint=mode`` holds the comparison (its lock) and
    waits before it looks at the paused one (first event set) until the second is set."""

    from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations

    entered, onward = threading.Event(), threading.Event()
    real = DuplicateCopyOperations._comparison_session

    def held(operations: Any, store: Any, keys: Any, start: str, *args: Any, **kw: Any) -> Any:
        if start == mode:
            assert store.running()
            entered.set()
            assert onward.wait(20)
        return real(operations, store, keys, start, *args, **kw)

    monkeypatch.setattr(DuplicateCopyOperations, "_comparison_session", held)
    return entered, onward


def _without_its_id(service: AutomationService) -> str:
    """The paused comparison's first line as an earlier version wrote it (no id)."""

    import json

    from beatneat.automation.duplicate_compare_checkpoint import JOURNAL_NAME

    journal = service.paths.cache_dir / JOURNAL_NAME
    first, newline, rest = journal.read_bytes().partition(b"\n")
    start = json.loads(first)
    start.pop("checkpoint_id", None)
    journal.write_bytes(json.dumps(start).encode("utf-8") + newline + rest)
    return str(start["started_at"])


@pytest.mark.parametrize("written_before_ids", [False, True])
def test_a_named_cancel_leaves_a_comparison_that_starts_over_meanwhile(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, written_before_ids: bool
) -> None:
    """0.8.64 (T1017d): the window's Cancel names the paused comparison (two groups). Another
    process has just taken the comparison to start over, and has not yet set the paused one
    aside. The Cancel was written for the comparison running, which then discarded its own
    progress. A request that names a comparison now reaches only a segment of that one."""

    from concurrent.futures import ThreadPoolExecutor

    _paused_after_two(service)
    shown = _without_its_id(service) if written_before_ids else _shown(service)
    entered, onward = _hold_the_start(monkeypatch, "start_over")
    server = _open(service.paths, Path())
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            replacement = executor.submit(
                server.audit_duplicate_copies,
                patterns="compare",
                from_checkpoint="start_over",
                max_groups=3,
            )
            try:
                assert entered.wait(20)
                answer = _cancel(service, shown)
            finally:
                onward.set()
            result = replacement.result(timeout=60)
    finally:
        server.close()

    # T1017e: the segment names its new comparison as it takes the comparison: ``replaced``.
    assert answer["outcome"] == "replaced" and not answer["discarded"], answer
    assert result["paused"] and result["checkpoint"]["set_aside"] == "start_over"
    kept = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
    assert kept["groups_done"] == 3 and kept["can_continue"], kept


def test_a_named_cancel_reaches_the_same_comparison_while_it_starts(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The comparison starting is the one named (it continues it): the Cancel is honoured."""

    from concurrent.futures import ThreadPoolExecutor

    finished = _paused_after_two(service)
    shown = _shown(service)
    entered, onward = _hold_the_start(monkeypatch, "continue")
    server = _open(service.paths, Path())
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            continued = executor.submit(
                server.audit_duplicate_copies, patterns="compare", from_checkpoint="continue"
            )
            try:
                assert entered.wait(20)
                answer = _cancel(service, shown)
            finally:
                onward.set()
            result = continued.result(timeout=60)
    finally:
        server.close()

    assert answer["outcome"] == "requested", answer
    assert result["checkpoint"]["set_aside"] == "cancelled"
    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]
    assert _groups(service) == finished


def test_an_unnamed_cancel_still_reaches_a_comparison_while_it_starts(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Cancel that names no comparison (the automation server's, the API's) is honoured by
    whatever comparison is starting, as before."""

    from concurrent.futures import ThreadPoolExecutor

    _paused_after_two(service)
    entered, onward = _hold_the_start(monkeypatch, "start_over")
    server = _open(service.paths, Path())
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            replacement = executor.submit(
                server.audit_duplicate_copies,
                patterns="compare",
                from_checkpoint="start_over",
                max_groups=3,
            )
            try:
                assert entered.wait(20)
                answer = service.audit_duplicate_copies(patterns="checkpoint", control="cancel")
            finally:
                onward.set()
            result = replacement.result(timeout=60)
    finally:
        server.close()

    assert answer["outcome"] == "requested", answer
    assert result["checkpoint"]["set_aside"] == "cancelled"
    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]


def test_a_cancel_while_the_pause_waits_for_the_control_lock_discards_it(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.64 (T1017d): the comparison wrote its pause and waits for the control file's lock to
    let go of the comparison; this process's Cancel came during that wait. It was looked at
    before the wait, so the three groups stayed for Continue. It is looked at once the lock is
    held."""

    from concurrent.futures import ThreadPoolExecutor

    from beatneat.automation import duplicate_compare_checkpoint as checkpoints
    from beatneat.automation.duplicate_compare_checkpoint import (
        CheckpointSession,
        ComparisonCheckpoint,
    )

    finished = _paused_after_two(service)
    cancel = threading.Event()
    writing, written, waiting = threading.Event(), threading.Event(), threading.Event()
    real_pause = CheckpointSession.pause
    real_wait = checkpoints._lock_wait

    def held_pause(session: CheckpointSession) -> None:
        writing.set()
        assert written.wait(20)
        real_pause(session)

    def noted_wait(seconds: float) -> None:
        waiting.set()
        real_wait(seconds)

    monkeypatch.setattr(CheckpointSession, "pause", held_pause)
    monkeypatch.setattr(checkpoints, "_lock_wait", noted_wait)
    with ThreadPoolExecutor(max_workers=1) as executor:
        continued = executor.submit(
            service.audit_duplicate_copies,
            patterns="compare",
            from_checkpoint="continue",
            max_groups=1,
            cancel_requested=cancel.is_set,
        )
        try:
            assert writing.wait(20)
            with ComparisonCheckpoint(service.paths.cache_dir)._control_lock():
                written.set()
                assert waiting.wait(20)  # its release waits for this lock
                cancel.set()
        finally:
            written.set()
        result = continued.result(timeout=60)

    assert result["checkpoint"]["set_aside"] == "cancelled" and not result["paused"]
    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]
    assert _groups(service) == finished
