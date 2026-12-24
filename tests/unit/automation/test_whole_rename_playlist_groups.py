"""0.9.8: playlists that several albums share give each album its own lines, across pages."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_whole_rename import EXECUTE, ITEMS, _preview


def test_shared_playlists_list_each_albums_own_lines_across_pages(tmp_path: Path) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        a, b = library.album("One", 2, album="Sea")
        (c,) = library.album("Two", 1, album="Mist")
        (d,) = library.album("Three", 1, album="Rain")
        morning = library.root / "Morning.m3u"
        evening = library.root / "Evening.m3u"
        # One song is named twice; one album is in both playlists.
        for playlist, songs in ((morning, (a, b, c, a)), (evening, (c, d))):
            playlist.write_bytes("".join(f"{library.below(song)}\n" for song in songs).encode())
        service = library.service
        plan = _preview(service)
        assert plan["albums"]["held"] == 0 and plan["albums"]["move"] == 3
        assert plan["songs"]["move"] == 4 and plan["playlist_count"] == 2
        assert plan["confirmation_id"] and plan["copy_confirmation_id"]
        query = {"preview_id": plan["preview_id"]}
        warnings = service.invoke(ITEMS, {**query, "kind": "warnings"})["items"]
        assert not any("shared_playlist" in row for row in warnings)
        rows = []
        for offset in range(6):
            page = service.invoke(
                ITEMS, {**query, "kind": "playlists", "limit": 1, "offset": offset}
            )
            assert page["total"] == 6
            rows.extend(page["items"])
        lines = {(str(row["album"]).rsplit(" / ", 1)[1], str(row["reason"])) for row in rows}
        assert lines == {
            ("Sea", f"{morning}, line 1"),
            ("Sea", f"{morning}, line 2"),
            ("Sea", f"{morning}, line 4"),
            ("Mist", f"{morning}, line 3"),
            ("Mist", f"{evening}, line 1"),
            ("Rain", f"{evening}, line 2"),
        }
        moves = {
            Path(row["source"]): Path(row["target"])
            for row in service.invoke(ITEMS, {**query, "kind": "move"})["items"]
        }
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["completed_albums"] == 3 and run["result"]["failed_albums"] == 0
        for playlist, songs in ((morning, (a, b, c, a)), (evening, (c, d))):
            expected = "".join(f"{library.below(moves[song])}\n" for song in songs)
            assert playlist.read_text() == expected


@pytest.mark.parametrize(
    "count,message",
    [(1, "Renamed 1 song in 1 album."), (2, "Renamed 2 songs in 1 album.")],
)
def test_run_message_counts_songs_and_albums_separately(
    tmp_path: Path, count: int, message: str
) -> None:
    with named_library(tmp_path) as library:
        library.album("Incoming", count)
        service = library.service
        plan = _preview(service)
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["message"] == message
