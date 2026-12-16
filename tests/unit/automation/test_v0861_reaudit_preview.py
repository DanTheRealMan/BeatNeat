"""0.8.61: the preview of every approved swap names the ones whose plan changed since approval.

On 2026-11-27 two re-audit executes (00:24 and 04:14 UTC) were refused: "None of these swaps is
an approved proposal with an unchanged plan". Their previews (``approved`` true) had listed the
approved swaps and given a confirmation, but only the execute compared each plan with the one
approved. The preview now does the same: it names the changed ones (``approval_changed``) and,
when none is unchanged, gives no confirmation (nothing to carry out). Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0836dq_reaudit import (  # noqa: F401 - the fixture
    _greenfields,
    _remove,
    _today,
    library,
)

from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_swap_repository import SwapProposalStore


def _approved_key(service: AutomationService, music: Path) -> tuple[str, Path, Path]:
    better, worse = _greenfields(service, music)
    _remove(service, [better, worse])
    _today(service)
    service.propose_duplicates_reaudit(require_analysis=False)
    (key,) = SwapProposalStore(service.session_factory).active_keys()
    service.decide_duplicates_reaudit(keys=[key], decision="approve")
    return key, better, worse


def test_an_approved_swap_whose_plan_changed_gives_no_confirmation(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    key, better, worse = _approved_key(service, music)
    # The plan approved then is not the plan now (what a change to its copies does).
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE duplicate_swap_proposals SET authority_digest = :digest "
                "WHERE proposal_key = :key"
            ),
            {"digest": "0" * 64, "key": key},
        )

    preview = service.preview_duplicates_reaudit(approved=True, require_analysis=False)

    # 0.8.61: the preview covers only what execute carries out: nothing here.
    assert preview["actionable_count"] == 0 and preview["group_keys"] == []
    assert preview["approval_changed"] == [key]
    assert [entry["key"] for entry in preview["not_included"]] == [key]
    # Until 0.8.61 a confirmation was offered, and the execute it led to was refused.
    assert preview["confirmation_id"] is None and preview["next_step"] is None
    assert worse.exists() and not better.exists()


def test_an_unchanged_approved_swap_still_previews_and_carries_out(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    _key, better, worse = _approved_key(service, music)

    preview = service.preview_duplicates_reaudit(approved=True, require_analysis=False)

    assert preview["approval_changed"] == [] and preview["confirmation_id"]
    done = service.execute_duplicates_reaudit(
        confirmation_id=str(preview["confirmation_id"]),
        group_keys=preview["group_keys"],
        require_analysis=False,
        synchronize_plex=False,
    )
    assert done["files_restored"] == 1 and better.exists() and not worse.exists()
    with pytest.raises(ValueError, match="No swap proposal is approved"):
        service.preview_duplicates_reaudit(approved=True, require_analysis=False)
