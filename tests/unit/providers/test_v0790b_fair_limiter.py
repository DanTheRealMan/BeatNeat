"""0.7.90 (part B): the shared provider limiters give callers fair turns and report their waits.

Deep Research and artwork discovery share MusicBrainz's one request a
second. A research chunk took about 6 minutes alone and 11-15 minutes while discovery ran, with
limiter waits of 1,800-3,000 s per chunk: the waiting threads won the limiter's lock in no order.
Now an interactive request goes first, batch research and the others take turns by
``provider_rate_research_share`` (stride scheduling), each kind's requests and waits are
counted, and ``system.activity`` reports them. No network.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import provider_runtime
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.providers import http as http_module
from beatneat.providers.http import (
    FairTurns,
    ObservedCancellation,
    RateLimiter,
    limiter_caller_of,
    limiter_caller_scope,
    tagged_cancellation,
)


@pytest.fixture(autouse=True)
def _share() -> Iterator[None]:
    before = http_module.research_share()
    yield
    http_module.set_research_share(before)


def _served(turns: FairTurns, share: float, count: int) -> list[str]:
    order: list[str] = []
    callers: dict[int, str] = {}
    for _ in range(count):
        ticket = turns.chosen()
        assert ticket is not None
        caller = callers.get(ticket) or next(
            name
            for name in ("interactive", "research", "discovery", "other")
            if ticket in turns._queues[name]
        )
        turns.start(ticket, caller, share)
        order.append(caller)
    return order


def _queue(turns: FairTurns, caller: str, count: int) -> None:
    for _ in range(count):
        turns.enqueue(caller)


def test_research_and_discovery_take_turns_by_the_share() -> None:
    even = FairTurns()
    _queue(even, "research", 10)
    _queue(even, "discovery", 10)
    assert _served(even, 0.5, 8) == ["research", "discovery"] * 4
    mostly_research = FairTurns()
    _queue(mostly_research, "research", 20)
    _queue(mostly_research, "discovery", 20)
    first_ten = _served(mostly_research, 0.8, 10)
    assert first_ten.count("research") == 8 and first_ten.count("discovery") == 2
    mostly_discovery = FairTurns()
    _queue(mostly_discovery, "discovery", 20)
    _queue(mostly_discovery, "research", 20)
    assert _served(mostly_discovery, 0.2, 10).count("discovery") == 8


def test_an_interactive_request_goes_first_and_an_idle_kind_saves_no_credit() -> None:
    turns = FairTurns()
    _queue(turns, "research", 6)
    for _ in range(4):  # research alone: its pass grows
        _served(turns, 0.5, 1)
    _queue(turns, "discovery", 4)
    turns.enqueue("interactive")
    order = _served(turns, 0.5, 5)
    assert order[0] == "interactive"
    # Discovery rejoins level with research: they alternate, research is not starved.
    assert order[1:] == ["research", "discovery", "research", "discovery"]
    # Discovery and other share their turns, the earliest first.
    shared = FairTurns()
    shared.enqueue("other")
    shared.enqueue("discovery")
    assert _served(shared, 0.5, 2) == ["other", "discovery"]


def test_callers_are_named_by_their_cancellation_or_their_thread() -> None:
    assert limiter_caller_of(None) == "other"
    assert limiter_caller_of(lambda: False) == "other"
    research = tagged_cancellation(lambda: False, "research")
    assert limiter_caller_of(research) == "research"
    # The innermost caller wins; an observer is kept.
    observer = object()
    inner = ObservedCancellation(lambda: False, observer, caller="interactive")  # type: ignore[arg-type]
    outer = tagged_cancellation(inner, "discovery")
    assert limiter_caller_of(outer) == "interactive" and outer.observer is observer
    with limiter_caller_scope("interactive"):
        assert limiter_caller_of(None) == "interactive"
        with limiter_caller_scope("discovery"):
            assert limiter_caller_of(None) == "interactive"
        with limiter_caller_scope("discovery", override=True):
            assert limiter_caller_of(None) == "discovery"
    assert limiter_caller_of(None) == "other"
    with pytest.raises(ValueError):
        tagged_cancellation(None, "everyone")


def test_the_limiter_serves_waiting_threads_in_fair_turns_and_counts_their_waits() -> None:
    http_module.set_research_share(0.5)
    limiter = RateLimiter(requests_per_second=50.0)
    limiter.acquire(is_cancelled=tagged_cancellation(None, "research"))
    order: list[str] = []
    lock = threading.Lock()
    gate = threading.Event()

    def take(caller: str) -> None:
        gate.wait(5)
        limiter.acquire(is_cancelled=tagged_cancellation(None, caller))
        with lock:
            order.append(caller)

    threads = [
        threading.Thread(target=take, args=(caller,))
        for caller in ["research"] * 6 + ["discovery"] * 6
    ]
    for thread in threads:
        thread.start()
    gate.set()
    for thread in threads:
        thread.join(timeout=10)
    assert len(order) == 12
    # After the first arrivals both kinds are queued: neither is starved.
    assert 2 <= order[:6].count("research") <= 4
    statistics = limiter.statistics()
    callers: dict[str, Any] = statistics["callers"]  # type: ignore[assignment]
    assert callers["research"]["requests"] == 7
    assert callers["discovery"]["requests"] == 6
    assert callers["discovery"]["wait_seconds"] > 0
    assert callers["interactive"]["requests"] == 0
    assert statistics["research_share"] == 0.5


def test_a_cancelled_waiter_leaves_its_turn() -> None:
    limiter = RateLimiter(requests_per_second=1.0)
    limiter.acquire()
    stop = threading.Event()
    errors: list[BaseException] = []

    def waiter() -> None:
        try:
            limiter.acquire(is_cancelled=tagged_cancellation(stop.is_set, "discovery"))
        except BaseException as error:  # the cancellation's ProviderHttpError
            errors.append(error)

    thread = threading.Thread(target=waiter)
    thread.start()
    time.sleep(0.1)
    stop.set()
    thread.join(timeout=5)
    assert errors and "cancelled" in str(errors[0])
    assert limiter.statistics()["callers"]["discovery"]["waiting_now"] == 0  # type: ignore[index]


def test_the_setting_reaches_the_limiters_and_system_activity_reports_them(
    tmp_path: Path,
) -> None:
    assert UserSettings().provider_rate_research_share == 50
    with pytest.raises(ValueError):
        UserSettings(provider_rate_research_share=95)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.update_settings({"provider_rate_research_share": 80})
        service._settings()
        assert http_module.research_share() == pytest.approx(0.8)
        limiter = provider_runtime._shared_rate_limiter("musicbrainz-test-v0790b", 1.0)
        limiter.acquire(is_cancelled=tagged_cancellation(None, "interactive"))
        activity = service.system_activity()
        entry = next(
            item
            for item in activity["provider_limiters"]
            if item["provider"] == "musicbrainz-test-v0790b"
        )
        assert entry["callers"]["interactive"]["requests"] == 1
        assert entry["research_share"] == pytest.approx(0.8)
        # 0.8.37 (part RP): the Full decode check reads files into its own results too.
        assert activity["lanes"]["cache_only_operations"] == [
            "audio.trim.find",
            "library.audio_quality.analyze",
            "library.decode_verify.check",
            "library.lossy_origin.audit",
            "library.lyrics.batch.lookup",
            "library.mood.batch.measure",
            "library.tempo_key.batch.measure",
        ]
    finally:
        service.close()
