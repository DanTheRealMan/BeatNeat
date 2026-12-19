"""Same-album companion copies stay bound to the cover transaction that created them."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from shutil import copyfile
from uuid import uuid4

import pytest
from mutagen.id3 import ID3, TALB
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.companion_creation import CompanionCreationPlan
from beatneat.application.scan_service import ScanService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.db.artwork_execution_repository import (
    ArtworkAuthorizationRepository,
    ArtworkExecutionSnapshotRepository,
)
from beatneat.db.companion_creation_repository import CompanionCreationEventStore
from beatneat.db.models import ArtworkExecutionSnapshotModel
from beatneat.domain.scope import OperationScope, ScanRoot


@pytest.fixture
def album(tmp_path: Path) -> Iterator[tuple[AutomationService, Path, Path, Path]]:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-companion-copy")
    sibling = seed.media_directory / "Second album folder" / "02 Song.mp3"
    sibling.parent.mkdir()
    copyfile(seed.source_path, sibling)
    image = tmp_path / "Cover.png"
    Image.new("RGB", (500, 500), "darkcyan").save(image)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"artwork_max_dimension": 300, "artwork_preserve_capped_originals": True}
        )
        _scan(service, seed.media_directory)
        yield service, seed.source_path, sibling, image


def _scan(service: AutomationService, folder: Path) -> None:
    ScanService(service.session_factory, inspector=inspect_media).scan(
        OperationScope(roots=(ScanRoot(folder, recursive=True),))
    )


def test_companion_copy_does_not_rewrite_sibling_audio_and_undo_removes_both_images(
    album: tuple[AutomationService, Path, Path, Path],
) -> None:
    service, track, sibling, image = album
    before, sibling_bytes = track.read_bytes(), sibling.read_bytes()
    first_image, second_image = track.parent / "Folder.png", sibling.parent / "Folder.png"
    preview = service.preview_cover_only(track, image_path=image, companion_copy_paths=(sibling,))
    assert {item["path"] for item in preview["companion_images"]} == {
        str(first_image),
        str(second_image),
    }
    assert preview["cohort_paths"] == [str(track)]
    assert not first_image.exists() and not second_image.exists()
    result = service.execute_cover_only(
        track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert sibling.read_bytes() == sibling_bytes
    assert track.read_bytes() != before
    with service.session_factory() as session:
        assert session.scalars(select(ArtworkExecutionSnapshotModel.source_path)).all() == [
            str(track)
        ]
    assert first_image.read_bytes() == second_image.read_bytes() == image.read_bytes()
    service.undo_artwork(result["undo"]["operation_ids"][0])
    assert not first_image.exists() and not second_image.exists()
    assert track.read_bytes() == before and sibling.read_bytes() == sibling_bytes


@pytest.mark.parametrize(
    "change", ["foreign_album", "destination_appears", "sibling_changes", "copy_setting_changed"]
)
def test_companion_copy_rejects_changed_or_unrelated_destinations(
    album: tuple[AutomationService, Path, Path, Path],
    change: str,
) -> None:
    service, track, sibling, image = album
    before = track.read_bytes()
    output = sibling.parent / "Folder.png"
    if change == "foreign_album":
        tags = ID3(sibling)
        tags.setall("TALB", [TALB(encoding=3, text=["Different Album"])])
        tags.save(sibling)
        _scan(service, track.parent)
        with pytest.raises(ValueError, match="verified album"):
            service.preview_cover_only(track, image_path=image, companion_copy_paths=(sibling,))
    else:
        preview = service.preview_cover_only(
            track, image_path=image, companion_copy_paths=(sibling,)
        )
        if change == "destination_appears":
            output.write_bytes(b"keep this file")
        elif change == "sibling_changes":
            with sibling.open("ab") as handle:
                handle.write(b"changed after preview")
        else:
            service.update_settings({"copy_shared_album_images": False})
        with pytest.raises(ValueError, match=r"companion|album folder|image settings"):
            service.execute_cover_only(
                track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
    assert track.read_bytes() == before
    assert not (track.parent / "Folder.png").exists()
    if change == "destination_appears":
        assert output.read_bytes() == b"keep this file"
    else:
        assert not output.exists()


def test_database_copy_authority_is_immutable_exact_and_single_use(
    album: tuple[AutomationService, Path, Path, Path],
) -> None:
    service, track, sibling, image = album
    source_url = image.as_uri()
    provenance = ArtworkProvenance(
        "reviewer_file",
        "Reviewed file",
        "reviewed-cover",
        "reviewed-cover",
        source_url,
        source_url,
        "a" * 64,
    )
    with service.session_factory.begin() as session:
        artwork = ArtworkAuthorizationRepository(session).authorize(
            source=track, candidate_id="reviewed-cover"
        )
        ArtworkExecutionSnapshotRepository(session).bind(
            source=track, provenance=provenance, authorization=artwork
        )
    parent = uuid4().hex
    authority = str(uuid4())
    plan = CompanionCreationPlan(
        kind="cover_front",
        owner=sibling,
        target=sibling.parent / "Folder.png",
        library_root=track.parent,
        backup_root=Path(service.get_settings()["backup_directory"]),
        authority=authority,
        size_bytes=100,
        sha256="a" * 64,
    ).serialize()
    store = CompanionCreationEventStore(service.session_factory)
    store.authorize_cover_copy(
        authority=authority,
        parent_decision_id=artwork.decision_id,
        parent_operation_id=parent,
        parent_source=str(track),
        plan_document=plan,
    )
    with service.engine.begin() as connection, pytest.raises(IntegrityError, match="append-only"):
        connection.execute(
            text("UPDATE cover_companion_copy_authorizations SET plan_document = '{}'")
        )
    for altered, linked in [
        (plan.replace("Folder.png", "Folder.jpg"), parent),
        (plan, uuid4().hex),
    ]:
        with pytest.raises((IntegrityError, ValueError), match=r"exact artwork|copy authority"):
            store.append(
                operation_id=uuid4().hex,
                parent_operation_id=linked,
                event_type="INTENT_RECORDED",
                plan_document=altered,
            )
    store.append(
        operation_id=uuid4().hex,
        parent_operation_id=parent,
        event_type="INTENT_RECORDED",
        plan_document=plan,
    )
    with pytest.raises((IntegrityError, ValueError), match=r"exact artwork|copy authority"):
        store.append(
            operation_id=uuid4().hex,
            parent_operation_id=parent,
            event_type="INTENT_RECORDED",
            plan_document=plan,
        )


def test_downgrade_holds_until_copied_images_are_undone(
    album: tuple[AutomationService, Path, Path, Path],
) -> None:
    from alembic import command
    from alembic.config import Config
    from tests.migration_head import HEAD_REVISION, migration_scripts

    service, track, sibling, image = album
    directory = track.parent
    original = track.read_bytes()
    preview = service.preview_cover_only(track, image_path=image, companion_copy_paths=(sibling,))
    result = service.execute_cover_only(
        track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", str(service.engine.url).replace("%", "%%"))
    with pytest.raises(RuntimeError, match="undo committed copies"):
        command.downgrade(config, "0111_audio_leveling")
    assert (directory / "Folder.png").exists() and (sibling.parent / "Folder.png").exists()
    with service.engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "0112_cover_companion_copies"
        )

    # The failed downgrade already applied the newer steps. Use the service on its full schema.
    command.upgrade(config, HEAD_REVISION)
    service.undo_artwork(result["undo"]["operation_ids"][0])
    command.downgrade(config, "0111_audio_leveling")
    assert track.read_bytes() == original
    assert not (directory / "Folder.png").exists()
    assert not (sibling.parent / "Folder.png").exists()
    with service.engine.connect() as connection:
        phases = connection.execute(text("SELECT event_type FROM companion_creation_events")).all()
        assert phases.count(("UNDONE",)) == 2
    command.upgrade(config, "0112_cover_companion_copies")
