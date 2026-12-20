"""Full Auto listens between recording checks and gives one actionable setup notice."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v0717_single_rewrite as combined
from tests.unit.automation.test_review_album_mode import _add_track
from tests.unit.automation.test_v092_review_recording import _OTHER, _PRINT, _row, _sound

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.pipeline import PROPOSAL_CHECK_PENDING, recording_messages

Batch = tuple[AutomationService, list[Path]]


@pytest.fixture
def pending(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Batch]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-recordings")
    with closing(combined._service(seeded, monkeypatch)) as service:
        combined._settings(service, seeded)
        service.update_settings(
            {
                "fingerprint_executable": str(tmp_path / "missing.exe"),
                "full_auto_batch_size": 1,
                "path_update_mode": "keep_current",
            }
        )
        paths = [seeded.media_directory / f"Album {i}" / "Song.mp3" for i in range(2)]
        for number, path in enumerate(paths, start=1):
            _add_track(service, seeded.source_path, path, number=number)
            record = _row(service, path)
            with service.session_factory.begin() as session:
                row = session.get(InventoryRecordModel, record.id)
                assert row is not None
                row.album = f"Album {number}"
                row.fingerprint_state = "ready"
                row.fingerprint = _PRINT
                row.fingerprint_duration_seconds = 52.0
                row.unresolved_reason = PROPOSAL_CHECK_PENDING
        before = [path.read_bytes() for path in paths]
        yield service, paths
        assert [path.read_bytes() for path in paths] == before
        assert all(_row(service, path).recording_check_pending for path in paths)


def _run(service: AutomationService, paths: list[Path], **hooks: Any) -> dict[str, Any]:
    preview = service.preview_full_auto(paths)
    return service.execute_full_auto(paths, confirmation_id=preview["confirmation_id"], **hooks)


@pytest.mark.parametrize("control", ["stop", "pause", "continue"])
def test_control_between_checks(
    pending: Batch, control: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths = pending
    reads = _sound(monkeypatch, _OTHER)
    events: list[dict[str, Any]] = []
    writes: list[Path] = []
    boundaries: list[int] = []

    def permit() -> bool:
        # Use a one-shot signal. Once Stop is heard, later callbacks cannot undo it.
        boundaries.append(len(reads))
        return control != "pause" or boundaries.count(1) != 1 or len(reads) != 1

    result = _run(
        service,
        paths,
        wait_for_permission=permit,
        is_cancelled=lambda: control == "stop" and bool(reads),
        event_callback=events.append,
        # The desktop counts a track as started here, excluding it from Continue.
        progress=lambda _done, _total, path: writes.append(path),
    )
    if control == "continue":
        assert reads == paths
        assert 1 in boundaries
        assert len(result["items"]) == 2 and not result["cancelled"]
    else:
        assert reads == paths[:1]
        assert result["cancelled"] and result["items"] == []
        assert not writes
        assert _row(service, paths[1]).unresolved_reason == PROPOSAL_CHECK_PENDING
    reports = [event for event in events if event["event"] == "recording_check_progress"]
    assert [(event["completed"], event["total"]) for event in reports] == [
        (i, 2) for i in range(1, len(reads) + 1)
    ]
    assert "50%" in reports[0]["message"] and reports[0]["eta_seconds"] >= 0


def test_missing_tool_notices_follow_the_pending_set(
    pending: Batch, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths = pending

    def missing(expected: int, scope: list[Path]) -> None:
        result = _run(service, scope)
        assert len(result["items"]) == len(scope)
        assert result["attention_count"] == expected
        for item, path in zip(result["items"], scope, strict=True):
            assert item["outcome"] == "write_refused"
            assert "fpcalc" in item["outcome_reason"]
            assert "Settings" in item["outcome_reason"]
            for detail in (item["outcome_reason"], item["write_refusal"]["message"]):
                assert path.name in detail and str(path.parent) not in detail

    missing(1, paths)
    missing(0, paths[::-1])
    missing(1, paths[:1])
    missing(1, paths)
    # A previously measured difference is never retried. The requested set has not
    # changed, but now just one of the two songs needs the unavailable tool.
    before = _row(service, paths[0])
    with service.session_factory.begin() as session:
        row = session.get(InventoryRecordModel, before.id)
        assert row is not None
        row.unresolved_reason = recording_messages(before.unresolved_reason)[1]
    result = _run(service, paths)
    assert [item["requires_attention"] for item in result["items"]] == [False, True]
    assert _run(service, paths)["attention_count"] == 0
    with monkeypatch.context() as patch:
        reads = _sound(patch, None)
        result = _run(service, paths)
        assert reads == paths[1:] and result["attention_count"] == 1
        assert "can't be compared" in result["items"][1]["outcome_reason"]
    assert _run(service, paths)["attention_count"] == 1


@pytest.mark.parametrize(
    "sound", ["missing", _OTHER, None], ids=["missing", "different", "timeout"]
)
def test_cancel_before_first_notice_does_not_silence_it(
    pending: Batch, sound: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths = pending
    if sound != "missing":
        _sound(monkeypatch, sound)
    events: list[dict[str, Any]] = []
    result = _run(
        service,
        paths,
        event_callback=events.append,
        is_cancelled=lambda: any(event["event"] == "recording_check_progress" for event in events),
    )
    assert result["cancelled"] and not result["items"]
    assert _run(service, paths)["attention_count"] == (1 if sound == "missing" else 2)
    assert _run(service, paths)["attention_count"] == 0


def test_planned_batches_share_the_notice_and_retry_the_checks(
    pending: Batch, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths = pending

    def run() -> dict[str, Any]:
        plan = service.preview_full_auto_batches(paths)
        assert plan["standing_refusal_count"] == 0 and len(plan["batches"]) == 2
        return service.execute_full_auto_batches(
            plan["batches"], confirmation_id=plan["confirmation_id"]
        )

    for expected in (1, 0):
        result = run()
        assert result["attention_count"] == expected
        assert [item["outcome"] for item in result["items"]] == ["write_refused"] * 2
    timeouts = _sound(monkeypatch, None)
    assert run()["attention_count"] == 2
    assert run()["attention_count"] == 0
    assert len(timeouts) == 4
    measured = _sound(monkeypatch, _OTHER)
    assert run()["attention_count"] == 0
    assert set(measured) == set(paths)
