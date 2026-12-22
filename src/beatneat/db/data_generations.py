"""Change generations (0.8.15; migration ``0084_change_generations``).

``data_generations`` keeps one counter per kind of change, bumped by triggers in the writer's own
transaction whenever a watched table changes (see the migration): ``inventory``,
``identification``, ``cover_journal``, ``cover_facts`` and ``audio_quality``. A process that
remembers something it read (the Albums view's index and facts, the Duplicates comparison's
library read) keys it by the counters it depends on and reads again only when one moved.

**Read the counters before the data they guard.** A commit between the two then leaves newer data
under older counters, so the next call sees the counters moved and reads again; the reverse order
could keep older data under newer counters, a stale result. :func:`read_generations` is one read
of a tiny table (about 50 µs).

The separate writer counters added in 0197 advance once per saved batch, in the same transaction
as the rows they identify. Deleting and reinserting a result never reuses an older generation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

GENERATION_NAMES: Final = (
    "inventory",
    "identification",
    "cover_journal",
    "cover_facts",
    "audio_quality",
)
_SQL: Final = "SELECT name, generation FROM data_generations"

type Generations = tuple[tuple[str, int], ...]


def next_generation(session: Session, name: str) -> int:
    """Reserve a batch number or refuse to write if the counter is missing or exhausted."""
    if name not in ("decode_full_saves", "comparison_saves"):
        raise ValueError("Unknown writer counter.")
    number = session.execute(
        text("""
            UPDATE data_generations SET generation = generation + 1
            WHERE name = :name AND typeof(generation) = 'integer'
              AND generation >= 0 AND generation < 9223372036854775807
            RETURNING generation
        """),
        {"name": name},
    ).scalar_one_or_none()
    if not isinstance(number, int):
        raise RuntimeError("Cannot allocate a new result generation.")
    return number


def _rows(session: Session) -> list[Any]:
    connection = session.connection()
    driver = getattr(connection.connection, "driver_connection", None)
    if driver is None:  # pragma: no cover - every supported engine has one
        return list(session.execute(text(_SQL)))
    cursor = driver.cursor()
    try:
        cursor.execute(_SQL)
        return list(cursor.fetchall())
    finally:
        cursor.close()


def read_generations(
    factory: sessionmaker[Session], names: Iterable[str] = GENERATION_NAMES
) -> Generations | None:
    """The named counters, in the order asked; None when the database has no counters (a copy
    older than migration 0084, or a read that failed): the caller then remembers nothing."""

    try:
        with factory() as session:
            return read_session_generations(session, names)
    except Exception:
        return None


def read_session_generations(session: Session, names: Iterable[str]) -> Generations | None:
    """Read the counters in the same connection as the data they guard."""

    wanted = tuple(names)
    try:
        found: Mapping[str, int] = {str(name): int(value) for name, value in _rows(session)}
    except Exception:  # no table (an older copy), a locked or closed database: no caching
        return None
    if any(name not in found for name in wanted):
        return None
    return tuple((name, found[name]) for name in wanted)


__all__ = ["GENERATION_NAMES", "Generations", "next_generation", "read_generations"]
