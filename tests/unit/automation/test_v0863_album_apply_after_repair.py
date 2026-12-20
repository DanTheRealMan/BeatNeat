"""0.8.63: Album Apply with a track that 0.8.61's repair before Apply trims first.

Album Apply hashed each track's size and modification time into its confirmation, so a track
repaired before the write (here a truncated final MPEG frame, trimmed under "When an approved file
is damaged: Repair it first, then apply") stopped the whole album with "The album proposals
changed". ``AlbumReviewAuthority.after_repairs`` now checks the album as it was confirmed, with the
repaired track's confirmed bytes. Synthetic files only.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from tests.unit.automation.test_review_album_mode import _add_track
from tests.unit.automation.test_v0861_repair_on_apply import TRUNCATED, _store_audit, _truncated

from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService


def test_album_apply_trims_a_truncated_final_frame_first_and_writes_the_album(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-album-trim")
    service = AutomationService.open(seeded.app_paths)
    with closing(service):
        service.update_settings(
            {"review_album_mode": "on", "backup_directory": str(seeded.backup_directory)}
        )
        # One track's audio ends in a partial MPEG frame; it keeps the seeded track's tags.
        source = tmp_path / "sources" / "Truncated.mp3"
        source.parent.mkdir(parents=True)
        source.write_bytes(_truncated(seeded.source_path.read_bytes()))
        root = seeded.media_directory / "Album"
        first, second = root / "One.mp3", root / "Two.mp3"
        _add_track(service, source, first, number=1)
        _add_track(service, seeded.source_path, second, number=2)
        _store_audit(service, first, TRUNCATED)
        damaged = first.read_bytes()
        assert locate_truncated_final_frame(damaged) is not None

        def invoke(operation: str, **values: object) -> dict[str, Any]:
            return service.invoke(f"review.album.{operation}", {"path": str(first), **values})

        inspected = invoke("inspect")
        assert [item["state"] for item in inspected["tracks"]] == ["ready", "ready"], [
            (item["path"], item["reasons"]) for item in inspected["tracks"]
        ]
        approved = invoke("approve", review_id=inspected["review_id"])
        preview = invoke("apply.preview", review_id=approved["review_id"])
        (planned,) = preview["repairs"]
        assert planned["path"] == str(first)
        assert [step["kind"] for step in planned["steps"]] == ["final_frames"]
        result = invoke(
            "apply.execute",
            review_id=approved["review_id"],
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        # The whole album was written: the trimmed track did not change "the album proposals".
        assert len(result["member_receipts"]) == 2
        repaired = first.read_bytes()
        assert repaired != damaged and locate_truncated_final_frame(repaired) is None
        assert inspect_media(first).metadata.title == "Proposed One"
        assert inspect_media(second).metadata.title == "Proposed Two"
