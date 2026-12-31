"""Keep the split album and send the other changes."""

import pytest

from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.automation.service import _plex_sync_fields, _plex_sync_leave_out


@pytest.mark.parametrize("folder", [False, True])
def test_omit_the_split_but_send_the_title(tmp_path, monkeypatch, folder):
    from tests.unit.automation.test_v099d_plex_sync_merges import _split, _split_library

    service, server, paths, artist = _split_library(tmp_path, monkeypatch)
    try:
        _split(server, artist, paths[:1])
        scope = {"roots": [str(server.library)]} if folder else {"paths": list(map(str, paths))}
        operation = "plex.folder_sync" if folder else "plex.sync"
        preview = service.invoke(operation + ".preview", scope)
        assert preview["album_split_merges"]
        result = service.invoke(
            operation + ".execute",
            {
                **scope,
                "confirmation_id": preview["confirmation_id"],
                "leave_out": {str(paths[0]): ["album_merge"]},
            },
        )
        assert not server.merges
        assert result["album_consolidation_skipped_items"][0]["reason"] == "left_out"
        assert all(t["title"] != "Old title" for t in server.tracks.values())
    finally:
        service.close()
        invalidate_album_catalog_cache()


def test_album_merge_is_only_an_exclusion():
    with pytest.raises(ValueError):
        _plex_sync_fields({"fields": ["album_merge"]})
    with pytest.raises(ValueError):
        _plex_sync_leave_out({"leave_out": {"song": ["album_merge", "typo"]}})
