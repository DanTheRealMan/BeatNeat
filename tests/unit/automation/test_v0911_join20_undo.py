"""History and a late Undo both check the recovery copy of a playlist."""

import pytest
from tests.unit.automation.test_v0911_join20_exports import (
    ARRANGE,
    replace_export,
)
from tests.unit.automation.test_v0911_join20_exports import music as music
from tests.unit.automation.test_v0911_join20_exports import service as service


@pytest.mark.parametrize("missing", [True, False])
def test_unavailable_old_playlist_has_no_undo(service, music, tmp_path, missing):
    target = tmp_path / "Out" / "List.csv"
    target.write_bytes(b"old")
    change = replace_export(service, music, target)
    written = target.read_bytes()
    [copy] = list((tmp_path / "Recovery").rglob("original.csv"))
    if missing:
        copy.unlink()
    else:
        copy.write_bytes(b"bad")
    [item] = service.invoke(ARRANGE + "changes", {})["changes"]
    assert not item["choices"] and "old playlist" in item["message"]
    refused = service.invoke(ARRANGE + "undo", change)
    assert refused["status"] == "refused" and not refused["choices"]
    assert "old playlist" in refused["message"] and "NFO" not in refused["message"]
    assert target.read_bytes() == written
