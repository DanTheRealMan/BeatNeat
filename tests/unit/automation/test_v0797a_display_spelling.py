"""0.7.97 part A (P3-6): a spelling a values decision names exactly is written even
when it differs from the file's only in display (case, an apostrophe, an ellipsis); under
``write_display_only_spelling`` = ``never`` it is skipped and reported (part of 46 no-change
rows in one run). Synthetic seed only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0797a_frames_only_rows import tagged_copy

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService

TYPOGRAPHIC = f"Don{chr(0x2019)}t Stop"


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str) -> dict[str, Any]:
    from tests.unit.automation.test_v0782_full_auto_plan import enable

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-display-{setting}")
    service = AutomationService.open(seeded.app_paths)
    try:
        enable(service, seeded, monkeypatch)
        service.update_settings({"tranche_pilot_size": 1, "write_display_only_spelling": setting})
        path = tagged_copy(
            service,
            seeded,
            "Rumours",
            title=TYPOGRAPHIC,
            artist="Fleetwood Mac",
            album="rumours",
            album_artist="Fleetwood Mac",
            date="1977",
            stale=False,
        )
        items = [
            {
                "path": str(path),
                "decision": "values",
                "values": {"title": "Don't Stop", "album": "Rumours"},
                "note": "The printed sleeve spells Rumours with a capital R.",
            }
        ]
        preview = service.preview_tranche(items, name="display")
        result = service.execute_tranche(
            items, confirmation_id=preview["confirmation_id"], name=preview["name"]
        )
        after = inspect_media(path).to_record()
    finally:
        service.close()
    return {"result": result, "after": after}


def test_a_decided_display_only_spelling_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _run(tmp_path, monkeypatch, "when_decided")
    (item,) = run["result"]["items"]
    assert item["state"] == "written", item
    assert run["after"]["title"] == "Don't Stop"
    assert run["after"]["album"] == "Rumours"
    assert sorted(item["detail"]["full_auto"]["display_equal_written"]) == ["album", "title"]
    assert run["result"]["receipt"]["display_equal_written"] == 1


def test_never_reports_and_skips(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run = _run(tmp_path, monkeypatch, "never")
    (item,) = run["result"]["items"]
    assert item["state"] == "not_written", item
    assert item["outcome"].startswith("no_changes")
    assert run["after"]["title"] == TYPOGRAPHIC
    assert sorted(item["detail"]["full_auto"]["display_equal_skipped"]) == ["album", "title"]
    assert item["verification"] == "already_as_decided"
    assert run["result"]["receipt"]["display_equal_skipped"] == 1


def test_never_keeps_the_spelling_while_apply_writes_a_different_field(tmp_path: Path) -> None:
    from beatneat.application.review_rows import review_field_pairs

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-mixed-spelling")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"write_display_only_spelling": "never"})
        path = tagged_copy(
            service,
            seeded,
            "Rumours",
            title=TYPOGRAPHIC,
            artist="Fleetwood Mac",
            album="Rumours",
            album_artist="Fleetwood Mac",
            date="1977",
            stale=False,
        )
        service.approve_values(
            path,
            title="Don't Stop",
            genre="Rock",
            lock_filename=True,
            evidence_note="Printed track list and genre.",
        )
        approved = service._review_queue_item(path)
        assert approved is not None
        rows = {name: after for name, _, after in review_field_pairs(approved)}
        assert rows["title"] == TYPOGRAPHIC
        assert "Display-only spelling kept by your settings" in approved.reason
        preview = service.preview_review_apply(path, approved.top_candidate_id)
        implicit = preview["manifest"]["managed_values"]
        assert implicit["title"] == TYPOGRAPHIC
        assert implicit["genre"] == "Rock"
        service.execute_review_apply(
            path,
            approved.top_candidate_id,
            confirmation_id=preview["confirmation_id"],
            synchronize_plex=False,
        )
        tags = inspect_media(path).to_record()
        assert tags["title"] == TYPOGRAPHIC
        assert tags["genre"] == "Rock"
    finally:
        service.close()
