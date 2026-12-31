"""Second verification probes for the 0.8.65 Duplicates redesign
(codex/v08x-0865-duplicates-redesign at da729c67a).

Real service, synthetic files in a temporary folder. Each test states what must hold and fails
on that head.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _mp3,
    _scan,
    library,
)

from beatneat.automation.service import AutomationService
from beatneat.ui.duplicates_presenter import group_view


def test_the_ranking_stays_on_the_page_once_the_real_removal_plan_has_arrived(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    """The page now takes the ranking (the ladder's steps, its rule sentences, the "Decoded
    audio" line and the "best lossy / best lossless" tags) from the removal's plan once the plan
    is read. The saved comparison's groups carry a ranking; the real plan's groups do not
    (``library.duplicates.remove.preview`` writes each group without one). So a quarter of a
    second after a group is selected, when its plan arrives, the ladder and those lines go.
    The desktop tests do not see it: their fake plan is a copy of the compared group, ranking
    included. A fix must guarantee: with the real plan, the ranking shown is the plan's own
    when it has one and the comparison's otherwise, never nothing."""

    service, music = library
    kept = _mp3(music / "Main Library" / "Coldwater.mp3", title="Coldwater", kbps=192)
    other = music / "Device Copies" / kept.name
    other.parent.mkdir(exist_ok=True)
    shutil.copyfile(kept, other)
    _scan(service, music)

    page = service.audit_duplicate_copies(patterns="compare", limit=10)
    (item,) = page["items"]
    assert item["removable"] and item["ranking"]["rounds"]
    before = group_view(item, format_duration=str)
    assert before.why.rounds and before.copies[0].decoded

    plan = service.preview_duplicate_copies_removal(
        paths=[Path(member["path"]) for member in item["members"]], recovery_capacity=False
    )
    (planned,) = plan["groups"]
    assert plan["confirmation_id"] and planned["removable"]

    after = group_view(item, format_duration=str, preview_group=planned)
    assert [copy.path for copy in after.copies] == [copy.path for copy in before.copies]
    assert after.why.rounds, "the steps are gone once the plan is read"
    assert after.why.reasons == before.why.reasons
    assert after.copies[0].decoded == before.copies[0].decoded
    assert after.copies[0].tag == before.copies[0].tag
