"""0.8.64 (T1017e): a pause's exact receipt, and Cancels that name it.

Every pause leaves a receipt: the comparison's ``checkpoint_id``, the nonce of the segment that
wrote it (``segment_id``) and its ``groups_done``. A comparison's result gives the receipt it
wrote itself, read while it still held the comparison (it re-read the shared status after
letting go, and could report another comparison's). A Cancel that names a receipt, or the nonce
of a running segment, deletes the progress only while it is still that exact pause, under the
control lock; otherwise it answers ``replaced`` (another comparison) or ``continued`` (the same
comparison went on in a newer segment) and does nothing. A segment takes the comparison already
naming the comparison it works on, so no request is ever conditional, and a named request never
replaces one that names nothing (the automation server's, HTTP, MCP). A synthetic library on
real services.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_compare_continue import _groups, _library, _open

from beatneat.automation.duplicate_audit_memory import AUDIT_MEMORY
from beatneat.automation.duplicate_compare_checkpoint import (
    JOURNAL_NAME,
    CheckpointSession,
    ComparisonCheckpoint,
)
from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations
from beatneat.automation.service import AutomationService

_WAIT_S = 20.0


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    paths, music = _library(tmp_path)
    opened = _open(paths, music, scan=True)
    AUDIT_MEMORY.clear()
    try:
        opened.audit_duplicate_copies(patterns="compare")
        yield opened
    finally:
        opened.close()
        AUDIT_MEMORY.clear()


@pytest.fixture
def server(service: AutomationService) -> Iterator[AutomationService]:
    """A second service on the same library (the automation server beside a window)."""

    other = _open(service.paths, Path())
    try:
        yield other
    finally:
        other.close()


def _wait(event: threading.Event) -> None:
    assert event.wait(_WAIT_S), "the held step was never released"


def _status(service: AutomationService) -> dict[str, Any]:
    return dict(service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"])


def _pause(service: AutomationService, *, mode: str = "start_over", size: int = 2) -> Any:
    result = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint=mode, max_groups=size
    )
    assert result["paused"], result["checkpoint"]
    return result["checkpoint"]


def _receipt(checkpoint: dict[str, Any]) -> dict[str, Any]:
    return {
        "checkpoint_id": checkpoint["checkpoint_id"],
        "segment": checkpoint["segment_id"],
        "groups_done": checkpoint["groups_done"],
    }


def _cancel(service: AutomationService, **named: Any) -> dict[str, Any]:
    return dict(service.audit_duplicate_copies(patterns="checkpoint", control="cancel", **named))


def _hold_the_start(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> tuple[threading.Event, threading.Event]:
    """A comparison started with ``from_checkpoint=mode`` holds the comparison and waits before
    it looks at the paused one until the second event is set."""

    entered, onward = threading.Event(), threading.Event()
    real = DuplicateCopyOperations._comparison_session

    def held(operations: Any, store: Any, keys: Any, start: str, *args: Any, **kw: Any) -> Any:
        if start == mode:
            assert store.running()
            entered.set()
            _wait(onward)
        return real(operations, store, keys, start, *args, **kw)

    monkeypatch.setattr(DuplicateCopyOperations, "_comparison_session", held)
    return entered, onward


def test_each_pause_names_its_comparison_its_segment_and_its_groups(
    service: AutomationService,
) -> None:
    first = _pause(service)
    again = _pause(service, mode="continue", size=1)

    assert first["checkpoint_id"] == again["checkpoint_id"]
    assert first["segment_id"] and again["segment_id"]
    assert first["segment_id"] != again["segment_id"]  # each segment has its own
    assert (first["groups_done"], again["groups_done"]) == (2, 3)
    assert _receipt(_status(service)) == _receipt(again)  # a status read gives the same


def test_a_segment_reports_its_own_pause_not_one_written_after_it_let_go(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A paused (three groups) and let go of the comparison; before it read the status for its
    result, B started over and paused after four groups. A's result gave B's id and count, and a
    window then discarded B on A's Cancel. A gives its own receipt."""

    first = _pause(service)
    released, onward = threading.Event(), threading.Event()
    real_release = ComparisonCheckpoint.release

    def held_release(store: ComparisonCheckpoint, **options: Any) -> bool:
        cancelled = real_release(store, **options)
        if options.get("paused") and not released.is_set():
            released.set()
            _wait(onward)
        return cancelled

    monkeypatch.setattr(ComparisonCheckpoint, "release", held_release)
    with ThreadPoolExecutor(max_workers=1) as executor:
        continued = executor.submit(
            service.audit_duplicate_copies,
            patterns="compare",
            from_checkpoint="continue",
            max_groups=1,
        )
        try:
            _wait(released)
            replacement = _pause(server, size=4)
        finally:
            onward.set()
        own = continued.result(timeout=_WAIT_S)["checkpoint"]

    assert own["checkpoint_id"] == first["checkpoint_id"] != replacement["checkpoint_id"]
    assert own["groups_done"] == 3 and own["segment_id"] != replacement["segment_id"]


