"""A replaced file can be brought back from History."""

from tests.unit.automation import test_playlist_export_operations as exports
from tests.unit.automation.test_playlist_export_operations import (
    _ask,
    _preview,
    _write,
)

music, service = exports.music, exports.service


def test_export_result_names_undo(service, music, tmp_path):
    target = tmp_path / "Out" / "List.csv"
    target.write_bytes(b"old")
    row = _preview(service, _ask(music, format="csv", path=str(target)))
    done = _write(service, row, replace=True)
    assert "Undo" in done["message"] and "old file" in done["message"]
