"""A request for one song must not import a sibling's unticked tags."""

from pathlib import Path

import pytest
from tests.unit.automation.plex_library import Song, opened_library

from beatneat.application.plex_integration import PlexIntegrationError

SONGS = (
    Song("North", "First", plex={"artist": "Previous"}),
    Song("North", "Second", plex={"title": "Former", "date": "2003"}),
)


def test_rejected_discovery_never_expands_a_review_to_the_entire_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = (Song("North", "First", plex=None), SONGS[1])
    with opened_library(tmp_path, monkeypatch, songs) as library:
        scans = []

        def reject(section: str, directory: str) -> None:
            scans.append(directory)
            raise PlexIntegrationError("Folder unavailable")

        monkeypatch.setattr(library.plex, "scan_directory", reject)
        preview = library.service.preview_plex_sync(library.paths)
        assert "full music-library scan" not in preview["effect"]
        result = library.service.execute_plex_sync(
            library.paths,
            confirmation_id=preview["preview_id"],
            merges_confirmed=True,
            leave_out={library.path("Second"): ["date"]},
        )
        assert scans == preview["preview"]["target_directories"]
        assert result["library_scan_fallback_count"] == 0
        assert result["failed_count"] and result["attention_count"]


def test_manual_progress_counts_songs_and_never_refreshes_an_unseen_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with opened_library(tmp_path, monkeypatch, SONGS) as library:
        progress = []
        library.sync(
            "First",
            merges_confirmed=True,
            progress=lambda done, total, text: progress.append((done, total)),
        )
        assert library.plex.requests["refresh_item"] == 0
        assert {total for _, total in progress} == {1}
        assert progress[-1] == (1, 1)


def test_artist_refresh_would_overwrite_an_unticked_sibling_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with opened_library(tmp_path, monkeypatch, SONGS) as library:
        plex = library.plex
        calls = []

        def refresh(key: str) -> None:
            calls.append(key)
            for track in plex.list_artist_tracks(key):
                plex.items[track.rating_key].date = "2011"

        monkeypatch.setattr(plex, "refresh_item", refresh)
        result = library.sync(leave_out={library.path("Second"): ["date"]})
        assert not calls
        assert library.changes() == {"Second": {"date"}}
        assert result["attention_count"] == 0


@pytest.mark.parametrize("new_date", ["2011", "2010"])
def test_read_back_catches_even_a_date_that_now_matches_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, new_date: str
) -> None:
    with opened_library(tmp_path, monkeypatch, SONGS[1:]) as library:
        plex = library.plex
        update = plex.update_track_metadata

        def change(section: str, key: str, *, values: dict[str, str]) -> None:
            update(section, key, values=values)
            plex.items[key].date = new_date

        monkeypatch.setattr(plex, "update_track_metadata", change)
        path = library.path("Second")
        result = library.sync(leave_out={path: ["date"]})
        assert result["attention_count"] == 1
        [warning] = result["attention_items"]
        assert warning["path"] == str(path)
        assert "date" in warning["message"].lower()
        assert "unticked" in warning["message"]
        assert plex.requests["update_track_metadata"] == 1
