"""0.8.62: a Duplicates comparison's Pause and Cancel from another process are never lost.

A review of 0.8.61 found three ways another client's control could go wrong: a new comparison
cleared a Cancel asked while it was starting, a second client's Pause replaced an outstanding
Cancel, and a control asked during the last group was answered "requested" while the comparison
went on and completed. Each request is now bound to the comparison it found running and decided
under the control file's own lock, so it is honoured or answered with what really happened (the
``outcome`` words the run controls use). Synthetic fixtures only; the races are set up with
deterministic hooks and events, never with sleeps.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_compare_continue import (
    _Compared,
    _groups,
    _library,
    _open,
    _summary,
    _uninterrupted,
)

from beatneat.automation import duplicate_compare_checkpoint as checkpoints
from beatneat.automation.duplicate_compare_checkpoint import (
    CONTROL_LOCK_BUSY,
    CONTROL_LOCK_NAME,
    CONTROL_NAME,
    JOURNAL_NAME,
    PARTIAL_NAME,
    ComparisonCheckpoint,
)
from beatneat.automation.duplicate_pattern_snapshot import ComparisonIndex
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

GROUPS_COMPARED = "Look-alike groups compared."


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, AppPaths, Path]]:
    paths, music = _library(tmp_path)
    service = _open(paths, music, scan=True)
    try:
        yield service, paths, music
    finally:
        service.close()


def _control(service: AutomationService, kind: str) -> dict[str, Any]:
    """Another client's Pause or Cancel (``patterns: "checkpoint"`` with ``control``)."""

    return service.audit_duplicate_copies(patterns="checkpoint", control=kind)


def _no_checkpoint_left(paths: AppPaths) -> bool:
    cache = paths.cache_dir
    return not (cache / PARTIAL_NAME).exists() and not (cache / JOURNAL_NAME).exists()


