"""An Apply renewal must keep every explicit removal bound to its decision."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.automation.test_v0796b_cleared_fields import _dated_copy

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db import review_repository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)


def test_renewal_carries_exact_clears_and_only_explicit_choices_replace_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-renew")
    service = AutomationService.open(seed.app_paths)
    try:
        path = _dated_copy(service, seed, "Full")
        clear = ("date", "disc", "genre", "track")
        result = service.approve_values(path, clear=list(clear), evidence_note="No release data.")
        candidate = str(result["candidate_id"])
        target = ReviewDecisionTarget(path=path, candidate_id=candidate)

        def renew(
            *,
            values: ReviewDecisionValues | None = None,
            explicit: bool = False,
            reuse: bool = False,
        ) -> tuple[str, tuple[str, ...]]:
            with service.session_factory.begin() as session:
                repo = IdentificationReviewRepository(session)
                repo.renew_approved_candidates(
                    (target,),
                    values_by_candidate={candidate: values} if values else None,
                    replace_choices=explicit,
                    reuse_unused=reuse,
                )
                current = repo.get_approved_decision(path, candidate)
                assert current
                fields = repo.decision_clears(current.id)
                if "date" in fields:
                    assert current.proposed_date is None
                if "genre" in fields:
                    assert current.proposed_genre is None
                return current.id, fields

        original_id, original_fields = renew()
        assert original_fields == clear
        assert renew(reuse=True) == (original_id, clear)
        values = ReviewDecisionValues(
            title="Synthetic Source",
            artist="MP3 Cleaner UAT",
            album="New album",
            date="2012-12-21",
            genre=None,
            composer=None,
            producer=None,
            publisher=None,
            keep_current_text_fields=frozenset({"date"}),
        )
        with pytest.raises(ValueError, match="date"):
            renew(values=values)
        with pytest.raises(ValueError, match="disc"):
            renew(
                values=replace(
                    values,
                    keep_current_text_fields=frozenset(),
                    keep_current_release_fields=frozenset({"disc"}),
                )
            )
        new_id, fields = renew(values=values, explicit=True, reuse=True)
        assert fields == ("disc", "genre", "track")
        assert new_id != original_id
        with service.session_factory() as session:
            assert review_repository.decision_clears(session, original_id) == clear
            assert review_repository.decision_clears(session, new_id) == fields

        # Even a storage call that silently failed must not publish a weaker approval.
        monkeypatch.setattr(review_repository, "record_decision_clears", lambda *_a, **_kw: None)
        with pytest.raises(ValueError, match="clear"):
            renew()
        with service.session_factory() as session:
            repo = IdentificationReviewRepository(session)
            current = repo.get_approved_decision(path, candidate)
            assert current and current.id == new_id
    finally:
        service.close()
