"""EBML, the binary element syntax of Matroska and WebM (RFC 8794): bounded reads and writes.

An EBML document is a tree of elements. Each element is an ID (a variable-length integer of
one to four bytes that keeps its length marker), a data size (a variable-length integer of one
to eight bytes whose marker is removed; all value bits set means "unknown size") and the data.
A master element's data is a sequence of child elements. Every reader here works on bytes held
in memory or on a bounded window of a stream, and raises :class:`EbmlError` (a ``ValueError``)
for anything that is not well formed: an element BeatNeat cannot prove the bounds of is never
written.

The CRC-32 element (``0xBF``), when present, is the first child of its parent and holds the
little-endian IEEE CRC-32 of every byte of the parent's data after it (RFC 8794, section 11.3.1).
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Final

CRC32_ID: Final = 0xBF
VOID_ID: Final = 0xEC
MAX_ID_LENGTH: Final = 4
MAX_SIZE_LENGTH: Final = 8


class EbmlError(ValueError):
    """The bytes are not a well-formed EBML element (or exceed a safety bound)."""


@dataclass(frozen=True, slots=True)
class Element:
    """One element: its ID, where it starts, where its data starts and its data size.

    ``size`` is ``None`` for an element of unknown size (only a Matroska Segment or Cluster may
    have one; their end is found by the caller). Offsets are relative to whatever buffer or file
    the element was read from.
    """

    id: int
    start: int
    data_start: int
    size: int | None

    @property
    def header_size(self) -> int:
        return self.data_start - self.start

    @property
    def end(self) -> int:
        if self.size is None:
            raise EbmlError("An element of unknown size has no known end.")
        return self.data_start + self.size


def read_id(data: bytes | bytearray | memoryview, offset: int) -> tuple[int, int]:
    """The element ID at ``offset`` and its length in bytes."""

    if offset >= len(data):
        raise EbmlError("An element ID runs past the end of the data.")
    first = data[offset]
    if first == 0:
        raise EbmlError("An element ID is invalid (a zero first byte).")
    length = 9 - first.bit_length()
    if length > MAX_ID_LENGTH:
        raise EbmlError("An element ID is longer than four bytes.")
    if offset + length > len(data):
        raise EbmlError("An element ID runs past the end of the data.")
    value = int.from_bytes(data[offset : offset + length], "big")
    payload = value & ((1 << (7 * length)) - 1)
    if payload == 0 or payload == (1 << (7 * length)) - 1:
        raise EbmlError("An element ID uses a reserved value.")
    return value, length


def read_size(data: bytes | bytearray | memoryview, offset: int) -> tuple[int | None, int]:
    """The data size at ``offset`` (``None``: unknown) and its length in bytes."""

    if offset >= len(data):
        raise EbmlError("An element size runs past the end of the data.")
    first = data[offset]
    if first == 0:
        raise EbmlError("An element size is longer than eight bytes.")
    length = 9 - first.bit_length()
    if offset + length > len(data):
        raise EbmlError("An element size runs past the end of the data.")
    raw = int.from_bytes(data[offset : offset + length], "big")
    value = raw & ((1 << (7 * length)) - 1)
    if value == (1 << (7 * length)) - 1:
        return None, length
    return value, length


def read_header(data: bytes | bytearray | memoryview, offset: int, *, base: int = 0) -> Element:
    """The element whose header starts at ``offset`` of ``data`` (offsets shifted by ``base``)."""

    element_id, id_length = read_id(data, offset)
    size, size_length = read_size(data, offset + id_length)
    return Element(element_id, base + offset, base + offset + id_length + size_length, size)


def children(
    data: bytes | bytearray | memoryview,
    start: int = 0,
    end: int | None = None,
    *,
    limit: int = 1_000_000,
) -> list[Element]:
    """Every child element of a master element's data ``data[start:end]``, in stored order.

    Offsets are those of ``data``. A child of unknown size, a child that runs past ``end`` and
    more than ``limit`` children are refused.
    """

    stop = len(data) if end is None else end
    if stop > len(data):
        raise EbmlError("A master element extends beyond the data read.")
    found: list[Element] = []
    position = start
    while position < stop:
        if len(found) >= limit:
            raise EbmlError("A master element has more children than the safety limit.")
        element = read_header(data, position)
        if element.size is None:
            raise EbmlError("An element inside a master element has an unknown size.")
        if element.end > stop:
            raise EbmlError("An element extends beyond its parent.")
        found.append(element)
        position = element.end
    return found


def iter_children(
    data: bytes | bytearray | memoryview,
    start: int = 0,
    end: int | None = None,
    *,
    limit: int = 10_000_000,
) -> Iterator[Element]:
    """:func:`children` one at a time (memory does not grow with a master's child count)."""

    stop = len(data) if end is None else end
    if stop > len(data):
        raise EbmlError("A master element extends beyond the data read.")
    position = start
    count = 0
    while position < stop:
        count += 1
        if count > limit:
            raise EbmlError("A master element has more children than the safety limit.")
        element = read_header(data, position)
        if element.size is None:
            raise EbmlError("An element inside a master element has an unknown size.")
        if element.end > stop:
            raise EbmlError("An element extends beyond its parent.")
        yield element
        position = element.end


def encode_id(element_id: int) -> bytes:
    """The stored bytes of an element ID (the ID keeps its length marker)."""

    if element_id <= 0 or element_id > 0x1FFFFFFF:
        raise EbmlError("An element ID is out of range.")
    return element_id.to_bytes((element_id.bit_length() + 7) // 8, "big")


def size_width(size: int) -> int:
    """The fewest bytes that store ``size`` (all-ones is reserved for unknown sizes)."""

    if size < 0:
        raise EbmlError("An element size cannot be negative.")
    width = 1
    while size >= (1 << (7 * width)) - 1:
        width += 1
        if width > MAX_SIZE_LENGTH:
            raise EbmlError("An element is too large for an eight-byte size.")
    return width


def encode_size(size: int, width: int | None = None) -> bytes:
    """A data size in ``width`` bytes (the fewest when ``None``)."""

    minimal = size_width(size)
    chosen = minimal if width is None else width
    if not minimal <= chosen <= MAX_SIZE_LENGTH:
        raise EbmlError("The element size does not fit the chosen width.")
    return ((1 << (7 * chosen)) | size).to_bytes(chosen, "big")


def encode_unknown_size(width: int) -> bytes:
    """The "unknown size" marker in ``width`` bytes."""

    if not 1 <= width <= MAX_SIZE_LENGTH:
        raise EbmlError("An unknown size needs one to eight bytes.")
    return ((1 << (8 * width)) - 1 >> (width - 1)).to_bytes(width, "big")


def element(element_id: int, data: bytes, *, size_length: int | None = None) -> bytes:
    """One stored element: ID, size and data."""

    return encode_id(element_id) + encode_size(len(data), size_length) + data


def encode_uint(value: int, width: int | None = None) -> bytes:
    """An unsigned integer in big-endian bytes (one byte at least; ``width`` when given)."""

    if value < 0:
        raise EbmlError("An unsigned integer cannot be negative.")
    minimal = max(1, (value.bit_length() + 7) // 8)
    chosen = minimal if width is None else width
    if not minimal <= chosen <= 8:
        raise EbmlError("The unsigned integer does not fit the chosen width.")
    return value.to_bytes(chosen, "big")


def decode_uint(data: bytes | bytearray | memoryview) -> int:
    if len(data) > 8:
        raise EbmlError("An unsigned integer is longer than eight bytes.")
    return int.from_bytes(data, "big")


def decode_float(data: bytes | bytearray | memoryview) -> float:
    if len(data) == 0:
        return 0.0
    if len(data) == 4:
        return float(struct.unpack(">f", bytes(data))[0])
    if len(data) == 8:
        return float(struct.unpack(">d", bytes(data))[0])
    raise EbmlError("A float element is not 0, 4 or 8 bytes long.")


def decode_text(data: bytes | bytearray | memoryview) -> tuple[str, bool]:
    """A string or UTF-8 element's text (trailing zero bytes removed) and whether it decoded
    exactly (``False``: invalid UTF-8, shown with replacement characters)."""

    raw = bytes(data).rstrip(b"\x00")
    try:
        return raw.decode("utf-8"), True
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), False


def void(total: int) -> bytes:
    """A Void element of exactly ``total`` bytes (two at least)."""

    if total < 2:
        raise EbmlError("A Void element needs two bytes at least.")
    for width in range(1, MAX_SIZE_LENGTH + 1):
        size = total - 1 - width
        if size >= 0 and size_width(size) <= width:
            return bytes((VOID_ID,)) + encode_size(size, width) + bytes(size)
    raise EbmlError("No Void element fits the space.")


def crc32(data: bytes | bytearray | memoryview) -> bytes:
    """The CRC-32 element data of ``data`` (little-endian, as RFC 8794 stores it)."""

    return struct.pack("<I", zlib.crc32(data) & 0xFFFFFFFF)


def crc_holds(data: bytes, parts: Sequence[Element]) -> bool | None:
    """Whether a master's CRC-32 (its first child) matches the data after it; ``None`` when it
    has none. ``data`` is the master's data and ``parts`` its children."""

    if not parts or parts[0].id != CRC32_ID:
        return None
    first = parts[0]
    if first.size != 4:
        return False
    return data[first.data_start : first.end] == crc32(data[first.end :])


def master(element_id: int, parts: Iterable[bytes], *, with_crc: bool = False) -> bytes:
    """A master element of the stored children ``parts`` (a CRC-32 first when ``with_crc``)."""

    body = b"".join(parts)
    if with_crc:
        body = element(CRC32_ID, crc32(body)) + body
    return element(element_id, body)


__all__ = [
    "CRC32_ID",
    "MAX_ID_LENGTH",
    "MAX_SIZE_LENGTH",
    "VOID_ID",
    "EbmlError",
    "Element",
    "children",
    "crc32",
    "crc_holds",
    "decode_float",
    "decode_text",
    "decode_uint",
    "element",
    "encode_id",
    "encode_size",
    "encode_uint",
    "encode_unknown_size",
    "iter_children",
    "master",
    "read_header",
    "read_id",
    "read_size",
    "size_width",
    "void",
]
