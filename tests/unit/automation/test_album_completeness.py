from __future__ import annotations

import csv
import hashlib
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy import select
from tests.albums_fixtures import SeedTrack, seed_tracks

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import ProviderCacheRepository


def test_completeness_counts_only_the_chosen_cached_edition(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    root = tmp_path / "Library"
    first = root / "Box" / "First.flac"
    bonus = root / "Other" / "Bonus.flac"
    unknown = root / "Unknown.flac"
    paths = (first, bonus, unknown)
    release_id, expired_id = str(UUID(int=10)), str(UUID(int=11))
    now = datetime.now(UTC)
    try:
        seed_tracks(
            service.session_factory,
            root,
            (
                SeedTrack("Box", "Band", "First", disc=1, track=1),
                SeedTrack("Box", "Band", "Bonus", disc=1, track=2),
                SeedTrack("Unknown", "Band", "Unknown", disc=1, track=1, review_state="approved"),
            ),
            files=paths,
        )
        with service.session_factory.begin() as session:
            for path, release, state in (
                (first, release_id, "applied"),
                (unknown, expired_id, "selected"),
            ):
                record = session.scalars(
                    select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
                ).one()
                session.add(
                    IdentificationCandidateModel(
                        id=str(UUID(int=record.id)),
                        inventory_record_id=record.id,
                        provider="musicbrainz",
                        provider_release_id=release,
                        title=record.title,
                        artist=record.artist,
                        album=record.album,
                        release_track_number=1,
                        release_disc_number=1,
                        status=state,
                        retrieved_at=now,
                        rank=1,
                        confidence_score=1.0,
                        query_summary="Synthetic choice",
                    )
                )
                query = urlencode(
                    {"inc": "recordings artist-credits release-groups", "fmt": "json"}
                )
                url = f"https://musicbrainz.org/ws/2/release/{release}?{query}"
                ProviderCacheRepository(session).upsert(
                    provider="musicbrainz",
                    key=f"release-tracklist:v1:{hashlib.sha256(url.encode()).hexdigest()}",
                    payload={
                        "id": release,
                        "title": record.album,
                        "media": [
                            {
                                "position": 1,
                                "tracks": [
                                    {"position": 1, "title": record.title},
                                    {"position": 2, "title": "Second"},
                                ],
                            },
                            {"position": 2, "tracks": [{"position": 1, "title": "Third"}]},
                        ],
                    },
                    retrieved_at=now - timedelta(days=30),
                    expires_at=None if path == first else now - timedelta(days=1),
                )

        report = service.invoke("library.albums.completeness.audit", {"csv_output": True})
        assert report["total"] == 1
        assert report["counts"] == {"complete": 0, "incomplete": 1, "unknown": 1}
        album = report["albums"][0]
        assert (album["album"], album["release_id"], album["present"], album["expected"]) == (
            "Box",
            release_id,
            1,
            3,
        )
        assert album["missing_discs"] == [2]
        assert album["missing_tracks"] == [
            {"disc": 1, "track": 2, "title": "Second"},
            {"disc": 2, "track": 1, "title": "Third"},
        ]
        assert album["extra_tracks"] == [
            {"path": str(bonus), "disc": 1, "track": 2, "title": "Bonus"}
        ]
        assert album["split_folders"]
        assert next(csv.DictReader(io.StringIO(report["csv"])))["status"] == "incomplete"
        unknown_albums = service.invoke("library.albums.completeness.audit", {"status": "unknown"})
        assert [item["album"] for item in unknown_albums["albums"]] == ["Unknown"]
        assert unknown_albums["albums"][0]["expected"] is None
        with service.session_factory.begin() as session:
            record = session.scalars(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(bonus))
            ).one()
            session.add(
                IdentificationCandidateModel(
                    id=str(UUID(int=record.id)),
                    inventory_record_id=record.id,
                    provider="musicbrainz",
                    provider_release_id=expired_id,
                    title=record.title,
                    artist=record.artist,
                    album=record.album,
                    status="applied",
                    retrieved_at=now,
                    rank=1,
                    confidence_score=1.0,
                    query_summary="Synthetic conflicting edition",
                )
            )
        assert service.invoke("library.albums.completeness.audit")["total"] == 0
    finally:
        service.close()
