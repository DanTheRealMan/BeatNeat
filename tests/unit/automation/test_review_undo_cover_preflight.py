"""Each song and restoration route must be viable before the first saved cover changes."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_confirmations import _execute
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _approve_with_cover,
    seeded,  # noqa: F401
    service,  # noqa: F401
)

from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.automation.service import AutomationService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore


@pytest.mark.parametrize("change", ["tag backup", "cover backup", "uncovered file"])
def test_every_batch_member_is_checked_before_any_cover_is_undone(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    change: str,
) -> None:
    _approve_with_cover(service, seeded)
    other, candidate = _second_track(service, seeded, "Other.mp3", "Other")
    if change == "uncovered file":
        service.approve(other, candidate)
    else:
        _approve_with_cover(service, SimpleNamespace(source_path=other, candidate_id=candidate))
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(other), "candidate_id": candidate},
    ]
    preview = service.preview_bulk_review_apply(selections)
    applied = service.invoke(
        "review.apply.bulk_execute",
        {
            "selections": selections,
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
        },
    )
    covers = applied["saved_covers"]["embedded"]
    store = ArtworkTransactionEventStore(service.session_factory)
    if change == "uncovered file":
        assert len(covers) == 1
        other.write_bytes(other.read_bytes() + b"changed")
    else:
        assert len(covers) == 2
        if change == "cover backup":
            event = store.committed_apply(covers[-1]["operation_id"])
        else:
            member = applied["member_receipts"][-1]
            event = FileTransactionEventStore(service.session_factory).load_transaction(
                member["operation_id"]
            )[-1]
        assert event is not None
        backup_key = "backup_path" if change == "cover backup" else "backup"
        Path(event.payload[backup_key]).write_bytes(b"damaged backup")
    before = {path: path.read_bytes() for path in (seeded.source_path, other)}
    with pytest.raises((MetadataMutationError, ValueError), match="Nothing was undone"):
        service.undo_bulk_review_apply(applied["operation_id"])
    assert all(path.read_bytes() == data for path, data in before.items())
    assert all(not store.undo_heads(cover["operation_id"]) for cover in covers)


def test_occupied_restore_path_refuses_before_cover_undo(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    service.update_settings({"path_update_mode": "standardized"})
    _approve_with_cover(service, seeded)
    applied = _execute(service, seeded)
    target = Path(applied["target_path"])
    assert target != seeded.source_path
    written = target.read_bytes()
    seeded.source_path.write_bytes(b"another file")
    with pytest.raises(MetadataMutationError, match="occupied"):
        service.undo_review_apply(applied["operation_id"])
    assert target.read_bytes() == written
    assert seeded.source_path.read_bytes() == b"another file"


def test_failure_after_cover_undo_names_the_changed_file(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _approve_with_cover(service, seeded)
    applied = _execute(service, seeded)
    target = Path(applied["target_path"])

    def late_change(*args, **kwargs):
        raise MetadataMutationError("Nothing was undone because the backup changed.")

    monkeypatch.setattr(MetadataMutationExecutor, "undo", late_change)
    with pytest.raises(MetadataMutationError) as failure:
        service.undo_review_apply(applied["operation_id"])
    message = str(failure.value)
    assert target.name in message and "cover" in message.lower()
    assert "Nothing was undone" not in message
    assert "backup changed" in message
