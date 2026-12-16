"""Linked Kodi playlists must keep named data as well as the lines the player reads."""

import sys
from contextlib import closing

import pytest
from tests.unit.automation.test_kodi_playlist_files import (
    OPTIONS,
    _kodi_playlist,
    _line,
    _use_kodi,
)
from tests.unit.automation.test_kodi_playlist_files import (
    kodi_folder as kodi_folder,
)
from tests.unit.automation.test_kodi_playlist_files import (
    seed as seed,
)

from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.automation.service import AutomationService


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named file streams")
@pytest.mark.parametrize("undo", [False, True], ids=["move", "undo"])
def test_a_named_note_cannot_be_removed_by_a_linked_playlist_edit(seed, kodi_folder, undo):
    track = seed.source_path
    playlist = kodi_folder / "Set.m3u8"
    playlist.write_bytes(_kodi_playlist(_line(seed.media_directory, track)).encode())
    note = playlist.with_name(playlist.name + ":notes")

    def add_note():
        try:
            note.write_bytes(b"Keep these transitions together.")
        except OSError:
            pytest.skip("Temporary volume has no named stream support")
        assert note.read_bytes() == b"Keep these transitions together."

    if not undo:
        add_note()
    with closing(AutomationService.open(seed.app_paths)) as service:
        _use_kodi(service, seed.media_directory, kodi_folder)
        service.approve(track, seed.candidate_id)
        before = playlist.read_bytes()

        def move():
            return service.execute_review_apply(
                track,
                seed.candidate_id,
                confirmation_id=preview["confirmation_id"],
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                **OPTIONS,
            )

        try:
            preview = service.preview_review_apply(track, seed.candidate_id, **OPTIONS)
            assert len(preview["playlist_edits"]) == 1
            if undo:
                operation = move()["operation_id"]
                before = playlist.read_bytes()
                add_note()
                service.undo_review_apply(operation)
            else:
                move()
        except (MetadataMutationError, ValueError):
            assert playlist.read_bytes() == before
        assert note.is_file(), "The playlist edit deleted the other stream."
        assert note.read_bytes() == b"Keep these transitions together."