def test_a_cancel_naming_the_pause_still_shown_discards_it(service: AutomationService) -> None:
    receipt = _receipt(_pause(service))

    answer = _cancel(service, **receipt)

    assert answer["outcome"] == "cancelled" and answer["discarded"], answer
    assert not _status(service)["exists"]


def test_a_cancel_naming_a_pause_that_was_continued_leaves_the_newer_one(
    service: AutomationService, server: AutomationService
) -> None:
    """The comparison went on in a newer segment and paused again (four groups): the receipt
    named the earlier pause, so nothing is done (``continued``)."""

    receipt = _receipt(_pause(service, size=3))
    newer = _pause(server, mode="continue", size=1)
    assert newer["checkpoint_id"] == receipt["checkpoint_id"] and newer["groups_done"] == 4

    answer = _cancel(service, **receipt)

    assert answer["outcome"] == "continued" and not answer["discarded"], answer
    assert "nothing was cancelled" in answer["message"]
    kept = _status(service)
    assert kept["groups_done"] == 4 and kept["can_continue"]


def test_a_cancel_naming_a_pause_that_is_being_continued_leaves_it(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    receipt = _receipt(_pause(service, size=3))
    entered, onward = _hold_the_start(monkeypatch, "continue")
    with ThreadPoolExecutor(max_workers=1) as executor:
        newer = executor.submit(
            server.audit_duplicate_copies,
            patterns="compare",
            from_checkpoint="continue",
            max_groups=1,
        )
        try:
            _wait(entered)
            answer = _cancel(service, **receipt)
        finally:
            onward.set()
        result = newer.result(timeout=_WAIT_S)

    assert answer["outcome"] == "continued" and not answer["discarded"], answer
    assert result["paused"] and result["checkpoint"]["set_aside"] is None
    assert _status(service)["groups_done"] == 4


def test_a_cancel_naming_a_pause_that_was_replaced_leaves_the_replacement(
    service: AutomationService, server: AutomationService
) -> None:
    receipt = _receipt(_pause(service))
    replacement = _pause(server, size=4)

    answer = _cancel(service, **receipt)

    assert answer["outcome"] == "replaced" and not answer["discarded"], answer
    assert _status(service)["checkpoint_id"] == replacement["checkpoint_id"]


def test_a_cancel_naming_a_pause_written_before_receipts_still_works(
    service: AutomationService,
) -> None:
    """A checkpoint an earlier version wrote: no id on its first line (its start time names
    it) and no segment on its pause."""

    _pause(service)
    journal = service.paths.cache_dir / JOURNAL_NAME
    lines = journal.read_bytes().splitlines(keepends=True)
    records = [json.loads(line) for line in lines]
    records[0].pop("checkpoint_id", None)
    for record in records:
        record.pop("segment", None)
    journal.write_bytes(b"".join(json.dumps(record).encode() + b"\n" for record in records))
    shown = _status(service)
    assert shown["checkpoint_id"] == records[0]["started_at"] and shown["segment_id"] is None

    answer = _cancel(service, **_receipt(shown))

    assert answer["outcome"] == "cancelled" and answer["discarded"], answer


def test_a_cancel_naming_a_running_segment_reaches_it(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window names its running segment (the nonce it gave it): the request is that
    segment's own, and is honoured, with no window needed afterwards."""

    finished = _groups(service)
    first = _pause(service)
    entered, onward = _hold_the_start(monkeypatch, "continue")
    with ThreadPoolExecutor(max_workers=1) as executor:
        continued = executor.submit(
            service.audit_duplicate_copies,
            patterns="compare",
            from_checkpoint="continue",
            segment="desktop-segment-1",
        )
        try:
            _wait(entered)
            answer = _cancel(
                service, segment="desktop-segment-1", checkpoint_id=first["checkpoint_id"]
            )
        finally:
            onward.set()
        result = continued.result(timeout=_WAIT_S)

    assert answer["outcome"] == "requested", answer
    assert result["checkpoint"]["set_aside"] == "cancelled"
    assert not _status(service)["exists"]
    assert _groups(service) == finished


def test_a_cancel_naming_a_segment_that_paused_meanwhile_discards_its_pause(
    service: AutomationService,
) -> None:
    """The segment (a Continue) paused and let go before the window's Cancel reached the
    comparison: the Cancel names it and the comparison it continued, and its pause (still the
    latest) is discarded."""

    _pause(service)
    own = _pause(service, mode="continue", size=1)

    answer = _cancel(service, segment=own["segment_id"], checkpoint_id=own["checkpoint_id"])

    assert answer["outcome"] == "cancelled" and answer["discarded"], answer
    assert not _status(service)["exists"]


def test_a_cancel_naming_a_new_segment_that_paused_and_was_continued(
    service: AutomationService, server: AutomationService
) -> None:
    """A segment that began the comparison (its nonce is on its first line) paused; a newer
    segment continued it. The Cancel names the first segment only: ``continued``."""

    own = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint="start_over", max_groups=2, segment="new-seg"
    )["checkpoint"]
    assert own["segment_id"] == "new-seg"
    _pause(server, mode="continue", size=1)

    answer = _cancel(service, segment="new-seg")

    assert answer["outcome"] == "continued" and not answer["discarded"], answer
    assert _status(service)["groups_done"] == 3


def test_a_cancel_reaching_a_segment_as_it_writes_its_pause_is_held_for_it(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The segment decided to pause and is writing it; the Cancel naming it is held for it and
    applied when it lets go: its pause is discarded."""

    _pause(service)
    writing, written = threading.Event(), threading.Event()
    real_pause = CheckpointSession.pause

    def held_pause(session: CheckpointSession) -> None:
        writing.set()
        _wait(written)
        real_pause(session)

    monkeypatch.setattr(CheckpointSession, "pause", held_pause)
    with ThreadPoolExecutor(max_workers=1) as executor:
        continued = executor.submit(
            service.audit_duplicate_copies,
            patterns="compare",
            from_checkpoint="continue",
            max_groups=1,
            segment="desktop-segment-2",
        )
        try:
            _wait(writing)
            answer = _cancel(service, segment="desktop-segment-2")
        finally:
            written.set()
        result = continued.result(timeout=_WAIT_S)

    assert answer["outcome"] == "requested", answer
    assert result["checkpoint"]["set_aside"] == "cancelled" and not result["paused"]
    assert not _status(service)["exists"]


def test_a_named_cancel_never_replaces_a_cancel_that_names_nothing(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While a comparison started over (not yet past setting the paused one aside), the API's
    Cancel (naming nothing) was answered ``requested``; the window's Cancel naming the paused
    comparison then replaced it, and the replacement went on. The named one is ``replaced``
    (the segment running already names its new comparison) and the API's Cancel stands."""

    old = _pause(service)
    entered, onward = _hold_the_start(monkeypatch, "start_over")
    with ThreadPoolExecutor(max_workers=1) as executor:
        replacement = executor.submit(
            server.audit_duplicate_copies,
            patterns="compare",
            from_checkpoint="start_over",
            max_groups=4,
        )
        try:
            _wait(entered)
            unnamed = _cancel(service)
            named = _cancel(service, checkpoint_id=old["checkpoint_id"])
            receipt = _cancel(service, **_receipt(old))
        finally:
            onward.set()
        result = replacement.result(timeout=_WAIT_S)

    assert unnamed["outcome"] == "requested", unnamed
    assert named["outcome"] == "replaced" and receipt["outcome"] == "replaced", (named, receipt)
    assert result["checkpoint"]["set_aside"] == "cancelled"
    assert not _status(service)["exists"]


def test_removing_the_progress_waits_out_a_status_reads_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refused to remove the checkpoint while a status read (the window's Cancel
    answer) held it open for a moment, and the comparison's own Cancel failed with "still in
    use". It is tried again for a short while; a handle that stays is still refused."""

    from beatneat.automation import duplicate_compare_checkpoint as checkpoints

    store = ComparisonCheckpoint(tmp_path)
    tmp_path.mkdir(exist_ok=True)
    store.journal_path.write_text("{}\n", encoding="utf-8")
    refusals = [2]
    real_unlink = Path.unlink

    def busy_unlink(path: Path, missing_ok: bool = False) -> None:
        if path == store.journal_path and refusals[0] > 0:
            refusals[0] -= 1
            raise PermissionError("synthetic: held by a status read")
        real_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", busy_unlink)
    monkeypatch.setattr(checkpoints, "_remove_wait", lambda _seconds: None)
    assert store.discard() and not store.journal_path.exists()

    store.journal_path.write_text("{}\n", encoding="utf-8")
    refusals[0] = 10_000
    with pytest.raises(ValueError, match="still in use"):
        store.discard()
