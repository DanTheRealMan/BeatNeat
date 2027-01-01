"""Lossless compression of large stored documents (0.8.x, unreleased; part Z).

The database had grown past 21 GB, two thirds of it a few columns of JSON and fingerprint text:
the file and artwork transaction journals, the provider results and the provider cache, the
fingerprints, the review and artwork execution snapshots. This module stores such a value
compressed and gives back exactly the text that was stored, byte for byte.

**The stored form.** A value whose UTF-8 encoding is longer than :data:`THRESHOLD_BYTES` is stored
as a BLOB: the four-byte marker :data:`MARKER` (``MCZ`` and the format version 1) and the zlib
stream (standard library, level :data:`LEVEL`) of its UTF-8 bytes. zlib's own Adler-32 checksum
verifies every read. A shorter value, a value that would not get smaller, and every value written
while ``database_compression`` is ``off`` stay ordinary TEXT. SQLite keeps the two apart by their
storage class (TEXT or BLOB), so old rows and new rows read the same way and a column can be
converted gradually (``application/database_compression``).

**Reading.** :func:`decode` returns a TEXT value unchanged and a marked BLOB decompressed; any
other BLOB is refused (:class:`CompressedTextError`), never guessed at. The ORM columns use
:class:`CompressedText`, a ``TypeDecorator`` that compresses on write and decodes on read. SQL
that needs a document's content (``json_extract``, comparisons, the schema's guards and expression
indexes) wraps the column in the SQL function :data:`SQL_FUNCTION` (``mp3_cleaner_document``),
which every application connection registers (``db/engine.register_sqlite_validation_functions``).
:func:`stored_document` builds that call for SQLAlchemy expressions.

**What compressing never changes.** The decoded text equals the original exactly: the same
characters, the same JSON key order and spacing. The schema's append-only guards (migration
``0091_compressed_documents``) allow an UPDATE of a journal row only when every other column is
unchanged and the decoded text is byte-identical, so the database itself refuses any conversion
that would change a value.

**Adding a compressed column** (see the developer guide): give the model column the
:class:`CompressedText` type, add the column to :data:`COMPRESSED_COLUMNS`, wrap every SQL that
reads its content in :data:`SQL_FUNCTION`, and check its CHECK constraints, triggers and
expression indexes, which see the stored BLOB. ``tests/unit/db/test_v08xz_document_access.py``
names any SQL text that reads a compressed column without the function.
"""

from __future__ import annotations

import threading
import zlib
from collections.abc import Mapping
from functools import lru_cache
from typing import Any, Final

from sqlalchemy import Engine, Text, event, func
from sqlalchemy.engine import Dialect
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.types import TypeDecorator, TypeEngine

from beatneat.application import gui_yield

MARKER: Final = b"MCZ\x01"
"""The first four bytes of a compressed value: ``MCZ`` and the format version (1: zlib)."""

MARKER_SQL: Final = "X'4D435A01'"
""":data:`MARKER` as an SQL BLOB literal (the schema's CHECK constraints compare with it)."""

THRESHOLD_BYTES: Final = 512
"""Values whose UTF-8 encoding is at most this long stay plain text."""

LEVEL: Final = 6
"""zlib's compression level (6: its default, the balance of size and speed)."""

SQL_FUNCTION: Final = "mp3_cleaner_document"
"""The SQL function that returns a stored value's text (``NULL`` stays ``NULL``)."""

# The columns stored with :class:`CompressedText` (table -> columns). The conversion run
# (``application/database_compression``) converts exactly these.
COMPRESSED_COLUMNS: Final[Mapping[str, tuple[str, ...]]] = {
    "file_transaction_events": ("payload_document",),
    "artwork_transaction_events": ("payload_document",),
    "provider_results": ("payload",),
    "provider_cache_entries": ("payload",),
    "fingerprints": ("fingerprint_payload",),
    "inventory_records": ("fingerprint",),
    "review_execution_snapshots": ("manifest_document",),
    "artwork_execution_snapshots": ("snapshot_document",),
}

_DECODE_CACHE_SIZE: Final = 256
_lock = threading.Lock()
_enabled = True


class CompressedTextError(ValueError):
    """A stored BLOB is not a compressed document, or it does not decompress."""


def compression_enabled() -> bool:
    """Whether new writes are compressed (``database_compression``; on by default)."""

    return _enabled


def set_compression_enabled(enabled: bool) -> None:
    """Apply ``database_compression`` to this process's new writes (reads never depend on it)."""

    global _enabled
    with _lock:
        _enabled = bool(enabled)


def is_compressed(value: object) -> bool:
    """Whether ``value`` is a stored compressed document (a BLOB starting with the marker)."""

    return isinstance(value, bytes | bytearray | memoryview) and bytes(value[:4]) == MARKER


def encode(value: str, *, enabled: bool | None = None) -> str | bytes:
    """The stored form of ``value``: compressed when that is on, long enough and smaller."""

    if not isinstance(value, str):
        raise TypeError(f"Only text documents are stored compressed, not {type(value).__name__}.")
    if not (_enabled if enabled is None else enabled):
        return value
    raw = value.encode("utf-8")
    if len(raw) <= THRESHOLD_BYTES:
        return value
    packed = MARKER + zlib.compress(raw, LEVEL)
    if len(packed) >= len(raw):
        return value
    return packed


