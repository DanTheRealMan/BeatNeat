"""0.7.99 (unreleased): the stale-frames rewrite of a written file without a date.

Example: ``library.stale_frames.rewrite`` skipped ``M:\\Music\\Unfiled\\Q-T\\
Steely Dan & Donald Fagan - What A Beautiful World.mp3`` with ``no_album_frame_plan`` on every
run. The audit calls a set compilation flag (TCMP) and a "Various Artists" album-artist sort
(TSO2) stale whether or not the file has a date, but ``plan_album_frames`` made no plan without a
date, so the rewrite could never clear them. Now a dateless album write clears those two and
leaves the original-date frames exactly as they are (``album_frames_without_date``). Synthetic
seed only.
"""

from __future__ import annotations

from pathlib import Path

from mutagen.id3 import ID3
from tests.unit.automation.test_v0796b_stale_frames_rewrite import _written_stale_copy

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.album_frames import read_album_frames
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService


def _dateless(tmp_path: Path, name: str) -> tuple[AutomationService, Path]:
    seeded = seed_synthetic_uat(tmp_path / name)
    service = AutomationService.open(seeded.app_paths)
    service.update_settings({"backup_strategy": "database_history"})
    written = _written_stale_copy(service, seeded, "Loose Single", "1982")
    tags = ID3(written)
    tags.delall("TDRC")
    tags.delall("TYER")
    tags.save(written, v1=0)
    service.scan(selected_files=[written])
    assert inspect_media(written).to_record()["date"] is None
    return service, written


def test_a_dateless_written_file_gets_its_compilation_frames_cleared(tmp_path: Path) -> None:
    service, written = _dateless(tmp_path, "mp3-cleaner-uat-dateless")
    try:
        before = inspect_media(written).to_record()
        audit = service.invoke("library.stale_frames.audit", {"paths": [str(written)]})
        preview = service.invoke("library.stale_frames.rewrite.preview", {"paths": [str(written)]})
        result = service.invoke(
            "library.stale_frames.rewrite.execute",
            {
                "paths": [str(written)],
                "confirmation_id": preview["confirmation_id"],
                "synchronize_plex": False,
            },
        )
        frames = read_album_frames(written) or {}
        after = inspect_media(written).to_record()
    finally:
        service.close()

    (item,) = audit["items"]
    assert item["date"] is None
    assert sorted(item["stale_kinds"]) == ["album_artist_sort", "compilation"]
    assert preview["executable"] is True
    assert "date" not in preview["items"][0]["values"]
    assert result["counts"] == {"written": 1, "skipped": 0, "total": 1}, result
    assert result["written"][0]["verified"] is True
    assert frames.get("compilation") == [] and frames.get("album_artist_sort") == []
    # The original-date frames are left exactly as they were (no date to align them with).
    assert sorted(frames.get("original_date") or []) == [
        "TDOR=1982",
        "TXXX:originalyear=1982",
    ]
    for field in ("title", "artist", "album", "album_artist", "date"):
        assert after[field] == before[field], field


def test_skip_keeps_the_0798_behaviour(tmp_path: Path) -> None:
    service, written = _dateless(tmp_path, "mp3-cleaner-uat-dateless-skip")
    try:
        service.update_settings({"album_frames_without_date": "skip"})
        preview = service.invoke("library.stale_frames.rewrite.preview", {"paths": [str(written)]})
        result = service.invoke(
            "library.stale_frames.rewrite.execute",
            {
                "paths": [str(written)],
                "confirmation_id": preview["confirmation_id"],
                "synchronize_plex": False,
            },
        )
    finally:
        service.close()

    assert result["skipped"] == [{"path": str(written), "reason": "no_album_frame_plan"}]
