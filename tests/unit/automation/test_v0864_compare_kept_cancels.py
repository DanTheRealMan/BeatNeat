"""0.8.64 (T1017f): a Cancel that is never lost, removal that is all or nothing, one reader.

* The window's confirmed Cancel is kept on disk first (``record_duplicate_cancel_intent``), and
  every later look at the comparison honours it: a Continue or a new comparison as it starts, a
  segment as it ends, a status read, another control. One naming the pause the checkpoint ends
  with discards it; any other is answered (``continued``, ``replaced``) and goes.
* A Cancel a segment accepted before its process stopped is honoured once its lock is stale.
* Removing the checkpoint is all or nothing: a refused partial file puts the checkpoint back, and
  the status offers Continue only while both files are there.
* The status, a control and the replay read the checkpoint the same way; a Continue keeps a
  torn line beside it and cuts it off before it adds its own.
* A receipt's group count is compared before a request reaches the segment it names.
* 0.8.64 (T1017g): the segment a Cancel names decides its comparison; a status read takes no
  lock over and says when it discarded; a refused put-back keeps the checkpoint; a kept Cancel
  is claimed before it is read and keeps its first answer; a refused discard of the segment's
  own Cancel waits (in the control file when its own file can't be written).
* 0.8.64 (T1017h): any error removing the files is a refusal and the segment still lets go of
  its lock; a read leaves kept Cancels to the comparison holding the lock.

A synthetic library on real services.
"""

from __future__ import annotations

import errno
import json
import os
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_compare_continue import _library, _open

from beatneat.automation import duplicate_compare_checkpoint as checkpoints
from beatneat.automation.duplicate_audit_memory import AUDIT_MEMORY
from beatneat.automation.duplicate_compare_checkpoint import (
    TORN_NAME,
    CheckpointSession,
    ComparisonCheckpoint,
    ComparisonPaused,
)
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


def _pause(
    service: AutomationService, *, mode: str = "start_over", size: int = 2, **options: Any
) -> dict[str, Any]:
    result = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint=mode, max_groups=size, **options
    )
    assert result["paused"], result["checkpoint"]
    return dict(result["checkpoint"])


def _receipt(checkpoint: dict[str, Any]) -> dict[str, Any]:
    return {
        "checkpoint_id": checkpoint["checkpoint_id"],
        "segment": checkpoint["segment_id"],
        "groups_done": checkpoint["groups_done"],
    }


def _cancel(service: AutomationService, **named: Any) -> dict[str, Any]:
    return dict(service.audit_duplicate_copies(patterns="checkpoint", control="cancel", **named))


def _store(service: AutomationService) -> ComparisonCheckpoint:
    return ComparisonCheckpoint(service.paths.cache_dir)


def _refuse(monkeypatch: pytest.MonkeyPatch, path: Path) -> list[int]:
    """Windows' sharing refusal on removing ``path`` (another handle holds it open)."""

    real = Path.unlink
    refusals: list[int] = []

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self == path:
            refusals.append(1)
            raise PermissionError("held open by another handle")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(checkpoints, "_remove_wait", lambda _seconds: None)
    return refusals


@contextmanager
def _held_after_its_pause(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, Any]]:
    """A segment writes its pause, then waits (before it lets go) until released."""

    written, onward = threading.Event(), threading.Event()
    real = CheckpointSession.pause

    def hold(session: Any) -> None:
        try:
            real(session)
        except ComparisonPaused:
            written.set()
            _wait(onward)
            raise

    monkeypatch.setattr(CheckpointSession, "pause", hold)
    try:
        yield written, onward
    finally:
        onward.set()


# ---- all or nothing ----------------------------------------------------------------------------


