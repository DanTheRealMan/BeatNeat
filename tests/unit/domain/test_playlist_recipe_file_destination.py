"""File recipes extend the saved rule without rewriting the Plex representation."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput


def test_file_destination_keeps_existing_plex_recipe_bytes(tmp_path: Path) -> None:
    legacy = '{"name":"Test mix","rule":null,"track_ids":[3,1],"playlist_key":null}'
    recipe = PlaylistRecipeInput.model_validate_json(legacy)
    assert recipe.model_dump_json() == legacy
    file_path = str(tmp_path / "Music" / "Test mix.m3u")
    file_recipe = PlaylistRecipeInput(name="Test mix", track_ids=(3, 1), file_path=file_path)
    assert PlaylistRecipeInput.model_validate_json(file_recipe.model_dump_json()) == file_recipe
    assert file_recipe.file_path == file_path
    with pytest.raises(ValidationError, match="one playlist destination"):
        PlaylistRecipeInput(
            name="Test mix", track_ids=(3, 1), file_path=file_path, playlist_key="2"
        )
    for bad in ("relative.m3u", file_path + ".txt", file_path + chr(10)):
        with pytest.raises(ValidationError, match="playlist file"):
            PlaylistRecipeInput(name="Test mix", track_ids=(3, 1), file_path=bad)
