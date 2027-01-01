"""0.9.11 gave the file that an export replaces an Undo, and 0.9.12 keeps notes about copies for
their next night. Nothing renews an export, so it gets the Undo and no notes."""

from pathlib import Path

import pytest
from sqlalchemy import func, select
from tests.unit.automation import test_playlist_export_operations as exports
from tests.unit.automation.test_playlist_export_operations import (
    ARRANGE,
    _ask,
    _kodi,
    _preview,
    _write,
)

from beatneat.application.playlist_copy_memory import MEMORY_PROVIDER
from beatneat.db.models import ProviderCacheEntryModel

music, service = exports.music, exports.service


def _notes(service) -> int:
    with service.session_factory() as session:
        return session.scalar(
            select(func.count())
            .select_from(ProviderCacheEntryModel)
            .where(ProviderCacheEntryModel.provider == MEMORY_PROVIDER)
        )


@pytest.mark.parametrize("keep", [False, True])
def test_an_export_over_a_file_has_an_undo_and_is_no_copy_to_renew(
    service, music: Path, tmp_path: Path, keep: bool
) -> None:
    (music / "Drive.m3u8").write_bytes(b"Jazz/02 Ebb.flac\nJazz/Gone.mp3\n")
    target = tmp_path / "Out" / "Weekend.m3u8"
    target.write_bytes(b"old")
    row = _preview(service, _ask(music, path=str(target), keep_missing=keep))
    assert row["status"] == "ready", row
    assert row["written"] == (2 if keep else 1)
    done = _write(service, row, replace=True)
    assert done["status"] == "applied", done
    assert service.invoke("library.playlists.copies.list", {})["copies"] == []
    assert _notes(service) == 0
    undone = service.invoke(ARRANGE + "undo", {"change_id": done["change_id"]})
    assert undone["status"] == "undone"
    assert target.read_bytes() == b"old"


def test_a_copy_has_both(service, music: Path, tmp_path: Path) -> None:
    folder = tmp_path / "Kodi"
    folder.mkdir()
    _kodi(service, music, folder)
    done = _write(service, _preview(service, _ask(music, program="kodi", name="Weekend")))
    assert done["status"] == "applied" and done["change_id"]
    [copy] = service.invoke("library.playlists.copies.list", {})["copies"]
    assert copy["name"] and _notes(service) == 1