@pytest.mark.parametrize("held", ["partial_path", "journal_path"])
def test_a_refused_removal_leaves_both_files_as_they_were(
    service: AutomationService,
    server: AutomationService,
    monkeypatch: pytest.MonkeyPatch,
    held: str,
) -> None:
    """The partial file went first and the checkpoint stayed when the checkpoint was refused,
    so the status offered Continue of a partial file that was gone. The checkpoint goes first
    now, and comes back when the partial file is refused."""

    _pause(service)
    store = _store(service)
    journal, partial = store.journal_path.read_bytes(), store.partial_path.read_bytes()
    refusals = _refuse(monkeypatch, getattr(store, held))

    with pytest.raises(ValueError, match="still in use"):
        _cancel(server)

    assert len(refusals) == checkpoints._REMOVE_ATTEMPTS
    monkeypatch.undo()
    assert store.journal_path.read_bytes() == journal
    assert store.partial_path.read_bytes() == partial
    assert _status(server)["can_continue"]
    assert _pause(server, mode="continue", size=1)["groups_done"] == 3


def test_continue_is_offered_only_while_both_files_are_there(
    service: AutomationService, server: AutomationService
) -> None:
    _pause(service)
    _store(service).partial_path.unlink()

    status = _status(server)

    assert status["exists"] and not status["can_continue"]
    assert status["cannot_continue"] == "incomplete"
    assert "missing" in status["reason"]
    with pytest.raises(ValueError, match="can't continue: Part of the paused comparison"):
        _pause(server, mode="continue", size=1)


