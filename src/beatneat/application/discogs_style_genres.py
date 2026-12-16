"""Matching Discogs styles as normal genre proposals in Review (0.8.58).

Choose styles explicitly by default, or enable a setting to offer
matching styles as normal genre proposals in Review. The setting is
``genre_discogs_style_proposals`` (off by default). When it is on:

* research that proves a track's exact Discogs release (the ``Discogs exact edition`` evidence of
  ``application/exact_edition``) reads that release's styles fresh from Discogs
  (``release_with_styles``; the release cache keeps no styles);
* each style that matches a MusicBrainz genre through the bundled genre tree and the saved genre
  rules (``review_style_names``, the same check as the explicit offer) is added to every proposal
  that carries the proof, under its MusicBrainz name: after the proposal's own genres, or after the
  file's genres when the proposal has none, so the proposal adds a genre and drops none;
* each added genre is one evidence item that links the Discogs release ("Data provided by
  Discogs"). The style's own label is not kept; only the MusicBrainz name is.

The proposal is then approved, edited (its genre chips) and applied like any other, and the field
policies still apply when it is written. Research writes nothing. A failed or ambiguous lookup
leaves the proposals as they were. The explicit offer (``library.genres.styles.review``, Review's
**Discogs styles…**) is unchanged.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any, Final, Protocol

from beatneat.application.exact_edition import (
    DISCOGS_SOURCE_NAME,
    EXACT_SOURCE_EDITION,
    discogs_release_track_position,
)
from beatneat.application.genre_hierarchy_audit import complete_stored_genres
from beatneat.application.genre_policy import genre_policy_for
from beatneat.application.genre_style_evidence import discogs_release_id, review_style_names
from beatneat.application.genre_taxonomy import bundled_genre_taxonomy
from beatneat.domain.genre_hierarchy import GenreHierarchy
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.providers.discogs_release import (
    DISCOGS_RELEASE_LOOKUP_ERRORS,
    DiscogsReleaseFacts,
)

DISCOGS_STYLE_GENRE: Final = "discogs_style_genre"
DISCOGS_STYLE_SOURCE: Final = "Discogs styles"
# Several genres in one proposal are joined as Review's own genre choices join them.
_JOIN: Final = ";"


class StyleReleaseGateway(Protocol):
    def release_with_styles(
        self, release_id: int, *, is_cancelled: Callable[[], bool] | None = None
    ) -> DiscogsReleaseFacts | None: ...


def proven_release_id(proposals: Sequence[CandidateProposal]) -> int | None:
    """The one Discogs release the proposals' exact-edition evidence names, or ``None`` when
    there is none or proofs disagree."""

    found = {
        release_id
        for proposal in proposals
        for item in proposal.evidence
        if item.kind == EXACT_SOURCE_EDITION
        and item.source == DISCOGS_SOURCE_NAME
        and item.supports
        and (release_id := discogs_release_id(item.source_url)) is not None
    }
    return next(iter(found)) if len(found) == 1 else None


def _carries(proposal: CandidateProposal, release_id: int) -> bool:
    return any(
        item.kind == EXACT_SOURCE_EDITION
        and item.source == DISCOGS_SOURCE_NAME
        and item.supports
        and discogs_release_id(item.source_url) == release_id
        for item in proposal.evidence
    )


def style_genre_summary(genre: str, release_id: int) -> str:
    return (
        f'A style on Discogs release {release_id} matches the MusicBrainz genre "{genre}". '
        "Data provided by Discogs."
    )


def with_discogs_style_genres(
    proposals: tuple[CandidateProposal, ...],
    *,
    release: DiscogsReleaseFacts,
    file_genres: tuple[str, ...] | None,
    duration_seconds: float | None,
    hierarchy: GenreHierarchy,
    policy: GenrePolicy,
) -> tuple[CandidateProposal, ...]:
    """The proposals with the release's matching styles added as genres (see the module)."""

    if not release.styles or duration_seconds is None:
        return proposals
    updated: list[CandidateProposal] = []
    for proposal in proposals:
        if (
            not _carries(proposal, release.release_id)
            or discogs_release_track_position(
                proposal.title, proposal.artist, duration_seconds, release
            )
            is None
        ):
            updated.append(proposal)
            continue
        own = policy.parts(proposal.genre)
        base = own or file_genres
        if base is None:
            # The file's genres were not all read: adding one could drop the others.
            updated.append(proposal)
            continue
        names = list(base)
        added: list[str] = []
        for style in release.styles:
            offers = review_style_names(
                (style,),
                tuple(names),
                hierarchy,
                policy,
                album=proposal.album,
                title=proposal.title,
            )
            genre = offers[0].genre if offers else None
            if genre is None:
                continue
            names.append(genre)
            added.append(genre)
        if not added:
            updated.append(proposal)
            continue
        evidence = tuple(
            EvidenceItem(
                source=DISCOGS_STYLE_SOURCE,
                kind=DISCOGS_STYLE_GENRE,
                supports=True,
                weight=0.0,
                summary=style_genre_summary(genre, release.release_id),
                source_url=release.source_url,
                retrieved_at=release.retrieved_at,
            )
            for genre in added
        )
        updated.append(
            replace(proposal, genre=_JOIN.join(names), evidence=(*proposal.evidence, *evidence))
        )
    return tuple(updated)


class DiscogsStyleGenres:
    """Research's hook (``DeepResearchService``): one fresh Discogs read per proven track."""

    def __init__(
        self,
        *,
        gateway: StyleReleaseGateway,
        session_factory: Any,
        settings: Any,
    ) -> None:
        self._gateway = gateway
        self._session_factory = session_factory
        self._settings = settings

    def __call__(
        self,
        inventory: Any,
        proposals: tuple[CandidateProposal, ...],
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CandidateProposal, ...]:
        release_id = proven_release_id(proposals)
        if release_id is None or (is_cancelled is not None and is_cancelled()):
            return proposals
        try:
            release = self._gateway.release_with_styles(release_id, is_cancelled=is_cancelled)
        except DISCOGS_RELEASE_LOOKUP_ERRORS:
            return proposals
        if (
            release is None
            or release.release_id != release_id
            or release.from_cache
            or not release.source_edition_tracklist_verified
            or (is_cancelled is not None and is_cancelled())
        ):
            return proposals
        return with_discogs_style_genres(
            proposals,
            release=release,
            file_genres=complete_stored_genres(getattr(inventory, "genres_document", None)),
            duration_seconds=getattr(inventory, "fingerprint_duration_seconds", None),
            hierarchy=bundled_genre_taxonomy().hierarchy,
            policy=genre_policy_for(self._session_factory, self._settings),
        )


__all__ = [
    "DISCOGS_STYLE_GENRE",
    "DISCOGS_STYLE_SOURCE",
    "DiscogsStyleGenres",
    "StyleReleaseGateway",
    "proven_release_id",
    "style_genre_summary",
    "with_discogs_style_genres",
]
