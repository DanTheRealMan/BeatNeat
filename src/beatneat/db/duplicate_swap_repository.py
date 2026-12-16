"""The reviewed list of the duplicates re-audit's swap proposals (0.8.36 part DQ, migration 0095).

``automation/duplicate_reaudit`` records each actionable re-audit item as a proposal
(``library.duplicates.reaudit.propose``), a reviewer approves or rejects it
(``library.duplicates.reaudit.decide``), and the execute carries out only approved proposals
whose plan is unchanged. The rules of the states:

* a new item is ``proposed``;
* proposing again leaves an ``applied`` proposal as it is; a proposal whose plan
  (``authority_digest``) is unchanged keeps its state and gets the new document; one whose plan
  changed goes back to ``proposed`` (its decision was about another plan);
* a ``proposed`` or ``approved`` proposal that a full propose no longer finds actionable becomes
  ``stale``;
* ``approve`` takes a ``proposed``, ``rejected`` or ``failed`` proposal; ``reject`` a ``proposed``,
  ``approved`` or ``failed`` one; ``reopen`` sends a ``rejected`` one back to ``proposed``; an
  ``applied`` or ``stale`` proposal takes no decision.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.domain.duplicate_copies import FORMAT_CLASS_SETTING

TABLE: Final = "duplicate_swap_proposals"
STATES: Final[tuple[str, ...]] = ("proposed", "approved", "rejected", "applied", "failed", "stale")
DECISIONS: Final[Mapping[str, tuple[frozenset[str], str]]] = {
    "approve": (frozenset({"proposed", "rejected", "failed"}), "approved"),
    "reject": (frozenset({"proposed", "approved", "failed"}), "rejected"),
    "reopen": (frozenset({"rejected"}), "proposed"),
}
MAX_NOTE: Final = 2000
_CHUNK: Final = 500
_PATTERN: Final = (
    "COALESCE(CASE WHEN json_valid(document) THEN json_extract(document, '$.pattern') END, "
    "'unclassified')"
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class SwapProposal:
    """One proposal of the reviewed list."""

    key: str
    verdict: str
    state: str
    authority_digest: str
    document: Mapping[str, Any]
    proposed_at: str
    decided_at: str | None = None
    applied_at: str | None = None
    apply_run_id: str | None = None
    note: str | None = None

    def summary(self) -> dict[str, Any]:
        summary = {
            "key": self.key,
            "verdict": self.verdict,
            "state": self.state,
            "proposed_at": self.proposed_at,
            "decided_at": self.decided_at,
            "applied_at": self.applied_at,
            "apply_run_id": self.apply_run_id,
            "note": self.note,
            "pattern": self.document.get("pattern") or "unclassified",
            **{
                name: self.document.get(name)
                # 0.8.59: restore_notes says a swap restores from a backup copy.
                for name in (
                    "reason",
                    "keep",
                    "recycle",
                    "repairs",
                    "kind",
                    "groups",
                    "restore_notes",
                )
                if name in self.document
            },
        }
        # Proposals saved before the wording change may still have an active approval.
        # Translate the two app-written suffixes when reading them, leaving the receipt alone.
        if isinstance(reason := summary.get("reason"), str):
            summary["reason"] = reason.replace(
                " (the best copy of its format class, duplicate_copies_keep_per_format_class)",
                f" (the best copy of its format class under your {FORMAT_CLASS_SETTING} setting)",
            ).replace(
                " (duplicate_copies_keep_per_format_class).",
                f" under your {FORMAT_CLASS_SETTING} setting.",
            )
        return summary


@dataclass(frozen=True, slots=True)
class ProposedItem:
    """What a propose records for one actionable item."""

    key: str
    verdict: str
    authority_digest: str
    document: Mapping[str, Any]


_COLUMNS: Final = (
    "proposal_key, verdict, state, authority_digest, document, proposed_at, decided_at, "
    "applied_at, apply_run_id, note"
)


def _row(row: Sequence[Any]) -> SwapProposal:
    try:
        document = json.loads(str(row[4]))
    except (TypeError, ValueError):
        document = {}
    return SwapProposal(
        key=str(row[0]),
        verdict=str(row[1]),
        state=str(row[2]),
        authority_digest=str(row[3]),
        document=document if isinstance(document, dict) else {},
        proposed_at=str(row[5]),
        decided_at=None if row[6] is None else str(row[6]),
        applied_at=None if row[7] is None else str(row[7]),
        apply_run_id=None if row[8] is None else str(row[8]),
        note=None if row[9] is None else str(row[9]),
    )


def _note(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    return cleaned[:MAX_NOTE] or None


class SwapProposalStore:
    """Read and change the reviewed list."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def get_many(self, keys: Iterable[str]) -> dict[str, SwapProposal]:
        wanted = sorted(set(keys))
        found: dict[str, SwapProposal] = {}
        statement = text(
            f"SELECT {_COLUMNS} FROM {TABLE} WHERE proposal_key IN :keys"  # nosec B608 # fixed names
        ).bindparams(bindparam("keys", expanding=True))
        with self._session_factory() as session:
            for start in range(0, len(wanted), _CHUNK):
                for row in session.execute(statement, {"keys": wanted[start : start + _CHUNK]}):
                    proposal = _row(row)
                    found[proposal.key] = proposal
        return found

    def listing(
        self,
        *,
        states: Sequence[str] | None = None,
        verdicts: Sequence[str] | None = None,
        pattern: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[SwapProposal], int]:
        """Proposals of these states and verdicts (all when None), oldest first, and the
        total."""

        clauses: list[str] = []
        parameters: dict[str, Any] = {"limit": int(limit), "offset": int(offset)}
        if states:
            clauses.append("state IN :states")
            parameters["states"] = list(states)
        if verdicts:
            clauses.append("verdict IN :verdicts")
            parameters["verdicts"] = list(verdicts)
        if pattern is not None:
            clauses.append(f"{_PATTERN} = :pattern")
            parameters["pattern"] = pattern
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        listing = text(
            f"SELECT {_COLUMNS} FROM {TABLE}{where} "  # nosec B608 # fixed names and clauses
            "ORDER BY proposed_at, proposal_key LIMIT :limit OFFSET :offset"
        )
        total = text(f"SELECT count(*) FROM {TABLE}{where}")  # nosec B608 # fixed names
        for name in ("states", "verdicts"):
            if name in parameters:
                listing = listing.bindparams(bindparam(name, expanding=True))
                total = total.bindparams(bindparam(name, expanding=True))
        with self._session_factory() as session:
            rows = [_row(row) for row in session.execute(listing, parameters)]
            count = int(
                session.execute(
                    total, {k: v for k, v in parameters.items() if k not in {"limit", "offset"}}
                ).scalar_one()
            )
        return rows, count

    def pattern_counts(
        self, *, states: Sequence[str] | None, verdicts: Sequence[str] | None
    ) -> dict[str, int]:
        """Count every matching proposal by the evidence that decided its re-audit."""
        conditions = []
        parameters = {}
        if states:
            conditions.append("state IN :states")
            parameters["states"] = list(states)
        if verdicts:
            conditions.append("verdict IN :verdicts")
            parameters["verdicts"] = list(verdicts)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        statement = text(
            f"SELECT {_PATTERN}, count(*) FROM {TABLE}{where} GROUP BY 1"  # nosec B608
        )
        for name in parameters:
            statement = statement.bindparams(bindparam(name, expanding=True))
        with self._session_factory() as session:
            return {
                str(pattern): int(count)
                for pattern, count in session.execute(statement, parameters)
            }

    def counts(self) -> dict[str, dict[str, int]]:
        """Proposals by state, then by verdict."""

        found: dict[str, dict[str, int]] = {}
        with self._session_factory() as session:
            for state, verdict, count in session.execute(
                text(f"SELECT state, verdict, count(*) FROM {TABLE} GROUP BY state, verdict")  # nosec B608 # fixed names
            ):
                found.setdefault(str(state), {})[str(verdict)] = int(count)
        return found

    def record(self, items: Sequence[ProposedItem]) -> dict[str, int]:
        """Record a propose's actionable items (see the module's rules)."""

        outcome = {"new": 0, "unchanged": 0, "reopened": 0, "applied_left": 0}
        if not items:
            return outcome
        existing = self.get_many(item.key for item in items)
        now = _now()
        with self._session_factory.begin() as session:
            for item in items:
                document = json.dumps(
                    item.document, ensure_ascii=False, sort_keys=True, default=str
                )
                before = existing.get(item.key)
                if before is None:
                    session.execute(
                        text(
                            f"INSERT INTO {TABLE} (proposal_key, verdict, state, "  # nosec B608 # fixed names
                            "authority_digest, document, proposed_at) VALUES (:key, :verdict, "
                            "'proposed', :digest, :document, :now)"
                        ),
                        {
                            "key": item.key,
                            "verdict": item.verdict,
                            "digest": item.authority_digest,
                            "document": document,
                            "now": now,
                        },
                    )
                    outcome["new"] += 1
                    continue
                if before.state == "applied":
                    outcome["applied_left"] += 1
                    continue
                if before.authority_digest == item.authority_digest and before.state != "stale":
                    session.execute(
                        text(
                            f"UPDATE {TABLE} SET document = :document, verdict = :verdict "  # nosec B608 # fixed names
                            "WHERE proposal_key = :key"
                        ),
                        {"key": item.key, "verdict": item.verdict, "document": document},
                    )
                    outcome["unchanged"] += 1
                    continue
                session.execute(
                    text(
                        f"UPDATE {TABLE} SET verdict = :verdict, state = 'proposed', "  # nosec B608 # fixed names
                        "authority_digest = :digest, document = :document, proposed_at = :now, "
                        "decided_at = NULL, note = :note WHERE proposal_key = :key"
                    ),
                    {
                        "key": item.key,
                        "verdict": item.verdict,
                        "digest": item.authority_digest,
                        "document": document,
                        "now": now,
                        "note": "Proposed again: the plan changed since the earlier proposal."
                        if before.state != "proposed"
                        else before.note,
                    },
                )
                outcome["reopened"] += 1
        return outcome

    def mark_stale(self, keys: Iterable[str]) -> int:
        """Proposed or approved proposals a full propose no longer finds actionable."""

        wanted = sorted(set(keys))
        if not wanted:
            return 0
        changed = 0
        statement = text(
            f"UPDATE {TABLE} SET state = 'stale', note = :note "  # nosec B608 # fixed names
            "WHERE proposal_key IN :keys AND state IN ('proposed', 'approved')"
        ).bindparams(bindparam("keys", expanding=True))
        with self._session_factory.begin() as session:
            for start in range(0, len(wanted), _CHUNK):
                result = session.execute(
                    statement,
                    {
                        "keys": wanted[start : start + _CHUNK],
                        "note": "The re-audit no longer finds this swap actionable.",
                    },
                )
                changed += int(getattr(result, "rowcount", 0) or 0)
        return changed

    def active_keys(self) -> set[str]:
        """The keys of proposed and approved proposals."""

        with self._session_factory() as session:
            return {
                str(row[0])
                for row in session.execute(
                    text(
                        f"SELECT proposal_key FROM {TABLE} "  # nosec B608 # fixed names
                        "WHERE state IN ('proposed', 'approved')"
                    )
                )
            }

    def decide(
        self, keys: Sequence[str], decision: str, *, note: str | None = None
    ) -> dict[str, dict[str, Any]]:
        """Approve, reject or reopen proposals; each key's previous and new state, or why it was
        refused (``unknown``, ``not_allowed``)."""

        if decision not in DECISIONS:
            raise ValueError(f"Unknown decision {decision!r}; decisions: {', '.join(DECISIONS)}.")
        allowed, target = DECISIONS[decision]
        existing = self.get_many(keys)
        results: dict[str, dict[str, Any]] = {}
        now = _now()
        with self._session_factory.begin() as session:
            for key in dict.fromkeys(keys):
                before = existing.get(key)
                if before is None:
                    results[key] = {"outcome": "unknown"}
                    continue
                if before.state not in allowed:
                    results[key] = {"outcome": "not_allowed", "state": before.state}
                    continue
                session.execute(
                    text(
                        f"UPDATE {TABLE} SET state = :state, decided_at = :now, note = :note "  # nosec B608 # fixed names
                        "WHERE proposal_key = :key"
                    ),
                    {"state": target, "now": now, "note": _note(note), "key": key},
                )
                results[key] = {"outcome": "decided", "previous": before.state, "state": target}
        return results

    def confirm_exact(self, expected: Mapping[str, str]) -> None:
        """Record confirmation of the reviewed evidence, with no partial approval on a mismatch."""
        update = text(
            f"UPDATE {TABLE} SET state = 'approved', decided_at = :now, note = :note "  # nosec B608 # fixed table
            "WHERE proposal_key = :key AND authority_digest = :digest "
            "AND state IN ('proposed', 'approved', 'failed')"
        )
        now = _now()
        with self._session_factory.begin() as session:
            for key, digest in expected.items():
                result = session.execute(
                    update,
                    {
                        "key": key,
                        "digest": digest,
                        "now": now,
                        "note": "Confirmed in the exact swap preview.",
                    },
                )
                if getattr(result, "rowcount", 0) != 1:
                    raise ValueError(
                        "A swap proposal changed or gone from review. Find swaps and preview again."
                    )

    def finish(self, key: str, *, applied: bool, run_id: str, note: str | None = None) -> None:
        """An approved proposal the execute carried out (``applied``) or could not (``failed``)."""

        with self._session_factory.begin() as session:
            session.execute(
                text(
                    f"UPDATE {TABLE} SET state = :state, applied_at = :now, apply_run_id = :run, "  # nosec B608 # fixed names
                    "note = :note WHERE proposal_key = :key AND state = 'approved'"
                ),
                {
                    "state": "applied" if applied else "failed",
                    "now": _now(),
                    "run": run_id,
                    "note": _note(note),
                    "key": key,
                },
            )


__all__ = [
    "DECISIONS",
    "STATES",
    "TABLE",
    "ProposedItem",
    "SwapProposal",
    "SwapProposalStore",
]
