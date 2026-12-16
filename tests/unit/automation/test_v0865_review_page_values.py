"""0.8.65: a Review page reads its rows' values without an ORM object for each (as the whole queue
does), and still shows what the session has changed and not written yet."""

from __future__ import annotations

from typing import Any

from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository


def test_a_page_shows_the_queue_s_rows_with_or_without_the_orm(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    with service.session_factory() as session:
        repository = IdentificationReviewRepository(session)
        page = repository.list_queue_page(limit=50)
        rows = [row for row in session.identity_map.values() if type(row) is InventoryRecordModel]
        assert not rows, "the page built ORM rows"
        assert page and page == repository.list_queue(limit=50, offset=0)

        record = session.get(InventoryRecordModel, page[0].inventory_record_id)
        assert record is not None
        record.title = "A title not written yet"
        (changed,) = [
            item
            for item in repository.list_queue_page(limit=50)
            if item.inventory_record_id == page[0].inventory_record_id
        ]
        assert changed.current_title == "A title not written yet"
