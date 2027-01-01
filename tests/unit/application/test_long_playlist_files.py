"""Long Navidrome playlist recipes use the same file checks as short selections."""

from pathlib import Path

from beatneat.application.playlist_recipe_files import playlist_file_bytes


def test_file_recipe_keeps_every_selected_path_in_order(tmp_path: Path) -> None:
    songs = [tmp_path / f"Song {i}.flac" for i in range(501)]
    for song in songs:
        song.touch()
    data = playlist_file_bytes(tmp_path / "List.m3u", tmp_path, songs)
    assert data.decode().splitlines() == ["#EXTM3U", *(song.name for song in songs)]
