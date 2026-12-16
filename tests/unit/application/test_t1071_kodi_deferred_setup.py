"""A deferred setup check must reach the real conflict before a settlement trial begins."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_sidecar_settlements import CURRENT, conflict

from beatneat.application import volume_reachability
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.db.pending_file_recovery import pending_recoveries


@pytest.mark.parametrize("undo", [False, True], ids=["write", "undo"])
def test_conflict_setup_rechecks_an_explicitly_deferred_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        store = AlbumCoverTransactions(factory).store
        target = track.parent / "folder.jpg"
        real_probe = volume_reachability.volume_answers
        withheld = False
        retries = []

        def unavailable_once(root: Path, *, timeout: float, refusal: bool = False) -> bool:
            nonlocal withheld
            if root == track.parent:
                assert refusal
                if not withheld:
                    withheld = True
                    return False
                (pending,) = pending_recoveries(factory)
                head = store.transaction(pending.operation_id)[-1]
                assert head.phase == ("UNDO_PREPARED" if undo else "PREPARED")
                assert head.sequence == pending.event_sequence
                assert pending.family == "album_cover" and pending.volumes
                assert target.read_bytes() == CURRENT
                retries.append(pending.operation_id)
            return real_probe(root, timeout=timeout, refusal=refusal)

        monkeypatch.setattr(volume_reachability, "volume_answers", unavailable_once)
        op, plan = conflict(service, track, device, monkeypatch, undo=undo)
        assert retries == [op]
        assert store.transaction(op)[-1].phase == "RECOVERY_REQUIRED"
        assert not pending_recoveries(factory)
        assert plan.target.read_bytes() == CURRENT
