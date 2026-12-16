"""Read-only application service for album cohort inference."""

from __future__ import annotations

from dataclasses import dataclass

from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.cohort import AlbumCohort, CohortTrack, infer_album_cohorts
from beatneat.domain.pipeline import MetadataState

_MAX_INVENTORY_ROWS = 100_000
_MAX_REVIEW_COHORT_SCOPE = 500


@dataclass(frozen=True, slots=True)
class AlbumCohortScope:
    """An immutable explicit selection of Review inventory identities."""

    inventory_record_ids: tuple[int, ...]

    def __post_init__(self) -> None:
        ids = self.inventory_record_ids
        if not isinstance(ids, tuple) or not 2 <= len(ids) <= _MAX_REVIEW_COHORT_SCOPE:
            raise ValueError("Album cohort scope requires 2-500 inventory record IDs.")
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in ids
        ):
            raise ValueError("Album cohort inventory record IDs must be positive integers.")
        if len(set(ids)) != len(ids):
            raise ValueError("Album cohort inventory record IDs must be unique.")


@dataclass(frozen=True, slots=True)
class AlbumCohortAnalysis:
    """Read-only evidence derived from one explicit inventory-ID scope."""

    scope: AlbumCohortScope
    eligible_inventory_record_ids: tuple[int, ...]
    excluded_inventory_record_ids: tuple[int, ...]
    cohorts: tuple[AlbumCohort, ...]


class CollectionCohortService:
    """Build immutable album proposals from a bounded inventory snapshot."""

    def __init__(self, session_factory: SessionFactory, *, page_size: int = 1000) -> None:
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not 1 <= page_size <= 5000
        ):
            raise ValueError("Cohort page size must be between 1 and 5000.")
        self._session_factory = session_factory
        self._page_size = page_size

    def infer(
        self,
        *,
        minimum_members: int = 2,
        minimum_confidence: float = 0.6,
    ) -> tuple[AlbumCohort, ...]:
        """Read one inventory snapshot and return proposals without persistence."""

        tracks: list[CohortTrack] = []
        with self._session_factory() as session:
            repository = InventoryRepository(session)
            count = repository.count()
            if count > _MAX_INVENTORY_ROWS:
                raise ValueError("Cohort inference accepts at most 100000 inventory rows per run.")
            for offset in range(0, count, self._page_size):
                for record in repository.list_page(limit=self._page_size, offset=offset):
                    if record.metadata_state is not MetadataState.READ:
                        continue
                    tracks.append(
                        CohortTrack(
                            path=record.path,
                            album_artist=record.album_artist,
                            album=record.album,
                            artist=record.artist,
                            track_number=record.track_number,
                            track_total=record.track_total,
                            disc_number=record.disc_number,
                            disc_total=record.disc_total,
                            date=record.date,
                            genre=record.genre,
                        )
                    )
        return infer_album_cohorts(
            tuple(tracks),
            minimum_members=minimum_members,
            minimum_confidence=minimum_confidence,
        )

    def infer_scope(
        self,
        scope: AlbumCohortScope,
        *,
        minimum_members: int = 2,
        minimum_confidence: float = 0.6,
    ) -> AlbumCohortAnalysis:
        """Infer only from one explicit, current, bounded inventory-ID scope."""

        with self._session_factory() as session:
            records = InventoryRepository(session).list_cohort_inputs(
                inventory_record_ids=scope.inventory_record_ids
            )
        found_ids = tuple(record.id for record in records)
        if set(found_ids) != set(scope.inventory_record_ids):
            raise ValueError("Cohort scope contains stale inventory records; refresh Review.")
        eligible = tuple(
            record for record in records if record.metadata_state is MetadataState.READ
        )
        excluded_ids = tuple(
            record.id for record in records if record.metadata_state is not MetadataState.READ
        )
        tracks = tuple(
            CohortTrack(
                path=record.path,
                album_artist=record.album_artist,
                album=record.album,
                artist=record.artist,
                track_number=record.track_number,
                track_total=record.track_total,
                disc_number=record.disc_number,
                disc_total=record.disc_total,
                date=record.date,
                genre=record.genre,
            )
            for record in eligible
        )
        return AlbumCohortAnalysis(
            scope=scope,
            eligible_inventory_record_ids=tuple(record.id for record in eligible),
            excluded_inventory_record_ids=excluded_ids,
            cohorts=infer_album_cohorts(
                tracks,
                minimum_members=minimum_members,
                minimum_confidence=minimum_confidence,
            ),
        )
