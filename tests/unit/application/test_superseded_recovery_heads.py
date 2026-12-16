"""Resolved history must not compete with the open recovery list."""

import json

from sqlalchemy import text
from tests.unit.db.test_v0836jx_journal_lookup_columns_migration import (
    _decision,
    _raw_file_event,
    _seed_review_approval,
    _valid_payload,
)

from beatneat.application import file_recovery
from beatneat.application.pending_file_recovery import waiting_entries
from beatneat.application.recovery_memo import RecoveryMemo
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def test_293_superseded_heads_do_not_enter_recovery_or_touch_the_music(tmp_path, monkeypatch):
    engine = create_database(tmp_path / "synthetic.sqlite3")
    try:
        factory = create_session_factory(engine)
        store = FileTransactionEventStore(factory)
        payloads = [
            _valid_payload(decision_id=_decision(i), candidate_id=f"candidate-{i}")
            for i in range(1, 294)
        ]
        for payload in payloads:
            _seed_review_approval(engine, payload)
        with engine.begin() as db:
            for index, payload in enumerate(payloads, start=1):
                for step, kind in enumerate(
                    (
                        "INTENT_RECORDED",
                        "RECOVERY_REQUIRED",
                        "RECOVERY_INTENT",
                        "RECOVERY_REQUIRED",
                    ),
                    start=1,
                ):
                    body = dict(payload)
                    if step == 4:
                        body["recovery_resolution"] = "superseded"
                    _raw_file_event(
                        db,
                        operation_id=f"{index:032x}",
                        index=step,
                        event_type=kind,
                        document=json.dumps(body, sort_keys=True, separators=(",", ":")),
                        columns=True,
                        compress=bool(index % 2),
                    )

        def unexpected(*args, **kwargs):
            raise AssertionError("no file reads or rechecks for a superseded receipt")

        monkeypatch.setattr(file_recovery, "_identity", unexpected)
        monkeypatch.setattr(file_recovery, "_recheck_required", unexpected)
        memo = RecoveryMemo(tmp_path / "memo.json")
        monkeypatch.setattr(memo, "_state", unexpected)
        result = file_recovery.recover_file_transactions(store, memo=memo)
        assert result.examined == 0 and not result.failed and memo.judged == 0
        assert waiting_entries(factory) == []
        with factory() as session:
            assert session.scalar(text("SELECT count(*) FROM file_transaction_events")) == 293 * 4
            # Exercise the SQL filter on both storage forms, even if compression defaults change.
            assert session.execute(
                text(
                    "SELECT count(payload_compressed), count(payload_document) "
                    "FROM file_transaction_events WHERE event_index = 4"
                )
            ).one() == (147, 146)
        # Exclude them in SQL, before decoding the 293 heads or applying the page limit.
        assert store.list_attention(limit=1) == ()
    finally:
        engine.dispose()
