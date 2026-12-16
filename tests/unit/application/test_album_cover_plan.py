"""Use the saved Review picture and the one album file already shared by the players."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from io import BytesIO
from pathlib import Path
from shutil import copyfile

import pytest
from PIL import Image
from tests.unit.automation.test_v0861_repair_on_apply import _candidate

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.application.saved_covers import keep_picture, save_approved_cover
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.providers.artwork import validate_artwork_bytes
from beatneat.providers.coverartarchive import CoverArtImage

_IMAGE = CoverArtImage(
    image_id=1,
    image_url="https://coverartarchive.org/release/invented/front",
    thumbnail_urls=(),
    types=("Front",),
    front=True,
    back=False,
    approved=True,
    comment=None,
)


def picture(color: str = "orange", *, kind: str = "JPEG") -> bytes:
    with BytesIO() as output:
        Image.new("RGB", (48, 48), color=color).save(output, format=kind)
        return output.getvalue()


def saved_album(
    tmp_path: Path, *, kind: str = "JPEG"
) -> tuple[AutomationService, Path, str, bytes]:
    """One exact album and a saved picture. The caller closes the offline service."""
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-album")
    service = AutomationService.open(seed.app_paths)
    device = "Listening room"
    try:
        service.update_settings(
            {
                "backup_directory": str(seed.backup_directory),
                "media_server_kodi": [
                    {
                        "enabled": True,
                        "name": device,
                        "mappings": [
                            {
                                "local_root": str(seed.media_directory),
                                "server_root": "smb://player.invalid/Music",
                            }
                        ],
                    }
                ],
            }
        )
        data = picture(kind=kind)
        payload = validate_artwork_bytes(
            url=_IMAGE.image_url, data=data, content_type=f"image/{kind.lower()}"
        )
        keep_picture(reviewed_cover_store_for(service.paths.data_dir), _IMAGE, payload)
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).approve_candidates(
                (ReviewDecisionTarget(seed.source_path, seed.candidate_id),)
            )
            save_approved_cover(
                session,
                path=seed.source_path,
                candidate_id=seed.candidate_id,
                image=_IMAGE,
                payload=payload,
            )
        return service, seed.source_path, device, data
    except Exception:
        service.close()
        raise


def test_one_cover_name_is_shared_across_players_and_platforms(tmp_path: Path) -> None:
    from beatneat.application.album_cover_plan import album_cover_target

    assert album_cover_target(tmp_path).name == "folder.jpg"
    names = (
        "folder.jpg",
        "Folder.jpg",
        "folder.JPG",
        "Folder.JPG",
        "cover.jpg",
        "Cover.JPG",
        "cover.jpeg",
        "Cover.jpeg",
        "folder.png",
        "cover.png",
    )
    for number, name in enumerate(names):
        folder = tmp_path / str(number)
        folder.mkdir()
        (folder / name).write_bytes(picture(kind="PNG" if name.endswith(".png") else "JPEG"))
        assert album_cover_target(folder).name == name


@pytest.mark.parametrize("name", ["FoLdEr.jpg", "FOLDER.jpg"])
def test_an_ignored_name_occupying_the_new_target_requires_a_manual_rename(
    tmp_path: Path, name: str
) -> None:
    from beatneat.application.album_cover_plan import album_cover_target

    original = tmp_path / name
    original.write_bytes(picture())
    with pytest.raises(CompanionFileError) as refusal:
        album_cover_target(tmp_path)
    words = str(refusal.value)
    assert "Kodi" in words and name in words and "folder.jpg" in words
    assert "file manager" in words and "check again" in words
    assert [p.name for p in tmp_path.iterdir()] == [name]
    assert original.read_bytes() == picture()


def test_thumbnail_displayed_by_kodi_is_the_only_possible_target(tmp_path: Path) -> None:
    from beatneat.application.album_cover_plan import album_cover_target

    (tmp_path / "thumb.jpg").write_bytes(picture())
    assert album_cover_target(tmp_path) == tmp_path / "thumb.jpg"


def test_competing_covers_and_unsafe_entries_are_never_taken_as_free(tmp_path: Path) -> None:
    from beatneat.application.album_cover_plan import album_cover_target

    (tmp_path / "Cover.jpg").write_bytes(picture())
    (tmp_path / "folder.png").write_bytes(picture(kind="PNG"))
    with pytest.raises(CompanionFileError, match="more than one"):
        album_cover_target(tmp_path)
    folder = tmp_path / "Other"
    folder.mkdir()
    (folder / "Folder.jpg").mkdir()
    with pytest.raises(CompanionFileError):
        album_cover_target(folder)
    with pytest.raises(CompanionFileError):
        album_cover_target(folder / "..")


def test_saved_jpeg_binds_the_owner_device_and_existing_picture_without_writing(
    tmp_path: Path,
) -> None:
    from beatneat.application.album_cover_plan import AlbumCoverPlan, plan_album_cover

    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        store = reviewed_cover_store_for(service.paths.data_dir)
        args = service.session_factory, service._settings(), store, device, path
        plan, proposed = plan_album_cover(*args)
        assert plan.owner.path == path and plan.library_root == path.parent
        assert plan.owner.sha256_hex == hashlib.sha256(path.read_bytes()).hexdigest()
        assert plan.album == "Synthetic Source Album"
        assert plan.device == device and "://" not in plan.serialize()
        assert plan.target.name == "folder.jpg" and plan.existing is None
        assert not plan.target.exists() and plan.current_target() is None
        assert proposed == data and plan.sha256 == hashlib.sha256(data).hexdigest()
        assert plan.size_bytes == len(data) and plan.mime_type == "image/jpeg"
        assert AlbumCoverPlan.deserialize(plan.serialize()) == plan

        target = path.with_name("Cover.jpeg")
        previous = picture("blue")
        target.write_bytes(previous)
        with pytest.raises(CompanionFileError):
            plan.current_target()
        replacement, fresh = plan_album_cover(*args)
        assert fresh == data and replacement.target.name == target.name
        assert replacement.existing is not None
        assert replacement.existing.identity.sha256_hex == hashlib.sha256(previous).hexdigest()
        assert replacement.current_target() == replacement.existing
        assert AlbumCoverPlan.deserialize(replacement.serialize()) == replacement
        from dataclasses import replace

        hidden = replace(replacement, original_attributes=6)
        assert AlbumCoverPlan.deserialize(hidden.serialize()) == hidden
        for invalid in (1, 7, -1, 32, True, 4.0):
            with pytest.raises(ValueError):
                replace(replacement, original_attributes=invalid)
        with pytest.raises(ValueError):
            replace(plan, original_attributes=2)
        assert target.read_bytes() == previous and not plan.target.exists()

        # An identical picture is a no-op for the caller, never a second name.
        target.write_bytes(data)
        same, fresh = plan_album_cover(*args)
        assert same.existing and same.existing.identity.sha256_hex == same.sha256
        assert same.target.name == target.name and fresh == data
        for change in (
            {"version": True},
            {"extra": 1},
            {"target_key": "folder:wrong"},
            {"decision_id": "not-a-decision"},
            {"mapping_sha256": "abc"},
            {"size_bytes": 0},
            {"mime_type": "image/png"},
            {"target": str(path.with_name("folder.jpg"))},
            {"target": str(path.with_name("cover.jpeg"))},
            {"backup_root": str(path.parent)},
            {"library_root": str(path.parent / "different")},
            {"album": "https://example.invalid/"},
        ):
            document = json.dumps(
                replacement.document() | change, sort_keys=True, separators=(",", ":")
            )
            with pytest.raises(CompanionFileError):
                AlbumCoverPlan.deserialize(document)


def test_unsupported_pictures_are_held_without_conversion(tmp_path: Path) -> None:
    from beatneat.application.album_cover_plan import plan_album_cover

    service, path, device, _ = saved_album(tmp_path, kind="PNG")
    with closing(service), pytest.raises(CompanionFileError, match="JPEG"):
        plan_album_cover(
            service.session_factory,
            service._settings(),
            reviewed_cover_store_for(service.paths.data_dir),
            device,
            path,
        )
    assert not path.with_name("folder.jpg").exists()


def test_a_changed_mapping_decision_or_source_cannot_reuse_the_plan(tmp_path: Path) -> None:
    from beatneat.application.album_cover_plan import plan_album_cover

    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        store = reviewed_cover_store_for(service.paths.data_dir)
        settings = service._settings()
        plan, _ = plan_album_cover(factory, settings, store, device.lower(), path)
        connection = settings.media_server_kodi[0]
        mapping = connection.mappings[0]
        for connections in (
            (),
            (connection, connection),
            (connection.model_copy(update={"enabled": False}),),
            (connection.model_copy(update={"mappings": ()}),),
            (
                connection.model_copy(
                    update={
                        "mappings": (
                            mapping.model_copy(update={"local_root": str(tmp_path / "Elsewhere")}),
                        )
                    }
                ),
            ),
        ):
            changed = settings.model_copy(update={"media_server_kodi": connections})
            with pytest.raises(ValueError, match="mapped"):
                plan_album_cover(factory, changed, store, device, path)
        remapped = mapping.model_copy(update={"server_root": "smb://player.invalid/Other"})
        changed = settings.model_copy(
            update={"media_server_kodi": (connection.model_copy(update={"mappings": (remapped,)}),)}
        )
        fresh, _ = plan_album_cover(factory, changed, store, device, path)
        assert fresh.mapping_sha256 != plan.mapping_sha256
        assert "player.invalid" not in fresh.serialize()
        with pytest.raises(CompanionFileError, match="saved"):
            plan_album_cover(
                factory, settings, reviewed_cover_store_for(tmp_path / "empty"), device, path
            )
        path.write_bytes(path.read_bytes() + b"changed")
        with pytest.raises((CompanionFileError, ValueError)):
            plan_album_cover(factory, settings, store, device, path)
        with factory.begin() as session:
            assert IdentificationReviewRepository(session).withdraw_approval(path)
        with pytest.raises(CompanionFileError, match="saved"):
            plan_album_cover(factory, settings, store, device, path)


def test_a_shared_album_needs_one_current_picture_choice(tmp_path: Path) -> None:
    from beatneat.application.album_cover_plan import plan_album_cover

    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        store = reviewed_cover_store_for(service.paths.data_dir)
        args = factory, service._settings(), store, device, path
        other = path.with_name("Second.mp3")
        copyfile(path, other)
        with pytest.raises(ValueError, match="one album"):
            plan_album_cover(*args)
        service.scan(selected_files=[other])
        candidate = _candidate(service, other, "Second track")
        plan_album_cover(*args)
        payload = validate_artwork_bytes(
            url=_IMAGE.image_url, content_type="image/jpeg", data=picture("violet")
        )
        keep_picture(store, _IMAGE, payload)
        with factory.begin() as session:
            save_approved_cover(
                session, path=other, candidate_id=candidate, image=_IMAGE, payload=payload
            )
        with pytest.raises(CompanionFileError, match="different"):
            plan_album_cover(*args)
        assert not path.with_name("folder.jpg").exists()


def test_no_second_file_beside_an_unsupported_or_disguised_image(tmp_path: Path) -> None:
    from beatneat.application.album_cover_plan import plan_album_cover

    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        store = reviewed_cover_store_for(service.paths.data_dir)
        args = service.session_factory, service._settings(), store, device, path
        target = path.with_name("cover.png")
        png = picture(kind="PNG")
        target.write_bytes(png)
        with pytest.raises(CompanionFileError, match="JPEG"):
            plan_album_cover(*args)
        disguised = target.rename(target.with_suffix(".jpg"))
        with pytest.raises(CompanionFileError, match="JPEG"):
            plan_album_cover(*args)
        assert disguised.read_bytes() == png and not path.with_name("folder.jpg").exists()


def test_recovery_must_be_outside_every_library_folder(tmp_path: Path) -> None:
    from beatneat.application.album_cover_plan import plan_album_cover

    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        second_root = tmp_path / "Other music"
        second_root.mkdir()
        service.add_root(second_root)
        service.scan(roots=[second_root])
        settings = service._settings().model_copy(
            update={"backup_directory": str(second_root / "Recovery")}
        )
        with pytest.raises(ValueError, match="outside"):
            plan_album_cover(
                service.session_factory,
                settings,
                reviewed_cover_store_for(service.paths.data_dir),
                device,
                path,
            )
