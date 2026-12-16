"""0.7.87: a discovery for a researched candidate asks the Discogs sources too.

Example: ``artwork.discover`` with
the decided ``candidate_id`` never ran the Discogs album-master, single-release or linked-release
sources; the same call with ``reviewer_values`` did, and found the original front of 14 tracks
held for "no cover" (the BluesWay LP front of "I Couldn't Believe My Eyes" on its Discogs master,
the Capitol EP of "The Tijuana Jail", Decca 18699 "Till the End of Time" - found only with the
A-side title as the album). Now (setting ``artwork_candidate_discogs_sources``, default
``review_discovery``) a candidate's discovery asks them, and (``artwork_a_side_album_search``) an
"A-Side / B-Side" release is searched by its A-side too. Fake gateways only; no network.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0765_linked_discogs_artwork import (
    _RELEASE,
    _Archive,
    _Linked,
    _Recording,
    _store_graphic,
)

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery, ArtworkDiscoveryService
from beatneat.application.provider_runtime import create_artwork_discovery_service
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.artwork_edition import a_side_title
from beatneat.providers.coverartarchive import CoverArtImage


def _discogs(image_id: int, comment: str, kind: str = "master") -> CoverArtImage:
    return CoverArtImage(
        image_id=image_id,
        image_url=f"https://i.discogs.com/{kind}/{image_id}.jpeg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=comment,
        provider_key="discogs",
        provider_name="Discogs",
        provider_url=f"https://www.discogs.com/{kind}/{image_id}",
    )


BLUESWAY = _discogs(6059, "Jimmy Witherspoon · I Couldn't Believe My Eyes (BluesWay BLS-6059)")
OTHER_ACT = _discogs(7000, "The Monkees · I Couldn't Believe My Eyes")


class _Store:
    """Three store graphics of the act's CD reissue: the structured-cover threshold is met."""

    provider_name = "Deezer album"

    def search(
        self, *, artist: str, album: str | None, title: str | None
    ) -> tuple[CoverArtImage, ...]:
        return tuple(
            replace(_store_graphic(image_id, "deezer"), comment=f"{artist} · {album or title}")
            for image_id in (1, 2, 3)
        )


class _Masters:
    provider_name = "Discogs album master"

    def __init__(self, *images: CoverArtImage) -> None:
        self.images = images
        self.calls: list[tuple[str, str, int | None]] = []

    def search_album(self, *, artist: str, album: str, year: int | None = None) -> Any:
        self.calls.append((artist, album, year))
        return self.images


class _Singles:
    provider_name = "Discogs single release"

    def __init__(self, *images: CoverArtImage) -> None:
        self.images = images
        self.calls: list[dict[str, Any]] = []

    def search_single(
        self, *, artist: str, title: str, year: int | None = None
    ) -> tuple[CoverArtImage, ...]:
        self.calls.append({"artist": artist, "title": title, "year": year})
        return self.images


def _service(
    *,
    linked: _Linked,
    masters: _Masters,
    singles: _Singles,
    candidate_discogs: bool = False,
    a_side: bool = True,
) -> ArtworkDiscoveryService:
    return ArtworkDiscoveryService(
        _Archive(),
        None,
        catalog_gateways=(_Store(),),
        linked_release_gateways=(linked,),
        album_master_gateways=(masters,),
        single_release_gateways=(singles,),
        linked_discogs_for_singles=True,
        candidate_discogs_sources=candidate_discogs,
        a_side_album=a_side,
    )


def _witherspoon(service: ArtworkDiscoveryService, **options: Any) -> ArtworkDiscovery:
    # A researched candidate: the 1973 album (its MusicBrainz release, three store graphics).
    return service.discover(
        _RELEASE,
        artist="Jimmy Witherspoon",
        album="I Couldn't Believe My Eyes",
        title="I Couldn't Believe My Eyes",
        album_artist="Jimmy Witherspoon",
        context_id="witherspoon",
        load_previews=False,
        release_date="1998",
        original_release_date="1973",
        release_types=("album",),
        **options,
    )


def test_without_the_option_a_candidate_discovery_is_as_in_0786() -> None:
    linked, masters, singles = _Linked(), _Masters(BLUESWAY), _Singles()

    discovery = _witherspoon(_service(linked=linked, masters=masters, singles=singles))

    assert linked.asked == [] and masters.calls == [] and singles.calls == []
    assert discovery.linked_discogs_reason is None
    assert BLUESWAY.image_id not in {item.image.image_id for item in discovery.candidates}


