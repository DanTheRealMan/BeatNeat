"""0.8.61: Check and resolve, the user's own resolution of a recovery entry nothing can prove.

The preview shows each affected path as it is now (exists, size, the integrity check, the
library's record, later writes); Mark as resolved records the decision in the journal only, is
refused when the facts changed since the check, and has Undo. Synthetic fixtures only.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_v0751_interrupted_apply_recovery import _retitle
from tests.integration.test_v0861_recovery_superseded_after_promotion import (
    _attention,
    _later_writes,
    _stopped_cover,
    _stopped_rename,
)

import beatneat.application.recovery_check as check_module
import beatneat.application.superseded_after_promotion as later_module
from beatneat.application import file_recovery as recovery_module
from beatneat.application.artwork_recovery import recover_artwork_transactions
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.recovery_check import RecoveryCheckError, RecoveryCheckService
from beatneat.application.scan_service import ScanService
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.domain.scope import OperationScope, ScanRoot


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(recovery_module, "remove_verified_file_by_handle", remove)
    monkeypatch.setattr(later_module, "remove_verified_file_by_handle", remove)


def _unprovable_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The stopped rename, its file changed outside BeatNeat: no rule can prove it."""

    case = _stopped_rename(tmp_path, monkeypatch, keep_stage=False)
    _retitle(case.source, "Edited Outside BeatNeat")
    ScanService(
        case.store._session_factory, inspector=inspect_mp3, batch_size=1, progress_every=1
    ).scan(OperationScope(roots=(ScanRoot(case.source.parent, recursive=False),)))
    return case


def test_the_check_shows_every_affected_path_in_plain_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _unprovable_rename(tmp_path, monkeypatch)
    service = RecoveryCheckService(case.store._session_factory)

    check = service.check(case.operation_id)

    assert check.title == "Tag change and rename of “066 - Easybeats - Friday On My Mind.mp3”"
    assert check.can_mark_resolved and not check.can_undo and check.refusal is None
    assert not check.can_settle_automatically
    assert "as it was about to put its copy in place" in check.summary
    original, new_name = check.paths
    assert (original.role, original.path) == ("Its original name", str(case.source))
    assert original.exists and original.size_bytes == case.source.stat().st_size
    assert original.library_match == "matches"
    assert original.integrity_state is not None
    assert (new_name.role, new_name.exists) == ("The new name it was given", False)
    assert new_name.library_match == "not_in_library"
    assert new_name.lines()[0] == "Does not exist"
    assert original.lines()[2] == "Library: Matches the library's current record"
    for text in (check.title, check.summary, *original.lines(), *new_name.lines()):
        assert case.operation_id not in text
    assert len(check.facts_token) == 64
    # Reading changes nothing.
    assert service.check(case.operation_id).facts_token == check.facts_token


def test_mark_as_resolved_records_the_decision_only_and_undo_reopens_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _unprovable_rename(tmp_path, monkeypatch)
    service = RecoveryCheckService(case.store._session_factory)
    before_bytes = case.source.read_bytes()
    backup = case.manifest.backup_path.read_bytes()
    check = service.check(case.operation_id)

    result = service.mark_resolved(case.operation_id, check.facts_token)

    assert result.outcome == "marked_resolved" and result.media_changed is False
    assert case.operation_id not in result.detail
    latest = case.store.load_transaction(case.operation_id)[-1]
    assert latest.event_type == "RECOVERY_REQUIRED"
    assert latest.payload["recovery_resolution"] == "marked_resolved"
    assert latest.payload["resolution_facts"] == check.facts_token
    report = _attention(case.store).inspect()
    assert case.operation_id not in {item.operation_id for item in report.items}
    assert [item.operation_id for item in report.marked_resolved] == [case.operation_id]
    assert report.marked_resolved[0].stage == "Marked as resolved"
    # No file, backup or name changed; the next start leaves the decision alone.
    assert case.source.read_bytes() == before_bytes
    assert case.manifest.backup_path.read_bytes() == backup
    assert not case.manifest.target_path.exists()
    events = case.store.load_transaction(case.operation_id)
    recover_file_transactions(case.store)
    assert case.store.load_transaction(case.operation_id) == events
    marked = service.check(case.operation_id)
    assert marked.marked_resolved and marked.can_undo and not marked.can_mark_resolved

    undone = service.undo(case.operation_id)

    assert undone.outcome == "reopened"
    latest = case.store.load_transaction(case.operation_id)[-1]
    assert latest.event_type == "RECOVERY_REQUIRED"
    assert "recovery_resolution" not in latest.payload
    assert "resolution_facts" not in latest.payload
    report = _attention(case.store).inspect()
    assert case.operation_id in {item.operation_id for item in report.items}
    assert report.marked_resolved == ()
    with pytest.raises(RecoveryCheckError, match="not marked as resolved"):
        service.undo(case.operation_id)
    assert case.source.read_bytes() == before_bytes


