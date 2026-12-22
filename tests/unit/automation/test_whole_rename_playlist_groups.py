"""A shared playlist holds all its albums and explains the safe next step once per group."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_whole_rename import EXECUTE, ITEMS, _preview

from beatneat.application import whole_rename


def test_shared_playlists_list_each_affected_album_once_across_pages(tmp_path: Path) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        a, b = library.album("One", 2, album="Sea")
        (c,) = library.album("Two", 1, album="Mist")
        (d,) = library.album("Three", 1, album="Rain")
        morning = library.root / "Morning.m3u"
        evening = library.root / "Evening.m3u"
        for playlist, songs in ((morning, (a, b, c, a)), (evening, (c, d))):
            playlist.write_bytes("".join(f"{library.below(song)}\n" for song in songs).encode())
        service = library.service
        plan = _preview(service)
        assert plan["albums"]["held"] == 3
        assert plan["songs"]["held"] == 4 and plan["playlist_count"] == 2
        assert plan["confirmation_id"] is plan["copy_confirmation_id"] is None
        query = {"preview_id": plan["preview_id"]}
        rows = []
        for offset in range(plan["warning_count"]):
            page = service.invoke(
                ITEMS, {**query, "kind": "warnings", "limit": 1, "offset": offset}
            )
            rows.extend(row for row in page["items"] if "shared_playlist" in row)
        assert len(rows) == 4
        held = service.invoke(ITEMS, {**query, "kind": "held"})["items"]
        for playlist, names in ((morning, {"Sea", "Mist"}), (evening, {"Mist", "Rain"})):
            group = [row for row in rows if row["shared_playlist"] == str(playlist)]
            assert {row["album"] for row in group} == {f"The Alders / {name}" for name in names}
            reason = (
                f"2 albums wait because {playlist.name} names them all. "
                "Rename them together in one selection."
            )
            assert {row["reason"] for row in group} == {reason}
            assert {row["album_key"] for row in held if reason in row["reason"]} == {
                row["album_key"] for row in group
            }


def test_only_recommend_a_selection_that_fits_the_song_limit() -> None:
    reason = whole_rename._playlist_hold
    assert reason("Morning.m3u", 12, 256) == (
        "12 albums wait because Morning.m3u names them all. Rename them together in one selection."
    )
    assert reason("Morning.m3u", 31, 257) == (
        "These 31 albums wait because Morning.m3u names them all. "
        "Together they have more songs than one Rename can take (256), "
        "so they stay where they are for now."
    )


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