def test_a_cancel_accepted_while_the_pause_was_written_waits_when_its_files_are_in_use(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Cancel the segment accepted as it wrote its pause found the checkpoint held by a status
    read: it was dropped, and the pause stayed resumable. It waits now, and the status says why
    the comparison can't continue; once the files are free a status read discards it."""

    first = _pause(service)
    store = _store(service)
    with ThreadPoolExecutor(max_workers=1) as pool, _held_after_its_pause(monkeypatch) as held:
        written, onward = held
        segment = pool.submit(_pause, service, mode="continue", size=1)
        _wait(written)
        assert _cancel(server)["outcome"] == "requested"
        refusals = _refuse(monkeypatch, store.journal_path)
        onward.set()
        result = segment.result(timeout=_WAIT_S)
    assert refusals and result["checkpoint_id"] == first["checkpoint_id"]

    waiting = _status(server)  # its files still in use: the read leaves the Cancel waiting
    assert waiting["exists"] and store.partial_path.is_file()
    assert not waiting["can_continue"] and waiting["cannot_continue"] == "cancelling"
    monkeypatch.undo()
    assert not _status(server)["exists"]  # the read honoured it once the files were free
    assert not store.partial_path.exists()


# ---- an accepted Cancel survives a restart ---------------------------------------------------


@pytest.mark.parametrize("named", ["unnamed", "segment"])
def test_a_cancel_accepted_before_the_server_stopped_is_honoured_after_its_restart(
    service: AutomationService, server: AutomationService, named: str
) -> None:
    """The server accepted Cancel (``requested``) and stopped before it applied it. Taking over
    its stale lock dropped the request, and the restarted server continued the comparison."""

    nonce = "stopped-segment"
    options = {"segment": nonce} if named == "segment" else {}
    pause = _pause(service, **options)
    store = _store(service)
    assert store.acquire(identity=nonce)
    store.bind(pause["checkpoint_id"])
    assert _cancel(server, **options)["outcome"] == "requested"
    assert store._beat is not None
    store._beat.set()  # the process stops: no heartbeat, no release
    stale = time.time() - checkpoints.RUNNING_STALE_SECONDS - 1
    os.utime(store.running_path, (stale, stale))

    restarted = _open(service.paths, Path())
    try:
        assert not _status(restarted)["exists"]
        with pytest.raises(ValueError, match="no paused comparison"):
            _pause(restarted, mode="continue", size=1)
    finally:
        restarted.close()


def test_a_continue_taking_over_a_stale_lock_honours_its_accepted_cancel(
    service: AutomationService, server: AutomationService
) -> None:
    pause = _pause(service)
    store = _store(service)
    assert store.acquire()
    store.bind(pause["checkpoint_id"])
    assert _cancel(server)["outcome"] == "requested"
    assert store._beat is not None
    store._beat.set()
    stale = time.time() - checkpoints.RUNNING_STALE_SECONDS - 1
    os.utime(store.running_path, (stale, stale))

    with pytest.raises(ValueError, match="no paused comparison"):
        _pause(server, mode="continue", size=1)


# ---- the window's Cancel, kept first ---------------------------------------------------------


def test_a_kept_cancel_is_honoured_by_the_next_continue_and_answers_its_window(
    service: AutomationService, server: AutomationService
) -> None:
    """The window closed before its Cancel reached the comparison: the Continue honours it."""

    pause = _pause(service)
    intent = service.record_duplicate_cancel_intent(**_receipt(pause))

    with pytest.raises(ValueError, match="no paused comparison"):
        _pause(server, mode="continue", size=1)
    answer = _cancel(service, **_receipt(pause), intent=intent)
    assert (answer["outcome"], answer["discarded"]) == ("cancelled", True)


def test_a_kept_cancel_for_a_pause_that_went_on_is_answered_continued(
    service: AutomationService, server: AutomationService
) -> None:
    pause = _pause(service)
    newer = _pause(server, mode="continue", size=1)
    intent = service.record_duplicate_cancel_intent(**_receipt(pause))

    assert _status(server)["groups_done"] == 3  # the read honoured it: it named another pause
    answer = _cancel(service, **_receipt(pause), intent=intent)
    assert (answer["outcome"], answer["discarded"]) == ("continued", False)
    assert _status(server)["segment_id"] == newer["segment_id"]


def test_a_kept_cancel_naming_a_segment_discards_its_pause_as_it_ends(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Cancel kept for the window's running segment and never sent (the window closed)."""

    first = _pause(service)
    with ThreadPoolExecutor(max_workers=1) as pool, _held_after_its_pause(monkeypatch) as held:
        written, onward = held
        segment = pool.submit(
            service.audit_duplicate_copies,
            patterns="compare",
            from_checkpoint="continue",
            max_groups=1,
            segment="window-nonce",
        )
        _wait(written)
        service.record_duplicate_cancel_intent(
            checkpoint_id=first["checkpoint_id"], segment="window-nonce", groups_done=None
        )
        onward.set()
        result = segment.result(timeout=_WAIT_S)

    assert not result["paused"] and result["checkpoint"]["set_aside"] == "cancelled"
    assert not _status(server)["exists"]


def test_a_withdrawn_cancel_changes_nothing(
    service: AutomationService, server: AutomationService
) -> None:
    pause = _pause(service)
    intent = service.record_duplicate_cancel_intent(**_receipt(pause))

    taken = service.withdraw_duplicate_cancel_intent(intent)

    assert taken["withdrawn"] and taken["checkpoint"]["groups_done"] == 2
    answer = _cancel(service, **_receipt(pause), intent=intent)
    assert (answer["outcome"], answer["discarded"]) == ("withdrawn", False)
    assert _status(server)["can_continue"]


def test_withdrawing_a_cancel_honoured_first_gives_its_answer(
    service: AutomationService, server: AutomationService
) -> None:
    pause = _pause(service)
    intent = service.record_duplicate_cancel_intent(**_receipt(pause))
    assert not _status(server)["exists"]  # a status read honoured it

    taken = service.withdraw_duplicate_cancel_intent(intent)

    assert not taken["withdrawn"]
    assert (taken["outcome"], taken["discarded"]) == ("cancelled", True)


def test_a_kept_cancel_names_something(service: AutomationService) -> None:
    with pytest.raises(ValueError, match="names the comparison"):
        service.record_duplicate_cancel_intent(checkpoint_id=None, segment=None)
    with pytest.raises(ValueError, match="Unknown Cancel"):
        _cancel(service, intent="../../elsewhere")


# ---- the comparison a segment's nonce names ---------------------------------------------------


def test_a_cancel_naming_the_segment_that_wrote_the_last_line_finds_its_comparison(
    service: AutomationService, server: AutomationService
) -> None:
    """The window's automatic Continue of a pause it never saw: the comparison's first line
    names the server's segment, and the window knew no comparison id (``replaced``)."""

    _pause(server)
    _pause(service, mode="auto", size=1, segment="window-nonce")

    answer = _cancel(service, segment="window-nonce")

    assert (answer["outcome"], answer["discarded"]) == ("cancelled", True)


def test_a_compare_tells_its_caller_which_comparison_it_works_on(
    service: AutomationService, server: AutomationService
) -> None:
    first = _pause(server)
    planned: list[str] = []

    _pause(service, mode="auto", size=1, on_plan=planned.append)

    assert planned == [first["checkpoint_id"]]


# ---- a receipt's group count ------------------------------------------------------------------


def test_a_receipt_with_another_count_does_not_reach_the_segment_writing_its_pause(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _pause(service)
    with ThreadPoolExecutor(max_workers=1) as pool, _held_after_its_pause(monkeypatch) as held:
        written, onward = held
        segment = pool.submit(_pause, service, mode="continue", size=1, segment="held")
        _wait(written)
        answer = _cancel(
            server, checkpoint_id=first["checkpoint_id"], segment="held", groups_done=2
        )
        onward.set()
        result = segment.result(timeout=_WAIT_S)

    assert (answer["outcome"], answer["discarded"]) == ("continued", False)
    assert result["groups_done"] == 3 and _status(server)["groups_done"] == 3


# ---- one reader ----------------------------------------------------------------------------------


def _without_segments(store: ComparisonCheckpoint) -> list[dict[str, Any]]:
    records = [json.loads(line) for line in store.journal_path.read_bytes().splitlines()]
    for record in records:
        record.pop("segment", None)
    return records


def test_a_torn_line_is_kept_aside_and_each_continue_compares_new_groups(
    service: AutomationService, server: AutomationService
) -> None:
    _pause(service)
    store = _store(service)
    lines = b"".join(json.dumps(r).encode() + b"\n" for r in _without_segments(store))
    torn = b'{"kind":"batch","done":'
    store.journal_path.write_bytes(lines + torn)

    assert _status(server)["groups_done"] == 2
    assert _pause(server, mode="continue", size=1)["groups_done"] == 3
    assert _status(server)["groups_done"] == 3
    assert _pause(server, mode="continue", size=1)["groups_done"] == 4
    assert (store.directory / TORN_NAME).read_bytes().startswith(torn)


def test_the_status_stops_where_the_replay_stops(
    service: AutomationService, server: AutomationService
) -> None:
    """An earlier version wrote a segment after a torn line: the lines after it are not read by
    the replay, and the status read from the end counted them."""

    _pause(service)
    _pause(service, mode="continue", size=1)
    store = _store(service)
    records = _without_segments(store)
    head = b"".join(json.dumps(r).encode() + b"\n" for r in records[:-2])
    tail = b"".join(json.dumps(r).encode() + b"\n" for r in records[-2:])
    store.journal_path.write_bytes(head + b'{"kind":"batch","done":' + tail)

    state = store.load()
    assert state is not None
    assert _status(server)["groups_done"] == state.done
    assert _pause(server, mode="continue", size=1)["groups_done"] == state.done + 1


def test_the_status_reads_only_what_was_added_since_it_last_read(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pause(service)
    store = _store(service)
    assert store.status(None)["groups_done"] == 2
    parsed: list[bytes] = []
    real = checkpoints._parsed

    def counting(raw: bytes) -> dict[str, Any] | None:
        parsed.append(raw)
        return real(raw)

    monkeypatch.setattr(checkpoints, "_parsed", counting)
    assert store.status(None)["groups_done"] == 2
    assert parsed == []
    with store.journal_path.open("ab") as journal:
        journal.write(b'{"kind":"paused","done":2,"segment":"another"}\n')
    assert store.status(None)["segment_id"] == "another"
    assert len(parsed) == 1


# ---- 0.8.64 (T1017g) ---------------------------------------------------------------------------


def test_a_cancel_naming_the_segment_that_wrote_the_pause_reaches_it_whatever_it_named(
    service: AutomationService, server: AutomationService
) -> None:
    """The window named the pause it knew before (the server had started over since): the
    segment named wrote the last line, so the Cancel is about its comparison (``replaced``)."""

    first = _pause(server)
    second = _pause(server, size=2)  # start over: a new comparison
    _pause(service, mode="auto", size=1, segment="window-nonce")

    answer = _cancel(service, checkpoint_id=first["checkpoint_id"], segment="window-nonce")

    assert second["checkpoint_id"] != first["checkpoint_id"]
    assert (answer["outcome"], answer["discarded"]) == ("cancelled", True)
    assert not _status(server)["exists"]


def test_a_status_read_never_takes_over_a_running_lock(
    service: AutomationService, server: AutomationService
) -> None:
    """A segment whose heartbeat paused past ``RUNNING_STALE_SECONDS`` (a system sleep, a clock
    step): a status read removed its lock, and a later Continue could open the same files."""

    _pause(service)
    store = _store(service)
    assert store.acquire(identity="live-segment")
    try:
        assert store._beat is not None
        store._beat.set()
        stale = time.time() - checkpoints.RUNNING_STALE_SECONDS - 1
        os.utime(store.running_path, (stale, stale))

        read = server.audit_duplicate_copies(patterns="checkpoint")
        assert read["read_only"] and not read["discarded"]
        assert store.running_path.exists()
        assert json.loads(store.running_path.read_text("utf-8"))["comparison"] == "live-segment"
    finally:
        store._unlock()


def test_a_refused_put_back_keeps_both_files(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The partial file was refused and putting the checkpoint back failed: the answer said
    "still in use" with the checkpoint gone. It is moved aside now and copied back."""

    _pause(service)
    store = _store(service)
    journal = store.journal_path.read_bytes()
    _refuse(monkeypatch, store.partial_path)

    def refuse_put_back(_self: Any, _aside: Path) -> None:
        raise OSError("Synthetic refusal of the rename back.")

    monkeypatch.setattr(ComparisonCheckpoint, "_put_back", refuse_put_back)
    with pytest.raises(ValueError, match="still in use"):
        _cancel(server)

    monkeypatch.undo()
    assert store.journal_path.read_bytes() == journal
    assert not (store.directory / checkpoints.DISCARDING_NAME).exists()
    assert _status(server)["can_continue"]


def test_a_removal_that_cannot_put_the_checkpoint_back_says_it_went(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pause(service)
    store = _store(service)
    _refuse(monkeypatch, store.partial_path)

    def refuse(_self: Any, _value: Any) -> None:
        raise OSError("Synthetic refusal.")

    monkeypatch.setattr(ComparisonCheckpoint, "_put_back", refuse)
    monkeypatch.setattr(ComparisonCheckpoint, "_copy_back", refuse)
    with pytest.raises(ValueError, match="checkpoint was removed") as refused:
        _cancel(server)

    assert "still in use" not in str(refused.value)
    monkeypatch.undo()
    assert not _status(server)["exists"]
    _cancel(server)  # Cancel again finishes: the partial file goes
    assert not store.partial_path.exists()
    assert not (store.directory / checkpoints.DISCARDING_NAME).exists()


def test_a_read_that_discards_says_it_is_not_read_only(
    service: AutomationService, server: AutomationService
) -> None:
    pause = _pause(service)
    service.record_duplicate_cancel_intent(**_receipt(pause))

    read = server.audit_duplicate_copies(patterns="checkpoint")

    assert not read["checkpoint"]["exists"]
    assert read["discarded"] and not read["read_only"]
    again = server.audit_duplicate_copies(patterns="checkpoint")
    assert again["read_only"] and not again["discarded"]


def test_a_saved_page_read_that_discards_says_so(
    service: AutomationService, server: AutomationService
) -> None:
    pause = _pause(service)
    service.record_duplicate_cancel_intent(**_receipt(pause))

    page = server.audit_duplicate_copies(patterns="saved")

    assert not page["checkpoint"]["exists"]
    assert page["discarded"] and not page["read_only"]
    assert server.audit_duplicate_copies(patterns="saved")["read_only"]


def test_a_kept_cancel_honoured_twice_keeps_its_first_answer(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its claim could not be removed (a scanner held it): the next look honoured it again and
    wrote "already finished" over "cancelled"."""

    pause = _pause(service)
    intent = service.record_duplicate_cancel_intent(**_receipt(pause))
    real = Path.unlink
    refused: list[Path] = []

    def unlink(path: Path, missing_ok: bool = False) -> None:
        if path.suffix == ".claim" and not refused:
            refused.append(path)
            raise PermissionError("Synthetic scanner handle.")
        real(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    assert not _status(server)["exists"]
    monkeypatch.undo()
    assert refused
    _status(server)  # the claim left behind is not decided again

    answer = _cancel(service, **_receipt(pause), intent=intent)
    assert (answer["outcome"], answer["discarded"]) == ("cancelled", True)
    assert not refused[0].exists()


def test_a_kept_cancel_unreadable_for_a_moment_waits_again(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It was read before it was claimed, and a moment's refusal answered it "nothing to
    cancel" and dropped it. It is claimed first now; one that can't be read waits again."""

    pause = _pause(service)
    intent = service.record_duplicate_cancel_intent(**_receipt(pause))
    real = ComparisonCheckpoint._read_json
    flaked: list[Path] = []

    def flaky(self: Any, path: Path) -> dict[str, Any] | None:
        if path.suffix == ".claim" and not flaked:
            flaked.append(path)
            return None  # a transient sharing refusal (a scanner)
        return real(self, path)

    monkeypatch.setattr(ComparisonCheckpoint, "_read_json", flaky)
    assert _status(server)["exists"]  # not honoured yet: it waits again
    assert flaked
    folder = _store(service).intents_path
    assert (folder / f"{intent}.json").is_file()

    answer = _cancel(service, **_receipt(pause), intent=intent)
    assert (answer["outcome"], answer["discarded"]) == ("cancelled", True)


def test_an_in_segment_cancel_whose_removal_is_refused_waits(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This process's Cancel ends a Continue and its discard is refused (a handle on the
    checkpoint): nothing kept it, and the next status offered Continue."""

    _pause(service)
    store = _store(service)
    _refuse(monkeypatch, store.journal_path)
    with pytest.raises(ValueError, match="still in use"):
        service.audit_duplicate_copies(
            patterns="compare",
            from_checkpoint="continue",
            max_groups=1,
            cancel_requested=lambda: True,
        )

    status = _status(server)
    assert status["exists"] and status["cannot_continue"] == "cancelling"
    monkeypatch.undo()
    assert not _status(server)["exists"]  # discarded once it was free
    assert not store.partial_path.exists()


def test_a_refused_cancel_that_cannot_be_kept_as_a_file_waits_in_the_control_file(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kept Cancel's own write failed too, and the Cancel was dropped (the write's error
    was suppressed). It waits in the control file now, as one a stopped segment accepted."""

    first = _pause(service)
    store = _store(service)
    with ThreadPoolExecutor(max_workers=1) as pool, _held_after_its_pause(monkeypatch) as held:
        written, onward = held
        segment = pool.submit(_pause, service, mode="continue", size=1)
        _wait(written)
        assert _cancel(server)["outcome"] == "requested"
        _refuse(monkeypatch, store.journal_path)

        def refuse(_self: Any, **_named: Any) -> str:
            raise OSError("Synthetic refusal of the Cancel's file.")

        monkeypatch.setattr(ComparisonCheckpoint, "record_intent", refuse)
        onward.set()
        result = segment.result(timeout=_WAIT_S)

    assert result["checkpoint_id"] == first["checkpoint_id"]
    waiting = _status(server)
    assert waiting["exists"] and waiting["cannot_continue"] == "cancelling"
    assert json.loads(store.control_path.read_text("utf-8"))["decision"] == "cancelled"
    monkeypatch.undo()
    assert not _status(server)["exists"]
    with pytest.raises(ValueError, match="no paused comparison"):
        _pause(server, mode="continue", size=1)


def test_a_stopped_segments_cancel_stays_when_it_cannot_be_kept_waiting(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    nonce = "stopped-segment"
    _pause(service, segment=nonce)
    store = _store(service)
    assert store.acquire(identity=nonce)
    assert _cancel(server, segment=nonce)["outcome"] == "requested"
    assert store._beat is not None
    store._beat.set()
    stale = time.time() - checkpoints.RUNNING_STALE_SECONDS - 1
    os.utime(store.running_path, (stale, stale))
    _refuse(monkeypatch, store.journal_path)

    def refuse(_self: Any, **_named: Any) -> str:
        raise OSError("Synthetic refusal of the Cancel's file.")

    monkeypatch.setattr(ComparisonCheckpoint, "record_intent", refuse)
    with pytest.raises(ValueError, match="still in use"):
        _pause(server, mode="auto", size=1)  # taking the lock over: its Cancel can't apply

    assert store.control_path.is_file()  # never dropped
    assert _status(server)["cannot_continue"] == "cancelling"
    monkeypatch.undo()
    assert not _status(server)["exists"]


# ---- 0.8.64 (T1017h) ---------------------------------------------------------------------------


def _no_hard_links(monkeypatch: pytest.MonkeyPatch) -> None:
    """A cache folder on a share without hard links (SMB, a NAS, FAT)."""

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(errno.EOPNOTSUPP, "Hard links are not supported on this share.")

    monkeypatch.setattr(os, "link", refuse)


def test_an_io_error_in_the_removal_never_leaves_the_lock_held(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Cancel reached the segment as it wrote its pause, and moving the checkpoint aside
    failed with a network error, not a sharing refusal: the error left ``release`` before the
    lock went, its heartbeat kept it fresh, and every later comparison was refused."""

    first = _pause(service)
    store = _store(service)
    aside = store.directory / checkpoints.DISCARDING_NAME
    real_replace = os.replace
    monkeypatch.setattr(checkpoints, "_remove_wait", lambda _seconds: None)
    with ThreadPoolExecutor(max_workers=1) as pool, _held_after_its_pause(monkeypatch) as held:
        written, onward = held
        segment = pool.submit(_pause, service, mode="continue", size=1)
        _wait(written)
        assert _cancel(server)["outcome"] == "requested"
        _no_hard_links(monkeypatch)

        def replace(source: Any, target: Any) -> None:
            if Path(target) == aside:
                raise OSError(errno.EIO, "An unexpected network error occurred.")
            real_replace(source, target)

        monkeypatch.setattr(os, "replace", replace)
        onward.set()
        result = segment.result(timeout=_WAIT_S)

    assert not store.running()
    assert result["checkpoint_id"] == first["checkpoint_id"]
    waiting = _status(server)  # the Cancel waits for its files
    assert waiting["exists"] and waiting["cannot_continue"] == "cancelling"
    monkeypatch.undo()
    assert not _status(server)["exists"]  # carried out once the share answers again


def test_an_io_error_removing_the_partial_file_is_a_refusal(
    service: AutomationService, server: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pause(service)
    store = _store(service)
    journal, partial = store.journal_path.read_bytes(), store.partial_path.read_bytes()
    real = Path.unlink

    def unlink(path: Path, missing_ok: bool = False) -> None:
        if path == store.partial_path:
            raise OSError(errno.EIO, "An unexpected network error occurred.")
        real(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(checkpoints, "_remove_wait", lambda _seconds: None)
    with pytest.raises(ValueError, match="could not be removed just now"):
        _cancel(server)

    monkeypatch.undo()
    assert store.journal_path.read_bytes() == journal
    assert store.partial_path.read_bytes() == partial
    assert _status(server)["can_continue"]


@pytest.mark.parametrize("lock", ["stale", "fresh"])
def test_a_read_leaves_kept_cancels_to_the_comparison_holding_the_lock(
    service: AutomationService, server: AutomationService, lock: str
) -> None:
    """A segment took the lock to continue a pause and had not opened its files when the
    window's late Cancel of that pause was kept. After a sleep its lock looked stale, and a
    status read discarded the pause under the live segment. Reads leave it to the comparison
    taking the lock over, or to this one as it lets go."""

    paused = _pause(service)
    store = _store(service)
    assert store.acquire(identity="live-segment", plan=lambda: paused["checkpoint_id"])
    try:
        intent = service.record_duplicate_cancel_intent(**_receipt(paused))
        if lock == "stale":
            assert store._beat is not None
            store._beat.set()
            stale = time.time() - checkpoints.RUNNING_STALE_SECONDS - 1
            os.utime(store.running_path, (stale, stale))

        read = server.audit_duplicate_copies(patterns="checkpoint")

        assert read["checkpoint"]["exists"] and read["read_only"]
        assert (store.intents_path / f"{intent}.json").is_file()
    finally:
        store.release()
    assert not _status(server)["exists"]  # it named the pause, which nothing continued
