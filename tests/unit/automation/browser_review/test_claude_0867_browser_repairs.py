"""Claude's second file-safety review of the server-owned Review (0.8.67): with the default "repair
first", Apply trims a damaged file's cut-off last frame before it writes the tags. The desktop's
confirmation lists that. The browser page has to list it too, or send the person to the desktop."""

from __future__ import annotations

import json
from dataclasses import replace
from uuid import UUID

import pytest

from beatneat.automation.browser_review.app import _apply_job_summary
from beatneat.automation.browser_review.apply_authority import ApplyAuthority
from beatneat.automation.browser_review.apply_preview import ApplyRefused
from beatneat.automation.browser_review.sessions import JOBS
from beatneat.db.review_repository import IdentificationReviewRepository

from ..test_v0861_repair_on_apply import _truncate_seeded
from .conftest import Review
from .test_v0862_apply_authority import session


@pytest.mark.allow_loopback
def test_the_browser_preview_shows_the_repair_it_would_make(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seed, runtime = review.service, review.seeded, review.runtime
    review.settings(backup_strategy="full_file", path_update_mode="keep_current")
    service.approve(seed.source_path, seed.candidate_id)
    _truncate_seeded(service, seed)
    repairs = service.preview_review_apply(seed.source_path, seed.candidate_id)["repairs"]
    assert repairs and repairs["steps"], "the desktop's preview lists the trim"
    with service.session_factory() as db:
        row = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
        assert row is not None
        ref = runtime.refs.row(row.inventory_record_id)
    authority = ApplyAuthority((UUID(int=1), 0), 1, "no_check", 1800, 900)
    monkeypatch.setattr(runtime.apply, "_current", lambda _: (service._settings(), authority))
    tab = session()
    tab = replace(tab, permissions=tab.permissions | {JOBS})
    try:
        preview = runtime.apply.preview(tab, [ref])
    except ApplyRefused:
        return
    shown = json.dumps(preview).casefold()
    assert "repair" in shown or "trim" in shown, sorted(preview)


def test_a_stop_after_a_repair_says_that_a_file_was_changed() -> None:
    """The run ended between its repairs and its tags: one file stays repaired."""

    result = {
        "cancelled": True,
        "media_changed": True,
        "repairs_kept": [{"path": "C:/Synthetic/Track.mp3"}],
        "message": "Ended before any tags were written.",
    }
    summary = _apply_job_summary({"result": result, "item_count": 3}, "cancelled")
    assert "repair" in summary["apply_message"].casefold(), summary["apply_message"]
