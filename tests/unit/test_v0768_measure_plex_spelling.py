"""0.7.68: the read-only Plex artist measurement reports what each merge-spelling choice merges.

``scripts/measure_plex_artists.py`` writes ``merge_spelling_choices`` into ``summary.json``: for
each choice of ``plex_artist_merge_multi_match_spelling`` (``musicbrainz``, ``most_tracks``,
``review``) the merge counts over the duplicate-artist groups, how many groups of two or more
agent matches it would merge (``merged_by_rule``) and why the others are left for review. A
synthetic library and a saved Plex catalog; the database is opened read-only and stays unchanged.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from scripts import measure_plex_artists as plex_artists
from tests.unit.test_measure_plex_artists import _mp3

from beatneat.application.plex_artist_audit import ArtistCatalog
from beatneat.application.plex_integration import PlexTrackMembership
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.domain.artist_names import PlexArtistItem

ALAN = "Alan O" + chr(0x2019) + "Day"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_measurement_reports_each_spelling_choice(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    for name in ("Angel", "Skinny", "Gimme"):
        _mp3(music / "Alan" / f"{name}.mp3", title=name, artist=ALAN, album="A")
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(music),
                "plex_server_root": "/music",
            }
        )
    finally:
        service.close()
    database = next((tmp_path / "app").rglob("inventory.sqlite3"))
    before = _sha(database)
    catalog = tmp_path / "catalog.json"
    # Two items of the artist, each matched by the agent to another online artist.
    plex_artists.save_catalog(
        catalog,
        ArtistCatalog(
            artists=(
                PlexArtistItem("249728", ALAN, "plex://artist/alan"),
                PlexArtistItem("310614", "Alan O'Day", "plex://artist/another-alan"),
            ),
            membership={
                "249728": [
                    PlexTrackMembership("1", "249728", "9", ("/music/Alan/Skinny.mp3",)),
                    PlexTrackMembership("3", "249728", "9", ("/music/Alan/Gimme.mp3",)),
                ],
                "310614": [PlexTrackMembership("2", "310614", "8", ("/music/Alan/Angel.mp3",))],
            },
            track_count=3,
            tracks_without_artist=0,
            read_seconds=0.0,
        ),
    )
    output = tmp_path / "out"
    assert (
        plex_artists.main(
            [
                "--database",
                str(database),
                "--output-dir",
                str(output),
                "--catalog-cache",
                str(catalog),
            ]
        )
        == 0
    )

    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["merge_settings"]["plex_artist_merge_multi_match_spelling"] == "musicbrainz"
    report = summary["merge_spelling_choices"]
    assert report["setting"] == "plex_artist_merge_multi_match_spelling"
    assert report["current"] == "musicbrainz" and report["multi_match_groups"] == 1
    choices = report["choices"]
    assert set(choices) == {"musicbrainz", "most_tracks", "review"}
    # No MusicBrainz name is stored for the synthetic tracks: MusicBrainz leaves it for review.
    assert choices["musicbrainz"]["merged_by_rule"] == 0
    assert choices["musicbrainz"]["spelling_review_reasons"] == {"no_musicbrainz_name": 1}
    # The item with more tracks (249728, two) keeps its spelling; 310614 merges into it.
    most = choices["most_tracks"]
    assert (most["merged_by_rule"], most["duplicates_merged_by_rule"]) == (1, 1)
    assert most["canonical_sources"] == {"most_tracks": 1}
    assert most["identity_ids"] == ["k:alanoday"]
    assert choices["review"]["merged_by_rule"] == 0
    assert choices["review"]["spelling_review_reasons"] == {"spelling_review_setting": 1}
    # The run itself followed the saved setting (musicbrainz).
    assert summary["merge"]["spelling_review_reasons"] == {"no_musicbrainz_name": 1}
    assert _sha(database) == before
