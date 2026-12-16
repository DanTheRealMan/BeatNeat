"""0.7.97 part B: a regroup's verification waits for Plex to settle before it
journals UNVERIFIED (for example, the post-scan sweep merged LaserLight Digital's
one-track containers, journaled UNVERIFIED, and minutes later plex.check showed all 48 tracks in
one album). A fake Plex only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0749_plex_album_splits import _service
from tests.unit.automation.test_v0796b_plex_regroup import (
    ModuleTime,
    _files,
    _one_track_containers,
    _paths,
)

import beatneat.automation.plex_regroup_operations as regroup_module
from beatneat.automation.plex_regroup_operations import PlexRegroupOperations


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waited: list[float] = []
    monkeypatch.setattr(regroup_module, "time", ModuleTime(waited.append))
    monkeypatch.setattr(regroup_module, "SCAN_WAIT_SECONDS", 0.0)
    return waited


def _late_settling(monkeypatch: pytest.MonkeyPatch, *, settles_after: int) -> list[int]:
    """plex.check reports the tracks apart until the ``settles_after``-th verification."""

    calls: list[int] = []
    original = PlexRegroupOperations._verify

    def verify(self: PlexRegroupOperations, client: Any, plan: Any) -> dict[str, Any]:
        calls.append(len(calls) + 1)
        result = original(self, client, plan)
        if len(calls) < settles_after:
            return {**result, "verified": False, "check_statuses": {"album_split": 3}}
        return result

    monkeypatch.setattr(PlexRegroupOperations, "_verify", verify)
    return calls


def _execute(service: Any, library: Path) -> dict[str, Any]:
    paths = [str(path) for path in _paths(library)]
    preview = service.invoke("plex.regroup.preview", {"paths": paths})
    return dict(
        service.invoke(
            "plex.regroup.execute",
            {"paths": paths, "confirmation_id": preview["confirmation_id"]},
        )
    )


def test_a_merge_plex_settles_later_is_journaled_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    service, library, plex = _service(tmp_path, _files())
    try:
        _one_track_containers(plex, library, exact=True)
        calls = _late_settling(monkeypatch, settles_after=3)
        result = _execute(service, library)
        journal = service.invoke("plex.regroup.journal", {"run_id": result["run_id"]})
    finally:
        service.close()

    assert result["counts"] == {"MERGED": 1}
    verification = result["results"][0]["verification"]
    assert verification["attempts"] == 3 and len(calls) == 3
    assert [entry["verified"] for entry in verification["tries"]] == [False, False, True]
    assert sleeps == [30.0, 30.0]  # plex_regroup_verify_delay_seconds before each later check
    (entry,) = journal["entries"]
    assert entry["state"] == "MERGED"
    assert entry["outcome"]["attempts"] == 3


def test_a_merge_that_never_settles_is_unverified_after_every_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    service, library, plex = _service(
        tmp_path, _files(), plex_regroup_verify_attempts=3, plex_regroup_verify_delay_seconds=5
    )
    try:
        _one_track_containers(plex, library, exact=True)
        _late_settling(monkeypatch, settles_after=99)
        result = _execute(service, library)
        journal = service.invoke("plex.regroup.journal", {"run_id": result["run_id"]})
    finally:
        service.close()

    assert result["counts"] == {"UNVERIFIED": 1}
    assert result["results"][0]["verification"]["attempts"] == 3
    assert sleeps == [5.0, 5.0]
    (entry,) = journal["entries"]
    assert entry["state"] == "UNVERIFIED"
    assert "after 3 checks" in entry["message"]


def test_one_attempt_keeps_the_verification_immediate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    service, library, plex = _service(tmp_path, _files(), plex_regroup_verify_attempts=1)
    try:
        _one_track_containers(plex, library, exact=True)
        calls = _late_settling(monkeypatch, settles_after=2)
        result = _execute(service, library)
    finally:
        service.close()

    assert result["counts"] == {"UNVERIFIED": 1}
    assert calls == [1] and sleeps == []


def test_the_settle_waits_for_plex_activity_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    service, library, plex = _service(tmp_path, _files(), plex_regroup_verify_delay_seconds=0)
    waited_for: list[str] = []
    monkeypatch.setattr(
        PlexRegroupOperations,
        "_wait_for_scan",
        staticmethod(lambda _client, key: waited_for.append(key)),
    )
    try:
        _one_track_containers(plex, library, exact=True)
        _late_settling(monkeypatch, settles_after=2)
        result = _execute(service, library)
    finally:
        service.close()

    assert result["counts"] == {"MERGED": 1}
    assert waited_for == ["1"] and sleeps == []
