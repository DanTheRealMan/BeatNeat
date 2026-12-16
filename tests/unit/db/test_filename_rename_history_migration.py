"""Backfill only completed filename transactions with a supported inventory owner."""

import json
import os

import pytest
from alembic import command
from sqlalchemy import select
from tests.unit.automation.test_duplicate_reaudit_kept_chain import _compared, _rename, _singles
from tests.unit.automation.test_v0761_duplicate_copies import _mp3, _scan
from tests.unit.automation.test_v0788b_duplicate_reaudit import _remove
from tests.unit.automation.test_v0788b_duplicate_reaudit import library as library
from tests.unit.db.test_v0770_reviewer_decision_schema import _config

from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.inventory_path_history import inventory_path_history

_PRIOR_REVISION = "0133_recognition_attempts"


def test_filename_history_upgrade_backfills_a_committed_rename_once(library, monkeypatch):
    service, music = library
    config = _config(service.paths.database_path)
    # Build evidence with today's writer, which requires the recovery projection.
    # Rewind to the historical schema only after the live operations finish.
    first, middle, last = _singles(service, music)
    earlier = _remove(service, [first, middle])
    with monkeypatch.context() as before_path_history:
        before_path_history.setattr(
            "beatneat.db.inventory_path_history.record_path_left", lambda *_a, **_kw: None
        )
        moved, operation = _rename(service, middle)
    _remove(service, [moved, last])
    command.downgrade(config, _PRIOR_REVISION)
    history = select(inventory_path_history.c.path, inventory_path_history.c.reason).where(
        inventory_path_history.c.operation_id == operation
    )
    with service.session_factory() as session:
        assert session.execute(history).all() == []

    command.upgrade(config, "head")
    with service.session_factory() as session:
        assert session.execute(history).all() == [(str(middle), "backfill")]
    preview = service.preview_duplicates_reaudit(
        run_ids=[earlier["run_id"]], require_analysis=False
    )
    assert preview["by_verdict"] == {"kept": 1}, preview
    assert _compared(service, [earlier["run_id"]])[0].kept_paths == [str(last)]

    command.downgrade(config, _PRIOR_REVISION)
    command.upgrade(config, "head")
    with service.session_factory() as session:
        assert session.execute(history).all() == [(str(middle), "backfill")]


def test_filename_history_upgrade_respects_undo_existing_rows_and_reused_paths(
    library, monkeypatch
):
    service, music = library
    config = _config(service.paths.database_path)
    original, existing, reused = (
        _mp3(music / folder / "Before.mp3", title=folder, track=1)
        for folder in ("Undo", "Existing", "Reused")
    )
    _scan(service, music)
    _rename(service, existing)
    with monkeypatch.context() as before_path_history:
        before_path_history.setattr(
            "beatneat.db.inventory_path_history.record_path_left", lambda *_a, **_kw: None
        )
        undone_path, undone_apply = _rename(service, original)
        service.undo_filename_rename(undone_apply)
        reused_path, _operation = _rename(service, reused)
    assert original.is_file() and not undone_path.exists()
    # A replacement at the destination occupies the old inventory row with different bytes.
    reused_path.write_bytes(b"Different contents")
    _scan(service, music)

    command.downgrade(config, _PRIOR_REVISION)
    # An interrupted transaction is still only intent, even when a path in its plan matches
    # an inventory record and its stats.
    events = FilenameRenameEventStore(service.session_factory)
    payload = events.load_transaction(undone_apply)[-1].payload
    document = json.loads(payload["plan_document"])
    pending = music / "Pending.mp3"
    document["members"][0]["source"]["path"] = str(pending)
    document["members"][0]["target_path"] = str(original)
    events.append(
        operation_id="f" * 32,
        transaction_kind="filename_apply",
        event_type="INTENT_RECORDED",
        payload={**payload, "plan_document": json.dumps(document)},
    )

    command.upgrade(config, "head")
    with service.session_factory() as session:
        paths = session.execute(
            select(inventory_path_history.c.path, inventory_path_history.c.reason)
        ).all()
    assert len(paths) == 3
    assert set(paths) == {
        (str(original), "backfill"),
        (str(undone_path), "backfill"),
        (str(existing), "filename_rename"),
    }


@pytest.mark.parametrize("existing_history", [False, True])
@pytest.mark.parametrize("identity_change", ["size", "mtime"])
def test_backfill_does_not_link_past_a_changed_intermediate_file(
    library, monkeypatch, existing_history, identity_change
):
    service, music = library
    config = _config(service.paths.database_path)
    original = _mp3(music / "Track" / "Before.mp3", title="Echo", track=1)
    _scan(service, music)
    with monkeypatch.context() as no_history:
        no_history.setattr(
            "beatneat.db.inventory_path_history.record_path_left", lambda *_a, **_kw: None
        )
        middle, _operation = _rename(service, original)
    if identity_change == "size":
        with middle.open("ab") as handle:
            handle.write(b"replacement bytes")
    else:
        stat = middle.stat()
        os.utime(middle, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    _scan(service, music)
    service.update_settings({"naming_template": "{artist} - {title}.mp3"})
    with monkeypatch.context() as no_history:
        if not existing_history:
            no_history.setattr(
                "beatneat.db.inventory_path_history.record_path_left", lambda *_a, **_kw: None
            )
        final, _operation = _rename(service, middle)
    assert final != middle
    command.downgrade(config, _PRIOR_REVISION)

    command.upgrade(config, "head")
    with service.session_factory() as session:
        paths = session.execute(
            select(inventory_path_history.c.path, inventory_path_history.c.reason)
        ).all()
    assert paths == [(str(middle), "filename_rename" if existing_history else "backfill")]
