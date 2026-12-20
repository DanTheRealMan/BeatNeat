"""0.8.65: the glitch check alone answers Pause and Cancel while a share holds a file call.

The glitch check alone walks an MP3's frames without decoding it. When the network share
stopped answering while it looked at a file, the open or a read did not return, and Pause and
Cancel took effect only once that call did. Now each walk runs on a helper thread that the run
looks past every quarter second: a Cancel ends the run at once, and the held walk is left to end
by itself. With several worker processes the run looks at Cancel the same way while it waits
for them. Synthetic files and databases only; the walk is a fake that waits.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import _earlier, _no_decode, _store

from beatneat.audio.mpeg_stream_continuity import StreamContinuity
from beatneat.automation import decode_verify_runs
from beatneat.db.decode_verify_repository import verification_key

__all__ = ["library"]


def test_cancel_ends_the_glitch_check_while_a_share_holds_a_walk(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path) for path in ordered])
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _no_decode)
    share_answers = threading.Event()
    started: list[str] = []

    def walk(path: str, size: int, _mtime: int) -> Any:
        started.append(path)
        assert share_answers.wait(30)  # the share does not answer until the test lets it
        return path, StreamContinuity(frames=100, state="checked"), size, None

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    cancel = threading.Event()
    outcome: list[dict[str, Any]] = []
    run = threading.Thread(
        target=lambda: outcome.append(
            service.audit_decodes(
                mode="stream_only", paths=ordered, workers=1, is_cancelled=cancel.is_set
            )
        ),
        daemon=True,
    )
    try:
        run.start()
        deadline = time.monotonic() + 10
        while not started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert started == [str(ordered[0])]

        cancel.set()
        run.join(5)

        # Before, the run waited for the held walk to return.
        assert not run.is_alive(), "Cancel waited for the share"
        assert outcome and outcome[0]["cancelled"], outcome
        assert outcome[0]["stored"] == 0, outcome  # the held walk's file was not counted
        assert started == [str(ordered[0])]  # no other file was started
    finally:
        share_answers.set()
        run.join(10)


def test_a_walk_that_answers_is_saved_as_before(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path) for path in ordered])
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _no_decode)

    def walk(path: str, size: int, _mtime: int) -> Any:
        return path, StreamContinuity(frames=100, state="checked"), size, None

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)

    result = service.audit_decodes(mode="stream_only", paths=ordered, workers=1)

    assert result["stored"] == len(ordered), result
    assert all(
        _store(service)
        .get_many([verification_key(path)])[verification_key(path)]
        .measurement.stream_state
        == "checked"
        for path in ordered
    )


def test_cancel_ends_the_glitch_check_while_worker_processes_hold_their_walks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def held_map(
        _function: Callable[..., Any], _items: Any, **options: Any
    ) -> Iterator[tuple[str, Any, int, str | None]]:
        # The workers' walks do not return (a share that does not answer); the map waits for
        # them and looks at should_stop meanwhile, as ordered_map does.
        should_stop = options.get("should_stop")
        deadline = time.monotonic() + 10
        while should_stop is None or not should_stop():
            if time.monotonic() > deadline:
                raise AssertionError("Cancel waited for the workers' walks")
            time.sleep(0.01)
        yield from ()

    monkeypatch.setattr(decode_verify_runs, "ordered_map", held_map)
    cancel = threading.Event()
    timer = threading.Timer(0.1, cancel.set)  # Cancel while the walks are held
    items = [("Harbour Lights.mp3", 4_000, 1), ("Paper Boats.mp3", 4_000, 1)]

    timer.start()
    try:
        outcomes = list(
            decode_verify_runs.DecodeVerifyRuns._stream_outcomes(items, 2, cancel.is_set)
        )
    finally:
        timer.cancel()

    # Before, the run waited for the workers to return.
    assert outcomes == []


def _held_walks(monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], threading.Event]:
    """The walk waits until the share answers; each walk's file is kept in ``started``."""

    share_answers = threading.Event()
    started: list[str] = []

    def walk(path: str, size: int, _mtime: int) -> Any:
        started.append(path)
        assert share_answers.wait(30)
        return path, StreamContinuity(frames=100, state="checked"), size, None

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    return started, share_answers


def _until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_each_pause_leaves_at_most_one_held_walk_per_share(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pause, Continue and Pause again while the share holds the same file: the walk a Pause
    left behind is waited for, never joined by another. Before, each Pause left one more held
    walk with the file open."""

    started, share_answers = _held_walks(monkeypatch)
    item = ("//nas-pause-test/music/Harbour Lights.mp3", 4_000, 1)
    paused = lambda: True  # noqa: E731 - Pause pressed
    try:
        assert decode_verify_runs._walk_within(item, paused) is None
        _until(lambda: bool(started))
        for _continue_then_pause in range(3):
            assert decode_verify_runs._walk_within(item, paused) is None
        assert started == [item[0]]

        share_answers.set()  # the share answers: the next walk starts once the held one ended
        outcome = decode_verify_runs._walk_within(item, lambda: False)

        assert outcome is not None and outcome[0] == item[0]
        assert started == [item[0], item[0]]
    finally:
        share_answers.set()


def test_a_held_walk_on_one_share_does_not_hold_another_share(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started, share_answers = _held_walks(monkeypatch)
    held = ("//nas-held-test/music/Paper Boats.mp3", 4_000, 1)
    other = ("//nas-other-test/music/Lantern Song.mp3", 4_000, 1)
    try:
        assert decode_verify_runs._walk_within(held, lambda: True) is None
        _until(lambda: held[0] in started)

        assert decode_verify_runs._walk_within(other, lambda: True) is None
        _until(lambda: other[0] in started)
    finally:
        share_answers.set()
