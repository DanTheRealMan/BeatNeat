"""Only the safe counts and warning travel to the browser."""

import json

import pytest
from tests.unit.application.test_t1099_move_warnings import connected

from beatneat.automation.browser_review.apply_preview import BrowserApplyPreview
from beatneat.db.review_repository import IdentificationReviewRepository


@pytest.mark.allow_loopback
def test_browser_shows_the_same_facts_and_no_connection_details(review):
    service, seed, runtime = review.service, review.seeded, review.runtime
    review.settings(
        backup_strategy="full_file",
        path_update_mode="keep_current",
        media_server_emby=connected(seed.media_directory),
        media_server_jellyfin=connected(seed.media_directory),
    )
    service.approve(seed.source_path, seed.candidate_id)
    raw = service.preview_review_apply(seed.source_path, seed.candidate_id)
    with service.session_factory() as db:
        row = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
        ref = runtime.refs.row(row.inventory_record_id)
    _, public = BrowserApplyPreview(service, runtime.model).prepare([ref], service._settings())
    assert public["media_server_warning"] == raw["media_server_warning"]
    assert public["media_server_risks"] == raw["media_server_risks"]
    assert "Emby" in public["media_server_warning"] and "Jellyfin" not in json.dumps(public)
    assert "example.test" not in json.dumps(public)
