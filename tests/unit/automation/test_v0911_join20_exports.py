"""An exported file can be replaced and restored whatever its size."""

from pathlib import Path

import pytest
from tests.unit.automation import test_playlist_export_operations as exports
from tests.unit.automation.test_playlist_export_operations import (
    ARRANGE,
    _ask,
    _preview,
    _write,
)

from beatneat.application import playlist_copies
from beatneat.application.playlist_export import ExportSong

music, service = exports.music, exports.service


def replace_export(service, music, target):
    row = _preview(service, _ask(music, format="csv", path=str(target)))
    assert row["status"] == "ready", row
    done = _write(service, row, replace=True)
    assert done["status"] == "applied", done
    return {"change_id": done["change_id"]}


def test_export_beside_recovery_and_never_inside_it(service, music, tmp_path):
    target = tmp_path / "List.csv"
    target.write_bytes(b"old")
    change = replace_export(service, music, target)
    assert service.invoke(ARRANGE + "undo", change)["status"] == "undone"
    assert target.read_bytes() == b"old"


@pytest.mark.parametrize("exists", [True, False])
def test_export_inside_recovery_explains_a_safe_destination(service, music, tmp_path, exists):
    target = tmp_path / "Recovery" / "List.csv"
    target.parent.mkdir(exist_ok=True)
    if exists:
        target.write_bytes(b"old")
    row = _preview(service, _ask(music, format="csv", path=str(target)))
    assert row["status"] == "blocked"
    assert "outside the recovery folder" in row["blocked"]["help"]


def test_large_previous_export_is_streamed_and_restored(service, music, tmp_path, monkeypatch):
    target = tmp_path / "Out" / "List.csv"
    old = b"a,b\r\n" * 1_700_000
    target.write_bytes(old)
    read_bytes = Path.read_bytes

    def bounded_read(path):
        assert path.suffix != ".csv"
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", bounded_read)
    change = replace_export(service, music, target)
    assert service.invoke(ARRANGE + "undo", change)["status"] == "undone"
    assert read_bytes(target) == old


def test_large_new_export_uses_a_free_name_when_undo_cannot_record_it(
    service, music, tmp_path, monkeypatch
):
    target = tmp_path / "Out" / "List.csv"
    target.write_bytes(b"old")
    export = playlist_copies.playlist_export

    def long_list(songs, *args, **kwargs):
        entries = [ExportSong(songs[0].path, "Title" * 200)] * 8500
        return export(entries, *args, **kwargs)

    monkeypatch.setattr(playlist_copies, "playlist_export", long_list)
    free = tmp_path / "Out" / "New.csv"
    preview = _preview(service, _ask(music, format="csv", path=str(free)))
    assert preview["status"] == "ready"
    assert _write(service, preview)["status"] == "applied"
    assert free.stat().st_size > 8 * 1024 * 1024
    # Migration 0205 checks the actual size of the new file in every replacement.
    blocked = _preview(service, _ask(music, format="csv", path=str(target)))
    assert blocked["status"] == "blocked" and blocked["confirmation_id"] is None
    assert "Undo" in blocked["blocked"]["reason"]
    assert "new name" in blocked["blocked"]["help"]
    assert target.read_bytes() == b"old"
