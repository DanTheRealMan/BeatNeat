"""0.9.12: a playlist rule by tempo that finds nothing says how many songs half and double match.

Synthetic songs and a made-up Plex only.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_plex_playlist_recipes import playlist_fixture

from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.automation.service import _CAPABILITIES
from beatneat.db.models import InventoryRecordModel

assert playlist_fixture  # the fixture: a small library, a made-up Plex and two of its songs
MATCHES = "half_double_tempo_matches"


def _tempo(service: Any, track: int, tempo: float) -> None:
    with service.session_factory.begin() as session:
        row = session.scalar(select(InventoryRecordModel).where(InventoryRecordModel.id == track))
        assert row is not None
        row.playlist_audio_ready, row.playlist_bpm = True, tempo


@pytest.mark.parametrize(("low", "high", "kept_as"), [(170, 190, 90), (65, 80, 142)])
def test_an_old_tempo_rule_says_what_half_and_double_would_find(
    playlist_fixture: Any, low: int, high: int, kept_as: int
) -> None:
    service, _plex, _, ids, _ = playlist_fixture
    for track in ids:
        _tempo(service, track, 110)
    _tempo(service, ids[0], kept_as)
    ops = PlexPlaylistRecipes(service)
    rule = {"bpm_min": low, "bpm_max": high}

    looked = ops.preview(recipe={"name": "Pace", "rule": rule})
    assert looked["match_count"] == 0 and looked["after"] == []
    assert looked[MATCHES] == 1

    # Nothing turns it on by itself: the saved rule stays as it was written.
    saved = ops.save({"name": "Pace", "rule": rule})
    assert "bpm_variants" not in saved["rule"]
    assert ops.preview(saved["recipe_id"])[MATCHES] == 1

    ticked = ops.preview(recipe={"name": "Pace", "rule": {**rule, "bpm_variants": True}})
    assert [row["id"] for row in ticked["after"]] == [ids[0]]
    assert MATCHES not in ticked


@pytest.mark.parametrize(
    "rule",
    [
        {"bpm_min": 100, "bpm_max": 120},  # it finds songs
        {"bpm_min": 150, "bpm_max": 160},  # nothing, and nothing with half and double either
        {"mood": "No such mood"},  # no tempo in it
    ],
    ids=["matches", "nothing either way", "no tempo"],
)
def test_the_count_is_only_there_when_it_helps(playlist_fixture: Any, rule: Any) -> None:
    service, _plex, _, ids, _ = playlist_fixture
    for track in ids:
        _tempo(service, track, 110)
    looked = PlexPlaylistRecipes(service).preview(recipe={"name": "Pace", "rule": rule})
    assert MATCHES not in looked


def test_the_other_tests_of_the_rule_still_count(playlist_fixture: Any) -> None:
    """Half and double answer for the tempo only: a song of another decade is not promised."""

    service, _plex, _, ids, _ = playlist_fixture
    for track in ids:
        _tempo(service, track, 90)
    rule = {"bpm_min": 170, "bpm_max": 190, "decade": 1010}
    looked = PlexPlaylistRecipes(service).preview(recipe={"name": "Pace", "rule": rule})
    assert looked["match_count"] == 0 and MATCHES not in looked


def test_the_answer_and_the_rule_are_described() -> None:
    (summary,) = (
        row.summary for row in _CAPABILITIES if row.name == "plex.playlists.recipes.preview"
    )
    assert MATCHES in summary and "bpm_variants" in summary
