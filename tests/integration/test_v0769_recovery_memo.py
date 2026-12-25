"""v0.7.69: startup recovery remembers the recovery-required entries it already judged.

Example (0.7.68): 61 s of a 251 s start re-judged 281 cover, 9 file and 2 bulk
RECOVERY_REQUIRED entries, each hashing its files on the share again, with the same outcome as
at every earlier start. Synthetic fixtures only (the 0.7.38/0.7.39 incident fixtures).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_v0738_roll_forward_recovery import _incident as _file_incident
from tests.integration.test_v0738_roll_forward_recovery import _retitle
from tests.integration.test_v0739_artwork_roll_forward import _incident as _cover_incident

from beatneat.application import artwork_recovery, file_recovery
from beatneat.application.recovery_memo import (
    MAX_AGE,
    RECOVERY_MEMO_FILE_NAME,
    RecoveryMemo,
    journaled_paths,
)
from beatneat.application.transaction_recovery import recover_media_transactions


def _count_calls(monkeypatch: pytest.MonkeyPatch, module: Any, name: str) -> list[str]:
    calls: list[str] = []
    real = getattr(module, name)

    def counted(store: Any, operation_id: str) -> Any:
        calls.append(operation_id)
        return real(store, operation_id)

    monkeypatch.setattr(module, name, counted)
    return calls


def test_a_judged_cover_apply_is_skipped_until_its_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    incident = _cover_incident(tmp_path)
    # Neither the written nor the original bytes: no rule can resolve it (left for attention).
    with incident.source.open("ab") as stream:
        stream.write(b"later edit")
    memo = tmp_path / "cache" / RECOVERY_MEMO_FILE_NAME
    judged = _count_calls(monkeypatch, artwork_recovery, "roll_forward_artwork_apply")
    session_factory = incident.store._session_factory
    events_before = len(incident.store.list_events(incident.operation_id))

    first = recover_media_transactions(session_factory, memo_path=memo)
    second = recover_media_transactions(session_factory, memo_path=memo)

    assert (first.judged, first.judgments_remembered) == (1, 0)
    assert (second.judged, second.judgments_remembered) == (0, 1)
    assert judged == [incident.operation_id]  # the second start did not judge it again
    assert len(incident.store.list_events(incident.operation_id)) == events_before
    document = json.loads(memo.read_text(encoding="utf-8"))
    assert list(document["entries"]) == [f"artwork:{incident.operation_id}"]
    assert str(incident.source) not in memo.read_text(encoding="utf-8")  # no paths stored

    # The file changes again: judged again (and remembered again).
    with incident.source.open("ab") as stream:
        stream.write(b"!")
    third = recover_media_transactions(session_factory, memo_path=memo)
    assert (third.judged, third.judgments_remembered) == (1, 0)
    assert judged == [incident.operation_id] * 2
    # Without a memo (History > Reconcile, tests) every entry is judged as before.
    recover_media_transactions(session_factory)
    assert len(judged) == 3


def test_a_resolvable_entry_is_never_held_back_by_the_memo(tmp_path: Path) -> None:
    incident = _cover_incident(tmp_path)
    written = incident.source.read_bytes()
    incident.source.write_bytes(written + b"x")
    memo = tmp_path / RECOVERY_MEMO_FILE_NAME
    session_factory = incident.store._session_factory
    assert recover_media_transactions(session_factory, memo_path=memo).judged == 1

    # The exact written bytes are back (as a promotion would leave them): the fingerprint
    # changed, so it is judged and rolled forward.
    incident.source.write_bytes(written)
    summary = recover_media_transactions(session_factory, memo_path=memo)

    assert summary.artwork_rolled_forward == 1 and summary.judgments_remembered == 0
    assert json.loads(memo.read_text(encoding="utf-8"))["entries"] == {}


def test_a_judged_file_apply_is_skipped_until_its_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, store, operation_id, _manifest = _file_incident(tmp_path)
    _retitle(source, "Somebody Else's Edit")
    memo = tmp_path / RECOVERY_MEMO_FILE_NAME
    judged = _count_calls(monkeypatch, file_recovery, "roll_forward_file_apply")
    session_factory = store._session_factory

    first = recover_media_transactions(session_factory, memo_path=memo)
    second = recover_media_transactions(session_factory, memo_path=memo)

    assert (first.judged, second.judged, second.judgments_remembered) == (1, 0, 1)
    assert judged == [operation_id]
    _retitle(source, "Yet Another Edit")
    assert recover_media_transactions(session_factory, memo_path=memo).judged == 1
    assert judged == [operation_id] * 2


def test_old_or_foreign_memos_are_ignored(tmp_path: Path) -> None:
    incident = _cover_incident(tmp_path)
    with incident.source.open("ab") as stream:
        stream.write(b"later edit")
    memo_path = tmp_path / RECOVERY_MEMO_FILE_NAME
    session_factory = incident.store._session_factory
    recover_media_transactions(session_factory, memo_path=memo_path)
    document = json.loads(memo_path.read_text(encoding="utf-8"))

    # Judged more than MAX_AGE ago: judged again.
    key = f"artwork:{incident.operation_id}"
    document["entries"][key]["judged_at"] = (
        datetime.now(UTC) - MAX_AGE - timedelta(hours=1)
    ).isoformat()
    memo_path.write_text(json.dumps(document), encoding="utf-8")
    assert recover_media_transactions(session_factory, memo_path=memo_path).judged == 1
    # Other recovery rules (another version of the modules): judged again.
    document = json.loads(memo_path.read_text(encoding="utf-8"))
    document["rules"] = "0" * 64
    memo_path.write_text(json.dumps(document), encoding="utf-8")
    assert recover_media_transactions(session_factory, memo_path=memo_path).judged == 1
    # Unreadable: ignored.
    memo_path.write_text("{not json", encoding="utf-8")
    assert recover_media_transactions(session_factory, memo_path=memo_path).judged == 1
    assert recover_media_transactions(session_factory, memo_path=memo_path).judged == 0


def test_the_fingerprint_follows_the_journal_and_every_journaled_file(tmp_path: Path) -> None:
    source = tmp_path / "song.mp3"
    source.write_bytes(b"one")
    staged = tmp_path / ".song.stage"

    class Event:
        def __init__(self, sequence: int, event_type: str, payload: dict[str, Any]) -> None:
            self.sequence = sequence
            self.event_type = event_type
            self.payload = payload

    manifest = json.dumps({"source": {"path": str(source)}, "staging_path": str(staged)})
    events = [
        Event(1, "INTENT_RECORDED", {"manifest_document": manifest, "library_root": "C:\\"}),
        Event(2, "RECOVERY_REQUIRED", {"source_path": str(source), "target_relative_path": "x"}),
    ]
    memo = RecoveryMemo(None, rules="r")
    first = memo.fingerprint(events)
    assert memo.fingerprint(events) == first
    assert journaled_paths(event.payload for event in events) == sorted([str(source), str(staged)])

    staged.write_bytes(b"partial")  # a file appears
    assert memo.fingerprint(events) != first
    second = memo.fingerprint(events)
    stat = source.stat()
    # A write promotes a new file with the old modification time put back (as BeatNeat
    # does): same size and time, but another file ID / creation time, so it is seen.
    replacement = tmp_path / "replacement.tmp"
    replacement.write_bytes(b"two")
    os.replace(replacement, source)
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert source.stat().st_size == stat.st_size
    assert memo.fingerprint(events) != second
    safety = tmp_path / "safety.mp3"  # an Undo's copy of the applied song
    undo = [Event(1, "RECOVERY_REQUIRED", {"undo_safety": str(safety)})]
    missing = memo.fingerprint(undo)
    safety.write_bytes(b"applied")
    assert memo.fingerprint(undo) != missing
    events.append(Event(3, "RECOVERY_CLEANUP_INTENT", {}))
    assert memo.fingerprint(events) != memo.fingerprint(events[:2])
    assert RecoveryMemo(None, rules="other").fingerprint(events) != memo.fingerprint(events)