@lru_cache(maxsize=_DECODE_CACHE_SIZE)
def _decode_blob(value: bytes) -> str:
    if value[:4] != MARKER:
        raise CompressedTextError(
            "A stored document is a BLOB without the compressed-document marker; it is not read."
        )
    try:
        return zlib.decompress(value[4:]).decode("utf-8")
    except (zlib.error, UnicodeDecodeError) as exc:
        raise CompressedTextError(
            f"A compressed document does not decompress ({type(exc).__name__}: {exc})."
        ) from exc


def decode(value: str | bytes | bytearray | memoryview) -> str:
    """The text of a stored value: TEXT unchanged, a compressed BLOB decompressed."""

    if isinstance(value, str):
        return value
    if isinstance(value, bytes | bytearray | memoryview):
        return _decode_blob(bytes(value))
    raise TypeError(f"A stored document is {type(value).__name__}, not text or a BLOB.")


def decode_optional(value: str | bytes | bytearray | memoryview | None) -> str | None:
    """:func:`decode`, with ``None`` (SQL NULL) unchanged."""

    return None if value is None else decode(value)


def stored_size(value: str | bytes | None) -> int:
    """The bytes a stored value takes in its column (UTF-8 for text, the BLOB's length)."""

    if value is None:
        return 0
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    return len(value)


def sql_document(value: object) -> object:
    """The SQL function :data:`SQL_FUNCTION`: a stored value's text; other values unchanged.

    0.8.35 (part QB): on a thread that reads under ``gui_yield.sql_functions_pause`` it pauses
    for a busy GUI thread first (one call per row of a whole-journal read)."""

    gui_yield.pause_in_sql_function()
    if isinstance(value, bytes | bytearray | memoryview):
        return _decode_blob(bytes(value))
    return value


def register_sql_function(dbapi_connection: Any) -> None:
    """Register :data:`SQL_FUNCTION` (deterministic) on a DB-API SQLite connection."""

    dbapi_connection.create_function(SQL_FUNCTION, 1, sql_document, deterministic=True)


def _register_on_connect(dbapi_connection: Any, _connection_record: object) -> None:
    # Python's sqlite3 (module ``sqlite3``) or the bundled pysqlite3 (``pysqlite3.dbapi2``).
    if any(
        base.__module__.split(".")[0] in {"sqlite3", "pysqlite3"}
        for base in type(dbapi_connection).__mro__
    ):
        register_sql_function(dbapi_connection)


# Every SQLAlchemy engine of this process gets the function on each new SQLite connection, so a
# reader that opened its own engine (a tool, a test) reads compressed documents too. The
# application's engines also register it with their guard functions (db/engine.py).
event.listen(Engine, "connect", _register_on_connect)


def stored_document(column: Any) -> ColumnElement[str]:
    """``mp3_cleaner_document(column)`` for SQLAlchemy: the text of a compressed column."""

    return func.mp3_cleaner_document(column, type_=Text())


def sql_text(column_sql: str) -> str:
    """``mp3_cleaner_document(<column_sql>)`` for SQL written as text."""

    return f"{SQL_FUNCTION}({column_sql})"


def journal_document_sql(alias: str | None = None) -> str:
    """A transaction journal row's payload text, as SQL (file and artwork events).

    The journals keep a payload as text in ``payload_document`` or compressed in
    ``payload_compressed`` (migration 0091), never both."""

    prefix = "" if alias is None else f"{alias}."
    return f"COALESCE({prefix}payload_document, {SQL_FUNCTION}({prefix}payload_compressed))"


def inventory_fingerprint_sql(alias: str | None = None) -> str:
    """An inventory row's fingerprint text, as SQL, wherever it is stored (migration 0091).

    With ``fingerprint_shared`` the row's own column is NULL and the fingerprint is its current
    fingerprint row's payload; otherwise it is the column (compressed when long)."""

    prefix = "" if alias is None else f"{alias}."
    return (
        f"CASE WHEN {prefix}fingerprint IS NULL AND {prefix}fingerprint_shared = 1 THEN "  # nosec B608 # fixed alias and column names
        f"(SELECT {SQL_FUNCTION}(shared_fingerprint.fingerprint_payload) FROM fingerprints AS "
        f"shared_fingerprint WHERE shared_fingerprint.id = {prefix}current_fingerprint_id) "
        f"ELSE {SQL_FUNCTION}({prefix}fingerprint) END"
    )


def inventory_has_fingerprint_sql(alias: str | None = None) -> str:
    """Whether an inventory row has a fingerprint, as SQL (cheaper than reading it)."""

    prefix = "" if alias is None else f"{alias}."
    return f"({prefix}fingerprint IS NOT NULL OR {prefix}fingerprint_shared = 1)"


class CompressedText(TypeDecorator[str]):
    """A TEXT column stored compressed when long (see the module); reads return the text."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> str | bytes | None:
        if value is None:
            return None
        return encode(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return decode(value)

    def coerce_compared_value(self, op: Any, value: Any) -> TypeEngine[Any]:
        # A value compared with the column is bound as plain text: it is never compressed.
        return Text()


__all__ = [
    "COMPRESSED_COLUMNS",
    "LEVEL",
    "MARKER",
    "MARKER_SQL",
    "SQL_FUNCTION",
    "THRESHOLD_BYTES",
    "CompressedText",
    "CompressedTextError",
    "compression_enabled",
    "decode",
    "decode_optional",
    "encode",
    "is_compressed",
    "register_sql_function",
    "set_compression_enabled",
    "sql_document",
    "sql_text",
    "stored_document",
    "stored_size",
]
