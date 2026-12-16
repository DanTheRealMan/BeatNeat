"""v0.7.15: library.deep_research runs tracks in parallel lanes, copies of one song together."""

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.automation.service as automation_module
from beatneat.automation.service import AutomationService, _deep_research_groups


def _record(
    path: str, artist: str | None, title: str | None, fingerprint: int | None = None
) -> Any:
    return SimpleNamespace(
        path=Path(path), artist=artist, title=title, current_fingerprint_id=fingerprint
    )


def test_copies_of_a_song_and_duplicate_audio_share_a_group() -> None:
    records = [
        _record("a.mp3", "Donna Summer", "Hot Stuff", 1),
        _record("b.mp3", "Queen", "We Are the Champions", 2),
        _record("c.mp3", "Donna Summer feat. X", "Hot Stuff (Radio Edit)", 3),
        _record("d.mp3", "Unknown", "Track 01", 2),
        _record("e.mp3", None, None, None),
        _record("f.mp3", None, None, None),
    ]

    groups = _deep_research_groups(records)

    assert sorted(sorted(group) for group in groups) == [[0, 2], [1, 3], [4], [5]]
    assert sum(len(group) for group in groups) == len(records)


def test_deep_research_runs_groups_in_parallel_and_keeps_request_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        _record(f"{index}.mp3", f"Artist {index}", f"Song {index}", index) for index in range(6)
    ]
    records.append(_record("copy.mp3", "Artist 0", "Song 0", 99))
    lock = threading.Lock()
    active = peak = 0
    threads: dict[str, str] = {}

    class FakeDeepResearch:
        def identify(self, path: Path) -> dict[str, str]:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                threads[path.name] = threading.current_thread().name
            time.sleep(0.05)
            with lock:
                active -= 1
            return {"path": path.name}

    monkeypatch.setattr(
        automation_module,
        "create_deep_research_service",
        lambda *_args, **_kwargs: FakeDeepResearch(),
    )
    service: Any = SimpleNamespace(
        _inventory_records=lambda *_args, **_kwargs: records,
        _settings=lambda: object(),
        session_factory=object(),
    )
    service._deep_research_in_lanes = AutomationService._deep_research_in_lanes.__get__(service)

    result = AutomationService.identify(service, [record.path for record in records], deep=True)

    assert result["mode"] == "deep"
    assert [item["path"] for item in result["items"]] == [record.path.name for record in records]
    assert peak > 1
    assert threads["copy.mp3"] == threads["0.mp3"]


def test_a_failed_track_is_reported_and_the_others_finish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.7.29: one track's unexpected error no longer fails the call (it did until 0.7.28)."""

    records = [_record("a.mp3", "A", "One", 1), _record("b.mp3", "B", "Two", 2)]

    class FailingDeepResearch:
        def identify(self, path: Path) -> dict[str, str]:
            if path.name == "b.mp3":
                raise RuntimeError("provider stalled")
            return {"path": path.name}

    monkeypatch.setattr(
        automation_module,
        "create_deep_research_service",
        lambda *_args, **_kwargs: FailingDeepResearch(),
    )
    service: Any = SimpleNamespace(
        _inventory_records=lambda *_args, **_kwargs: records,
        _settings=lambda: object(),
        session_factory=object(),
    )
    service._deep_research_in_lanes = AutomationService._deep_research_in_lanes.__get__(service)

    result = AutomationService.identify(service, [record.path for record in records], deep=True)

    first, second = result["items"]
    assert first == {"path": "a.mp3"}
    assert second["disposition"] == "failed"
    assert second["summary"].startswith(
        "Deep Research stopped on an unexpected error (RuntimeError: provider stalled)"
    )
    assert result["failed_tracks"] == 1


def test_deep_research_reports_batch_limiter_wait_and_timeout_totals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.7.18: the same totals library.process reports, summed from the per-track items."""

    records = [_record("a.mp3", "A", "One", 1), _record("b.mp3", "B", "Two", 2)]
    outcomes = {
        "a.mp3": {"path": "a.mp3", "limiter_wait_seconds": 12.5, "timed_out": False},
        "b.mp3": {"path": "b.mp3", "limiter_wait_seconds": 7.25, "timed_out": True},
    }

    class FakeDeepResearch:
        def identify(self, path: Path) -> dict[str, object]:
            return outcomes[path.name]

    monkeypatch.setattr(
        automation_module,
        "create_deep_research_service",
        lambda *_args, **_kwargs: FakeDeepResearch(),
    )
    service: Any = SimpleNamespace(
        _inventory_records=lambda *_args, **_kwargs: records,
        _settings=lambda: object(),
        session_factory=object(),
    )
    service._deep_research_in_lanes = AutomationService._deep_research_in_lanes.__get__(service)

    result = AutomationService.identify(service, [record.path for record in records], deep=True)

    assert result["deep_research_limiter_wait_seconds"] == pytest.approx(19.75)
    assert result["deep_research_timeouts"] == 1
