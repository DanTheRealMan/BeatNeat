"""0.8.65 review: Review in a browser shows the saved cover its Apply writes, and binds it.

The browser's Apply asks the server for an exact preview and sends the confirmed arguments,
which its consent seals. The preview now names the cover an approval saved, the browser's
confirmation shows it on its track, and the arguments carry it (``saved_cover_decisions``): the
Apply writes that cover and no other. Invented names only.
"""

from __future__ import annotations

import base64

import pytest

from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.application.saved_covers import chosen_cover_document, keep_picture
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

from .conftest import Review

pytestmark = pytest.mark.allow_loopback

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_IMAGE = CoverArtImage(
    image_id=41,
    image_url="https://coverartarchive.org/release/invented/front",
    thumbnail_urls=(),
    types=("Front",),
    front=True,
    back=False,
    approved=True,
    comment=None,
)
_PICTURE = ArtworkImageBytes(
    url=_IMAGE.image_url,
    content_type="image/png",
    data=_PNG,
    width=1,
    height=1,
    final_url=_IMAGE.image_url,
)


def test_the_browser_apply_shows_the_saved_cover_and_binds_it(review: Review) -> None:
    service = review.service
    seed = review.seeded
    review.settings(
        path_update_mode="keep_current",
        backup_strategy="full_file",
        backup_directory=str(seed.backup_directory),
    )
    keep_picture(reviewed_cover_store_for(service.paths.data_dir), _IMAGE, _PICTURE)
    service.invoke(
        "review.approve",
        {
            "path": str(seed.source_path),
            "candidate_id": seed.candidate_id,
            "cover": chosen_cover_document(_IMAGE, _PICTURE),
        },
    )
    with service.session_factory() as db:
        row = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
    assert row is not None
    refs = [review.runtime.refs.row(row.inventory_record_id)]

    plan, projection = review.runtime.apply._planner.prepare(refs, service._settings())

    (shown,) = projection["rows"]
    assert shown["cover"] == "Embed the cover chosen in Review (1 x 1 px), with its own Undo."
    assert projection["covers_note"] == ""
    preview = service.preview_review_apply(seed.source_path, seed.candidate_id)
    (cover,) = preview["saved_covers"]
    assert plan.arguments()["saved_cover_decisions"] == [cover["decision_id"]]
