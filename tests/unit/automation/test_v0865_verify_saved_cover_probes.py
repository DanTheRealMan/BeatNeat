"""0.8.65 verification of the saved-cover fixes (head ae657d6de): probes on the server's routes.

Each test states the expected result for the saved cover.
They reuse the part's own fixtures (``test_v0865_saved_cover_server_writes``). Invented names
and a seeded synthetic library only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _ORIGINAL,
    _PNG,
    _apply,
    _apply_without_embedding,
    _approve_with_cover,
    _chosen_cover,
    _cover,
    _waits,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat import cli
from beatneat.application.saved_covers import saved_cover_for
from beatneat.automation.service import AutomationService


@pytest.mark.parametrize("policy", ["never_change", "fill_if_empty"])
def test_the_cover_field_policy_holds_for_a_saved_cover_the_server_writes(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    policy: str,
) -> None:
    """Settings > field write policies > Cover: "never change", or "fill if empty" for a file
    that has a cover, keep the file's cover. The server's own cover write refuses there
    (``_require_cover_policy``) and so does the desktop's saved-cover write
    (``_execute_authorized_artwork_cohort``). The server's saved-cover write must not be the
    one route that overwrites a cover the policy keeps."""

    decision_id = _approve_with_cover(service, seeded)
    service.update_settings({"field_policy_cover": policy})

    result = _apply(service, seeded)

    target = Path(result["target_path"])
    assert _cover(target) == _ORIGINAL, "the policy keeps this cover; the saved one was written"
    assert result["saved_covers"].get("embedded_count") == 0
    assert _waits(service, decision_id)  # owed, and listed with the reason


def test_the_start_up_catch_up_respects_the_cover_field_policy(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """The same policy at the unattended catch-up: nobody is there to notice the overwrite."""

    decision_id, target = _apply_without_embedding(service, seeded)
    service.update_settings({"field_policy_cover": "never_change"})

    cli._run_startup_recovery(service, "test server")

    assert _cover(target) == _ORIGINAL
    assert _waits(service, decision_id)


def test_a_cover_saved_after_the_preview_is_not_written_under_that_confirmation(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """One confirmation lists every change it writes. A preview that named no saved cover, then
    a cover saved before the execute (a read-only desktop's picture arriving late does exactly
    this): the execute called with that preview's confirmation, as an agent or the desktop
    through the server calls it (no ``saved_cover_decisions``), must leave the cover owed."""

    service.approve(seeded.source_path, seeded.candidate_id)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    assert preview["saved_covers"] == []  # what the person confirmed: tags only

    late = service.invoke(
        "review.saved_covers.save",
        {
            "path": str(seeded.source_path),
            "candidate_id": seeded.candidate_id,
            "cover": _chosen_cover(service),
        },
    )
    assert late["saved"] is True

    result = service.invoke(
        "review.apply.execute",
        {
            "path": str(seeded.source_path),
            "candidate_id": seeded.candidate_id,
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
        },
    )

    target = Path(result["target_path"])
    assert _cover(target) == _ORIGINAL, "a cover the confirmation never listed was written"
    assert _waits(service, late["decision_id"])


def test_an_apply_the_owner_undid_does_not_get_its_cover_at_the_next_catch_up(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """The tags are applied with the cover left owed, then the owner undoes that Apply. The
    file is as it was before the Apply. The server's next start must not write the cover into
    it unasked: the Apply it belonged to no longer stands."""

    decision_id = _approve_with_cover(service, seeded)
    service.update_settings({"embed_artwork": False})
    result = _apply(service, seeded)
    assert result["saved_covers"]["status"] == "embedding_off"
    service.update_settings({"embed_artwork": True})
    assert _waits(service, decision_id)

    service.invoke("review.undo", {"operation_id": result["operation_id"]})
    assert _cover(seeded.source_path) == _ORIGINAL

    report = cli._run_startup_recovery(service, "test server")

    assert _cover(seeded.source_path) == _ORIGINAL, (
        "the catch-up wrote the cover into a file whose Apply was undone: "
        f"{report.get('saved_covers')}"
    )


def test_a_late_picture_does_not_override_a_later_approval_that_keeps_the_current_cover(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """A read-only desktop approves with a cover whose picture is still downloading. The owner
    then approves again with Keep this cover. The first approval's picture arrives after that:
    it must not be saved, because the approval it was chosen with no longer stands."""

    arguments = {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}
    service.invoke("review.approve", arguments)  # the cover is still downloading
    service.invoke("review.approve", {**arguments, "keep_current_cover": True})

    late = service.invoke(
        "review.saved_covers.save", {**arguments, "cover": _chosen_cover(service)}
    )

    assert late["saved"] is False, "the picture of a replaced approval was saved"
    with service.session_factory() as session:
        assert saved_cover_for(session, seeded.source_path) is None
    result = _apply(service, seeded)
    assert _cover(Path(result["target_path"])) == _ORIGINAL
    assert _PNG != _ORIGINAL


def test_a_database_only_save_never_becomes_an_unattended_cover_write(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """``review.saved_covers.save`` is listed as writing the database only and takes no
    confirmation. It accepts a track whose tags are already applied (any track ever applied in
    Review), and the next start-up then writes that picture into the file with no preview and
    no confirmation. No cover was chosen with this track's approval at all: nothing may be
    written into the file until a person confirms it (Write them now)."""

    service.approve(seeded.source_path, seeded.candidate_id)
    result = _apply(service, seeded)  # tags only; no cover was ever chosen
    target = Path(result["target_path"])
    assert result["saved_covers"]["status"] == "nothing_owed"
    assert _cover(target) == _ORIGINAL

    service.invoke(
        "review.saved_covers.save",
        {
            "path": str(target),
            "candidate_id": seeded.candidate_id,
            "cover": _chosen_cover(service),
        },
    )
    report = cli._run_startup_recovery(service, "test server")

    assert _cover(target) == _ORIGINAL, (
        "a picture bound by a database-only call was written at start-up, unconfirmed: "
        f"{report.get('saved_covers')}"
    )


def test_the_batch_undo_still_works_after_the_apply_embedded_a_saved_cover(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """A Bulk Apply keeps one Undo for the batch. Since the Apply also embeds the saved covers,
    that Undo must still put every file back as it was (tags and cover), or at the very least
    say which cover writes to undo first. On the branch one embedded cover refuses the whole
    batch's Undo because the file changed since Apply."""

    _approve_with_cover(service, seeded)
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    service.approve(second, candidate)  # no cover chosen for it
    before = {path: path.read_bytes() for path in (seeded.source_path, second)}
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.invoke("review.apply.bulk_preview", {"selections": selections})
    arguments = {"selections": selections, "confirmation_id": preview["confirmation_id"]}
    for key in ("source_removal_confirmation_id", "playlist_exception_confirmation_id"):
        if preview.get(key):
            arguments[key] = preview[key]
    applied = service.invoke("review.apply.bulk_execute", arguments)
    assert applied["saved_covers"]["embedded_count"] == 1

    try:
        service.invoke("review.bulk_undo", {"operation_id": applied["operation_id"]})
    except Exception as refusal:
        assert "cover" in str(refusal).lower(), (
            f"the batch's Undo is refused and does not say why or what to undo first: {refusal}"
        )
    else:
        assert {path: path.read_bytes() for path in before} == before
