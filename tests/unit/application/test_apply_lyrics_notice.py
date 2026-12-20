"""An exported text file stays a document when Apply changes the song's path."""

from unittest.mock import Mock

import pytest
from tests.unit.application.test_lyric_export_rename import setup as setup

from beatneat.application.bulk_metadata_mutation import (
    BulkMutationMember,
    bind_bulk_album_companions,
)
from beatneat.application.folder_rest_plan import bind_last_song
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import MutationManifest
from beatneat.config import UserSettings


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("exported", [False, True])
def test_apply_names_the_exported_text_that_stays(setup, bulk, exported):
    song, exports, _, _, _ = setup("Light", publish=exported)
    text = song.with_suffix(".txt")
    manifest = Mock(spec=MutationManifest)
    manifest.source = capture_source_identity(song)
    manifest.target_path = song.with_name("Sunrise.mp3")
    manifest.companions = ()
    if bulk:
        members, held = bind_bulk_album_companions(
            [BulkMutationMember(manifest, "album")], exports.factory, intake_folders=()
        )
        assert not held
        result = members[0]
    else:
        result = bind_last_song(manifest, exports.factory, UserSettings(move_folder_rest=False))
    notes = " ".join(item.message for item in result.staying_files)
    assert (text.name in notes) == exported
    assert text.read_bytes() == b"Light" and song.exists()
    assert result.manifest is manifest
