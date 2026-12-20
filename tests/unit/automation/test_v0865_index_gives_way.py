"""0.8.65: the index of Review in a browser gives way to a request the server is answering.

Below 20,000 tracks the server builds that index itself, once after each start, in Python
throughout. A request beside it takes the interpreter lock back after each of its statements, so it
ended when the build did: 0.2 s instead of 0.05 s at 3,000 tracks."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from beatneat.application import gui_yield
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.browser_review import projection


def _work(seconds: float) -> None:
    until = time.perf_counter() + seconds
    while time.perf_counter() < until:
        gui_yield.pause_for_gui()


def test_a_thread_gives_way_while_a_request_is_answered_and_not_for_ever() -> None:
    answering = threading.Event()
    asked: list[float] = []

    def request() -> bool:
        asked.append(time.perf_counter())
        return answering.is_set()

    with gui_yield.giving_way_to_requests(request):
        _work(0.02)
        assert asked  # looked, and went on at once
        answering.set()
        timer = threading.Timer(0.05, answering.clear)
        timer.start()
        started = time.perf_counter()
        while answering.is_set():
            gui_yield.pause_for_gui()
        assert time.perf_counter() - started >= 0.03
        timer.join()

        # A request that never ends holds it for the one short total, no longer.
        answering.set()
        started = time.perf_counter()
        _work(gui_yield.MAX_GIVING_WAY_SECONDS + 0.05)
        before = len(asked)
        _work(0.02)
        assert len(asked) == before, "it kept on waiting after its total"
        assert time.perf_counter() - started < gui_yield.MAX_GIVING_WAY_SECONDS + 1.0
    asked.clear()
    _work(0.01)
    assert not asked, "a thread outside the block asked"


def test_only_the_thread_in_the_block_gives_way() -> None:
    asked: list[int] = []

    def request() -> bool:
        asked.append(threading.get_ident())
        return False

    with gui_yield.giving_way_to_requests(request):
        other = threading.Thread(target=_work, args=(0.02,))
        other.start()
        other.join()
        assert asked == []
        _work(0.01)
    assert set(asked) == {threading.get_ident()}


def test_a_request_counts_for_its_first_moment_and_a_run_never() -> None:
    activity = ActivityRegistry()
    assert not activity.answering(10.0)
    run = activity.begin("library.scan", transport="http", run_id="run-1")
    assert not activity.answering(10.0)
    with activity.track("review.queue.list", transport="http"):
        assert activity.answering(10.0)
        time.sleep(0.02)
        assert not activity.answering(0.01)
    assert not activity.answering(10.0)
    activity.end(run, outcome="completed")


def test_the_index_build_gives_way_to_browser_pages_and_interface_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    activity = ActivityRegistry()

    class _Session:
        def __enter__(self) -> _Session:
            return self

        def __exit__(self, *_error: object) -> None:
            return None

        def scalar(self, _statement: object) -> int:
            return 1

    settings = SimpleNamespace(model_dump=lambda mode: {})
    model = projection.ReviewReadModel(
        SimpleNamespace(session_factory=_Session, activity=activity, paths=None),
        settings=lambda: settings,
        refs=projection.RefCodec(),
        revision=SimpleNamespace(current=lambda: "1"),  # type: ignore[arg-type]
        reads=_Session,  # type: ignore[arg-type]
        background=False,
    )
    monkeypatch.setattr(model, "roots", lambda: ())
    monkeypatch.setattr(model, "_routing", lambda: ("score", 80))
    seen: list[bool] = []

    def read(_function: object, _factory: object, _args: object, *, rows: int) -> object:
        answering, left = gui_yield._SLICE.requests
        assert left == gui_yield.MAX_GIVING_WAY_SECONDS
        seen.append(answering())
        with model.answering():
            seen.append(answering())
        with activity.track("review.queue.list", transport="http"):
            seen.append(answering())
        seen.append(answering())
        return "packed"

    index = SimpleNamespace(facets=SimpleNamespace(bits={}))

    def unpack(packed: object, *, clock: object) -> SimpleNamespace:
        assert packed == "packed"
        return index

    monkeypatch.setattr(projection, "read_in_worker", read)
    monkeypatch.setattr(projection, "_unpack_index", unpack)
    assert model.build_now() is index
    assert seen == [False, True, True, False]
