"""0.7.74: the automation service reads the whole Review queue in one query, never in pages.

Paging the queue with ``list_queue(limit=500, offset=...)`` re-ran the projection for every page
(20,374 rows: 139 s, 11 s in one query). Approve All, the proposal-quality audit and
the artwork cohort now use ``list_full_queue``; the bounded ``review.list`` page stays a page.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.review_repository import IdentificationReviewRepository


def test_whole_queue_operations_read_once_and_never_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "v0774-queue"))
    reads: list[dict[str, object]] = []

    def paged(*_args: object, **_kwargs: object) -> list[object]:
        raise AssertionError("the whole queue must not be paged")

    def full(_repository: object, **filters: object) -> list[object]:
        reads.append(filters)
        return []

    monkeypatch.setattr(IdentificationReviewRepository, "list_queue", paged)
    monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", full)
    try:
        approved = service.approve_all()
        audit = service.audit_proposal_quality()
    finally:
        service.close()

    assert approved["approved"] == 0
    assert audit["media_changed"] is False
    assert reads == [{"undecided_only": True}, {}]
