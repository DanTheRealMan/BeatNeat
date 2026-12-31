"""SQLite indexes for the exact spelling counts used by small Review reads."""

from __future__ import annotations

import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Final
from weakref import WeakKeyDictionary

from sqlalchemy import Connection, Engine, bindparam, text
from sqlalchemy.orm import Session

from beatneat.domain.album_title import album_title_key
from beatneat.domain.artist_names import (
    artist_spelling_key,
    clean_spelling,
    has_lookalikes,
    is_multi_valued,
    loose_spelling_key,
)

_LIVE: Final = "status NOT IN ('unavailable', 'error')"
# Bump this when the normalized spelling rules change. The Unicode version also
# changes the stored stamp, including when a different Python build opens the library.
SPELLING_RULES_VERSION: Final = 1
SPELLING_RULES_STAMP: Final = f"{SPELLING_RULES_VERSION}:{unicodedata.unidata_version}"
_ARTIST_KEY: Final = f"mp3_cleaner_review_artist_spelling_v{SPELLING_RULES_VERSION}"
_LOOSE_KEY: Final = f"mp3_cleaner_review_artist_loose_v{SPELLING_RULES_VERSION}"
_ALBUM_KEY: Final = f"mp3_cleaner_review_album_spelling_v{SPELLING_RULES_VERSION}"


@dataclass(frozen=True, slots=True)
class SpellingIndex:
    name: str
    column: str
    function: str
    values: tuple[str, ...]

    @property
    def create_sql(self) -> str:
        expression = f"{self.function}({self.column}), " + ", ".join(self.values)
        return f"CREATE INDEX {self.name} ON inventory_records ({expression}) WHERE {_LIVE}"

    def grouped_sql(self, *, indexed: bool = True, library: str = "1") -> str:
        """``library``: which rows vote (``inventory_scope.library_sql``)."""

        access = f"INDEXED BY {self.name}" if indexed else "NOT INDEXED"
        columns = ", ".join(self.values)
        # Only the fixed schema descriptors below supply SQL identifiers. The key is bound.
        return (
            f"SELECT {columns}, COUNT(*) FROM inventory_records {access} "  # nosec B608
            f"WHERE {_LIVE} AND {self.function}({self.column}) = :key AND {library} "
            f"GROUP BY {columns}"
        )

    def grouped_keys_sql(self, library: str = "1") -> str:
        """``library`` as above, for the rows ``item``."""

        columns = ", ".join(f"item.{column}" for column in self.values)
        # These SQL identifiers come from this module; requested keys are parameters.
        return (
            f"SELECT wanted.value, {columns}, COUNT(*) "  # nosec B608
            "FROM json_each(:keys) AS wanted "
            f"CROSS JOIN inventory_records AS item INDEXED BY {self.name} "
            f"ON {self.function}(item.{self.column}) = wanted.value "
            f"WHERE {_LIVE} AND {library} GROUP BY wanted.value, {columns}"
        )

    def whole_grouping_sql(self, *, indexed: bool) -> str:
        source = f"INDEXED BY {self.name}" if indexed else "NOT INDEXED"
        keys = ", ".join((f"{self.function}({self.column})", *self.values))
        return (
            f"SELECT {keys}, count(*) FROM inventory_records {source} "  # nosec B608
            f"WHERE {_LIVE} GROUP BY {keys} ORDER BY {keys}"
        )


ARTIST_INDEX: Final = SpellingIndex("ix_review_spelling_artist", "artist", _ARTIST_KEY, ("artist",))
ALBUM_ARTIST_INDEX: Final = SpellingIndex(
    "ix_review_spelling_album_artist", "album_artist", _ARTIST_KEY, ("album_artist",)
)
LOOSE_ARTIST_INDEX: Final = SpellingIndex(
    "ix_review_spelling_artist_loose", "artist", _LOOSE_KEY, ("artist",)
)
LOOSE_ALBUM_ARTIST_INDEX: Final = SpellingIndex(
    "ix_review_spelling_album_artist_loose", "album_artist", _LOOSE_KEY, ("album_artist",)
)
ALBUM_INDEX: Final = SpellingIndex(
    "ix_review_spelling_album", "album", _ALBUM_KEY, ("album", "album_artist")
)
SPELLING_INDEXES: Final = (
    ARTIST_INDEX,
    ALBUM_ARTIST_INDEX,
    LOOSE_ARTIST_INDEX,
    LOOSE_ALBUM_ARTIST_INDEX,
    ALBUM_INDEX,
)


@lru_cache(maxsize=8192)
def _credit_keys(value: str) -> tuple[str, str]:
    spelling = clean_spelling(value)
    if not spelling or is_multi_valued(spelling) or has_lookalikes(spelling):
        return "", ""
    exact = artist_spelling_key(spelling)
    return exact, loose_spelling_key(spelling) if exact else ""


@lru_cache(maxsize=8192)
def _album_key(value: str | None) -> str:
    return album_title_key(clean_spelling(value))


