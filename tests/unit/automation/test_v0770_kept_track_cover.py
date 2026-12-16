"""0.7.70 parts A and B together: a kept track's cover decision is written without a candidate.

Part A (durable reviewer decisions) turns a track's cover decision into its Full Auto artwork
choice, and a ``keep`` closes the track's Review row, so the kept track has no Review candidate
for the 0.7.65 held-track cover path (``no_review_candidate``, part A's hand-off). Part B's
candidate-free cover-only write (setting ``full_auto_cover_only_without_candidate``) is what that
cover needs: the track stays kept, its tags untouched, and the reviewed cover is embedded.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.automation.test_v0770_reviewer_decisions import _png_file, _run_full_auto

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0770-kept-cover")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _text_frames(path: Path) -> dict[str, list[str]]:
    tags = ID3(path)
    return {
        key: [str(value) for value in frame.text]
        for key, frame in tags.items()
        if key[:1] == "T" and hasattr(frame, "text")
    }


def _embedded_cover(path: Path) -> bytes | None:
    pictures = ID3(path).getall("APIC")
    return bytes(pictures[0].data) if pictures else None


@pytest.mark.parametrize("cover_only", [True, False])
def test_a_kept_tracks_cover_decision_is_written_as_a_cover_only_write(
    service: AutomationService,
    seeded: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cover_only: bool,
) -> None:
    image, _sha = _png_file(tmp_path / "reviewed.png", "navy")
    before_tags = _text_frames(seeded.source_path)
    before_cover = _embedded_cover(seeded.source_path)
    service.record_reviewer_decision(seeded.source_path, kind="keep", note="Tags are right.")
    service.record_reviewer_decision(
        seeded.source_path,
        kind="cover",
        note="The original sleeve.",
        cover={"image_path": str(image)},
    )

    run = _run_full_auto(
        service, seeded, monkeypatch, full_auto_cover_only_without_candidate=cover_only
    )

    item = run["item"]
    assert item["outcome"] == "reviewer_kept", item
    assert item["applied"] is False
    assert run["preview"]["artwork_choices_from_decisions"]
    # The kept tags are untouched either way.
    assert _text_frames(seeded.source_path) == before_tags
    if cover_only:
        assert item.get("artwork_embedded_on_hold") is True, item
        assert _embedded_cover(seeded.source_path) not in {None, before_cover}
        assert run["result"]["artwork_embedded_on_hold_count"] == 1
    else:
        # 0.7.65-0.7.69 behaviour: the cover waits for a Review candidate.
        assert not item.get("artwork_embedded_on_hold"), item
        assert item.get("artwork_on_hold_exclusion") == "no_review_candidate", item
        assert _embedded_cover(seeded.source_path) == before_cover
