"""0.7.96 part B: representative covers of non-music content.

The keyword override (``representative_cover_keyword_overrides``, a call's ``keywords``): a beer
commercial is represented by the brand's picture, not the words of its title. Same-name act
disambiguation (``representative_cover_same_name_acts``): a clip of the film "Caddyshack" is never
represented by a DJ called Caddyshack, and of two acts called "South Park" the one whose releases
name the show is chosen. Fake gateways only; no network.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.application.test_v0786_representative_artwork import (
    _Commons,
    _deezer_cover,
    _service,
)

from beatneat.application.representative_artwork import (
    RepresentativePolicy,
    RepresentativeQuery,
)
from beatneat.application.representative_runtime import representative_policy
from beatneat.config import UserSettings
from beatneat.providers.representative_sources import DeezerAlbum, DeezerArtist

_PICTURE = "https://cdn-images.dzcdn.net/images/artist/" + "d" * 32 + "/1000x1000-000000-80-0-0.jpg"


class _SameNameDeezer:
    """Deezer with several acts of one name, each with its own albums."""

    def __init__(self, acts: dict[int, tuple[str, tuple[str, ...]]]) -> None:
        self.acts = acts
        self.song_searches: list[str] = []

    def artists(self, name: str, *, is_cancelled: Any = None) -> list[DeezerArtist]:
        return [
            DeezerArtist(artist_id, act, _PICTURE)
            for artist_id, (act, _albums) in self.acts.items()
            if act.casefold() == name.casefold()
        ]

    def artist(self, name: str, *, is_cancelled: Any = None) -> DeezerArtist | None:
        found = self.artists(name)
        return found[0] if found else None

    def albums(self, artist_id: int, *, is_cancelled: Any = None) -> tuple[DeezerAlbum, ...]:
        _act, titles = self.acts[artist_id]
        return tuple(
            DeezerAlbum(artist_id * 10 + index, title, _deezer_cover(str(index)), "1999-01-01")
            for index, title in enumerate(titles, start=1)
        )

    def song_albums(
        self, artist: str, title: str, *, is_cancelled: Any = None
    ) -> tuple[DeezerAlbum, ...]:
        self.song_searches.append(title)
        return ()


def _albums_only(**policy: Any) -> RepresentativePolicy:
    return RepresentativePolicy(kinds=("artist_album", "artist_photo"), generated=False, **policy)


def _isolated(policy: RepresentativePolicy, deezer: Any) -> Any:
    return _service(policy, deezer=deezer, musicbrainz=None, cover_art=None, discogs=None)


def test_the_keyword_override_and_a_calls_keywords_replace_the_titles_words() -> None:
    commons = _Commons()
    policy = RepresentativePolicy(
        kinds=("keyword_image",),
        generated=False,
        keyword_overrides="Budweiser = Budweiser neon sign; Caddyshack = golf course",
    )
    service = _service(policy, commons=commons)

    beer = service.discover(RepresentativeQuery(title="Whassup", artist="Budweiser"))
    film = service.discover(
        RepresentativeQuery(title="Gopher", artist="Bill Murray", album="Caddyshack \u2013 Clips")
    )
    commons.searched.clear()
    asked = service.discover(
        RepresentativeQuery(title="Whassup", artist="Budweiser", keywords=("frogs", "beer can"))
    )

    assert beer.keywords.queries == ("Budweiser neon sign",)
    assert film.keywords.queries == ("golf course",)
    assert commons.searched == ["frogs", "beer can"]
    assert asked.keywords.queries == ("frogs", "beer can")
    assert asked.context_id != beer.context_id


def test_a_film_clip_is_never_represented_by_a_same_name_dj() -> None:
    deezer = _SameNameDeezer({7: ("Caddyshack", ("Techno Nights", "Club Tools"))})
    query = RepresentativeQuery(
        title="Gopher", artist="Caddyshack", album="Caddyshack \u2013 Clips", content_class="clip"
    )

    refused = _isolated(_albums_only(), deezer).discover(query)
    first = _isolated(_albums_only(same_name_acts="first_match"), deezer).discover(query)

    assert not [item for item in refused.candidates if item.source == "deezer"]
    (outcome,) = [item for item in refused.source_outcomes if item.source == "Deezer artist"]
    assert outcome.state == "no_match" and "same_name_act_rejected" in outcome.summary
    assert {item.title for item in first.candidates if item.kind == "artist_album"} == {
        "Techno Nights",
        "Club Tools",
    }


def test_of_two_same_name_acts_the_one_naming_the_show_is_chosen() -> None:
    deezer = _SameNameDeezer(
        {
            3: ("South Park", ("Rap Sessions", "Street Tape")),
            4: ("South Park", ("South Park: Bigger, Longer & Uncut", "Chef Aid")),
        }
    )
    query = RepresentativeQuery(
        title="Chef's Song",
        artist="South Park",
        album="South Park \u2013 Clips",
        content_class="clip",
    )

    discovery = _isolated(_albums_only(), deezer).discover(query)

    albums = {item.title for item in discovery.candidates if item.kind == "artist_album"}
    assert albums == {"South Park: Bigger, Longer & Uncut", "Chef Aid"}
    # A show's clip never borrows a same-name act's song search.
    assert deezer.song_searches == []
    photos = [item for item in discovery.candidates if item.kind == "artist_photo"]
    assert all("South Park" in (item.candidate.image.comment or "") for item in photos)


def test_one_music_act_is_accepted_and_several_need_shared_words() -> None:
    single = _SameNameDeezer({1: ("Nirvana", ("Bleach", "Nevermind"))})
    pair = _SameNameDeezer(
        {1: ("Nirvana", ("The Story of Simon Simopath",)), 2: ("Nirvana", ("Bleach", "Nevermind"))}
    )
    query = RepresentativeQuery(title="Lithium", artist="Nirvana", album="Nevermind")

    one = _isolated(_albums_only(), single).discover(query)
    chosen = _isolated(_albums_only(), pair).discover(query)

    assert {item.title for item in one.candidates if item.kind == "artist_album"} >= {"Nevermind"}
    assert "The Story of Simon Simopath" not in {
        item.title for item in chosen.candidates if item.kind == "artist_album"
    }


def test_the_settings_reach_the_policy_and_the_query_is_validated() -> None:
    settings = UserSettings(
        representative_cover_keyword_overrides="Budweiser = Budweiser neon sign",
        representative_cover_same_name_acts="first_match",
    )

    policy = representative_policy(settings)

    assert policy.keyword_overrides == "Budweiser = Budweiser neon sign"
    assert policy.same_name_acts == "first_match"
    assert representative_policy(UserSettings()).same_name_acts == "disambiguate"
    with pytest.raises(ValueError, match="keywords"):
        RepresentativeQuery(title="Whassup", keywords=("a", "b", "c", "d", "e"))
