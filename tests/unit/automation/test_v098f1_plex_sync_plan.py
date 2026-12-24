"""0.9.8 (part F1, review fix 1): a Plex sync preview lists what the sync does besides the tag
differences, so Sync to Plex never says that Plex already matches while a sync would still merge
an album Plex splits or check an artist Plex lists the tracks under.

Synthetic data only: the fakes of the 0.7.49 split tests and the 0.7.19 artist agent tests.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.unit.automation import test_v0719_plex_artist_agent as agent
from tests.unit.automation import test_v0749_plex_album_splits as splits
from tests.unit.automation.test_v0719_plex_artist_agent import (
    AGENT_GUID,
    EN_DASH,
    _three_mark_almond_tracks,
)

_fast = splits._fast  # the split tests' quick Plex checks (autouse fixture)
library = agent.library  # the artist agent tests' library and fake Plex (fixture)


def _one_album_in_two(tmp_path: Path, **settings: Any) -> tuple[Any, Any, list[Path]]:
    files = {
        f"Example Band/Example Album/Example Band - {title}.mp3": {
            "title": title,
            "artist": "Example Band",
            "album_artist": "Example Band",
            "album": "Example Album",
            "date": "1994",
            "track": index,
        }
        for index, title in enumerate(("One", "Two", "Three", "Four"), start=1)
    }
    service, library_root, plex = splits._service(tmp_path, files, **settings)
    paths = sorted((library_root / "Example Band/Example Album").glob("*.mp3"))
    artist = plex.artist("Example Band")
    first = plex.album(artist, "Example Album", year=1994)
    second = plex.album(artist, "Example Album", year=1994)
    for path in paths[:2]:
        plex.track(first, path)
    for path in paths[2:]:
        plex.track(second, path)
    return service, plex, paths


def test_the_preview_lists_a_split_album_whose_tags_all_match(tmp_path: Path) -> None:
    service, plex, paths = _one_album_in_two(tmp_path)
    try:
        made = service.preview_plex_sync(paths)
        assert all(item["status"] == "synchronized" for item in made["preview"]["comparisons"])
        (merge,) = made["album_split_merges"]
        assert merge["album"] == "Example Album" and merge["plex_album_count"] == 2
        assert sorted(merge["paths"]) == sorted(str(path) for path in paths)
        assert plex.merges == []  # the preview changes nothing

        result = service.execute_plex_sync(paths, confirmation_id=str(made["confirmation_id"]))

        # What the preview listed is what the sync did.
        assert len({plex.album_of(path) for path in paths}) == 1
        assert result["album_container_merge_count"] == 1
    finally:
        service.close()


def test_with_merging_off_the_preview_lists_no_merge(tmp_path: Path) -> None:
    service, _plex, paths = _one_album_in_two(tmp_path, plex_merge_sync_album_splits=False)
    try:
        assert service.preview_plex_sync(paths)["album_split_merges"] == []
    finally:
        service.close()


def test_the_preview_lists_tracks_plex_shows_under_another_artist(library) -> None:  # type: ignore[no-untyped-def]
    paths = _three_mark_almond_tracks(library)
    library.artist(
        "a21", title="C l i m a t e", guid=AGENT_GUID, local_title=f"Mark{EN_DASH}Almond"
    )

    made = library.service.preview_plex_sync(paths)

    (check,) = made["artist_container_checks"]
    assert check["plex_artist"] == "C l i m a t e"
    assert check["expected_album_artist"] == "Mark-Almond"
    assert sorted(check["paths"]) == sorted(str(path) for path in paths)
    assert library.plex.unmatched == []  # read only
    # Not part of the confirmed scope: the sync reads both again.
    assert "artist_container_checks" not in made["preview"]


def test_a_matching_artist_is_not_listed(library) -> None:  # type: ignore[no-untyped-def]
    paths = _three_mark_almond_tracks(library)
    library.artist("a21", title="Mark-Almond", guid="local://a21", local_title="Mark-Almond")

    made = library.service.preview_plex_sync(paths)

    assert made["artist_container_checks"] == [] and made["album_split_merges"] == []
