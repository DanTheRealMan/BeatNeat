"""0.8.64: on the automation server, Kodi's playlist notes ask for nothing; a Kodi problem asks.

A Kodi device whose **Kodi: Playlist folder** is blank gives a plain ``playlist_notes`` line and
no ``playlist_exception_confirmation_id``, so Review's Apply, Bulk Apply and Rename execute
without one. A Kodi playlist file that cannot be read is a ``playlist_problems`` entry: the
preview gives the id, an execute without it is refused, and one with it leaves that playlist
unchanged.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track

from beatneat.application.playlist_file_updates import LEAVE_PLAYLISTS_UNCHANGED
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService

OPTIONS = {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
BLANK = "Living room's playlist files weren't checked: Kodi: Playlist folder is blank."
BROKEN = b"#EXTM3U\n\xff\xfe not text\n"


def _use_kodi(service: AutomationService, music: Path, folder: Path | None) -> None:
    service.update_settings(
        {
            **OPTIONS,
            "media_server_kodi": [
                {
                    "enabled": True,
                    "name": "Living room",
                    "mappings": [{"local_root": str(music), "server_root": "smb://nas/Music"}],
                    "playlist_folder": "" if folder is None else str(folder),
                }
            ],
        }
    )


@pytest.fixture
def seed(tmp_path: Path) -> UatSeedResult:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-kodi-notes")


@pytest.fixture
def kodi_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "Kodi" / "userdata" / "playlists" / "music"
    folder.mkdir(parents=True)
    return folder


def test_an_unreadable_kodi_playlist_asks_for_the_choice_on_the_server(
    seed: UatSeedResult, kodi_folder: Path
) -> None:
    source = seed.source_path
    broken = kodi_folder / "Broken.m3u8"
    broken.write_bytes(BROKEN)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _use_kodi(service, seed.media_directory, kodi_folder)
        service.approve(source, seed.candidate_id)
        preview = service.preview_review_apply(source, seed.candidate_id, **OPTIONS)
        (problem,) = preview["playlist_problems"]
        assert problem["path"] == str(broken) and problem["kind"] == "playlist"
        assert preview["playlist_notes"] == []
        exception_id = preview["playlist_exception_confirmation_id"]
        assert exception_id is not None
        arguments = {
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
            "synchronize_plex": False,
            **OPTIONS,
        }
        with pytest.raises(ValueError, match=LEAVE_PLAYLISTS_UNCHANGED):
            service.execute_review_apply(source, seed.candidate_id, **arguments)
        assert source.exists()
        service.execute_review_apply(
            source, seed.candidate_id, playlist_exception_confirmation_id=exception_id, **arguments
        )
        assert not source.exists()
        assert broken.read_bytes() == BROKEN


def test_a_bulk_apply_with_only_a_kodi_note_executes_without_an_id(seed: UatSeedResult) -> None:
    source = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        _use_kodi(service, seed.media_directory, None)
        service.approve(source, seed.candidate_id)
        second, second_id = _second_track(service, seed, "Second Note.mp3", "Second Note")
        service.approve(second, second_id)
        selections = [
            {"path": str(source), "candidate_id": seed.candidate_id},
            {"path": str(second), "candidate_id": second_id},
        ]
        preview = service.preview_bulk_review_apply(selections)
        assert preview["playlist_problems"] == []
        assert preview["playlist_notes"] == [{"path": None, "reason": BLANK}]
        assert preview["playlist_exception_confirmation_id"] is None
        service.execute_bulk_review_apply(
            selections,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
            synchronize_plex=False,
        )
        assert not source.exists() and not second.exists()


def test_a_rename_with_only_a_kodi_note_executes_without_an_id(seed: UatSeedResult) -> None:
    source = seed.source_path
    with closing(AutomationService.open(seed.app_paths)) as service:
        _use_kodi(service, seed.media_directory, None)
        preview = service.preview_filename_rename([source])
        assert preview["playlist_problems"] == []
        assert preview["playlist_notes"] == [{"path": None, "reason": BLANK}]
        assert preview["playlist_exception_confirmation_id"] is None
        receipt = service.execute_filename_rename(
            [source], confirmation_id=preview["confirmation_id"]
        )
        target = Path(receipt["changes"][0]["target"])
        assert not source.exists() and target.exists()
