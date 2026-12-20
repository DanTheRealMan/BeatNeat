"""A very long researched album title must never block Apply or Full Auto naming (0.7.17)."""

from pathlib import Path
from types import SimpleNamespace

import pytest

import beatneat.automation.service as automation_module
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel

# A synthetic stand-in for a ~90-word album title (600 characters).
LONG_ALBUM = " ".join(f"Word{index:03d}" for index in range(80))[:600].rstrip()


def _service_with_long_album(tmp_path: Path, template: str) -> tuple[AutomationService, object]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-long-album")
    backup = tmp_path / "long-album-backups"
    backup.mkdir()
    service = AutomationService.open(seeded.app_paths)
    service.update_settings(
        {
            "path_update_mode": "standardized",
            "naming_template": template,
            "backup_directory": str(backup),
        }
    )
    with service.session_factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
        assert candidate is not None
        candidate.album = LONG_ALBUM
    return service, seeded


def test_long_album_is_kept_in_tags_when_the_filename_is_locked(tmp_path: Path) -> None:
    assert len(LONG_ALBUM) >= 590
    service, seeded = _service_with_long_album(tmp_path, "{artist} - {title}.mp3")
    try:
        service.approve(seeded.source_path, seeded.candidate_id, lock_filename=True)

        preview = service.invoke(
            "review.apply.preview",
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "lock_filename": True,
            },
        )

        manifest = preview["manifest"]
        assert manifest["managed_values"]["album"] == LONG_ALBUM
        assert Path(manifest["target_path"]) == seeded.source_path
    finally:
        service.close()


@pytest.mark.parametrize(
    "template",
    ["{artist} - {title}.mp3", "{album_artist}/{album}/{disc_track} - {title}.mp3"],
)
def test_long_album_renders_a_bounded_target_path(tmp_path: Path, template: str) -> None:
    service, seeded = _service_with_long_album(tmp_path, template)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)

        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

        manifest = preview["manifest"]
        target = Path(manifest["target_path"])
        relative = target.relative_to(Path(manifest["library_root"]))
        assert manifest["managed_values"]["album"] == LONG_ALBUM
        assert len(str(relative)) <= 240
        assert all(len(part) <= 255 for part in relative.parts)
        if "{album}" in template:
            assert LONG_ALBUM.startswith(relative.parts[1])
            assert len(relative.parts[1]) < len(LONG_ALBUM)
        else:
            assert LONG_ALBUM[:40] not in str(relative)
    finally:
        service.close()


def test_full_auto_naming_preflight_accepts_a_long_album(tmp_path: Path) -> None:
    item = SimpleNamespace(
        current_track_number=1,
        current_track_total=12,
        current_disc_number=1,
        current_disc_total=1,
        proposed_artist="Synthetic Artist",
        proposed_album=LONG_ALBUM,
        current_album="Synthetic Album",
        proposed_title="Synthetic Title",
        proposed_date=None,
        current_date="1987-05-02",
        proposed_genre=None,
        current_genre=None,
    )
    for template in (
        "{artist} - {title}.mp3",
        "{album_artist}/{album}/{disc_track} - {title}.mp3",
        "{album_artist}/{album}< ({year})>/<{genre} - >{disc_track} - {title}.mp3",
    ):
        automation_module._preflight_full_auto_naming(
            tmp_path / "source.mp3",
            item,  # type: ignore[arg-type]
            template,
            include_disc_when_single=True,
        )
