"""A Sync to Plex comparison can span many selections and one whole catalog."""

from pathlib import Path

import pytest
from tests.unit.automation.plex_library import Song, opened_library

import beatneat.application.plex_integration as plex
import beatneat.automation.service as automation


def _item(key):
    return {"ratingKey": str(key), "Media": [{"Part": [{"file": f"/music/{key}"}]}]}


def test_count_paths_once_and_stop_on_the_last_part(monkeypatch):
    client = object.__new__(plex.PlexClient)
    pages = []
    calls = []
    original = plex._track_file_paths

    def paths(track):
        calls.append(track.rating_key)
        return original(track)

    def page(_url, *, request_headers):
        index = int(request_headers["X-Plex-Container-Start"])
        pages.append(index)
        item = _item(index)
        if index == 19:
            item["Media"][0]["Part"].append({"file": "/music/last"})
        return {"size": 1, "offset": index, "totalSize": 30, "Metadata": [item]}

    monkeypatch.setattr(plex, "_track_file_paths", paths)
    monkeypatch.setattr(client, "_container", page)
    wanted = {f"/music/{i}" for i in range(20)} | {"/music/last"}
    assert len(client.list_tracks("1", wanted_paths=wanted)) == 20
    assert pages == list(range(20))
    assert len(calls) <= 40


@pytest.mark.parametrize("broken", [{"ratingKey": "12"}, {}, _item(12)])
def test_a_gap_in_new_items_never_proves_absence(monkeypatch, broken):
    client = object.__new__(plex.PlexClient)
    monkeypatch.setattr(
        client, "_container", lambda *a, **kw: {"Metadata": [broken], "totalSize": 3}
    )
    assert not client.list_tracks_added_after("1", after_rating_key="10").complete


def test_an_early_empty_page_does_not_complete_a_catalog(monkeypatch):
    client = object.__new__(plex.PlexClient)
    replies = iter([{"Metadata": [_item(1)], "totalSize": 2}, {"Metadata": []}])
    monkeypatch.setattr(client, "_container", lambda *a, **kw: next(replies))
    seen = []
    with pytest.raises(plex.PlexIntegrationError):
        client.list_tracks("1", catalog_page=lambda tracks, last: seen.append(last))
    assert seen == [False]


def test_wrong_order_after_the_watermark_cannot_hide_a_new_song(monkeypatch):
    client = object.__new__(plex.PlexClient)
    monkeypatch.setattr(client, "_container", lambda *a, **kw: {"Metadata": [_item(1), _item(2)]})
    assert not client.list_tracks_added_after("1", after_rating_key="1").complete


def test_full_read_never_chooses_between_two_holders():
    read = automation.catalog.CatalogRead("library", 1000, ["/music/1"])
    track = plex.PlexTrack("1", "/music/1", None, None, None, None, False)
    read.page([track], False)
    read.page([plex.PlexTrack("2", "/music/1", None, None, None, None, False)], True)
    assert read.ambiguous == {"/music/1"}
    assert not read.matches and not read.entries


def _parts(tmp_path, monkeypatch):
    monkeypatch.setattr(automation, "_PLEX_INDEXED_PATH_BULK_LIMIT", 1)
    return opened_library(
        tmp_path,
        monkeypatch,
        [Song("Side", str(i), plex={} if i < 4 else None) for i in range(6)],
    )


def test_each_part_reuses_the_whole_read_and_checks_new_songs(tmp_path: Path, monkeypatch):
    with _parts(tmp_path, monkeypatch) as library:
        server, preview = library.plex, library.service.preview_plex_sync
        read = server.list_tracks
        floors = []

        def catalog(key, *, wanted_paths=None, **kwargs):
            return tuple(
                t for t in read(key) if wanted_paths is None or t.file_path in wanted_paths
            )

        def added(key, *, after_rating_key, **kwargs):
            floors.append(int(after_rating_key))
            tracks = tuple(
                server._track(t) for t in server.items.values() if int(t.rating_key) > floors[-1]
            )
            return plex.PlexNewTracks(tracks, complete=True, pages=1)

        monkeypatch.setattr(server, "list_tracks", catalog)
        monkeypatch.setattr(server, "list_tracks_added_after", added, raising=False)
        preview(library.paths[:2])
        assert len(library.service._plex_path_cache) == 4
        result = preview(library.paths[2:])
        assert server.requests["list_tracks"] == 1
        assert server.requests["list_tracks_by_rating_keys"] == 1
        assert len(floors) == 1
        assert [r["status"] for r in result["preview"]["comparisons"]][-2:] == ["not_in_plex"] * 2
        new = server.add(library.paths[4], values=Song("Side", "4").tags, poster=None)
        result = preview(library.paths[4:])
        assert result["preview"]["comparisons"][0]["rating_key"] == new
        assert not server.requests["list_tracks_for_paths"]
        assert len(floors) == 2
        library.clock.advance(1801)
        preview([library.paths[-1]])
        assert server.requests["list_tracks_for_paths"] == 1
        library.service.invoke(
            "plex.sync.preview",
            {
                "paths": list(map(str, library.paths[:2])),
                "refresh_catalog": True,
            },
        )
        assert server.requests["list_tracks"] == 2


def test_incomplete_delta_keeps_exact_lookup(tmp_path, monkeypatch):
    with _parts(tmp_path, monkeypatch) as library:
        monkeypatch.setattr(
            library.plex,
            "list_tracks_added_after",
            lambda *a, **kw: plex.PlexNewTracks((), complete=False, pages=1),
            raising=False,
        )
        library.service.preview_plex_sync(library.paths[:2])
        library.service.preview_plex_sync(library.paths[-1:])
        assert library.plex.requests["list_tracks_for_paths"] == 1


def test_cache_is_saved_once_after_all_parts_and_survives_interruption(tmp_path, monkeypatch):
    with _parts(tmp_path, monkeypatch) as library:
        service = library.service
        target = service._plex_path_identity_cache_path
        with service.plex_sync_comparison():
            service.preview_plex_sync(library.paths[:2])
            assert not target.exists()
            library.clock.advance(120)
            service.preview_plex_sync(library.paths[2:4])
            assert not target.exists()
        assert len(service._load_plex_path_identity_cache()) == 4
        original = target.read_bytes()

        def fail(*args):
            raise OSError

        monkeypatch.setattr(automation.os, "replace", fail)
        service._write_plex_path_identity_cache()
        assert target.read_bytes() == original
        assert not list(target.parent.glob(target.name + ".*.tmp"))
        target.write_bytes(original[:-2])
        assert not service._load_plex_path_identity_cache()
