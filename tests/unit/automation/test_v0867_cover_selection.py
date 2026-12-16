"""A bad cover target does not grant permission to write to it or block the other songs."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.audio.test_v0867_untagged_cover import FRAME
from tests.unit.automation.test_v0770_cover_only_writes import _add_track, _png, seeded

from beatneat.application.scan_service import ScanService
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.domain.scope import OperationScope, ScanRoot

__all__ = ["seeded"]


def test_preview_write_and_undo_untagged_mp3(seeded, tmp_path):
    song = seeded.media_directory / "No tags.mp3"
    song.write_bytes(FRAME * 200)
    cover = tmp_path / "cover.png"
    cover.write_bytes(_png("orange", size=640))
    with closing(AutomationService.open(seeded.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(seeded.media_directory, recursive=True),))
        )
        preview = service.invoke(
            "artwork.cover_only.preview", {"path": str(song), "image_path": str(cover)}
        )
        assert preview["cohort_paths"] == [str(song)]
        assert preview["existing_artwork_count"] == 0 and song.read_bytes() == FRAME * 200
        result = service.execute_cover_only(
            song, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        assert read_media_embedded_front_cover(song).data == cover.read_bytes()
        service.undo_artwork(result["undo"]["operation_ids"][0])
        assert song.read_bytes() == FRAME * 200


@pytest.mark.parametrize("problem", ["empty", "missing", "junk", "bad tags", "invalid picture"])
def test_bad_sibling_is_named_and_excluded_from_the_confirmed_write(seeded, tmp_path, problem):
    from mutagen.id3 import APIC, ID3

    good = seeded.values_track
    bad = _add_track(
        seeded, "Bad.mp3", album="Former Album", album_artist="Former Act", title="Bad"
    )
    before = good.read_bytes()
    if problem == "missing":
        bad.unlink()
    elif problem == "junk":
        bad.write_bytes(b"unrecognized data")
    elif problem == "invalid picture":
        tags = ID3(bad)
        tags.setall("APIC", [APIC(mime="image/png", type=3, data=b"not an image")])
        tags.save(bad)
    else:
        bad.write_bytes(b"" if problem == "empty" else b"ID3\x08\x00\x00" + bytes(30))
    cover = tmp_path / "cover.png"
    cover.write_bytes(_png("orange", size=640))
    with closing(AutomationService.open(seeded.app_paths)) as service:
        preview = service.preview_cover_only(
            good, scope="cohort", paths=(bad, good), image_path=str(cover)
        )
        assert preview["cohort_paths"] == [str(good)] and good.read_bytes() == before
        (skipped,) = preview["skipped_covers"]
        assert skipped["path"] == str(bad) and skipped["reason"] == "unreadable"
        assert skipped["message"]
        if problem == "empty":
            assert "empty" in skipped["message"]
        # Even if this file comes back before confirmation, it was outside the preview.
        bad.write_bytes(FRAME * 200)
        result = service.execute_cover_only(
            good, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        assert read_media_embedded_front_cover(good).data == cover.read_bytes()
        assert bad.read_bytes() == FRAME * 200
        service.undo_artwork(result["undo"]["operation_ids"][0])
        assert good.read_bytes() == before


def test_empty_anchor_has_no_write_targets(seeded, tmp_path):
    song: Path = seeded.values_track
    song.write_bytes(b"")
    cover = tmp_path / "cover.png"
    cover.write_bytes(_png("orange", size=640))
    with closing(AutomationService.open(seeded.app_paths)) as service:
        preview = service.preview_cover_only(song, image_path=str(cover))
        assert not preview["cohort_paths"] and preview["confirmation_id"] is None
        (skipped,) = preview["skipped_covers"]
        assert skipped["path"] == str(song) and "empty" in skipped["message"]
        assert not song.read_bytes()


def test_bad_anchor_is_still_bound_after_exclusion(seeded, tmp_path):
    anchor = seeded.values_track
    song = _add_track(
        seeded, "Other.mp3", album="Former Album", album_artist="Former Act", title="Other"
    )
    before = song.read_bytes()
    anchor.write_bytes(b"ID3\x08\x00\x00" + bytes(30))
    cover = tmp_path / "cover.png"
    cover.write_bytes(_png("orange", size=640))
    with closing(AutomationService.open(seeded.app_paths)) as service:
        preview = service.preview_cover_only(anchor, scope="cohort", image_path=str(cover))
        assert preview["cohort_paths"] == [str(song)]
        anchor.write_bytes(FRAME * 200)
        with pytest.raises(ValueError, match="anchor changed"):
            service.execute_cover_only(
                anchor, confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
        assert song.read_bytes() == before


def test_unreadable_container_is_skipped_too(seeded, tmp_path):
    from beatneat.db.repositories import InventoryRepository

    bad = seeded.media_directory / "Broken.wav"
    bad.write_bytes(b"unreadable song")
    cover = tmp_path / "cover.png"
    cover.write_bytes(_png("orange", size=640))
    with closing(AutomationService.open(seeded.app_paths)) as service:
        with service.session_factory() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=bad,
                size_bytes=bad.stat().st_size,
                modified_time_ns=bad.stat().st_mtime_ns,
                status="error",
            )
            session.commit()
        preview = service.preview_cover_only(bad, image_path=str(cover))
        assert preview["confirmation_id"] is None and not preview["cohort_paths"]
        assert preview["skipped_covers"][0]["path"] == str(bad)