def test_a_cancel_asked_while_the_comparison_starts_is_honoured(
    library: tuple[AutomationService, AppPaths, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked once the new comparison holds its lock, before its first group: the comparison
    used to clear the request when it started and then ran to its end."""

    service, paths, _music = library
    compared = _Compared(monkeypatch)
    answers: list[dict[str, Any]] = []
    real_acquire = ComparisonCheckpoint.acquire

    def acquire(store: ComparisonCheckpoint, **options: Any) -> bool:
        taken = real_acquire(store, **options)  # 0.8.64 (T1017e): its nonce and plan
        if taken and not answers:
            answers.append(_control(service, "cancel"))
        return taken

    monkeypatch.setattr(ComparisonCheckpoint, "acquire", acquire)

    page = service.audit_duplicate_copies(patterns="compare")

    assert answers[0]["outcome"] == "requested" and answers[0]["requested"]
    assert answers[0]["message"].startswith("Cancel was asked for.")
    assert not page["paused"] and page["checkpoint"]["set_aside"] == "cancelled"
    assert not page["compared"] and not page["checkpoint"]["exists"]
    assert compared.main == [], "no group was compared after the Cancel"
    assert _no_checkpoint_left(paths)
    assert not (paths.cache_dir / CONTROL_NAME).exists()


def test_a_pause_never_replaces_a_pending_cancel(
    library: tuple[AutomationService, AppPaths, Path],
) -> None:
    """Client A cancels, then client B pauses before the comparison looks: Cancel wins."""

    service, paths, _music = library
    answers: list[dict[str, Any]] = []

    def progress(_done: int, total: int | None, _message: str) -> None:
        if total and not answers:
            answers.append(_control(service, "cancel"))
            answers.append(_control(service, "pause"))

    page = service.audit_duplicate_copies(patterns="compare", progress=progress)

    assert [answer["outcome"] for answer in answers] == ["requested", "already_cancelling"]
    assert answers[1]["requested"] is False
    assert answers[1]["message"].startswith("Cancel was already asked for")
    assert not page["paused"] and page["checkpoint"]["set_aside"] == "cancelled"
    assert not page["checkpoint"]["exists"] and _no_checkpoint_left(paths)


def test_a_pause_asked_during_the_last_group_pauses_with_every_group_compared(
    library: tuple[AutomationService, AppPaths, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The comparison looked for requests only between groups (every half second): a Pause
    asked during the last group was answered "requested" and the comparison completed anyway.
    It now decides under the control file's lock, so the acknowledged Pause holds it."""

    service, _paths, _music = library
    expected, expected_summary, total = _uninterrupted(service)
    # No look between groups at all: only the decision can see the request.
    monkeypatch.setattr(checkpoints, "CONTROL_POLL_SECONDS", 1e9)
    answers: list[dict[str, Any]] = []

    def progress(done: int, all_: int | None, message: str) -> None:
        if message == GROUPS_COMPARED and all_ == total and done == total and not answers:
            answers.append(_control(service, "pause"))

    page = service.audit_duplicate_copies(patterns="compare", progress=progress)

    assert answers[0]["outcome"] == "requested"
    assert page["paused"], "the acknowledged Pause holds the comparison"
    checkpoint = page["checkpoint"]
    assert checkpoint["paused"] and checkpoint["can_continue"]
    assert (checkpoint["groups_done"], checkpoint["groups_total"]) == (total, total)

    # Continue only decides the whole albums and saves: the uninterrupted result.
    again = service.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")
    assert again["compared"] and not again["paused"]
    assert again["checkpoint"]["continued_from"] == total
    assert _groups(service) == expected
    assert _summary(service) == expected_summary


def test_a_control_after_the_comparison_completed_is_answered_too_late(
    library: tuple[AutomationService, AppPaths, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every group compared and the comparison saving: Pause and Cancel come too late, and
    say so (``already_completed``) instead of "requested"."""

    service, paths, _music = library
    answers: list[dict[str, Any]] = []
    real_finish = ComparisonIndex.finish

    def finish(index: ComparisonIndex, **values: Any) -> Any:
        if not answers:
            answers.append(_control(service, "pause"))
            answers.append(_control(service, "cancel"))
        return real_finish(index, **values)

    monkeypatch.setattr(ComparisonIndex, "finish", finish)

    page = service.audit_duplicate_copies(patterns="compare")

    assert [answer["outcome"] for answer in answers] == ["already_completed"] * 2
    assert answers[0]["message"].startswith("Too late to pause")
    assert answers[1]["message"].startswith("Too late to cancel")
    assert not any(answer["requested"] for answer in answers)
    assert page["compared"] and not page["paused"]
    assert not page["checkpoint"]["exists"] and _no_checkpoint_left(paths)
    assert not (paths.cache_dir / CONTROL_NAME).exists()


def test_a_cancel_that_reaches_a_comparison_writing_its_pause_discards_it(
    library: tuple[AutomationService, AppPaths, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancel wins until the comparison ends: one asked while it writes its pause still
    discards the progress (it was answered "requested" and left a paused comparison)."""

    service, paths, _music = library
    answers: list[dict[str, Any]] = []
    real_pause = checkpoints.CheckpointSession.pause

    def pause(session: checkpoints.CheckpointSession) -> None:
        try:
            real_pause(session)
        except checkpoints.ComparisonPaused:
            answers.append(_control(service, "pause"))
            answers.append(_control(service, "cancel"))
            raise

    monkeypatch.setattr(checkpoints.CheckpointSession, "pause", pause)

    page = service.audit_duplicate_copies(patterns="compare", max_groups=2)

    # A second Pause changes nothing (it is pausing); the Cancel is honoured as it ends.
    assert [answer["outcome"] for answer in answers] == ["requested", "requested"]
    assert not page["paused"] and page["checkpoint"]["set_aside"] == "cancelled"
    assert not page["checkpoint"]["exists"] and _no_checkpoint_left(paths)


def test_controls_with_no_comparison_running_say_what_they_did(
    library: tuple[AutomationService, AppPaths, Path],
) -> None:
    service, paths, _music = library

    nothing = _control(service, "pause")
    assert nothing["outcome"] == "already_finished" and not nothing["requested"]
    assert nothing["message"] == "No comparison is running, so there was nothing to pause."
    assert not (paths.cache_dir / CONTROL_NAME).exists(), "no request is left for later"

    service.audit_duplicate_copies(patterns="compare", max_groups=2)
    cancelled = _control(service, "cancel")
    assert cancelled["outcome"] == "cancelled" and cancelled["discarded"]
    assert not cancelled["checkpoint"]["exists"]

    again = _control(service, "cancel")
    assert again["outcome"] == "already_finished" and not again["discarded"]
    assert again["message"].startswith("No comparison is running or paused")
    # A read stays a read.
    read = service.audit_duplicate_copies(patterns="checkpoint")
    assert read["read_only"] and "outcome" not in read


@pytest.mark.parametrize(
    "left",
    (
        {"comparison": "0" * 32, "request": "cancel", "decision": None},
        {"request": "cancel", "at": "2026-11-28T00:00:00+00:00"},
    ),
    ids=("for an earlier comparison", "without a comparison"),
)
def test_a_request_left_for_an_earlier_comparison_never_reaches_a_new_one(
    library: tuple[AutomationService, AppPaths, Path], left: dict[str, Any]
) -> None:
    service, paths, _music = library
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    (paths.cache_dir / CONTROL_NAME).write_text(json.dumps(left), encoding="utf-8")

    page = service.audit_duplicate_copies(patterns="compare")

    assert page["compared"] and not page["paused"]
    assert page["checkpoint"]["set_aside"] is None


def test_the_running_lock_names_the_comparison(
    library: tuple[AutomationService, AppPaths, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each comparison's lock carries its own identity, and the request is bound to it."""

    service, paths, _music = library
    seen: list[tuple[str, dict[str, Any]]] = []

    def progress(_done: int, total: int | None, _message: str) -> None:
        if total and not seen:
            lock = json.loads((paths.cache_dir / checkpoints.RUNNING_NAME).read_text("utf-8"))
            _control(service, "pause")
            control = json.loads((paths.cache_dir / CONTROL_NAME).read_text("utf-8"))
            seen.append((str(lock["comparison"]), control))

    service.audit_duplicate_copies(patterns="compare", progress=progress)

    identity, control = seen[0]
    assert len(identity) == 32
    assert control["comparison"] == identity and control["request"] == "pause"


def test_a_stale_control_lock_is_broken(
    library: tuple[AutomationService, AppPaths, Path],
) -> None:
    """A lock left by a process that ended while holding it doesn't block requests."""

    service, paths, _music = library
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    held = paths.cache_dir / CONTROL_LOCK_NAME
    held.write_text("", encoding="utf-8")
    old = time.time() - checkpoints.CONTROL_LOCK_STALE_SECONDS - 60
    os.utime(held, (old, old))

    assert _control(service, "pause")["outcome"] == "already_finished"
    assert not held.exists()


def test_a_held_control_lock_makes_a_request_wait_then_answers_it(
    library: tuple[AutomationService, AppPaths, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths, _music = library
    store = ComparisonCheckpoint(paths.cache_dir)
    waiting = threading.Event()
    released = threading.Event()

    def wait(_seconds: float) -> None:
        waiting.set()
        released.wait(timeout=30)

    monkeypatch.setattr(checkpoints, "_lock_wait", wait)
    results: list[dict[str, Any]] = []
    lock = store._control_lock()
    lock.__enter__()
    try:
        asker = threading.Thread(target=lambda: results.append(_control(service, "pause")))
        asker.start()
        assert waiting.wait(timeout=30), "the request waits for the lock"
        assert not results
    finally:
        lock.__exit__(None, None, None)
        released.set()
    asker.join(timeout=30)
    assert results and results[0]["outcome"] == "already_finished"


def test_a_control_lock_that_stays_busy_refuses_in_plain_words(
    library: tuple[AutomationService, AppPaths, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths, _music = library
    monkeypatch.setattr(checkpoints, "CONTROL_LOCK_WAIT_SECONDS", 0.0)
    lock = ComparisonCheckpoint(paths.cache_dir)._control_lock()
    lock.__enter__()
    try:
        with pytest.raises(ValueError, match=r"busy answering another request. Try again"):
            _control(service, "cancel")
    finally:
        lock.__exit__(None, None, None)
    assert CONTROL_LOCK_BUSY.endswith("Try again in a moment.")
