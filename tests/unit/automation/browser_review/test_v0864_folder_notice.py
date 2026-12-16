"""0.8.64: Review in a browser applies a selection whose only playlist problem is a library folder
the search could not look in, and says how many folders were not searched."""

import json
from pathlib import Path

import pytest

from beatneat.automation.browser_review.apply_preview import BrowserApplyPreview
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.scope import ScanRoot

from .conftest import Review

pytestmark = pytest.mark.allow_loopback


def test_a_missing_folder_is_a_notice_and_the_browser_applies(review: Review) -> None:
    service = review.service
    seed = review.seeded
    source = seed.source_path
    ready = source.with_name("Ready.m3u8")
    ready.write_bytes(f"{source.name}\n".encode())
    gone = Path(seed.app_paths.database_path).parent.parent / "Old share" / "Music"
    with service.session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(gone, recursive=True), available=True)
        session.commit()
    review.settings(
        path_update_mode="standardized",
        naming_template="{artist} - {title}.mp3",
        backup_strategy="full_file",
    )
    service.approve(source, seed.candidate_id)
    with service.session_factory() as db:
        item = IdentificationReviewRepository(db).get_queue_item(source)
    assert item is not None
    ref = review.runtime.refs.row(item.inventory_record_id)
    planner = BrowserApplyPreview(service, review.runtime.model)

    plan, projection = planner.prepare([ref], service._settings())
    assert projection["playlist_notice"] == (
        "1 library folder couldn't be searched for playlists, so any playlists there weren't "
        "checked."
    )
    # The folder's path stays in the desktop.
    assert str(gone) not in json.dumps(projection)
    assert "playlist_exception_confirmation_id" not in plan.arguments()

    result = service.invoke(plan.operation, plan.arguments())
    assert result["operation_id"]
    assert not source.exists()
    assert ready.read_bytes() != f"{source.name}\n".encode()
