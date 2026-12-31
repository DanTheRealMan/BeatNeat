"""The comparison shows the exact album artist that Apply plans."""

from pathlib import Path

import pytest
from sqlalchemy import select
from tests.unit.automation.test_rv1_probe_server_dates import _seed

from beatneat.application.release_policy import JOINT_ALBUM_CREDIT_MARKER
from beatneat.application.review_rows import review_field_pairs
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("joint", "Diana Ross & Lionel Richie"),
        ("charity", "Various Artists"),
        ("library", "The Miracles"),
        # 0.9.10: your own pick for this artist comes before the spelling most copies use.
        ("pick", "The MIRACLES"),
    ],
)
def test_album_artist_comparison_and_apply_agree(tmp_path: Path, case: str, expected: str) -> None:
    seeded, service = _seed(tmp_path, f"effective-album-artist-{case}")
    path = seeded.source_path
    try:
        if case == "pick":
            service.set_artist_name_override(expected)
        if case in {"library", "pick"}:
            service.update_settings(
                {
                    "approved_credit_spelling": "as_researched",
                    "approved_album_spelling": "library_majority",
                    "album_artist_convergence_spelling": "library_majority",
                }
            )
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert candidate is not None
            candidate.provider_release_id = None
            if case == "joint":
                candidate.artist = expected
                candidate.album_artist = expected
                candidate.query_summary = f"{candidate.query_summary} {JOINT_ALBUM_CREDIT_MARKER}"
            elif case == "charity":
                candidate.artist = "USA for Africa"
                candidate.album_artist = None
            else:
                candidate.artist = "THE MIRACLES"
                candidate.album_artist = "THE MIRACLES"
                # One Library sibling with this album uses its established credit.
                other = path.with_name("Other Synthetic Track.mp3")
                InventoryRepository(session).upsert_discovered_file(
                    path=other, size_bytes=200, modified_time_ns=1, status="ok"
                )
                sibling = session.scalar(
                    select(InventoryRecordModel).where(InventoryRecordModel.path == str(other))
                )
                assert sibling is not None
                sibling.artist = sibling.album_artist = "The Miracles"
                sibling.album = candidate.album

        pending = service._review_queue_item(path)
        assert pending is not None
        service.approve(path, seeded.candidate_id, lock_filename=True)
        approved = service._review_queue_item(path)
        assert approved is not None
        rows = {name: after for name, _, after in review_field_pairs(approved)}
        preview = service.preview_review_apply(path, seeded.candidate_id)
        assert rows["album_artist"] == expected
        assert preview["manifest"]["managed_values"]["album_artist"] == expected
        assert pending.proposed_album_artist == expected
    finally:
        service.close()
