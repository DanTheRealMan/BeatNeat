"""Exact-album cohort resolution for shared artwork application."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from sqlalchemy import func, select

from beatneat.application.release_policy import (
    looks_like_compilation_title,
    title_is_catalog_identifier,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import companion_filter, scope_expressions
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateRecord, ReviewQueueItem
from beatneat.domain.placeholder_tags import album_folder

_MAX_ARTWORK_COHORT = 500


@dataclass(frozen=True, slots=True)
class AlbumArtworkCohort:
    """A bounded exact album/artist match with the explicitly selected source first."""

    album: str
    artist: str
    paths: tuple[Path, ...]
    candidate_id: str | None = None
    shareable: bool = True
    scope_reason: str = "Exact album and artist identity verified."


class AlbumArtworkCohortService:
    """Resolve tracks that can safely share one approved front-cover image."""

    def __init__(self, session_factory: SessionFactory, *, page_size: int = 1000) -> None:
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not 1 <= page_size <= 5000
        ):
            raise ValueError("Artwork cohort page size must be between 1 and 5000.")
        self._session_factory = session_factory
        self._page_size = page_size

    def resolve(
        self,
        source: Path,
        *,
        album: str | None,
        artist: str | None,
        include_review_proposals: bool = True,
        review_rows: Iterable[ReviewQueueItem] | None = None,
    ) -> AlbumArtworkCohort:
        """Return current inventory paths matching normalized album plus album owner.

        Album and owner are both required. This deliberately avoids album-title-only matching,
        which could spread artwork across unrelated releases with common names.
        ``include_review_proposals=False`` (0.7.70, a cover-only write) leaves out the tracks
        whose current Review proposal, not their tags, names the album. ``review_rows``
        (0.8.36): the Review queue's rows when the caller holds a current read of them (the
        desktop's loaded queue); otherwise the whole queue is read here (92 s and more at
        200,000 rows, for every approval with a cover and every Apply that embeds one).
        """

        source = source.expanduser().resolve(strict=False)
        matches: list[Path] = []
        with self._session_factory() as session:
            repository = InventoryRepository(session)
            source_record = repository.get_by_path(source)
            resolved_album = album or (None if source_record is None else source_record.album)
            resolved_artist = artist or (
                None
                if source_record is None
                else source_record.album_artist or source_record.artist
            )
            album_key = _identity_key(resolved_album)
            artist_key = _identity_key(resolved_artist)
            if not album_key or not artist_key:
                return AlbumArtworkCohort(
                    album=resolved_album or "",
                    artist=resolved_artist or "",
                    paths=(source,),
                )
            companions = companion_filter(session, source, Path(album_folder(source)))
            fast_inventory_matches = repository.list_exact_album_artwork_paths(
                album=resolved_album or "",
                artist=resolved_artist or "",
                companions=companions,
            )
            matches.extend(
                path.expanduser().resolve(strict=False) for path in fast_inventory_matches
            )

            # SQLite NOCASE is intentionally a fast ASCII prefilter. Preserve the previous
            # Unicode/control-character tolerant behavior when the known source itself proves
            # the prefilter could not represent this album identity.
            source_owner = (
                None
                if source_record is None
                else source_record.album_artist or source_record.artist
            )
            source_matches_identity = bool(
                source_record is not None
                and _identity_key(source_record.album) == album_key
                and _identity_key(source_owner) == artist_key
            )
            if source_matches_identity and source not in matches:
                offset = 0
                while True:
                    inventory_page = repository.list_page(
                        limit=self._page_size, offset=offset, inventory_filter=companions
                    )
                    for record in inventory_page:
                        owner = record.album_artist or record.artist
                        if (
                            _identity_key(record.album) == album_key
                            and _identity_key(owner) == artist_key
                        ):
                            matches.append(record.path.expanduser().resolve(strict=False))
                    if len(inventory_page) < self._page_size:
                        break
                    offset += len(inventory_page)

            # A sibling can still carry old or empty embedded album tags while its current
            # Review proposal resolves to the exact album selected here. Include that durable
            # proposal projection so artwork is not needlessly researched or applied one track
            # at a time. The Review repository supplies only each track's current top/selected
            # proposal and applies the saved featured-artist policy before matching.
            # 0.7.74: the whole queue in one query; paging it re-ran the projection per page
            # (139 s for about 20,000 rows in a measured library, for every cover Apply's cohort).
            if include_review_proposals:
                rows = (
                    IdentificationReviewRepository(session).list_full_queue()
                    if review_rows is None
                    else review_rows
                )
                proposed = {
                    item.inventory_record_id: item.path
                    for item in rows
                    if _fast_identity_key(item.proposed_album) == album_key
                    and _fast_identity_key(item.researched_artist or item.proposed_artist)
                    == artist_key
                }
                record_id = InventoryRecordModel.id
                there = session.scalars(
                    select(record_id).where(
                        record_id.in_(
                            select(
                                func.json_each(json.dumps(list(proposed)))
                                .table_valued("value")
                                .c.value
                            )
                        ),
                        *scope_expressions(companions),
                    )
                )
                matches.extend(
                    Path(proposed[found]).expanduser().resolve(strict=False) for found in there
                )

        ordered = (source, *sorted({path for path in matches if path != source}, key=str))
        if len(ordered) > _MAX_ARTWORK_COHORT:
            raise ValueError("One shared-artwork album cohort exceeds the 500-track safety bound.")
        return AlbumArtworkCohort(
            album=resolved_album or "",
            artist=resolved_artist or "",
            paths=ordered,
        )

    def resolve_candidate(
        self,
        source: Path,
        candidate: CandidateRecord,
        *,
        album: str | None = None,
        artist: str | None = None,
        review_rows: Iterable[ReviewQueueItem] | None = None,
    ) -> AlbumArtworkCohort:
        """Resolve siblings only for the exact, share-safe Review candidate.

        A chosen image remains valid for its selected source even when the release identity is
        incomplete or collection-like. It must never spread to siblings in that case. Binding the
        candidate here also prevents an asynchronous UI refresh from substituting another row's
        album label after cohort discovery has started.
        """

        source = source.expanduser().resolve(strict=False)
        resolved_album = album or candidate.album or ""
        resolved_artist = artist or candidate.artist or ""
        refusal = _candidate_scope_refusal(
            candidate,
            album=resolved_album,
            artist=resolved_artist,
        )
        if refusal is not None:
            return AlbumArtworkCohort(
                album=resolved_album,
                artist=resolved_artist,
                paths=(source,),
                candidate_id=candidate.id,
                shareable=False,
                scope_reason=refusal,
            )
        return replace(
            self.resolve(
                source, album=resolved_album, artist=resolved_artist, review_rows=review_rows
            ),
            candidate_id=candidate.id,
        )


def bind_artwork_cohort_primary(
    primary_source: Path,
    paths: tuple[Path, ...],
    *,
    replaced_source: Path | None = None,
) -> tuple[Path, ...]:
    """Return one canonical cohort with the explicitly selected source first.

    A metadata Apply can rename the selected file before its bundled artwork transaction starts.
    Path spellings may also differ lexically while identifying the same Windows file. Rebinding is
    therefore based on resolved, case-normalized identity rather than raw ``Path`` equality.
    """

    primary = primary_source.expanduser().resolve(strict=False)
    primary_key = _path_identity_key(primary)
    replaced_key = None if replaced_source is None else _path_identity_key(replaced_source)
    ordered = [primary]
    seen = {primary_key}
    for path in paths:
        candidate = path.expanduser().resolve(strict=False)
        if replaced_key is not None and _path_identity_key(candidate) == replaced_key:
            candidate = primary
        key = _path_identity_key(candidate)
        if key in seen:
            continue
        seen.add(key)
        ordered.append(candidate)
    return tuple(ordered)


def _path_identity_key(path: Path) -> str:
    return normalize_path(path.expanduser().resolve(strict=False))


def artwork_paths_equivalent(left: Path, right: Path) -> bool:
    """Compare absolute artwork transaction paths by canonical Windows-safe identity."""

    return _path_identity_key(left) == _path_identity_key(right)


def _identity_key(value: str | None) -> str:
    normalized = unicodedata.normalize("NFKC", value or "")
    visible = "".join(
        " " if unicodedata.category(character) in {"Cc", "Cf", "Cs"} else character
        for character in normalized
    )
    return " ".join(visible.split()).casefold()


def _fast_identity_key(value: str | None) -> str:
    """``_identity_key``, without its character-by-character pass for printable ASCII (where
    NFKC changes nothing and no control or format character can occur; 0.8.36: every Review row
    is compared)."""

    if value and value.isascii() and value.isprintable():
        return " ".join(value.split()).casefold()
    return _identity_key(value)


def _artist_identity_key(value: str | None) -> str:
    normalized = _identity_key(value).replace("&", " and ").replace("+", " and ")
    visible = "".join(character if character.isalnum() else " " for character in normalized)
    return " ".join(visible.split())


def _candidate_scope_refusal(
    candidate: CandidateRecord,
    *,
    album: str,
    artist: str,
) -> str | None:
    if not album.strip() or not artist.strip():
        return "Album-wide artwork reuse requires both an album and its artist."
    if _identity_key(candidate.album) != _identity_key(album):
        return "The effective album differs from the album bound to the selected artwork context."
    if _artist_identity_key(candidate.artist) != _artist_identity_key(artist):
        return "The effective album artist differs from the selected artwork context."
    if looks_like_compilation_title(album):
        return "Collection-like album proposals must be re-researched before artwork is shared."
    if title_is_catalog_identifier(album):
        return "A barcode-like catalog identifier cannot authorize album-wide artwork reuse."
    if not (
        candidate.release_group_id
        or candidate.provider_release_id
        or (candidate.release_confidence_score or 0.0) >= 0.44
    ):
        return "The selected proposal has no release-level evidence for album-wide artwork reuse."
    return None
