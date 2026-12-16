"""v0.7.3 throughput: provider-recovery waits for automation, parallel artwork discovery."""

import time
from pathlib import Path
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest

from beatneat.application.library_processing import ProviderRecoveryBudget
from beatneat.automation.service import (
    AutomationService,
    _artwork_discovery_items,
    _ArtworkDiscoveryCacheEntry,
    _provider_recovery_arguments,
)
from beatneat.db.repositories import normalize_path


def test_automation_process_waits_through_cooldowns_by_default() -> None:
    arguments = _provider_recovery_arguments({})
    assert arguments["wait_for_provider_recovery"] is True
    assert isinstance(arguments["provider_recovery_budget"], ProviderRecoveryBudget)
    assert arguments["provider_recovery_budget"].total_seconds == 300.0

    custom = _provider_recovery_arguments({"provider_recovery_seconds": 90})
    assert custom["provider_recovery_budget"].total_seconds == 90.0
    assert _provider_recovery_arguments({"wait_for_provider_recovery": False}) == {
        "wait_for_provider_recovery": False
    }


@pytest.mark.parametrize(
    "values",
    [
        {"wait_for_provider_recovery": "yes"},
        {"provider_recovery_seconds": -1},
        {"provider_recovery_seconds": 1801},
        {"provider_recovery_seconds": True},
    ],
)
def test_recovery_arguments_are_validated(values: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _provider_recovery_arguments(values)


def test_artwork_discovery_items_are_validated() -> None:
    assert _artwork_discovery_items([{"path": "a.mp3", "candidate_id": "c1"}]) == [
        (Path("a.mp3"), "c1")
    ]
    for bad in (None, [{"path": "a.mp3"}], [{"path": 1, "candidate_id": "c"}], ["a"]):
        with pytest.raises(ValueError):
            _artwork_discovery_items(bad)


def test_discover_many_runs_items_in_parallel_and_isolates_failures() -> None:
    lanes = Barrier(4)

    def discover_artwork(path: Path, candidate_id: str) -> dict[str, object]:
        if candidate_id == "bad":
            raise ValueError("no candidate")
        lanes.wait(timeout=30)
        return {"recommended_candidate": {"image": {"image_id": 1}}}

    fake = SimpleNamespace(discover_artwork=discover_artwork)
    items = [(Path(f"{index}.mp3"), f"c{index}") for index in range(4)] + [(Path("x"), "bad")]
    result = AutomationService.discover_artwork_many(fake, items)  # type: ignore[arg-type]

    assert result["count"] == 5 and result["error_count"] == 1
    assert [item["candidate_id"] for item in result["items"]] == ["c0", "c1", "c2", "c3", "bad"]
    assert "error" in result["items"][-1] and "discovery" in result["items"][0]
    with pytest.raises(ValueError):
        AutomationService.discover_artwork_many(fake, [])  # type: ignore[arg-type]


def test_remembered_discovery_requires_the_same_unchanged_file(tmp_path: Path) -> None:
    source = tmp_path / "track.mp3"
    source.write_bytes(b"audio")
    identity = source.stat()
    discovery = object()
    fake = SimpleNamespace(
        _artwork_discovery_cache={
            (normalize_path(source), "cand"): _ArtworkDiscoveryCacheEntry(
                expires_at=time.monotonic() + 60,
                source_size=identity.st_size,
                source_mtime_ns=identity.st_mtime_ns,
                discovery=discovery,  # type: ignore[arg-type]
            )
        },
        _artwork_discovery_cache_lock=Lock(),
    )
    remembered = AutomationService._remembered_artwork_discovery
    assert remembered(fake, source, "cand") is discovery  # type: ignore[arg-type]
    assert remembered(fake, source, "other") is None  # type: ignore[arg-type]
    source.write_bytes(b"audio changed")
    assert remembered(fake, source, "cand") is None  # type: ignore[arg-type]
