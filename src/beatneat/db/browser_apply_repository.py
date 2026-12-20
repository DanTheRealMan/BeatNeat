"""Bound one-use browser Apply admission and explicit pre-dispatch continuation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from sqlalchemy import Connection, text

from .operation_run_repository import utc_now


@dataclass(frozen=True, slots=True)
class BrowserApplyScope:
    origin: str
    identity: str = field(repr=False)
    revision: int
    settings_sha256: str = field(repr=False)
    plan_sha256: str = field(repr=False)
    records: tuple[int, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class BrowserApplyConsent:
    scope: BrowserApplyScope
    dispatched: bool
    continued_by: str | None
    run_status: str
    # 0.8.62: the shared Cancel of an interrupted run (a cancelled record that claims it, see
    # automation/runs.py) ended it: its progress is discarded and it never continues.
    cancelled: bool = False

    @property
    def resumable(self) -> bool:
        return (
            self.run_status == "interrupted"
            and not self.dispatched
            and self.continued_by is None
            and not self.cancelled
        )


class BrowserApplyConsentRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def record(self, run_id: str, scope: BrowserApplyScope) -> None:
        self._connection.execute(
            text(
                "INSERT INTO browser_apply_consents "
                "(run_id, origin, identity, authorization_revision, settings_sha256, "
                "plan_sha256, records_json) "
                "VALUES (:run_id, :origin, :identity, :revision, :settings, :plan, :records)"
            ),
            {
                "run_id": run_id,
                "origin": scope.origin,
                "identity": scope.identity,
                "revision": scope.revision,
                "settings": scope.settings_sha256,
                "plan": scope.plan_sha256,
                "records": json.dumps(scope.records, separators=(",", ":")),
            },
        )

    def get(self, run_id: str) -> BrowserApplyConsent | None:
        row = self._connection.execute(
            text(
                "SELECT consent.*, run.status FROM browser_apply_consents AS consent "
                "JOIN operation_runs AS run USING (run_id) WHERE consent.run_id = :run_id"
            ),
            {"run_id": run_id},
        ).first()
        if row is None:
            return None
        return BrowserApplyConsent(
            BrowserApplyScope(
                row.origin,
                row.identity,
                row.authorization_revision,
                row.settings_sha256,
                row.plan_sha256,
                tuple(json.loads(row.records_json)),
            ),
            row.dispatched_at is not None,
            row.continued_by,
            row.status,
        )

    def can_continue(self, run_id: str) -> bool:
        consent = self.get(run_id)
        return consent is not None and consent.resumable

    def fence_dispatch(self, run_id: str) -> None:
        changed = self._connection.execute(
            text(
                "UPDATE browser_apply_consents SET dispatched_at = :now "
                "WHERE run_id = :run_id AND continued_by IS NULL AND dispatched_at IS NULL"
            ),
            {"run_id": run_id, "now": utc_now()},
        ).rowcount
        if changed != 1:
            raise ValueError("This browser Apply was already used or has no durable authorization.")

    def consume_for_continue(self, run_id: str, successor: str) -> None:
        changed = self._connection.execute(
            text(
                "UPDATE browser_apply_consents SET continued_by = :successor "
                "WHERE run_id = :run_id AND continued_by IS NULL AND dispatched_at IS NULL"
            ),
            {"run_id": run_id, "successor": successor},
        ).rowcount
        if changed != 1:
            raise ValueError("The interrupted Apply changed. Check desktop Activity.")
