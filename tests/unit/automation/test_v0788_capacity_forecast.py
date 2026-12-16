"""0.7.88 part A: planned batches forecast recovery capacity, and a capacity refusal ends the
attempts that cannot fit.

Example: 11 of 13 planned duplicates batches were refused at a 256 GiB recovery
limit and the preview had not said so (each batch was judged alone against the store as it was,
and each refusal walked the 31,274-file recovery folder on the NAS again). The preview now judges
every batch's recovery need in order from one measurement, with a headline, and the execute does
not attempt a later batch whose need no longer fits the room the refusal measured. Real MPEG
files, temporary databases; Full Auto's own preview and execute are recorders.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _network,
    _scan,
    library,
)
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0782_batched_operations import (  # noqa: F401
    _FullAuto,
    _loose_pair,
    _rush,
    full_auto,
)

from beatneat.application.recovery_capacity import clear_recovery_usage_cache
from beatneat.automation.service import AutomationService


@pytest.fixture(autouse=True)
def _fresh_walks() -> Any:
    clear_recovery_usage_cache()
    yield
    clear_recovery_usage_cache()


def _second_loose_pair(music: Path) -> tuple[Path, Path]:
    # Other audio than Tom Sawyer's (its own length and marker), in a folder of its own.
    first = _track(
        music / "Loose" / "Rush - Limelight.mp3",
        title="Limelight",
        number=None,
        frames=640,
        marker=b"LIME",
    )
    second = music / "Loose" / "Rush - Limelight-Copy(1).mp3"
    shutil.copy2(first, second)
    return first, second


def _plan(service: AutomationService, paths: list[Path], **arguments: Any) -> dict[str, Any]:
    return service.invoke(
        "library.duplicates.remove.batches.preview",
        {"paths": [str(path) for path in paths], **arguments},
    )


def test_the_preview_forecasts_every_batch_and_fits(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed, copies = _rush(music)
    loose = _loose_pair(music)
    _scan(service, music)
    _network(monkeypatch)
    service.update_settings({"duplicates_batch_max_files": 4, "duplicates_batch_max_groups": 2})

    plan = _plan(service, [*filed, *copies, *loose])

    forecast = plan["recovery_forecast"]
    assert forecast["status"] == "fits"
    assert forecast["headline"].startswith(f"All {plan['batch_count']} batches fit")
    for batch in plan["batches"]:
        need = batch["recovery_need"]
        assert need["files"] == batch["files_removed"]
        assert need["bytes"] > 0
        assert batch["recovery_forecast"] == "fits"
    assert forecast["need_files"] == plan["files_removed"] == 7
    assert forecast["proposal"]["code"] == "proposed"
    # The batches' own previews no longer walk the recovery folder: one forecast measurement.
    assert forecast["current_files"] == 0
    assert not any("exceed" in sentence for sentence in plan["attention"])


def test_a_capacity_refusal_is_forecast_and_later_batches_that_cannot_fit_are_not_attempted(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed, copies = _rush(music)
    loose = _loose_pair(music)
    limelight = _second_loose_pair(music)
    _scan(service, music)
    _network(monkeypatch)
    service.update_settings({"duplicates_batch_max_files": 2, "duplicates_batch_max_groups": 1})
    named = [*filed, *copies, *loose, *limelight]
    first = _plan(service, named)
    assert first["batch_count"] == 3
    needs = [int(batch["recovery_need"]["bytes"]) for batch in first["batches"]]
    # The first batch fits, the second does not, and the third is larger than what is left.
    limit = needs[0] + min(needs[1:]) // 2
    service.update_settings({"recovery_limit_mode": "disk_space", "recovery_max_bytes": limit})

    plan = _plan(service, named)

    forecast = plan["recovery_forecast"]
    assert forecast["status"] == "exceeds"
    assert [batch["recovery_forecast"] for batch in plan["batches"]] == [
        "fits",
        "exceeds",
        "exceeds",
    ]
    assert forecast["batches_exceeding"] == 2 and forecast["first_exceeding"] == 1
    assert forecast["need_more_bytes"] == sum(needs) - limit
    assert forecast["headline"].startswith("2 batches would exceed the recovery limit (need ")
    assert "proposed limit 230 GiB" in forecast["headline"]
    assert forecast["headline"] in plan["attention"]

    result = service.invoke(
        "library.duplicates.remove.batches.execute",
        {"batches": plan["batches"], "confirmation_id": plan["confirmation_id"]},
    )

    statuses = [batch["status"] for batch in result["batches"]]
    assert statuses == ["completed", "batch_refused", "capacity_not_attempted"]
    assert result["batches"][1]["refusal"] == "recovery_capacity"
    assert "Proposed limit for this volume: 230 GiB" in result["batches"][1]["detail"]
    assert result["batches"][2]["recovery_need"]["bytes"] == needs[2]
    assert result["batches_refused_capacity"] == 1
    assert result["batches_not_attempted_capacity"] == 1
    capacity = result["recovery_capacity"]
    assert capacity["refused_batch"] == 1 and capacity["batches_not_attempted"] == 1
    assert capacity["room_bytes"] < needs[2]
    assert "batches that were refused" in capacity["next_step"]
    assert result["status"] == "partial"

    # Capacity refusals are never standing refusals: the next preview plans both again.
    service.update_settings({"recovery_max_bytes": 5 * 1024**3})
    again = _plan(service, named)
    assert again["standing_refusal_count"] == 0
    assert again["batch_count"] == 2 and again["recovery_forecast"]["status"] == "fits"


def test_a_tampered_recovery_need_only_decides_whether_a_batch_is_attempted(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed, copies = _rush(music)
    loose = _loose_pair(music)
    _scan(service, music)
    _network(monkeypatch)
    service.update_settings({"duplicates_batch_max_files": 2})
    plan = _plan(service, [*filed, *copies, *loose])
    batches = [dict(batch, recovery_need={"files": -1, "bytes": "x"}) for batch in plan["batches"]]
    # The need is informational: the plan's confirmation does not bind it.
    result = service.invoke(
        "library.duplicates.remove.batches.execute",
        {"batches": batches, "confirmation_id": plan["confirmation_id"]},
    )
    assert result["status"] == "completed" and result["recovery_capacity"] is None


def test_full_auto_batches_forecast_and_stop_attempting_at_the_limit(
    full_auto: tuple[AutomationService, Path, _FullAuto],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music, recorder = full_auto
    tracks = [
        _track(
            music / "Unfiled" / f"Single {index}.mp3",
            title=f"Single {index}",
            number=None,
            album=f"Single {index}",
            marker=f"S{index}".encode(),
        )
        for index in range(4)
    ]
    _scan(service, music)
    service.update_settings({"full_auto_batch_size": 2})

    plan = service.invoke(
        "library.full_auto.batches.preview", {"paths": [str(path) for path in tracks]}
    )

    forecast = plan["recovery_forecast"]
    assert forecast["status"] == "fits"
    assert [batch["recovery_need"]["files"] for batch in plan["batches"]] == [2, 2]
    sizes = sum(path.stat().st_size for path in tracks)
    assert forecast["need_bytes"] == sizes
    assert all(batch["recovery_forecast"] == "fits" for batch in plan["batches"])

    original = recorder.execute

    def stop_at_the_limit(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        result = original(paths, **kwargs)
        if len(recorder.executes) == 1:
            result["recovery_capacity_required_count"] = 1
            result["recovery_capacity_block"] = {
                "current_file_count": 10,
                "current_bytes": 1_000,
                "maximum_file_count": 3_000,
                "maximum_bytes": 1_010,
                "message": "The recovery disk-space limit would be exceeded.",
            }
        return result

    monkeypatch.setattr(service, "execute_full_auto", stop_at_the_limit)

    result = service.execute_full_auto_batches(
        plan["batches"], confirmation_id=plan["confirmation_id"]
    )

    assert [batch["status"] for batch in result["batches"]] == [
        "completed",
        "capacity_not_attempted",
    ]
    assert len(recorder.executes) == 1
    assert result["batches_not_attempted_capacity"] == 1
    assert result["recovery_capacity"]["refused_batch"] == 0
    assert result["recovery_capacity"]["room_bytes"] == 10
