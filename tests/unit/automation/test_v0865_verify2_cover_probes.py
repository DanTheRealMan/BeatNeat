"""0.8.65 second verification of the saved-cover fixes (head 2a41968e4): server-route probes.

The rule under test: no cover is ever written without a confirmation that listed it. The
start-up catch-up is now a run of its own (``review.saved_covers.catch_up``), so the first
verification's probes that drove it through ``cli._run_startup_recovery`` no longer reach it;
these drive the run itself and Write them now. They reuse the
part's own fixtures. Invented names and a seeded synthetic library only.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3
from PIL import Image
from sqlalchemy import select
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _ORIGINAL,
    _PNG,
    _apply,
    _apply_with_a_failed_cover,
    _apply_without_embedding,
    _approve_with_cover,
    _chosen_cover,
    _cover,
    _waits,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.application.artwork_mutation import ArtworkMutationError, ArtworkMutationExecutor
from beatneat.application.saved_cover_writes import catch_up_saved_covers, owed_saved_covers
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel


def _catch_up(service: AutomationService) -> dict[str, Any]:  # noqa: F811
    """The start-up catch-up, as its run executes it."""

    return dict(service.invoke("review.saved_covers.catch_up", {}))


def _sealed(service: AutomationService) -> list[Any]:  # noqa: F811
    with service.session_factory() as session:
        return catch_up_saved_covers(session)


# -- the catch-up -----------------------------------------------------------------------------


@pytest.mark.parametrize("policy", ["never_change", "fill_if_empty"])
def test_the_catch_up_run_checks_the_cover_field_policy_again(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    policy: str,
) -> None:
    """A cover an Apply confirmed and that then failed is the catch-up's. The Cover field write
    policy is read again when the catch-up runs: set since, it keeps the file's cover."""

    decision_id, target = _apply_with_a_failed_cover(service, seeded, monkeypatch)
    assert _sealed(service)
    service.update_settings({"field_policy_cover": policy})

    result = _catch_up(service)

    assert _cover(target) == _ORIGINAL, result
    assert _waits(service, decision_id)
    assert "Settings" in str(result.get("failed"))  # the reason, in plain words


def test_the_catch_up_run_leaves_an_apply_the_owner_undid_alone(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sealed and owed, then the owner undoes that Apply: the file is as it was before, and the
    catch-up must not put the cover into it."""

    _decision_id, target = _apply_with_a_failed_cover(service, seeded, monkeypatch)
    with service.session_factory() as session:
        (owed,) = owed_saved_covers(session)

    service.invoke("review.undo", {"operation_id": owed.apply_operation_id})
    assert _cover(seeded.source_path) == _ORIGINAL

    result = _catch_up(service)

    assert result.get("embedded_count", 0) == 0, result
    assert _cover(seeded.source_path) == _ORIGINAL
    assert not target.exists() or _cover(target) == _ORIGINAL
    assert _sealed(service) == []


def test_the_catch_up_run_never_replaces_a_cover_put_in_since_the_confirmed_apply(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cover is owed only while the file is the confirmed Apply's result. The Apply's cover
    write failed (sealed, owed). The person then puts another cover into the file with another
    program, and the Library scans the file. The unattended catch-up must leave that file
    alone: only a person's confirmation (Write them now, or the next Apply) may replace it."""

    decision_id, target = _apply_with_a_failed_cover(service, seeded, monkeypatch)
    other = io.BytesIO()
    Image.new("RGB", (2, 2), (200, 30, 30)).save(other, format="PNG")
    tags = ID3(target)
    tags.delall("APIC")
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=other.getvalue()))
    tags.save(target)
    service.scan(selected_files=[target])
    with service.session_factory() as session:
        inventory = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(target))
        )
        assert inventory is not None
        # The Library's record is the changed file now.
        assert inventory.modified_time_ns == target.stat().st_mtime_ns

    result = _catch_up(service)

    assert _cover(target) == other.getvalue(), (
        f"the catch-up replaced a cover put in after the confirmed Apply: {result}"
    )
    assert _waits(service, decision_id)


