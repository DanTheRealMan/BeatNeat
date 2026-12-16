"""Offline exact-edition proofs eligible to request a Discogs release's styles."""

from datetime import UTC, datetime
from pathlib import Path

from beatneat.application.exact_edition import DISCOGS_SOURCE_NAME, EXACT_SOURCE_EDITION
from beatneat.application.genre_style_evidence import (
    exact_discogs_style_editions,
    review_style_names,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.domain.genre_hierarchy import GenreHierarchy
from beatneat.domain.genre_policy import GenrePolicy


def test_only_scoped_current_exact_release_proofs_can_supply_styles(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 1, 2, tzinfo=UTC)
    with factory.begin() as session:
        for record_id in (1, 2):
            path = tmp_path / f"Track {record_id}.mp3"
            session.add(
                InventoryRecordModel(
                    id=record_id,
                    path=str(path),
                    normalized_path=normalize_path(path),
                    filename=path.name,
                    size_bytes=123,
                    modified_time_ns=456,
                    status="ok",
                    discovered_at=now,
                )
            )
        session.flush()
        for identifier, record, status in (
            ("applied", 1, "applied"),
            ("rejected", 1, "rejected"),
            ("older-run", 1, "proposed"),
            ("outside", 2, "applied"),
        ):
            session.add(
                IdentificationCandidateModel(
                    id=identifier,
                    inventory_record_id=record,
                    provider="MusicBrainz",
                    title="Synthetic Title",
                    artist="Synthetic Artist",
                    confidence_score=0.95,
                    rank=1,
                    status=status,
                    query_summary="Synthetic evidence",
                    retrieved_at=now,
                )
            )
        session.flush()
        for owner, kind, supports, url in (
            ("applied", EXACT_SOURCE_EDITION, True, "https://www.discogs.com/release/123"),
            ("applied", EXACT_SOURCE_EDITION, True, "https://www.discogs.com/release/456"),
            ("applied", EXACT_SOURCE_EDITION, False, "https://www.discogs.com/release/111"),
            ("applied", "discogs_release_proof", True, "https://www.discogs.com/release/900"),
            ("applied", EXACT_SOURCE_EDITION, True, "https://www.discogs.com/master/123"),
            ("applied", EXACT_SOURCE_EDITION, True, "https://example.test/release/123"),
            ("rejected", EXACT_SOURCE_EDITION, True, "https://www.discogs.com/release/345"),
            ("older-run", EXACT_SOURCE_EDITION, True, "https://www.discogs.com/release/678"),
            ("outside", EXACT_SOURCE_EDITION, True, "https://www.discogs.com/release/999"),
        ):
            session.add(
                CandidateEvidenceModel(
                    candidate_id=owner,
                    source=DISCOGS_SOURCE_NAME,
                    kind=kind,
                    supports=supports,
                    weight=0.0,
                    summary="Synthetic evidence",
                    source_url=url,
                    retrieved_at=now,
                )
            )
    with factory() as session:
        proofs = exact_discogs_style_editions(session, [1, 1, *range(3, 1501)])
    assert list(proofs) == [1]
    assert [(proof.release_id, proof.candidate_id, proof.source_url) for proof in proofs[1]] == [
        (123, "applied", "https://www.discogs.com/release/123"),
        (456, "applied", "https://www.discogs.com/release/456"),
    ]
    assert len({proof.evidence_id for proof in proofs[1]}) == 2


def test_style_review_offers_only_allowed_canonical_genre_names() -> None:
    graph = GenreHierarchy(
        {"gaze": "Shoegaze", "soul": "R&B", "rock": "Rock", "protected": "Anime"}, ()
    )
    found = review_style_names(
        ("shoegaze", "A different spelling", "R&B/Soul", "Rock", "BadMusic", "Anime"),
        ("Rock",),
        graph,
        GenrePolicy(),
        album=None,
        title=None,
    )
    assert [(row.style, row.genre) for row in found] == [
        ("shoegaze", "Shoegaze"),
        ("A different spelling", None),
        ("R&B/Soul", "R&B"),
        ("Rock", None),
        ("BadMusic", None),
        ("Anime", None),
    ]
    assert all(row.note for row in found)
    assert (
        review_style_names(
            ("shoegaze",), ("Rock",), graph, GenrePolicy(values="single"), album=None, title=None
        )[0].genre
        is None
    )
    assert (
        review_style_names(("shoegaze",), None, graph, GenrePolicy(), album=None, title=None)[
            0
        ].genre
        is None
    )
