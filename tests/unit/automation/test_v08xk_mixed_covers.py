"""0.8.17: Use the album's main cover on a Mixed covers album's odd tracks.

The plan (read-only, the database alone), the preview (reads the main cover's bytes from the
album's own file, checks each odd track on disk, binds the write) and the execute (the existing
artwork transaction: backup, verification, journal, Undo with ``artwork.undo``). Synthetic
library in temporary folders only.
"""

from __future__ import annotations

import hashlib
import io
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from tests.unit.automation.cover_facts_support import picture, track

from beatneat.application import album_index
from beatneat.application.activity_feed import read_activity
from beatneat.application.cover_facts import current_pictures
from beatneat.application.mixed_covers import (
    MixedCoverRules,
    plan_mixed_covers,
)
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.mixed_covers_operations import MixedCoversOperations
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository

MAIN = picture(600, seed=1)
OTHER = picture(500, seed=7)


def _resized(data: bytes, side: int) -> bytes:
    """The same picture at another size (a rendition: difference hash within 8 bits)."""

    with Image.open(io.BytesIO(data)) as image:
        out = io.BytesIO()
        image.convert("RGB").resize((side, side)).save(out, "JPEG", quality=92)
    return out.getvalue()


def _open(tmp_path: Path, music: Path, **settings: Any) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    backups = tmp_path / "backups"
    backups.mkdir(exist_ok=True)
    service.update_settings({"embed_artwork": True, "backup_directory": str(backups), **settings})
    service.add_root(music)
    service.scan(roots=[music])
    album_index.clear_album_caches()
    return service


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    """Glasshouse: three tracks carry the main picture, one an odd picture (one odd track)."""

    music = tmp_path / "Music"
    for number in (1, 2, 3):
        track(music / "Glasshouse" / f"0{number}.mp3", title=f"Song {number}", cover=MAIN)
    track(music / "Glasshouse" / "04.mp3", title="Song 4", cover=OTHER)
    service = _open(tmp_path, music)
    try:
        yield service, music
    finally:
        service.close()
        album_index.clear_album_caches()


def _key(owner: str = "Juniper Vale", album: str = "Glasshouse") -> str:
    return f"{owner.casefold()}\x1f{album.casefold()}"


def _cover(path: Path) -> bytes | None:
    cover = read_media_embedded_front_cover(path)
    return None if cover is None else bytes(cover.data)


def _record_id(service: AutomationService, path: Path) -> int:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return int(record.id)


# -- the plan -------------------------------------------------------------------------------


