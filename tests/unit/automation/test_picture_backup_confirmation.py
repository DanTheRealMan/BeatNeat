"""The cover preview binds whether the original file stays available for Undo."""

from pathlib import Path
from typing import Any

import pytest

from beatneat.application.artwork_mutation import ArtworkMutationError
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService

from .test_v0752_reviewer_artwork import _image
from .test_v0770_cover_only_writes import _add_track


@pytest.mark.parametrize("mode", ["embed", "cover_only", "batch"])
@pytest.mark.parametrize("keep", [True, False])
def test_cover_uses_the_previewed_backup_strategy(tmp_path: Path, mode: str, keep: bool) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cover-retention")
    service = AutomationService.open(seed.app_paths)
    source = seed.source_path
    before = source.read_bytes()
    image = tmp_path / "front.png"
    image.write_bytes(_image())

    def preview() -> dict[str, Any]:
        if mode == "embed":
            return service.preview_artwork_embed(
                source, seed.candidate_id, image_path=str(image), scope="exact"
            )
        return service.preview_cover_only(source, image_path=str(image))

    try:
        service.update_settings({"backup_strategy": "full_file" if keep else "database_history"})
        original = preview()
        confirmation = original["confirmation_id"]
        service.update_settings({"backup_strategy": "database_history" if keep else "full_file"})
        # Two tabs previewing identical bytes must never overwrite each other's promise.
        other = preview()
        if mode == "embed":
            result = service.execute_artwork_embed(
                source,
                seed.candidate_id,
                image_path=str(image),
                scope="exact",
                confirmation_id=confirmation,
                synchronize_plex=False,
            )
        elif mode == "batch":
            run = service.execute_cover_only_batch(
                [{"path": str(source), "confirmation_id": confirmation}], synchronize_plex=False
            )
            assert run["status"] == "completed", run.get("error")
            result = run["result"]
        else:
            result = service.execute_cover_only(
                source, confirmation_id=confirmation, synchronize_plex=False
            )
        (receipt,) = result["receipts"]
        assert source.read_bytes() != before
        assert Path(receipt["backup_path"]).exists() is keep
        assert original["backup_retained"] is keep and other["backup_retained"] is not keep
        assert confirmation != other["confirmation_id"]
        assert result["backup_retained"] is keep
        if mode != "embed":
            assert result["undo"]["operation_ids"] == ([receipt["operation_id"]] if keep else [])
        if keep:
            service.undo_artwork(receipt["operation_id"])
            assert source.read_bytes() == before
    finally:
        service.close()


def test_linked_folder_image_needs_the_track_backup_for_undo(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cover-parent")
    (seed.media_directory / "Album").mkdir()
    track = _add_track(
        seed, "Album/Track.mp3", album="New Album", album_artist="Example", title="Track"
    )
    service = AutomationService.open(seed.app_paths)
    image = tmp_path / "front.png"
    image.write_bytes(_image(size=(400, 400)))
    try:
        service.update_settings(
            {"artwork_max_dimension": 300, "artwork_folder_image_format": "jpeg"}
        )
        preview = service.preview_cover_only(
            track, image_path=str(image), preserve_capped_original=True
        )
        (companion,) = preview["companion_images"]
        service.update_settings({"backup_strategy": "database_history"})
        result = service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        folder = Path(companion["path"])
        before = (track.read_bytes(), folder.read_bytes())
        backup = Path(result["backup_path"])
        assert backup.is_relative_to(tmp_path)
        backup.rename(tmp_path / "unavailable.mp3")
        with pytest.raises(ArtworkMutationError, match="file identity could not be verified"):
            service.undo_artwork(result["operation_id"])
        assert (track.read_bytes(), folder.read_bytes()) == before
        assert result["backup_retained"] is True
    finally:
        service.close()