def _bulk_apply_with_a_failed_cover(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, Any], dict[Path, bytes]]:
    """Bulk Apply of two tracks; the one saved cover its confirmation listed fails once."""

    _approve_with_cover(service, seeded)
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    before = {path: path.read_bytes() for path in (seeded.source_path, second)}
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.invoke("review.apply.bulk_preview", {"selections": selections})
    assert len(preview["saved_covers"]) == 1
    arguments: dict[str, Any] = {
        "selections": selections,
        "confirmation_id": preview["confirmation_id"],
    }
    for key in ("source_removal_confirmation_id", "playlist_exception_confirmation_id"):
        if preview.get(key):
            arguments[key] = preview[key]
    original = ArtworkMutationExecutor.apply

    def failing(self: Any, **_arguments: Any) -> Any:
        raise ArtworkMutationError("an invented failure before the backup")

    monkeypatch.setattr(ArtworkMutationExecutor, "apply", failing)
    try:
        applied = service.invoke("review.apply.bulk_execute", arguments)
    finally:
        monkeypatch.setattr(ArtworkMutationExecutor, "apply", original)
    assert applied["saved_covers"]["failed_count"] == 1
    return applied, before


def test_a_bulk_applys_failed_cover_is_the_catch_ups_and_one_undo_restores_both_files(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bulk Apply: the cover its confirmation listed fails once, is sealed, and the catch-up
    writes it. The batch's one Undo then restores both files byte for byte."""

    applied, before = _bulk_apply_with_a_failed_cover(service, seeded, monkeypatch)
    assert len(_sealed(service)) == 1

    caught = _catch_up(service)
    assert caught["embedded_count"] == 1, caught

    service.invoke("review.bulk_undo", {"operation_id": applied["operation_id"]})
    for path, data in before.items():
        assert path.read_bytes() == data, path.name


def test_the_catch_up_run_leaves_a_batch_the_owner_undid_alone(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sealed and owed after a Bulk Apply, then the owner undoes the batch: the files are as
    they were, and the catch-up must not put the cover into one of them."""

    applied, before = _bulk_apply_with_a_failed_cover(service, seeded, monkeypatch)
    service.invoke("review.bulk_undo", {"operation_id": applied["operation_id"]})

    result = _catch_up(service)

    assert result.get("embedded_count", 0) == 0, result
    for path, data in before.items():
        assert path.read_bytes() == data, path.name
    assert _sealed(service) == []


def test_the_catch_up_run_never_writes_a_cover_bound_by_a_late_save(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """No cover was chosen with the approval. A save for the applied track is refused; were it
    accepted, the catch-up still must not write it."""

    service.approve(seeded.source_path, seeded.candidate_id)
    result = _apply(service, seeded)
    target = Path(result["target_path"])

    late = service.invoke(
        "review.saved_covers.save",
        {"path": str(target), "candidate_id": seeded.candidate_id, "cover": _chosen_cover(service)},
    )
    caught = _catch_up(service)

    assert late["saved"] is False
    assert caught.get("embedded_count", 0) == 0 and _cover(target) == _ORIGINAL


# -- Write them now ---------------------------------------------------------------------------


def test_write_them_now_checks_the_cover_field_policy(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    decision_id, target = _apply_without_embedding(service, seeded)
    service.update_settings({"field_policy_cover": "never_change"})
    preview = service.invoke("review.saved_covers.preview", {})

    if preview.get("confirmation_id"):
        result = service.invoke(
            "review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        assert result.get("embedded_count", 0) == 0, result

    assert _cover(target) == _ORIGINAL
    assert _waits(service, decision_id)


def test_a_write_them_now_confirmation_cannot_be_used_twice(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """The confirmation names the owed covers it offered. Once they are written, the same
    confirmation writes nothing more (a cover undone since is not written again by it)."""

    _decision_id, target = _apply_without_embedding(service, seeded)
    preview = service.invoke("review.saved_covers.preview", {})
    first = service.invoke(
        "review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]}
    )
    assert _cover(target) == _PNG
    service.invoke("artwork.undo", {"operation_id": first["embedded"][0]["operation_id"]})
    assert _cover(target) == _ORIGINAL

    with pytest.raises(ValueError):
        service.invoke(
            "review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]}
        )

    assert _cover(target) == _ORIGINAL
