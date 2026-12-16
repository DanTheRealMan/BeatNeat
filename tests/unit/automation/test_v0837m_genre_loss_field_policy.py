"""0.8.37 merge (parts QX and RP): the genre repair's lost-genre restores honour the field policies.

Part QX's genre repair proposes the genres an older write lost (reason ``lost``,
``genre_loss_restore``); part RP's batch writers leave out a file whose planned values break a
field write policy (``field_policy_genre`` = ``never_change``; ``fill_if_empty`` when the file has
a genre). Both apply: with the genre kept by its policy the restore writes nothing, without a
policy it restores the genres as QX built it.

Synthetic seed library only (``seed_synthetic_uat``, FLAC).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0837qx_integrity_audits import _genres, _lost_flac

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService


@pytest.fixture
def flac_library(tmp_path: Path) -> Iterator[tuple[UatSeedResult, AutomationService]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-merge-genres", media_format="flac")
    service = AutomationService.open(seeded.app_paths)
    try:
        yield seeded, service
    finally:
        service.close()


def _restore(service: AutomationService, copy: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    plan = service.plan_genre_repair(paths=[copy])
    (lost,) = [item for item in plan["rows"] if item["reason"] == "lost"]
    assert lost["values"] == ["Rock", "Blues"]
    preview = service.preview_genre_repair(plan_id=plan["plan_id"], reasons=["lost"])
    if not preview.get("confirmation_id"):
        return preview, {}
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    return preview, result


@pytest.mark.parametrize("policy", ["never_change", "fill_if_empty"])
def test_a_kept_genre_is_not_restored(
    flac_library: tuple[UatSeedResult, AutomationService], policy: str
) -> None:
    seeded, service = flac_library
    copy = _lost_flac(seeded, service, f"Kept-{policy}")
    service.update_settings({"field_policy_genre": policy})
    _preview, result = _restore(service, copy)
    assert int(result.get("written") or 0) == 0
    assert _genres(copy) == ["Rock"]


def test_without_a_policy_the_lost_genres_come_back(
    flac_library: tuple[UatSeedResult, AutomationService],
) -> None:
    seeded, service = flac_library
    copy = _lost_flac(seeded, service, "Restored")
    _preview, result = _restore(service, copy)
    assert result["written"] == 1
    assert _genres(copy) == ["Rock", "Blues"]