def test_one_odd_track_is_planned_from_the_database(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    plan = service.plan_mixed_covers()
    assert plan["read_only"] is True
    assert plan["total"] == 1 and plan["totals"]["albums_offered"] == 1
    album = plan["albums"][0]
    assert album["key"] == _key() and album["status"] == "offered"
    main = album["main_cover"]
    assert main["sha256"] == hashlib.sha256(MAIN).hexdigest()
    assert (main["width"], main["height"], main["tracks"]) == (600, 600, 3)
    assert main["folders"] == [str(music / "Glasshouse")]
    assert Path(main["source_path"]).name == "01.mp3"
    (odd,) = album["odd_tracks"]
    assert Path(odd["path"]).name == "04.mp3"
    assert odd["reason"] == "different_picture" and odd["checked"] is True
    assert odd["picture"]["width"] == 500 and odd["protection"] is None
    assert album["tracks_checked"] == 1


def test_execute_writes_the_main_cover_and_undo_restores_it(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    odd = music / "Glasshouse" / "04.mp3"
    before = odd.read_bytes()
    preview = service.preview_mixed_covers(keys=[_key()])
    assert preview["albums_offered"] == 1 and preview["tracks_checked"] == 1
    assert preview["albums"][0]["main_cover"]["source_verified"] is True
    assert preview["confirmation_id"]
    result = service.execute_mixed_covers(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["tracks_written"] == 1 and result["failed_paths"] == []
    assert result["albums"][0]["status"] == "written"
    assert _cover(odd) == MAIN
    # The artwork transaction kept a verified backup; Undo restores the exact bytes.
    (operation,) = result["undo"]["operation_ids"]
    assert result["undo"]["operation"] == "artwork.undo"
    service.undo_artwork(operation)
    assert odd.read_bytes() == before
    # A confirmation is used once.
    with pytest.raises(ValueError, match="Use a fresh preview"):
        service.execute_mixed_covers(confirmation_id=preview["confirmation_id"])


@pytest.mark.parametrize("keep", [True, False])
@pytest.mark.parametrize("rebuild", [True, False])
def test_mixed_cover_binds_backup_at_preview(
    library: tuple[AutomationService, Path], tmp_path: Path, keep: bool, rebuild: bool
) -> None:
    service, music = library
    source = music / "Glasshouse" / "04.mp3"
    before = source.read_bytes()
    service.update_settings({"backup_strategy": "full_file" if keep else "database_history"})
    preview = service.preview_mixed_covers(keys=[_key()])
    service.update_settings({"backup_strategy": "database_history" if keep else "full_file"})
    other = service.preview_mixed_covers(keys=[_key()])
    writer = AutomationService.open(AppPaths.from_base(tmp_path / "app")) if rebuild else service
    try:
        result = writer.execute_mixed_covers(
            confirmation_id=preview["confirmation_id"], keys=[_key()], synchronize_plex=False
        )
        (receipt,) = result["receipts"]
        assert source.read_bytes() != before
        assert Path(receipt["backup_path"]).exists() is keep
        assert result["backup_retained"] is preview["backup_retained"] is keep
        assert preview["confirmation_id"] != other["confirmation_id"]
        assert ("Undo" in preview["warning"]) is keep
        assert result["undo"]["operation_ids"] == ([receipt["operation_id"]] if keep else [])
        if keep:
            writer.undo_artwork(receipt["operation_id"])
            assert source.read_bytes() == before
    finally:
        if rebuild:
            writer.close()


def test_the_write_is_one_activity_row_and_the_facts_are_read_again(
    library: tuple[AutomationService, Path], tmp_path: Path
) -> None:
    service, music = library
    track(music / "Glasshouse" / "05.mp3", title="Song 5", cover=None)
    service.scan(roots=[music])
    album_index.clear_album_caches()
    preview = service.invoke("library.albums.mixed_covers.preview", {"keys": [_key()]})
    assert preview["tracks_checked"] == 2  # a different picture and no picture
    # As a transport runs it (the activity registry tracks the write).
    with service.activity.track("library.albums.mixed_covers.execute", transport="http"):
        result = service.invoke(
            "library.albums.mixed_covers.execute",
            {"confirmation_id": preview["confirmation_id"], "synchronize_plex": False},
        )
    assert result["tracks_written"] == 2
    rows = [
        row for row in read_activity(service.session_factory).entries if row.journal == "artwork"
    ]
    assert len(rows) == 1 and rows[0].count == 2
    # The service's write listener asked for the written files' facts to be read again.
    assert service.cover_facts_refresher.wait_idle(30)
    pictures = current_pictures(
        service.session_factory,
        {_record_id(service, music / "Glasshouse" / name) for name in ("04.mp3", "05.mp3")},
    )
    assert {value[0] for value in pictures.values() if value} == {hashlib.sha256(MAIN).hexdigest()}


def test_a_cross_folder_album_writes_the_odd_track_in_its_other_folder(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    for number in (1, 2):
        track(
            music / "Main Library" / "Glasshouse" / f"0{number}.mp3", title=f"S{number}", cover=MAIN
        )
    odd = track(music / "Device Copies" / "F01" / "XYZA.mp3", title="S3", cover=OTHER)
    service = _open(tmp_path, music)
    try:
        album = service.plan_mixed_covers(keys=[_key()])["albums"][0]
        assert album["main_cover"]["folders"] == [str(music / "Main Library" / "Glasshouse")]
        assert album["odd_tracks"][0]["folder"] == str(odd.parent)
        preview = service.preview_mixed_covers(keys=[_key()])
        service.execute_mixed_covers(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        assert _cover(odd) == MAIN
    finally:
        service.close()
        album_index.clear_album_caches()


def test_album_folder_rule_takes_the_picture_of_the_folder_holding_most_of_the_album(
    tmp_path: Path,
) -> None:
    music = tmp_path / "Music"
    # The album folder holds three tracks: two carry OTHER, one MAIN. Elsewhere three loose
    # copies carry MAIN, so MAIN is the most carried picture.
    track(music / "Album" / "01.mp3", title="A", cover=OTHER)
    track(music / "Album" / "02.mp3", title="B", cover=OTHER)
    track(music / "Album" / "03.mp3", title="C", cover=MAIN)
    for name in ("x", "y"):
        track(music / f"Loose {name}" / "t.mp3", title=f"L{name}", cover=MAIN)
    service = _open(tmp_path, music)
    try:
        most = service.plan_mixed_covers(keys=[_key()])["albums"][0]
        assert most["main_cover"]["sha256"] == hashlib.sha256(MAIN).hexdigest()
        service.update_settings({"mixed_covers_main_cover": "album_folder"})
        folder = service.plan_mixed_covers(keys=[_key()])["albums"][0]
        assert folder["main_cover"]["sha256"] == hashlib.sha256(OTHER).hexdigest()
        assert folder["main_cover"]["rule"] == "album_folder"
        assert len(folder["odd_tracks"]) == 3
    finally:
        service.close()
        album_index.clear_album_caches()


def test_a_compilation_is_left_out_and_included_under_the_setting(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    for number in (1, 2):
        track(
            music / "Hits" / f"0{number}.mp3",
            title=f"H{number}",
            album="Summer Hits",
            album_artist="Various Artists",
            cover=MAIN,
        )
    track(
        music / "Hits" / "03.mp3",
        title="H3",
        album="Summer Hits",
        album_artist="Various Artists",
        cover=OTHER,
    )
    service = _open(tmp_path, music)
    key = _key("Various Artists", "Summer Hits")
    try:
        # Neither flagged Mixed covers (the Albums view's filter and badge) nor offered.
        listed = service.invoke("library.albums.list", {"filter": "mixed_covers"})
        assert listed["total"] == 0
        assert service.plan_mixed_covers()["total"] == 0
        named = service.plan_mixed_covers(keys=[key])["albums"][0]
        assert named["skipped"] == "compilation" and named["compilation"] is True
        service.update_settings({"mixed_covers_compilations": "include"})
        album_index.clear_album_caches()
        listed = service.invoke("library.albums.list", {"filter": "mixed_covers"})
        assert listed["total"] == 1
        included = service.plan_mixed_covers(keys=[key])["albums"][0]
        assert included["status"] == "offered" and len(included["odd_tracks"]) == 1
    finally:
        service.close()
        album_index.clear_album_caches()


def test_the_preview_leaves_out_an_album_most_of_whose_tracks_carry_the_compilation_flag(
    library: tuple[AutomationService, Path],
) -> None:
    service, _music = library
    flagged = MixedCoversOperations(service, flag_reader=lambda _path: True)
    preview = flagged.preview(keys=[_key()])
    assert preview["albums_offered"] == 0 and preview["confirmation_id"] is None
    assert preview["albums"][0]["skipped"] == "compilation_flag"
    # One flagged track (the odd one, from a compilation) does not make the album one.
    odd_only = MixedCoversOperations(service, flag_reader=lambda path: path.name == "04.mp3")
    assert odd_only.preview(keys=[_key()])["albums_offered"] == 1
    service.update_settings({"mixed_covers_compilations": "include"})
    assert flagged.preview(keys=[_key()])["albums_offered"] == 1


def test_a_reviewed_cover_is_offered_unchecked(
    library: tuple[AutomationService, Path], tmp_path: Path
) -> None:
    service, music = library
    odd = music / "Glasshouse" / "04.mp3"
    image = tmp_path / "front.jpg"
    image.write_bytes(OTHER)
    service.record_reviewer_decision(
        odd, kind="cover", note="The single's sleeve.", cover={"image_path": str(image)}
    )
    album = service.plan_mixed_covers(keys=[_key()])["albums"][0]
    (offered,) = album["odd_tracks"]
    assert offered["protection"] == "reviewed" and offered["checked"] is False
    assert "unchecked" in offered["why"]
    preview = service.preview_mixed_covers(keys=[_key()])
    assert preview["tracks_checked"] == 0 and preview["tracks_offered"] == 1
    # Executed without naming it, nothing is written; named explicitly, it is.
    result = service.execute_mixed_covers(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["tracks_written"] == 0 and _cover(odd) == OTHER
    preview = service.preview_mixed_covers(keys=[_key()])
    result = service.execute_mixed_covers(
        confirmation_id=preview["confirmation_id"],
        record_ids=[offered["record_id"]],
        synchronize_plex=False,
    )
    assert result["tracks_written"] == 1 and _cover(odd) == MAIN


def test_a_kept_cover_is_offered_unchecked(library: tuple[AutomationService, Path]) -> None:
    service, music = library
    service.record_reviewer_decision(
        music / "Glasshouse" / "04.mp3", kind="cover", note="Keep.", cover={"keep_current": True}
    )
    (offered,) = service.plan_mixed_covers(keys=[_key()])["albums"][0]["odd_tracks"]
    assert offered["protection"] == "kept" and offered["checked"] is False


def test_a_tie_is_left_out(tmp_path: Path) -> None:
    """Under ``mixed_covers_ties`` ``leave`` (0.8.17's behaviour; 0.8.19's default asks)."""

    music = tmp_path / "Music"
    track(music / "A" / "01.mp3", title="One", cover=MAIN)
    track(music / "A" / "02.mp3", title="Two", cover=OTHER)
    service = _open(tmp_path, music, mixed_covers_ties="leave")
    try:
        album = service.plan_mixed_covers()["albums"][0]
        assert album["skipped"] == "tie" and album["odd_tracks"] == []
        assert "No clear main cover" in album["why"]
        preview = service.preview_mixed_covers(keys=[_key()])
        assert preview["confirmation_id"] is None
    finally:
        service.close()
        album_index.clear_album_caches()


def test_a_small_main_cover_is_redirected_to_find_a_better_cover(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    small = picture(200, seed=3)
    for number in (1, 2):
        track(music / "A" / f"0{number}.mp3", title=f"T{number}", cover=small)
    track(music / "A" / "03.mp3", title="T3", cover=OTHER)
    service = _open(tmp_path, music)
    try:
        album = service.plan_mixed_covers()["albums"][0]
        assert album["skipped"] == "small"
        assert album["main_cover"]["short_side"] == 200
        assert "Find a better cover" in album["why"]
        service.update_settings({"albums_small_cover_min_pixels": 150})
        assert service.plan_mixed_covers()["albums"][0]["status"] == "offered"
    finally:
        service.close()
        album_index.clear_album_caches()


def test_the_largest_rendition_the_album_carries_is_written(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    large = _resized(MAIN, 900)
    track(music / "A" / "01.mp3", title="One", cover=MAIN)
    track(music / "A" / "02.mp3", title="Two", cover=MAIN)
    third = track(music / "A" / "03.mp3", title="Three", cover=large)
    odd = track(music / "A" / "04.mp3", title="Four", cover=OTHER)
    service = _open(tmp_path, music)
    try:
        album = service.plan_mixed_covers()["albums"][0]
        main = album["main_cover"]
        assert (main["width"], main["renditions"], main["tracks"]) == (900, 2, 3)
        assert main["source_path"] == str(third)
        # A smaller copy of the main picture is not odd (ruling (as)).
        assert [Path(item["path"]).name for item in album["odd_tracks"]] == ["04.mp3"]
        preview = service.preview_mixed_covers(keys=[_key()])
        service.execute_mixed_covers(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        assert _cover(odd) == large
    finally:
        service.close()
        album_index.clear_album_caches()


def test_a_track_changed_after_the_preview_refuses_its_album(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    odd = music / "Glasshouse" / "04.mp3"
    preview = service.preview_mixed_covers(keys=[_key()])
    stat = odd.stat()
    os.utime(odd, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    result = service.execute_mixed_covers(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["tracks_written"] == 0
    assert result["albums"][0]["status"] == "refused"
    assert _cover(odd) == OTHER


def test_a_track_changed_since_the_scan_is_left_out_of_the_preview(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    odd = music / "Glasshouse" / "04.mp3"
    stat = odd.stat()
    os.utime(odd, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    preview = service.preview_mixed_covers(keys=[_key()])
    assert preview["albums"][0]["skipped"] == "nothing_current"
    assert preview["confirmation_id"] is None


def test_record_ids_the_preview_did_not_offer_are_refused(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    preview = service.preview_mixed_covers(keys=[_key()])
    main_track = _record_id(service, music / "Glasshouse" / "01.mp3")
    with pytest.raises(ValueError, match="did not offer"):
        service.execute_mixed_covers(
            confirmation_id=preview["confirmation_id"], record_ids=[main_track]
        )


def test_changed_write_settings_refuse_the_confirmation(
    library: tuple[AutomationService, Path], tmp_path: Path
) -> None:
    service, _music = library
    preview = service.preview_mixed_covers(keys=[_key()])
    other = tmp_path / "other-backups"
    other.mkdir()
    service.update_settings({"backup_directory": str(other)})
    with pytest.raises(ValueError, match="settings changed"):
        service.execute_mixed_covers(confirmation_id=preview["confirmation_id"])


def test_the_preview_needs_the_write_settings(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    track(music / "A" / "01.mp3", title="One", cover=MAIN)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        with pytest.raises(ValueError, match="artwork embedding"):
            service.preview_mixed_covers(keys=[_key()])
    finally:
        service.close()


def test_the_plan_reads_nothing_but_the_database(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music = library

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the plan opened a media file")

    monkeypatch.setattr("beatneat.application.cover_fact_reader._front_picture", refuse)
    monkeypatch.setattr("beatneat.automation.mixed_covers_operations.read_front_picture", refuse)
    plan = plan_mixed_covers(service.session_factory, MixedCoverRules())
    assert plan.totals()["albums_offered"] == 1


def test_arguments_are_checked(library: tuple[AutomationService, Path]) -> None:
    service, _music = library
    for bad in ({"keys": []}, {"keys": "a key"}, {"status": "every"}, {"limit": 0}):
        with pytest.raises(ValueError):
            service.invoke("library.albums.mixed_covers.plan", bad)
    with pytest.raises(ValueError):
        service.invoke("library.albums.mixed_covers.preview", {})
    with pytest.raises(ValueError):
        service.invoke(
            "library.albums.mixed_covers.execute",
            {"confirmation_id": "x", "record_ids": ["1"]},
        )


def test_another_process_rebuilds_the_confirmation_from_the_keys(
    library: tuple[AutomationService, Path], tmp_path: Path
) -> None:
    """A one-shot terminal call previews in one process and executes in another: the execute
    names the preview's keys, previews them again and accepts only the identical binding."""

    service, music = library
    odd = music / "Glasshouse" / "04.mp3"
    preview = service.invoke("library.albums.mixed_covers.preview", {"keys": [_key()]})
    assert preview["keys"] == [_key()]
    other = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        # Without the keys the confirmation is unknown here.
        with pytest.raises(ValueError, match="Use a fresh preview"):
            other.invoke(
                "library.albums.mixed_covers.execute",
                {"confirmation_id": preview["confirmation_id"]},
            )
        result = other.invoke(
            "library.albums.mixed_covers.execute",
            {
                "confirmation_id": preview["confirmation_id"],
                "keys": [_key()],
                "synchronize_plex": False,
            },
        )
        assert result["tracks_written"] == 1 and _cover(odd) == MAIN
        # Written once: the same confirmation no longer matches the albums as they are now.
        with pytest.raises(ValueError, match="Use a fresh preview"):
            other.invoke(
                "library.albums.mixed_covers.execute",
                {"confirmation_id": preview["confirmation_id"], "keys": [_key()]},
            )
    finally:
        other.close()
