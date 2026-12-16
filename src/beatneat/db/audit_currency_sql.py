"""The SQL form of ``domain/audit_currency`` (0.8.63): whether a saved verdict is today's.

The Library filters, Review's damaged sources, Home's count and the "check these again" job
select in SQL, so they use :func:`audit_current_expression`, which mirrors
``audit_version_current`` step by step with the same constants (a parity test,
``tests/unit/db/test_v0863_audit_currency_sql.py``, compares both on many rows). Every branch is
written so that a NULL column never makes the result NULL: the expression is always true or false.
It uses no expanding ``IN`` parameter, so a select that holds it compiles to plain positional SQL
(``application/library_statistics`` materializes its rows that way).
"""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import and_, case, func, literal, or_
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audit_currency import (
    AUDIT_VERSION,
    AUDITED_STATES,
    HEADER_CAUSED_CODES,
    MP4_STRUCTURE_CODE,
    OUTDATED_STATE,
    V4_AUDIT_VERSION,
    V5_AUDIT_VERSION,
    V6_AUDIT_VERSION,
    V7_AUDIT_VERSION,
    V8_AUDIT_VERSION,
    V9_JUDGED_CODES,
)
from beatneat.domain.duration import (
    HEADER_DURATION_ABSOLUTE_TOLERANCE_SECONDS,
    HEADER_DURATION_RELATIVE_TOLERANCE,
)
from beatneat.domain.unreadable_audio import FINDING_KINDS

_AUDITED: Final = tuple(sorted(AUDITED_STATES))


def _one_of(value: Any, choices: tuple[str, ...]) -> ColumnElement[bool]:
    """``value`` equals one of ``choices`` (equalities, not an expanding IN parameter)."""

    return or_(*(value == choice for choice in choices))


def _unreliable(header: Any, decoded: Any) -> ColumnElement[bool]:
    """``domain/duration.header_duration_is_unreliable`` (False when either length is NULL)."""

    delta = func.abs(header - decoded)
    return and_(
        header.is_not(None),
        decoded.is_not(None),
        header > 0,
        decoded > 0,
        delta > HEADER_DURATION_ABSOLUTE_TOLERANCE_SECONDS,
        delta > decoded * HEADER_DURATION_RELATIVE_TOLERANCE,
    )


def audit_current_expression(model: Any = InventoryRecordModel) -> ColumnElement[bool]:
    """Whether today's audit stands behind the row's saved verdict (``audit_version_current``;
    rows never audited are judged too, so callers combine it with the state)."""

    findings = func.coalesce(model.audio_integrity_findings, "")
    version = func.coalesce(model.audio_integrity_version, "")
    kind = func.coalesce(model.fingerprint_failure_kind, "")
    estimate = model.header_duration_seconds
    duration = model.duration_seconds
    decoded = model.fingerprint_duration_seconds

    def has(fragment: str) -> ColumnElement[bool]:
        return func.instr(findings, fragment) > 0

    def quoted(code: str) -> ColumnElement[bool]:
        return has(f'"{code}"')

    kind_missing = or_(*(and_(kind == value, ~quoted(value)) for value in sorted(FINDING_KINDS)))
    header_affected = or_(
        _unreliable(estimate, duration), *(quoted(code) for code in HEADER_CAUSED_CODES)
    )
    mismatch = and_(
        duration.is_not(None),
        decoded.is_not(None),
        duration > 0,
        decoded > duration,
        _unreliable(duration, decoded),
        or_(estimate.is_(None), _unreliable(estimate, decoded)),
    )
    older = or_(version == V5_AUDIT_VERSION, and_(version == V4_AUDIT_VERSION, estimate.is_(None)))
    current = case(
        (kind_missing, literal(0)),
        (version == AUDIT_VERSION, literal(1)),
        (or_(*(quoted(code) for code in V9_JUDGED_CODES)), literal(0)),
        (header_affected, literal(0)),
        (_one_of(version, (V8_AUDIT_VERSION, V7_AUDIT_VERSION)), literal(1)),
        (and_(version == V6_AUDIT_VERSION, has(MP4_STRUCTURE_CODE)), literal(0)),
        (version == V6_AUDIT_VERSION, literal(1)),
        (has(MP4_STRUCTURE_CODE), literal(0)),
        (and_(older, ~mismatch), literal(1)),
        else_=literal(0),
    )
    return current == 1


def outdated_audit_expression(model: Any = InventoryRecordModel) -> ColumnElement[bool]:
    """A saved verdict (pass, attention or fail) today's audit does not stand behind."""

    return and_(_one_of(model.audio_integrity_state, _AUDITED), ~audit_current_expression(model))


def current_audit_expression(model: Any = InventoryRecordModel) -> ColumnElement[bool]:
    """A saved verdict today's audit stands behind (the Library's integrity filters)."""

    return and_(_one_of(model.audio_integrity_state, _AUDITED), audit_current_expression(model))


def effective_state_expression(model: Any = InventoryRecordModel) -> ColumnElement[str]:
    """``domain/audit_currency.effective_integrity_state`` in SQL."""

    return case(
        (outdated_audit_expression(model), literal(OUTDATED_STATE)),
        else_=model.audio_integrity_state,
    )


__all__ = [
    "audit_current_expression",
    "current_audit_expression",
    "effective_state_expression",
    "outdated_audit_expression",
]
