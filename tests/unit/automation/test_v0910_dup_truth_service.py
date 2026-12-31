"""0.9.10: a removal plan says the steps of its own choice. Synthetic files, no network."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _fingerprint, _mp3, _scan

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


@pytest.fixture
def shelf(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings({"backup_directory": str(tmp_path / "backups")})
    service.add_root(music)
    try:
        yield service, music
    finally:
        service.close()


def test_a_plan_for_fewer_copies_has_the_steps_of_that_choice(
    shelf: tuple[AutomationService, Path],
) -> None:
    service, music = shelf
    low, middle, best = (
        _mp3(music / folder / "Harbor.mp3", title="Harbor", artist="Neon Atlas", kbps=kbps)
        for folder, kbps in (("A", 96), ("B", 160), ("C", 320))
    )
    others = [
        _mp3(
            music / folder / "Low Tide.mp3",
            title="Low Tide",
            artist="Neon Atlas",
            kbps=kbps,
            frames=600,
            marker=b"BBBB",
        )
        for folder, kbps in (("A", 96), ("B", 160))
    ]
    _scan(service, music)
    _fingerprint(service, [low, middle, best], "a" * 64)
    _fingerprint(service, others, "b" * 64)

    def plan(*paths: Path) -> list[dict[str, object]]:
        found = service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
        return list(found["groups"])

    (whole,) = plan(low, middle, best)
    assert whole["kept_path"] == str(best)
    (fewer,) = plan(low, middle)
    assert fewer["kept_path"] == str(middle)
    ranking = fewer["ranking"]
    assert isinstance(ranking, dict)
    (steps,) = ranking["rounds"]
    assert set(steps["paths"]) == {str(low), str(middle)} and steps["kept"] == str(middle)
    member = fewer["members"][0]  # type: ignore[index]
    assert member["decided_against"] is None
    # A plan of several groups stays short.
    several = plan(low, middle, *others)
    assert len(several) == 2 and all("ranking" not in group for group in several)