def test_a_candidate_discovery_asks_the_linked_releases_and_the_album_masters() -> None:
    linked, masters, singles = _Linked(), _Masters(BLUESWAY, OTHER_ACT), _Singles()
    service = _service(linked=linked, masters=masters, singles=singles)

    discovery = _witherspoon(service, candidate_discogs=True)

    assert linked.asked == [_RELEASE]
    assert discovery.linked_discogs_reason == "candidate_discogs"
    assert masters.calls == [("Jimmy Witherspoon", "I Couldn't Believe My Eyes", 1973)]
    offered = {item.image.image_id for item in discovery.candidates}
    # The act's own master is offered; another act's master of the title is not.
    assert BLUESWAY.image_id in offered and OTHER_ACT.image_id not in offered
    assert singles.calls == []  # a 1973 album is no single
    outcomes = {item.source: item for item in discovery.source_outcomes}
    assert "Candidate covers: Discogs sources" in outcomes["Discogs album master"].summary
    assert "Candidate covers: Discogs sources" in outcomes["Discogs linked release"].summary
    # The service's default (the setting "always") does the same; an explicit False does not.
    always = _Masters(BLUESWAY)
    _witherspoon(
        _service(linked=_Linked(), masters=always, singles=_Singles(), candidate_discogs=True)
    )
    assert always.calls
    explicit = _Masters(BLUESWAY)
    _witherspoon(
        _service(linked=_Linked(), masters=explicit, singles=_Singles(), candidate_discogs=True),
        candidate_discogs=False,
    )
    assert explicit.calls == []


def test_a_single_titled_a_side_b_side_is_searched_by_its_a_side_too() -> None:
    decca = _discogs(18699, "Perry Como · Till The End Of Time / That's The Ticket (Decca 18699)")
    linked, masters, singles = _Linked(), _Masters(), _Singles(decca)
    service = _service(linked=linked, masters=masters, singles=singles)

    # The B-side's candidate: the 1945 78, catalogued by MusicBrainz as an album.
    discovery = service.discover(
        _RELEASE,
        artist="Perry Como",
        album="Till the End of Time / Love Letters",
        title="Love Letters",
        album_artist="Perry Como",
        context_id="como",
        load_previews=False,
        release_date="1945",
        original_release_date="1945",
        release_types=("album",),
        candidate_discogs=True,
    )

    assert [call["title"] for call in singles.calls] == ["Love Letters", "Till the End of Time"]
    assert {call["year"] for call in singles.calls} == {1945}
    assert masters.calls == [
        ("Perry Como", "Till the End of Time / Love Letters", 1945),
        ("Perry Como", "Till the End of Time", 1945),
    ]
    assert decca.image_id in {item.image.image_id for item in discovery.candidates}
    single_outcome = next(
        item for item in discovery.source_outcomes if item.source == "Discogs single release"
    )
    assert 'A-side title "Till the End of Time"' in single_outcome.summary


def test_the_a_side_setting_off_searches_the_full_title_only() -> None:
    singles = _Singles()
    service = _service(linked=_Linked(), masters=_Masters(), singles=singles, a_side=False)
    service.discover(
        _RELEASE,
        artist="Perry Como",
        album="Till the End of Time / Love Letters",
        title="Love Letters",
        context_id="como",
        load_previews=False,
        release_date="1945",
        release_types=("single",),
    )
    assert [call["title"] for call in singles.calls] == ["Love Letters"]


def test_a_reviewers_album_is_searched_by_its_a_side_as_a_single() -> None:
    singles = _Singles()
    service = _service(linked=_Linked(), masters=_Masters(), singles=singles)
    service.discover(
        None,
        artist="Ronnie Hilton",
        album="Lonely Pup (In a Christmas Shop) / The Twelve Days of Christmas",
        title="The Twelve Days of Christmas",
        album_artist="Ronnie Hilton",
        context_id="reviewer-values:hilton",
        load_previews=False,
        release_date="1960",
        reviewer_album=True,
    )
    assert [call["title"] for call in singles.calls] == [
        "The Twelve Days of Christmas",
        "Lonely Pup (In a Christmas Shop)",
    ]


def test_the_a_side_of_a_release_title() -> None:
    assert a_side_title("Till the End of Time / Love Letters") == "Till the End of Time"
    assert a_side_title("City Lights / Invitation to the Blues") == "City Lights"
    # One title with a slash (no spaces) is no pair of sides.
    assert a_side_title("AC/DC Live") is None and a_side_title("Either/Or") is None
    assert a_side_title("Hits") is None and a_side_title(None) is None


def test_the_runtime_and_artwork_discover_take_the_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    default = create_artwork_discovery_service(
        session_factory, UserSettings(online_lookup_enabled=True)
    )
    always = create_artwork_discovery_service(
        session_factory,
        UserSettings(
            online_lookup_enabled=True,
            artwork_candidate_discogs_sources="always",
            artwork_a_side_album_search=False,
        ),
    )
    # Research and Full Auto's own discoveries ask them only with "always".
    assert default._candidate_discogs_sources is False  # type: ignore[attr-defined]
    assert default._a_side_album is True  # type: ignore[attr-defined]
    assert always._candidate_discogs_sources is True  # type: ignore[attr-defined]
    assert always._a_side_album is False  # type: ignore[attr-defined]
    assert UserSettings().artwork_candidate_discogs_sources == "review_discovery"

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0787-discogs")
    recording = _Recording()
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: recording
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.discover_artwork(seeded.source_path, seeded.candidate_id)
        service.update_settings({"artwork_candidate_discogs_sources": "never"})
        service.discover_artwork(seeded.source_path, seeded.candidate_id)
    finally:
        service.close()
    # artwork.discover is a reviewer's discovery: it asks them unless the setting is "never".
    assert recording.calls[0]["candidate_discogs"] is True
    assert recording.calls[1]["candidate_discogs"] is False