def register_spelling_index_functions(connection: Any) -> None:
    """Register the deterministic functions for reads and SQLite's transactional index updates."""

    # The old names remain readable while the writer transaction replaces their indexes.
    for version in range(1, SPELLING_RULES_VERSION + 1):
        connection.create_function(
            f"mp3_cleaner_review_artist_spelling_v{version}",
            1,
            lambda value: _credit_keys(value)[0] if isinstance(value, str) else "",
            deterministic=True,
        )
        connection.create_function(
            f"mp3_cleaner_review_artist_loose_v{version}",
            1,
            lambda value: _credit_keys(value)[1] if isinstance(value, str) else "",
            deterministic=True,
        )
        connection.create_function(
            f"mp3_cleaner_review_album_spelling_v{version}",
            1,
            lambda value: _album_key(value) if isinstance(value, str) else "",
            deterministic=True,
        )


# Per database, the schema version the answer below was found at.
_AVAILABLE: WeakKeyDictionary[Engine, tuple[int, bool]] = WeakKeyDictionary()


def spelling_indexes_available(session: Session) -> bool:
    """Whether the database has every spelling index. SQLite counts each change of the schema,
    so the answer is looked up again only after one (every Review page asks). Inside a write it is
    always looked up: a write that is taken back takes the count back too."""

    bind = session.get_bind()
    connection = session.connection()
    writes = getattr(connection.connection.dbapi_connection, "in_transaction", True)
    if writes or not isinstance(bind, Engine):
        return _find_spelling_indexes(session)
    version = int(connection.exec_driver_sql("PRAGMA schema_version").scalar_one())
    known = _AVAILABLE.get(bind)
    if known is not None and known[0] == version:
        return known[1]
    found = _find_spelling_indexes(session)
    _AVAILABLE[bind] = version, found
    return found


def _find_spelling_indexes(session: Session) -> bool:
    names = tuple(index.name for index in SPELLING_INDEXES)
    statement = text(
        "SELECT count(*) FROM sqlite_schema WHERE type='index' AND name IN :names"
    ).bindparams(bindparam("names", expanding=True))
    found: object = session.scalar(statement, {"names": names})
    return found == len(names)


def _grouping_matches(connection: Connection, index: SpellingIndex) -> bool:
    indexed = connection.exec_driver_sql(index.whole_grouping_sql(indexed=True)).all()
    fresh = connection.exec_driver_sql(index.whole_grouping_sql(indexed=False)).all()
    return indexed == fresh


def spelling_rules_state_available(connection: Connection) -> bool:
    return bool(
        connection.exec_driver_sql(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'review_spelling_rules'"
        ).scalar()
    )


def _present_indexes(connection: Connection) -> tuple[bool, bool, set[str]]:
    """Whether the rules are recorded, whether they are today's, and the indexes that exist."""
    has_stamp = spelling_rules_state_available(connection)
    stamp = (
        connection.exec_driver_sql(
            "SELECT rules_stamp FROM review_spelling_rules WHERE id = 1"
        ).scalar()
        if has_stamp
        else SPELLING_RULES_STAMP
    )
    existing = set(
        connection.exec_driver_sql(
            "SELECT name FROM sqlite_schema WHERE type = 'index' AND tbl_name = 'inventory_records'"
        ).scalars()
    )
    return has_stamp, stamp == SPELLING_RULES_STAMP, existing


def mismatched_spelling_indexes(connection: Connection) -> tuple[str, ...]:
    """The indexes that are missing, follow older rules or hold other spelling groups than the
    Library does. A read: :func:`rebuild_spelling_indexes` changes them."""
    _has_stamp, current, existing = _present_indexes(connection)
    return tuple(
        index.name
        for index in SPELLING_INDEXES
        if not current or index.name not in existing or not _grouping_matches(connection, index)
    )


def rebuild_spelling_indexes(connection: Connection, names: Collection[str]) -> tuple[str, ...]:
    """Rebuild these indexes under writer authority; all of them when the rules changed."""
    has_stamp, current, existing = _present_indexes(connection)
    rebuilt = []
    for index in SPELLING_INDEXES:
        if current and index.name not in names:
            continue
        if current and index.name in existing:
            connection.exec_driver_sql(f"REINDEX {index.name}")
        else:
            connection.exec_driver_sql(f"DROP INDEX IF EXISTS {index.name}")
            connection.exec_driver_sql(index.create_sql)
        if not _grouping_matches(connection, index):
            raise RuntimeError("The Review spelling index did not match its inventory.")
        rebuilt.append(index.name)
    if has_stamp and not current:
        connection.exec_driver_sql(
            "INSERT INTO review_spelling_rules (id, rules_stamp) VALUES (1, ?) "
            "ON CONFLICT (id) DO UPDATE SET rules_stamp = excluded.rules_stamp",
            (SPELLING_RULES_STAMP,),
        )
    if rebuilt:
        connection.exec_driver_sql(
            "UPDATE data_generations SET generation = generation + 1 WHERE name = 'inventory'"
        )
    return tuple(rebuilt)


def rebuild_mismatched_spelling_indexes(connection: Connection) -> tuple[str, ...]:
    """Compare all spelling groups and rebuild differences under writer authority."""
    return rebuild_spelling_indexes(connection, mismatched_spelling_indexes(connection))
