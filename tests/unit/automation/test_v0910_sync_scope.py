"""One confirmation for large Sync to Plex selections."""

import pytest
from tests.unit.automation.plex_library import Song, opened_library

import beatneat.application.plex_integration as plex
import beatneat.automation.service as automation


def test_large_scope_keeps_one_confirmation_and_all_fields():
    from beatneat.automation.api import PlexSyncScopeRequest, _plex_sync_arguments

    paths = [f"song-{i}" for i in range(100_001)]
    request = PlexSyncScopeRequest(
        paths=paths,
        scan_roots=paths,
        confirmation_id="preview",
        leave_out={path: ["title"] for path in paths},
    )
    arguments = _plex_sync_arguments(request)
    assert len(arguments["paths"]) == len(arguments["leave_out"]) == len(paths)
    assert automation._plex_sync_scan_scope(arguments)["scan_roots"][-1].name == paths[-1]


def test_large_metadata_read_still_uses_small_requests(monkeypatch):
    client = object.__new__(plex.PlexClient)
    sizes = []

    def page(url):
        sizes.append(len(url.split("?")[0].split("/")[-1].split(",")))
        return {"Metadata": []}

    monkeypatch.setattr(client, "_container", page)
    client.list_tracks_by_rating_keys([str(i) for i in range(100_001)])
    assert sum(sizes) == 100_001
    assert max(sizes) <= 64


def test_parts_have_one_ordered_confirmation_and_no_partial_authority(tmp_path, monkeypatch):
    songs = [Song("Side", str(i), plex={"title": "Previous"}) for i in range(5)]
    with opened_library(tmp_path, monkeypatch, songs) as library:
        service, paths = library.service, library.paths
        expected = service.preview_plex_sync(paths)
        service._plex_preview_cache.clear()
        monkeypatch.setattr(automation, "_PLEX_SYNC_PART_SIZE", 2)
        compare = service.compare_plex
        parts = []

        def part(batch, **options):
            parts.append(batch)
            return compare(batch, **options)

        monkeypatch.setattr(service, "compare_plex", part)
        preview = service.preview_plex_sync(paths)
        assert parts == [paths[:2], paths[2:4], paths[4:]]
        assert preview["confirmation_id"] == expected["confirmation_id"]
        assert not service._plex_preview_cache
        with pytest.raises(ValueError, match="distinct"):
            service.preview_plex_sync([*paths, paths[0]])
        partial = service.preview_plex_sync(paths[:2])
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_plex_sync(paths, confirmation_id=partial["confirmation_id"])
        assert all(track.title == "Previous" for track in library.plex.items.values())
        service.execute_plex_sync(paths, confirmation_id=preview["confirmation_id"])
        assert {track.title for track in library.plex.items.values()} == set("01234")


def test_cancel_between_parts_discards_the_confirmation(tmp_path, monkeypatch):
    with opened_library(tmp_path, monkeypatch, [Song("Disc", str(i)) for i in range(4)]) as lib:
        monkeypatch.setattr(automation, "_PLEX_SYNC_PART_SIZE", 2)
        compare, done = lib.service.compare_plex, []

        def part(batch, **options):
            result = compare(batch, **options)
            done.append(batch)
            return result

        monkeypatch.setattr(lib.service, "compare_plex", part)
        result = lib.service.preview_plex_sync(lib.paths, is_cancelled=lambda: bool(done))
        assert result["cancelled"] and "confirmation_id" not in result
        assert done == [lib.paths[:2]]
