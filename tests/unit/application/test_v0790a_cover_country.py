"""0.7.90 (part A, ruling an): an album's front cover comes from its original country's edition.

Rule (an): "Covers: prefer the original country's front; use another
country's issue only when nothing else is usable." The album's original country is its earliest
official release's (MusicBrainz's dated editions, one cached release-group browse); a Cover Art
Archive front of another country's edition ranks below every original-country front, and is still
offered (and recommended) when nothing else is usable. ``artwork_original_country_front``
any_country is the ranking before 0.7.90. Synthetic metadata only.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscoveryService,
    ArtworkRankingContext,
    rank_with_cross_provider_consensus,
    recommended_artwork_candidate,
)
from beatneat.config import UserSettings
from beatneat.providers.coverartarchive import CoverArtImage

_GROUP = "00000000-0000-4000-8000-0000000000aa"
_US = "00000000-0000-4000-8000-000000000001"
_JP = "00000000-0000-4000-8000-000000000002"
_UK = "00000000-0000-4000-8000-000000000003"


def _front(image_id: int, release: str, *, front: bool = True) -> ArtworkCandidate:
    return ArtworkCandidate(
        image=CoverArtImage(
            image_id=image_id,
            image_url=f"https://example.invalid/{image_id}.jpg",
            thumbnail_urls=(),
            types=("Front",) if front else ("Back",),
            front=front,
            back=not front,
            approved=True,
            comment=None,
            provider_url=f"https://coverartarchive.org/release/{release}",
        ),
        thumbnail=None,
    )


def _context(**changes: object) -> ArtworkRankingContext:
    base = ArtworkRankingContext(
        album="Thriller",
        release_id=_JP,
        release_group_id=_GROUP,
        release_countries={_US: "us", _JP: "jp", _UK: "gb"},
        original_country="us",
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def _ranked(candidates: list[ArtworkCandidate], context: ArtworkRankingContext) -> list[int]:
    ranked = rank_with_cross_provider_consensus(candidates, context, agreement={}, design_hashes={})
    return [candidate.image.image_id for candidate in ranked]


def test_the_default_prefers_the_original_country() -> None:
    assert UserSettings().artwork_original_country_front == "original_country"


def test_the_original_countrys_front_ranks_first() -> None:
    # The candidate release is the Japanese edition; the US original's front still leads.
    candidates = [_front(1, _JP), _front(2, _UK), _front(3, _US)]
    assert _ranked(candidates, _context())[0] == 3
    # Without the countries (any_country, or no browse) the candidate's own edition leads.
    plain = _ranked(candidates, _context(release_countries={}, original_country=None))
    assert plain[0] == 1


def test_another_countrys_issue_when_nothing_else_is_usable() -> None:
    candidates = [_front(1, _JP), _front(3, _US, front=False)]
    ranked = rank_with_cross_provider_consensus(
        candidates, _context(), agreement={}, design_hashes={}
    )
    chosen = recommended_artwork_candidate(ranked)
    assert chosen is not None and chosen.image.image_id == 1


@dataclass(frozen=True)
class _Dated:
    release_id: str
    title: str
    date: str | None
    country: str | None
    has_front: bool | None = True


class _Groups:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def release_group_dated_releases(self, group: str, **_kwargs: object) -> tuple[_Dated, ...]:
        self.asked.append(group)
        return (
            _Dated(_JP, "Thriller", "1982-12-01", "JP"),
            _Dated(_US, "Thriller", "1982-11-30", "US"),
            _Dated(_UK, "Thriller", "1983", "GB"),
        )


def test_the_original_country_is_the_earliest_editions() -> None:
    groups = _Groups()
    service = ArtworkDiscoveryService(
        gateway=None,  # type: ignore[arg-type]
        image_client=None,  # type: ignore[arg-type]
        release_group_gateway=groups,  # type: ignore[arg-type]
    )
    found = service._release_countries(_GROUP, _JP)
    assert found["original_country"] == "us"
    assert found["release_countries"][_JP.casefold()] == "jp"
    assert groups.asked == [_GROUP]
    assert service._release_countries("itunes-collection-1", None) == {}
