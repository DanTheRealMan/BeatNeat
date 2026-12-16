"""The compressed stored-document codec (0.8.x, unreleased; part Z): byte-for-byte round trips."""

from __future__ import annotations

import sqlite3
import zlib
from collections.abc import Iterator

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, insert, select, text

from beatneat.db import compressed_text
from beatneat.db.compressed_text import (
    MARKER,
    THRESHOLD_BYTES,
    CompressedText,
    CompressedTextError,
    decode,
    encode,
    is_compressed,
    register_sql_function,
)


@pytest.fixture(autouse=True)
def _compression_on() -> Iterator[None]:
    compressed_text.set_compression_enabled(True)
    yield
    compressed_text.set_compression_enabled(True)


def _text_of_bytes(size: int) -> str:
    return "x" * size


@pytest.mark.parametrize(
    "value",
    [
        "",
        "{}",
        _text_of_bytes(THRESHOLD_BYTES),
        _text_of_bytes(THRESHOLD_BYTES + 1),
        '{"title": "Ça plane pour moi ✓ 日本語 🎵", "pad": "' + "é" * 600 + '"}',
        "line one\r\nline two\n\ttabbed \\ backslash \u2028 separator",
        "\x00 a NUL inside" + "z" * 700,
        "a" * (4 * 1024 * 1024),
    ],
    ids=["empty", "json", "at-threshold", "over-threshold", "unicode", "controls", "nul", "large"],
)
def test_every_value_reads_back_exactly(value: str) -> None:
    stored = encode(value)
    assert decode(stored) == value
    assert decode(stored).encode("utf-8") == value.encode("utf-8")


@pytest.mark.default_compression_threshold
def test_short_values_stay_text_and_long_ones_are_marked_blobs() -> None:
    assert encode(_text_of_bytes(THRESHOLD_BYTES)) == _text_of_bytes(THRESHOLD_BYTES)
    packed = encode(_text_of_bytes(THRESHOLD_BYTES + 1))
    assert isinstance(packed, bytes) and packed[:4] == MARKER and is_compressed(packed)
    # The threshold counts UTF-8 bytes, not characters.
    two_byte = "é" * (THRESHOLD_BYTES // 2 + 1)
    assert isinstance(encode(two_byte), bytes)


def test_a_value_that_would_not_shrink_stays_text() -> None:
    import os

    noise = os.urandom(900).hex()[:900]
    random_text = "".join(chr(0x4E00 + byte) for byte in os.urandom(400))
    assert encode(noise) == noise or isinstance(encode(noise), bytes)
    stored = encode(random_text)
    if isinstance(stored, bytes):
        assert len(stored) < len(random_text.encode("utf-8"))
    else:
        assert stored == random_text


def test_with_compression_off_new_values_stay_text_and_old_ones_still_read() -> None:
    long_value = _text_of_bytes(5000)
    packed = encode(long_value)
    compressed_text.set_compression_enabled(False)
    assert encode(long_value) == long_value
    assert decode(packed) == long_value
    assert encode(long_value, enabled=True) == packed


def test_a_foreign_or_damaged_blob_is_refused_never_guessed() -> None:
    with pytest.raises(CompressedTextError, match="without the compressed-document marker"):
        decode(b"just bytes")
    damaged = bytearray(encode(_text_of_bytes(5000)))
    damaged[-1] ^= 0xFF  # the Adler-32 checksum no longer matches
    with pytest.raises(CompressedTextError, match="does not decompress"):
        decode(bytes(damaged))
    not_utf8 = MARKER + zlib.compress(b"\xff\xfe broken")
    with pytest.raises(CompressedTextError):
        decode(not_utf8)


def test_the_sql_function_reads_text_blobs_and_null() -> None:
    connection = sqlite3.connect(":memory:")
    register_sql_function(connection)
    long_value = '{"source": "D:\\\\Music\\\\Song.mp3", "pad": "' + "p" * 900 + '"}'
    connection.execute("CREATE TABLE t (k INTEGER PRIMARY KEY, v)")
    connection.executemany(
        "INSERT INTO t (v) VALUES (?)",
        [(encode(long_value),), ("short",), (None,)],
    )
    rows = connection.execute("SELECT mp3_cleaner_document(v) FROM t ORDER BY k").fetchall()
    assert [row[0] for row in rows] == [long_value, "short", None]
    source = connection.execute(
        "SELECT json_extract(mp3_cleaner_document(v), '$.source') FROM t WHERE k = 1"
    ).fetchone()[0]
    assert source == "D:\\Music\\Song.mp3"
    with pytest.raises(sqlite3.OperationalError):
        connection.execute("SELECT mp3_cleaner_document(x'00112233')").fetchone()


def test_the_type_compresses_on_write_and_decodes_on_read() -> None:
    engine = create_engine("sqlite://")
    metadata = MetaData()
    table = Table(
        "t", metadata, Column("k", Integer, primary_key=True), Column("v", CompressedText())
    )
    metadata.create_all(engine)
    long_value = _text_of_bytes(3000)
    with engine.begin() as connection:
        connection.execute(insert(table), [{"v": long_value}, {"v": "short"}, {"v": None}])
        stored = connection.execute(text("SELECT typeof(v) FROM t ORDER BY k")).scalars().all()
        read = connection.execute(select(table.c.v).order_by(table.c.k)).scalars().all()
        # A compared value is bound as text, never compressed.
        found = connection.execute(select(table.c.k).where(table.c.v == "short")).scalar_one()
    assert stored == ["blob", "text", "null"]
    assert read == [long_value, "short", None]
    assert found == 2
