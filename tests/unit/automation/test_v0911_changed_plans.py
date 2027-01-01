"""Outside edits leave independent confirmed songs and their Undo intact."""

import os
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0770_cover_only_writes import _REVIEWED, _add_track, _cover

from beatneat.application.artwork_mutation import ArtworkMutationError
from beatneat.application.external_edits import collect_external_edits
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


@pytest.fixture
def songs(tmp_path: Path) -> Iterator[Any]:
    seed = seed_synthetic_uat(tmp_path / "beatneat-uat-plans")
    first, second = (
        _add_track(seed, name + ".mp3", album="Coast", album_artist="Cloud", title=name)
        for name in ("Sand", "Waves")
    )
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "backup_directory": str(seed.backup_directory),
                "external_edit_response": "rescan",
                "backup_strategy": "full_file",
            }
        )
        yield service, first, second


def _edit(path: Path) -> bytes:
    before = path.stat()
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(data)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    return bytes(data)


def test_cover_writes_only_the_unchanged_song_and_consumes_the_preview(
    songs: Any, tmp_path: Path
) -> None:
    service, first, second = songs
    image = tmp_path / "cover.png"
    image.write_bytes(_REVIEWED)
    preview = service.preview_cover_only(first, image_path=image, scope="cohort")
    assert set(preview["cohort_paths"]) == {str(first), str(second)}
    original, edited = first.read_bytes(), _edit(second)
    with collect_external_edits() as notices:
        result = service.execute_cover_only(
            first, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
    assert result["failed_paths"] == [str(second)]
    assert result["refused"][0]["external_edit"]["differences"]["contents"] == "changed"
    assert [notice.path for notice in notices] == [second]
    assert _cover(first) == _REVIEWED and second.read_bytes() == edited
    with pytest.raises(ValueError, match="preview"):
        service.execute_cover_only(
            first, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
    (operation,) = result["undo"]["operation_ids"]
    service.undo_artwork(operation)
    assert first.read_bytes() == original and second.read_bytes() == edited


def test_artwork_undo_offers_a_comparison_without_restoring_over_an_edit(
    songs: Any, tmp_path: Path
) -> None:
    service, first, _ = songs
    image = tmp_path / "cover.png"
    image.write_bytes(_REVIEWED)
    preview = service.preview_cover_only(first, image_path=image, scope="exact")
    result = service.execute_cover_only(
        first, confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    service.update_settings({"external_edit_response": "ask"})
    edited = _edit(first)
    with collect_external_edits() as notices, pytest.raises(ArtworkMutationError):
        service.undo_artwork(result["operation_id"])
    (notice,) = notices
    assert notice.report == {"response": "ask", "requires_preview": True}
    assert notice.compare()["differences"]["contents"] == "changed"
    assert first.read_bytes() == edited


def test_rename_separates_the_edited_file_without_replanning_a_name(songs: Any) -> None:
    service, first, second = songs
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
    )
    paths = [first, second]
    preview = service.preview_filename_rename(paths)
    original, edited = first.read_bytes(), _edit(second)
    result = service.execute_filename_rename(paths, confirmation_id=preview["confirmation_id"])
    assert result["renamed_count"] == 1
    assert result["changes"][0]["source"] == str(first)
    assert result["refused"][0]["path"] == str(second)
    assert result["refused"][0]["external_edit"]["differences"]["contents"] == "changed"
    assert second.read_bytes() == edited
    service.undo_filename_rename(result["operation_id"])
    assert first.read_bytes() == original and second.read_bytes() == edited


def test_a_different_template_cannot_reuse_the_rest_of_a_rename(songs: Any) -> None:
    from beatneat.application.filename_rename import FilenameRenameError

    service, first, second = songs
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
    )
    paths = [first, second]
    preview = service.preview_filename_rename(paths)
    edited = _edit(second)
    service.update_settings({"naming_template": "{title} - {artist}.mp3"})
    with pytest.raises(FilenameRenameError):
        service.execute_filename_rename(paths, confirmation_id=preview["confirmation_id"])
    assert first.exists() and second.read_bytes() == edited


def test_rename_undo_compares_the_new_path_and_never_replaces_an_edit(songs: Any) -> None:
    from beatneat.application.filename_rename import FilenameRenameError

    service, first, _ = songs
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
    )
    preview = service.preview_filename_rename([first])
    result = service.execute_filename_rename([first], confirmation_id=preview["confirmation_id"])
    target = Path(result["changes"][0]["target"])
    edited = _edit(target)
    with collect_external_edits() as edits, pytest.raises(FilenameRenameError):
        service.undo_filename_rename(result["operation_id"])
    assert edits[0].path == target and edits[0].report["differences"]["contents"] == "changed"
    assert target.read_bytes() == edited and not first.exists()