def test_mark_as_resolved_is_refused_when_the_facts_changed_since_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _unprovable_rename(tmp_path, monkeypatch)
    service = RecoveryCheckService(case.store._session_factory)
    check = service.check(case.operation_id)
    events = case.store.load_transaction(case.operation_id)
    _retitle(case.source, "Changed Again After The Check")

    with pytest.raises(RecoveryCheckError, match="changed since you checked"):
        service.mark_resolved(case.operation_id, check.facts_token)

    assert case.store.load_transaction(case.operation_id) == events
    again = service.check(case.operation_id)
    assert again.facts_token != check.facts_token
    assert again.paths[0].library_match == "changed"
    service.mark_resolved(case.operation_id, again.facts_token)


def test_a_change_while_marking_closes_the_entry_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The facts are read again after the recorded intent; a change in between refuses."""

    case = _unprovable_rename(tmp_path, monkeypatch)
    service = RecoveryCheckService(case.store._session_factory)
    check = service.check(case.operation_id)
    real_digest = check_module._digest
    calls: list[int] = []

    def changes_on_the_last_read(head: Any, paths: Any) -> str:
        calls.append(1)
        value = real_digest(head, paths)
        return "0" * 64 if len(calls) >= 2 else value

    monkeypatch.setattr(check_module, "_digest", changes_on_the_last_read)
    with pytest.raises(RecoveryCheckError, match="changed since you checked"):
        service.mark_resolved(case.operation_id, check.facts_token)

    events = case.store.load_transaction(case.operation_id)
    assert [event.event_type for event in events[-2:]] == ["RECOVERY_INTENT", "RECOVERY_REQUIRED"]
    assert "recovery_resolution" not in events[-1].payload


def test_an_entry_reconcile_can_prove_is_settled_automatically_not_marked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _stopped_rename(tmp_path, monkeypatch, keep_stage=False)
    _later_writes(case)
    service = RecoveryCheckService(case.store._session_factory)

    check = service.check(case.operation_id)

    assert check.can_settle_automatically and not check.can_mark_resolved
    assert check.refusal is not None and "Settle automatically" in check.refusal
    assert [write.label for write in check.paths[0].later_writes] == [
        "Tags written",
        "Tags written",
    ]
    assert "tags written" in check.paths[0].lines()[3]
    with pytest.raises(RecoveryCheckError, match="Settle automatically"):
        service.mark_resolved(case.operation_id, check.facts_token)


def test_a_cover_entry_is_marked_and_reopened_through_its_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _stopped_cover(tmp_path)
    store = case["artwork_store"]
    operation_id = case["operation_id"]
    service = RecoveryCheckService(store.session_factory)
    check = service.check(operation_id)
    assert check.title == "Cover change of “09 The Night Will Only Know.mp3”"
    assert [path.role for path in check.paths] == ["The file"]
    assert check.paths[0].exists
    assert "while it was putting the original back" in check.summary

    service.mark_resolved(operation_id, check.facts_token)

    events = store.list_events(operation_id)
    assert [event.event_type for event in events[-2:]] == [
        "RECOVERY_CLEANUP_INTENT",
        "RECOVERY_REQUIRED",
    ]
    assert events[-1].payload["recovery_resolution"] == "marked_resolved"
    recover_artwork_transactions(store)
    assert store.list_events(operation_id) == events
    service.undo(operation_id)
    assert "recovery_resolution" not in store.list_events(operation_id)[-1].payload
    assert operation_id in {
        item.operation_id for item in _attention(case["file_store"]).inspect().items
    }


def test_unknown_and_settled_entries_are_refused_in_plain_words(tmp_path: Path) -> None:
    from tests.integration.test_v0751_interrupted_apply_recovery import _store

    service = RecoveryCheckService(_store(tmp_path)._session_factory)

    with pytest.raises(RecoveryCheckError, match="unknown"):
        service.check("not-an-entry")
    with pytest.raises(RecoveryCheckError, match="no longer needs attention"):
        service.check("0" * 32)
