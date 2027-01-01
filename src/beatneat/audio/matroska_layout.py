"""The structure of a Matroska or WebM file: a bounded walk, the audio digest and a safe re-layout.

A Matroska file is an EBML header (its DocType is ``matroska`` or ``webm``) and one Segment. The
Segment's top-level elements are the SeekHead (an index of where the others start), Info,
Tracks, Chapters, Cues (an index of where the Clusters start), Attachments, Tags, Void padding
and the Clusters that hold the audio blocks. Every position the SeekHead and the Cues store is
relative to the start of the Segment's data.

:func:`read_layout` walks the top-level elements once: one small read per element, a Cluster
of unknown size (live streams) scanned child by child to find its end. It refuses what it cannot
prove the bounds of (:class:`MatroskaStructureError`; ``truncated`` names an incomplete file).

:func:`audio_digest` is a SHA-256 of what playback depends on: the Tracks element (codecs and
their private data), the Info element without its Title, and every Cluster's children without
Void, CRC-32 and the Cluster's own Position. Two files with equal digests carry the same audio
blocks in the same Clusters.

:func:`relayout` writes a new set of top-level elements into a file BeatNeat controls (a
staged copy). Each element owns the Void padding that follows it. A changed element that fits
its own space (or a new one that fits a Void before the first Cluster) is written there and the
rest of the space stays Void: no other byte moves. When it does not fit, the space grows, the
elements after it move as whole byte ranges, and every SeekHead and Cues position is
recalculated; the Cluster bytes themselves are copied unchanged.
"""

from __future__ import annotations

import hashlib
import os
import struct
import zlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Final

from beatneat.audio import ebml
from beatneat.audio.ebml import CRC32_ID, VOID_ID, EbmlError, Element
from beatneat.media_reads import read_slot

# -- element IDs (RFC 9559) ----------------------------------------------------------------------

EBML_ID: Final = 0x1A45DFA3
EBML_READ_VERSION: Final = 0x42F7
EBML_MAX_ID_LENGTH: Final = 0x42F2
EBML_MAX_SIZE_LENGTH: Final = 0x42F3
DOC_TYPE: Final = 0x4282
DOC_TYPE_READ_VERSION: Final = 0x4285
SEGMENT: Final = 0x18538067
SEEK_HEAD: Final = 0x114D9B74
SEEK: Final = 0x4DBB
SEEK_ID: Final = 0x53AB
SEEK_POSITION: Final = 0x53AC
INFO: Final = 0x1549A966
TIMESTAMP_SCALE: Final = 0x2AD7B1
DURATION: Final = 0x4489
TITLE: Final = 0x7BA9
MUXING_APP: Final = 0x4D80
WRITING_APP: Final = 0x5741
TRACKS: Final = 0x1654AE6B
TRACK_ENTRY: Final = 0xAE
TRACK_NUMBER: Final = 0xD7
TRACK_UID: Final = 0x73C5
TRACK_TYPE: Final = 0x83
FLAG_DEFAULT: Final = 0x88
CODEC_ID: Final = 0x86
CONTENT_ENCODINGS: Final = 0x6D80
CONTENT_ENCODING: Final = 0x6240
CONTENT_ENCODING_TYPE: Final = 0x5033
AUDIO: Final = 0xE1
SAMPLING_FREQUENCY: Final = 0xB5
OUTPUT_SAMPLING_FREQUENCY: Final = 0x78B5
CHANNELS: Final = 0x9F
BIT_DEPTH: Final = 0x6264
CLUSTER: Final = 0x1F43B675
CLUSTER_TIMESTAMP: Final = 0xE7
CLUSTER_POSITION: Final = 0xA7
CLUSTER_PREV_SIZE: Final = 0xAB
SIMPLE_BLOCK: Final = 0xA3
BLOCK_GROUP: Final = 0xA0
SILENT_TRACKS: Final = 0x5854
ENCRYPTED_BLOCK: Final = 0xAF
CUES: Final = 0x1C53BB6B
CUE_POINT: Final = 0xBB
CUE_TIME: Final = 0xB3
CUE_TRACK_POSITIONS: Final = 0xB7
CUE_CLUSTER_POSITION: Final = 0xF1
CUE_CODEC_STATE: Final = 0xEA
CUE_REFERENCE: Final = 0xDB
CUE_REF_CLUSTER: Final = 0x97
CUE_REF_CODEC_STATE: Final = 0xEB
ATTACHMENTS: Final = 0x1941A469
CHAPTERS: Final = 0x1043A770
TAGS: Final = 0x1254C367

# The children a Cluster of unknown size may hold; any other ID ends it (RFC 8794, 6.2).
_CLUSTER_CHILDREN: Final = frozenset(
    {
        CLUSTER_TIMESTAMP,
        CLUSTER_POSITION,
        CLUSTER_PREV_SIZE,
        SIMPLE_BLOCK,
        BLOCK_GROUP,
        SILENT_TRACKS,
        ENCRYPTED_BLOCK,
        VOID_ID,
        CRC32_ID,
    }
)
# Positions (relative to the Segment's data) the Cues store.
_CUE_POSITIONS: Final = frozenset(
    {CUE_CLUSTER_POSITION, CUE_CODEC_STATE, CUE_REF_CLUSTER, CUE_REF_CODEC_STATE}
)
# Masters the walk descends into to reach those positions.
_CUE_MASTERS: Final = frozenset({CUE_POINT, CUE_TRACK_POSITIONS, CUE_REFERENCE})
# Where each Cues master may sit (RFC 9559): Cues > CuePoint > CueTrackPositions > CueReference.
# A Cues master anywhere else is a damaged index, so the walk is never deeper than four levels.
_CUE_CHILD_MASTER: Final[Mapping[int, int]] = {
    CUES: CUE_POINT,
    CUE_POINT: CUE_TRACK_POSITIONS,
    CUE_TRACK_POSITIONS: CUE_REFERENCE,
}
# A Cues value longer than this is compared by its digest.
_CUE_VALUE_BYTES: Final = 64
_BLOCKS: Final = frozenset({SIMPLE_BLOCK, BLOCK_GROUP, ENCRYPTED_BLOCK})
# The top-level elements whose data a write reads into memory, with their safety bounds.
MAX_TAGS_BYTES: Final = 32 * 1024 * 1024
MAX_ATTACHMENTS_BYTES: Final = 200 * 1024 * 1024
MAX_OTHER_BYTES: Final = 16 * 1024 * 1024
# A Segment of more top-level elements than this is refused (a 50-hour recording in
# one-second Clusters has 180,000).
_MAX_TOP_LEVEL: Final = 500_000
_MAX_CLUSTER_CHILDREN: Final = 5_000_000
_CHUNK: Final = 1024 * 1024
_HEADER_WINDOW: Final = 12
# Headers are read through a window of this size, so a walk of small elements costs one read
# per window instead of one per element.
_WINDOW: Final = 64 * 1024
_WHOLE_CLUSTER: Final = 16 * 1024 * 1024
# The Void a re-layout leaves after a grown Tags element, so the next edit fits in place.
TAGS_PADDING: Final = 4096
NAMES: Final[Mapping[int, str]] = {
    SEEK_HEAD: "SeekHead",
    INFO: "Info",
    TRACKS: "Tracks",
    CHAPTERS: "Chapters",
    CLUSTER: "Cluster",
    CUES: "Cues",
    ATTACHMENTS: "Attachments",
    TAGS: "Tags",
    VOID_ID: "Void",
}


class MatroskaStructureError(EbmlError):
    """The Matroska structure cannot be verified; ``truncated`` names an incomplete file."""

    def __init__(self, message: str, *, truncated: bool = False) -> None:
        super().__init__(message)
        self.truncated = truncated


class NotMatroskaError(MatroskaStructureError):
    """The file does not start with a Matroska or WebM EBML header."""


@dataclass(frozen=True, slots=True)
class TopElement:
    """One top-level element of the Segment (absolute file offsets)."""

    id: int
    start: int
    data_start: int
    end: int
    unknown_size: bool = False

    @property
    def size(self) -> int:
        return self.end - self.data_start

    @property
    def name(self) -> str:
        return NAMES.get(self.id, "unknown")


@dataclass(frozen=True, slots=True)
class Layout:
    """The verified top-level structure of one Matroska or WebM file."""

    file_size: int
    doc_type: str
    header_end: int
    segment_start: int
    segment_data_start: int
    segment_size_width: int
    segment_unknown_size: bool
    segment_end: int
    elements: tuple[TopElement, ...]
    bytes_read: int = 0
    # False for a quick read (``read_layout(quick=True)``): the elements before the first
    # Cluster and those the SeekHead names after it, no Cluster. Never written from.
    complete: bool = True
    # The bytes of the Clusters (a quick read: the Segment after the first Cluster, less the
    # elements the SeekHead names there).
    cluster_bytes: int = 0
    # The longest element ID and size the EBML header allows (EBMLMaxIDLength,
    # EBMLMaxSizeLength).
    max_id_length: int = ebml.MAX_ID_LENGTH
    max_size_length: int = ebml.MAX_SIZE_LENGTH

    @property
    def trailing_bytes(self) -> int:
        return self.file_size - self.segment_end

    def relative(self, position: int) -> int:
        return position - self.segment_data_start

    def first(self, element_id: int) -> TopElement | None:
        return next((item for item in self.elements if item.id == element_id), None)

    def all(self, element_id: int) -> tuple[TopElement, ...]:
        return tuple(item for item in self.elements if item.id == element_id)

    def first_cluster_index(self) -> int:
        return next(
            (index for index, item in enumerate(self.elements) if item.id == CLUSTER),
            len(self.elements),
        )

    def cluster_index(self) -> dict[int, int]:
        """Each Cluster's position (relative) to its index among the Clusters."""

        found: dict[int, int] = {}
        for item in self.elements:
            if item.id == CLUSTER:
                found[self.relative(item.start)] = len(found)
        return found

    def starts(self) -> dict[int, TopElement]:
        """Each top-level element by its position (relative to the Segment's data)."""

        return {self.relative(item.start): item for item in self.elements}


# -- reading -----------------------------------------------------------------------------------


class HeaderReader:
    """Element headers read through a window of :data:`_WINDOW` bytes, each checked against the
    ID and size lengths the file's EBML header allows."""

    def __init__(
        self,
        stream: BinaryIO,
        *,
        max_id: int = ebml.MAX_ID_LENGTH,
        max_size: int = ebml.MAX_SIZE_LENGTH,
    ) -> None:
        self.stream = stream
        self.max_id = max_id
        self.max_size = max_size
        self._start = 0
        self._data = b""

    def header(self, position: int, limit: int) -> Element:
        need = min(_HEADER_WINDOW, max(0, limit - position))
        if position < self._start or position + need > self._start + len(self._data):
            self.stream.seek(position)
            self._data = self.stream.read(max(need, min(_WINDOW, max(0, limit - position))))
            self._start = position
        offset = position - self._start
        window = self._data[offset : offset + need]
        try:
            element = ebml.read_header(window, 0, base=position)
        except EbmlError as exc:
            if len(window) < _HEADER_WINDOW and position + len(window) >= limit:
                raise MatroskaStructureError(
                    "An element header is cut short at the end of the file.", truncated=True
                ) from exc
            raise MatroskaStructureError(f"An element header is damaged: {exc}") from exc
        id_length = len(ebml.encode_id(element.id))
        if id_length > self.max_id or element.header_size - id_length > self.max_size:
            raise MatroskaStructureError(
                f"The element at byte {position:,} uses a longer ID or size than the file's "
                "EBML header allows."
            )
        return element


def stream_children(
    stream: BinaryIO, start: int, end: int, *, limit: int = 100_000
) -> list[Element]:
    """The children headers of a master element in a file (``start``/``end``: its data),
    read without its children's data."""

    reader = HeaderReader(stream)
    found: list[Element] = []
    position = start
    while position < end:
        if len(found) >= limit:
            raise MatroskaStructureError(
                "A master element has more children than the safety limit."
            )
        child = reader.header(position, end)
        if child.size is None or child.end > end:
            raise MatroskaStructureError("An element extends beyond its parent.")
        found.append(child)
        position = child.end
    return found


def _header_at(stream: BinaryIO, position: int, limit: int) -> Element:
    return HeaderReader(stream).header(position, limit)


def read_ebml_header(data: bytes) -> tuple[str, int, int, int]:
    """The DocType, DocTypeReadVersion, EBMLMaxIDLength and EBMLMaxSizeLength of an EBML
    header's data (checked)."""

    values: dict[int, bytes] = {}
    for child in ebml.children(data, limit=64):
        values.setdefault(child.id, data[child.data_start : child.end])
    if ebml.decode_uint(values.get(EBML_READ_VERSION, b"\x01")) > 1:
        raise MatroskaStructureError("The EBML header needs a newer EBML reader.")
    max_id = ebml.decode_uint(values.get(EBML_MAX_ID_LENGTH, b"\x04"))
    max_size = ebml.decode_uint(values.get(EBML_MAX_SIZE_LENGTH, b"\x08"))
    if not 1 <= max_id <= ebml.MAX_ID_LENGTH:
        raise MatroskaStructureError("The EBML header allows IDs longer than four bytes.")
    if not 1 <= max_size <= ebml.MAX_SIZE_LENGTH:
        raise MatroskaStructureError("The EBML header allows sizes longer than eight bytes.")
    doc_type, exact = ebml.decode_text(values.get(DOC_TYPE, b"matroska"))
    if not exact or doc_type not in {"matroska", "webm"}:
        raise NotMatroskaError(f"The EBML DocType is not Matroska or WebM ({doc_type!r}).")
    read_version = ebml.decode_uint(values.get(DOC_TYPE_READ_VERSION, b"\x01"))
    return doc_type, read_version, max_id, max_size


def read_segment_header(
    stream: BinaryIO, file_size: int
) -> tuple[str, HeaderReader, Element, Element, int]:
    """Read through the Segment header. Only read_layout checks that its payload fits."""

    if file_size < 8:
        raise NotMatroskaError("The file is too small for a Matroska header.")
    stream.seek(0)
    if stream.read(4) != ebml.encode_id(EBML_ID):
        raise NotMatroskaError("The file does not start with an EBML header.")
    header = _header_at(stream, 0, file_size)
    if header.size is None or header.size > 4096 or header.end > file_size:
        raise MatroskaStructureError("The EBML header has an unsafe size.")
    stream.seek(header.data_start)
    doc_type, read_version, max_id, max_size = read_ebml_header(stream.read(header.size))
    reader = HeaderReader(stream, max_id=max_id, max_size=max_size)
    if read_version > 4:
        raise MatroskaStructureError(
            f"The file needs a Matroska reader of version {read_version}; BeatNeat reads "
            "versions 1 to 4."
        )
    bytes_read = header.end
    position = header.end
    # Void padding may sit between the EBML header and the Segment.
    while True:
        if position >= file_size:
            raise MatroskaStructureError("The file has no Matroska Segment.", truncated=True)
        segment = reader.header(position, file_size)
        bytes_read += segment.header_size
        if segment.id == SEGMENT:
            break
        if segment.id != VOID_ID or segment.size is None:
            raise MatroskaStructureError("The EBML header is not followed by a Segment.")
        position = segment.end
    return doc_type, reader, header, segment, bytes_read


def read_layout(stream: BinaryIO, file_size: int, *, quick: bool = False) -> Layout:
    """Walk the EBML header and every top-level element of the Segment (bounded).

    ``quick`` (a Library scan's read) stops at the first Cluster and adds the elements the
    SeekHead names after it (Tags and Attachments that mkvmerge stores at the end), so a file
    costs a few reads whatever its length. Writers always walk the whole Segment.
    """

    doc_type, reader, header, segment, bytes_read = read_segment_header(stream, file_size)
    max_id, max_size = reader.max_id, reader.max_size
    unknown = segment.size is None
    segment_end = file_size if segment.size is None else segment.end
    if segment_end > file_size:
        raise MatroskaStructureError(
            f"The Segment declares {segment_end - segment.data_start:,} bytes but the file "
            f"holds {file_size - segment.data_start:,}; the file is an incomplete copy or "
            "download.",
            truncated=True,
        )
    elements: list[TopElement] = []
    position = segment.data_start
    while position < segment_end:
        if len(elements) >= _MAX_TOP_LEVEL:
            raise MatroskaStructureError("The Segment has more elements than the safety limit.")
        item = reader.header(position, segment_end)
        bytes_read += item.header_size
        if quick and item.id == CLUSTER:
            return _quick_layout(
                reader,
                Layout(
                    file_size=file_size,
                    doc_type=doc_type,
                    header_end=header.end,
                    segment_start=segment.start,
                    segment_data_start=segment.data_start,
                    segment_size_width=segment.header_size - len(ebml.encode_id(SEGMENT)),
                    segment_unknown_size=unknown,
                    segment_end=segment_end,
                    elements=tuple(elements),
                    bytes_read=bytes_read,
                    complete=False,
                    max_id_length=max_id,
                    max_size_length=max_size,
                ),
                item.start,
            )
        if item.size is None:
            if item.id != CLUSTER:
                raise MatroskaStructureError(
                    f"A {NAMES.get(item.id, 'top-level')} element of unknown size is not supported."
                )
            end, scanned = _unknown_cluster_end(reader, item.data_start, segment_end)
            bytes_read += scanned
            elements.append(TopElement(item.id, item.start, item.data_start, end, True))
            position = end
            continue
        if item.end > segment_end:
            raise MatroskaStructureError(
                f"The {NAMES.get(item.id, 'element')} at byte {item.start:,} extends beyond the "
                "end of the file; the file is an incomplete copy or download.",
                truncated=item.end > file_size,
            )
        elements.append(TopElement(item.id, item.start, item.data_start, item.end))
        position = item.end
    width = segment.header_size - len(ebml.encode_id(SEGMENT))
    return Layout(
        file_size=file_size,
        doc_type=doc_type,
        header_end=header.end,
        segment_start=segment.start,
        segment_data_start=segment.data_start,
        segment_size_width=width,
        segment_unknown_size=unknown,
        segment_end=segment_end,
        elements=tuple(elements),
        bytes_read=bytes_read,
        cluster_bytes=sum(item.end - item.start for item in elements if item.id == CLUSTER),
        max_id_length=max_id,
        max_size_length=max_size,
    )


# The elements a quick read looks for after the first Cluster.
_INDEXED_LATE: Final = frozenset({SEEK_HEAD, INFO, TRACKS, CHAPTERS, CUES, ATTACHMENTS, TAGS})


def _quick_layout(reader: HeaderReader, front: Layout, first_cluster: int) -> Layout:
    """``front`` with the elements its SeekHead (and a SeekHead it names) places after the
    first Cluster; one that is not where the SeekHead says is left out."""

    found: dict[int, TopElement] = {item.start: item for item in front.elements}
    heads = [item for item in front.elements if item.id == SEEK_HEAD]
    bytes_read = front.bytes_read
    for _round in range(2):
        later: list[TopElement] = []
        for head in heads:
            try:
                entries = seek_entries(read_element(reader.stream, head, MAX_OTHER_BYTES))
            except EbmlError:
                continue
            for target, position in entries:
                start = front.segment_data_start + position
                if target not in _INDEXED_LATE or start < first_cluster or start in found:
                    continue
                try:
                    item = reader.header(start, front.segment_end)
                except MatroskaStructureError:
                    continue
                bytes_read += item.header_size
                if item.id != target or item.size is None or item.end > front.segment_end:
                    continue
                element = TopElement(item.id, item.start, item.data_start, item.end)
                found[element.start] = element
                if element.id == SEEK_HEAD:
                    later.append(element)
        heads = later
    elements = tuple(sorted(found.values(), key=lambda item: item.start))
    late = sum(item.end - item.start for item in elements if item.start >= first_cluster)
    return Layout(
        file_size=front.file_size,
        doc_type=front.doc_type,
        header_end=front.header_end,
        segment_start=front.segment_start,
        segment_data_start=front.segment_data_start,
        segment_size_width=front.segment_size_width,
        segment_unknown_size=front.segment_unknown_size,
        segment_end=front.segment_end,
        elements=elements,
        bytes_read=bytes_read,
        complete=False,
        cluster_bytes=max(0, front.segment_end - first_cluster - late),
        max_id_length=front.max_id_length,
        max_size_length=front.max_size_length,
    )


def _unknown_cluster_end(reader: HeaderReader, start: int, limit: int) -> tuple[int, int]:
    """Where a Cluster of unknown size ends: at the first element that is not one of its
    children, or at the end of the Segment."""

    position = start
    scanned = 0
    for _index in range(_MAX_CLUSTER_CHILDREN):
        if position >= limit:
            return limit, scanned
        child = reader.header(position, limit)
        scanned += child.header_size
        if child.id not in _CLUSTER_CHILDREN:
            return position, scanned
        if child.size is None:
            raise MatroskaStructureError("A Cluster child of unknown size is not supported.")
        if child.end > limit:
            raise MatroskaStructureError(
                "A Cluster of unknown size ends inside a block; the file is incomplete.",
                truncated=True,
            )
        position = child.end
    raise MatroskaStructureError("A Cluster has more children than the safety limit.")


def read_element(stream: BinaryIO, item: TopElement, limit: int) -> bytes:
    """The stored bytes of a top-level element (header and data), bounded by ``limit``."""

    if item.end - item.start > limit:
        raise MatroskaStructureError(
            f"The {item.name} element ({item.end - item.start:,} bytes) is larger than "
            "BeatNeat reads safely."
        )
    stream.seek(item.start)
    data = stream.read(item.end - item.start)
    if len(data) != item.end - item.start:
        raise MatroskaStructureError(f"The {item.name} element is cut short.", truncated=True)
    return data


def element_limit(element_id: int) -> int:
    if element_id == TAGS:
        return MAX_TAGS_BYTES
    if element_id == ATTACHMENTS:
        return MAX_ATTACHMENTS_BYTES
    return MAX_OTHER_BYTES


def body(stored: bytes) -> tuple[bytes, list[Element]]:
    """A stored master element's data and its children (a CRC-32 that does not match is
    refused)."""

    head = ebml.read_header(stored, 0)
    data = stored[head.data_start :]
    if head.size is None or head.size != len(data):
        raise MatroskaStructureError("A master element's size does not match its bytes.")
    parts = ebml.children(data)
    if ebml.crc_holds(data, parts) is False:
        raise MatroskaStructureError(
            f"The {NAMES.get(head.id, 'element')} element fails its CRC-32 check; it is damaged."
        )
    return data, parts


def has_crc(stored: bytes) -> bool:
    _data, parts = body(stored)
    return bool(parts) and parts[0].id == CRC32_ID


def rebuild(element_id: int, children_bytes: Sequence[bytes], *, crc: bool) -> bytes:
    """A master element of these stored children, with a recalculated CRC-32 when ``crc``."""

    return ebml.master(element_id, children_bytes, with_crc=crc)


def child_parts(stored: bytes) -> list[tuple[int, bytes]]:
    """``(id, stored bytes)`` of each child of a stored master, its CRC-32 left out."""

    data, parts = body(stored)
    return [(part.id, data[part.start : part.end]) for part in parts if part.id != CRC32_ID]


# -- SeekHead and Cues -------------------------------------------------------------------------


def seek_entries(stored: bytes) -> list[tuple[int, int]]:
    """``(element ID, position)`` of each Seek of a stored SeekHead."""

    entries: list[tuple[int, int]] = []
    for part_id, part in child_parts(stored):
        if part_id != SEEK:
            continue
        values: dict[int, bytes] = {}
        for child_id, child in child_parts(part):
            values.setdefault(child_id, child[ebml.read_header(child, 0).data_start :])
        if SEEK_ID not in values or SEEK_POSITION not in values:
            raise MatroskaStructureError("A SeekHead entry lacks its ID or position.")
        try:
            target, _length = ebml.read_id(values[SEEK_ID], 0)
        except EbmlError as exc:
            raise MatroskaStructureError("A SeekHead entry names an invalid ID.") from exc
        entries.append((target, ebml.decode_uint(values[SEEK_POSITION])))
    return entries


def _remap_uint(stored: bytes, mapping: Callable[[int], int], widen: int) -> bytes:
    head = ebml.read_header(stored, 0)
    value = ebml.decode_uint(stored[head.data_start :])
    mapped = mapping(value)
    width = max(len(stored) - head.data_start, len(ebml.encode_uint(mapped)), widen)
    return ebml.element(head.id, ebml.encode_uint(mapped, width))


def _seek_entry_remapped(stored: bytes, mapping: Callable[[int], int], widen: int) -> bytes:
    head = ebml.read_header(stored, 0)
    crc = has_crc(stored)
    parts = [
        _remap_uint(part, mapping, widen) if part_id == SEEK_POSITION else part
        for part_id, part in child_parts(stored)
    ]
    return rebuild(head.id, parts, crc=crc)


def master_children(data: bytes, element: Element) -> list[Element]:
    """The children of a master element held in ``data`` (offsets of ``data``, nothing copied),
    its CRC-32 checked and left out."""

    if element.size is None or element.end > len(data):
        raise MatroskaStructureError("A master element extends beyond the data read.")
    parts = ebml.children(data, element.data_start, element.end)
    if parts and parts[0].id == CRC32_ID:
        first = parts[0]
        expected = ebml.crc32(memoryview(data)[first.end : element.end])
        if first.size != 4 or data[first.data_start : first.end] != expected:
            raise MatroskaStructureError(
                f"The {NAMES.get(element.id, 'unknown')} element fails its CRC-32 check; it is "
                "damaged."
            )
        parts = parts[1:]
    return parts


def iter_master_children(data: bytes, element: Element) -> Iterator[Element]:
    """:func:`master_children` one at a time, its CRC-32 checked before the first one."""

    if element.size is None or element.end > len(data):
        raise MatroskaStructureError("A master element extends beyond the data read.")
    parts = ebml.iter_children(data, element.data_start, element.end)
    first = next(parts, None)
    if first is None:
        return
    if first.id == CRC32_ID:
        expected = ebml.crc32(memoryview(data)[first.end : element.end])
        if first.size != 4 or data[first.data_start : first.end] != expected:
            raise MatroskaStructureError(
                f"The {NAMES.get(element.id, 'unknown')} element fails its CRC-32 check; it is "
                "damaged."
            )
    else:
        yield first
    yield from parts


def _cue_child(element: Element, child: Element) -> bool:
    """Whether ``child`` is the Cues master ``element`` may hold (True), a value (False); a
    Cues master in any other place refuses the index."""

    if child.id not in _CUE_MASTERS:
        return False
    if _CUE_CHILD_MASTER.get(element.id) != child.id:
        raise MatroskaStructureError(
            "The seek index (Cues) is damaged: an entry sits where Matroska does not allow it."
        )
    return True


def _cue_leaves(stored: bytes) -> Iterator[tuple[tuple[int, ...], Element]]:
    """Every value of a stored Cues element with the masters above it, in stored order. The
    walk follows the Cues tree only (four levels at most) and copies nothing."""

    top = ebml.read_header(stored, 0)
    if top.id != CUES or top.size is None or top.end != len(stored):
        raise MatroskaStructureError("The Cues element's size does not match its bytes.")
    stack: list[tuple[Element, tuple[int, ...], Iterator[Element]]] = [
        (top, (), iter_master_children(stored, top))
    ]
    while stack:
        element, path, remaining = stack[-1]
        child = next(remaining, None)
        if child is None:
            stack.pop()
        elif _cue_child(element, child):
            stack.append((child, (*path, child.id), iter_master_children(stored, child)))
        else:
            yield path, child


def _remap_cue_tree(
    stored: bytes, element: Element, mapping: Callable[[int], int], widen: int
) -> bytes:
    parts_with_crc = ebml.children(stored, element.data_start, element.end)
    crc = bool(parts_with_crc) and parts_with_crc[0].id == CRC32_ID
    parts: list[bytes] = []
    for child in master_children(stored, element):
        if child.id in _CUE_POSITIONS:
            parts.append(_remap_uint(stored[child.start : child.end], mapping, widen))
        elif _cue_child(element, child):
            parts.append(_remap_cue_tree(stored, child, mapping, widen))
        else:
            parts.append(stored[child.start : child.end])
    return rebuild(element.id, parts, crc=crc)


def remap_seek_head(
    stored: bytes, mapping: Callable[[int], int], *, widen: int = 0, add: Sequence[bytes] = ()
) -> bytes:
    """A SeekHead with every position mapped (and the Seek entries ``add`` appended)."""

    head = ebml.read_header(stored, 0)
    crc = has_crc(stored)
    parts: list[bytes] = []
    for part_id, part in child_parts(stored):
        parts.append(_seek_entry_remapped(part, mapping, widen) if part_id == SEEK else part)
    return rebuild(head.id, [*parts, *add], crc=crc)


def remap_cues(stored: bytes, mapping: Callable[[int], int], *, widen: int = 0) -> bytes:
    """Cues with every Cluster and codec-state position mapped."""

    top = ebml.read_header(stored, 0)
    if top.id != CUES or top.size is None or top.end != len(stored):
        raise MatroskaStructureError("The Cues element's size does not match its bytes.")
    return _remap_cue_tree(stored, top, mapping, widen)


def seek_entry(element_id: int, position: int, *, width: int = 0) -> bytes:
    """One Seek entry naming ``element_id`` at ``position``."""

    return ebml.master(
        SEEK,
        (
            ebml.element(SEEK_ID, ebml.encode_id(element_id)),
            ebml.element(
                SEEK_POSITION,
                ebml.encode_uint(position, max(width, len(ebml.encode_uint(position)))),
            ),
        ),
    )


def cue_records(stored: bytes, clusters: Mapping[int, int]) -> list[tuple[object, ...]]:
    """What the Cues say, with each Cluster position replaced by the Cluster's index (so two
    layouts' Cues can be compared); a position that names no Cluster is kept as ``None``. A
    long value is compared by its digest."""

    records: list[tuple[object, ...]] = []
    for path, child in _cue_leaves(stored):
        value = memoryview(stored)[child.data_start : child.end]
        if child.id in {CUE_CLUSTER_POSITION, CUE_REF_CLUSTER}:
            records.append((*path, child.id, clusters.get(ebml.decode_uint(value))))
        elif child.id in _CUE_POSITIONS:
            records.append((*path, child.id, "codec-state", ebml.decode_uint(value)))
        elif len(value) > _CUE_VALUE_BYTES:
            records.append((*path, child.id, hashlib.sha256(value).hexdigest()))
        else:
            records.append((*path, child.id, bytes(value)))
    return records


def cue_digest(stored: bytes, clusters: Mapping[int, int]) -> str:
    """A SHA-256 of :func:`cue_records`, computed record by record (equal for two layouts'
    Cues that say the same; memory does not grow with the index)."""

    digest = hashlib.sha256(b"mp3-cleaner-matroska-cues-v1")
    for path, child in _cue_leaves(stored):
        value = memoryview(stored)[child.data_start : child.end]
        if child.id in {CUE_CLUSTER_POSITION, CUE_REF_CLUSTER}:
            record: object = clusters.get(ebml.decode_uint(value))
        elif child.id in _CUE_POSITIONS:
            record = ("codec-state", ebml.decode_uint(value))
        else:
            record = hashlib.sha256(value).hexdigest()
        digest.update(repr((path, child.id, record)).encode("ascii"))
    return digest.hexdigest()


def cue_positions(stored: bytes) -> list[tuple[int, int]]:
    """``(id, value)`` of every stored position in a Cues element."""

    return [
        (child.id, ebml.decode_uint(memoryview(stored)[child.data_start : child.end]))
        for _path, child in _cue_leaves(stored)
        if child.id in _CUE_POSITIONS
    ]


def require_indexes(layout: Layout, stream: BinaryIO) -> None:
    """Every SeekHead entry names the element it points at, and every Cluster position the
    Cues store is a Cluster (a damaged index is never carried into a write)."""

    starts = layout.starts()
    clusters = layout.cluster_index()
    for head in layout.all(SEEK_HEAD):
        stored = read_element(stream, head, MAX_OTHER_BYTES)
        for target, position in seek_entries(stored):
            found = starts.get(position)
            if found is None or found.id != target:
                raise MatroskaStructureError(
                    f"The SeekHead says a {NAMES.get(target, 'element')} starts at byte "
                    f"{position:,} of the Segment, but it does not; the file's index is damaged."
                )
    for cues in layout.all(CUES):
        stored = read_element(stream, cues, MAX_OTHER_BYTES)
        for element_id, position in cue_positions(stored):
            if element_id in {CUE_CLUSTER_POSITION, CUE_REF_CLUSTER} and position not in clusters:
                raise MatroskaStructureError(
                    "The Cues point at a Cluster that is not there; the file's seek index is "
                    "damaged."
                )
            if (
                element_id in {CUE_CODEC_STATE, CUE_REF_CODEC_STATE}
                and position
                and (position not in starts)
            ):
                raise MatroskaStructureError("The Cues point at a codec state that is not there.")


# -- the audio digest ------------------------------------------------------------------------------


def _digest_children(stored: bytes, skip: frozenset[int], digest: hashlib._Hash) -> None:
    for part_id, part in child_parts(stored):
        if part_id in skip:
            continue
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)


def audio_digest(path: Path) -> bytes:
    """SHA-256 of the Tracks, the Info without its Title and every Cluster's children without
    Void, CRC-32 and Position (see the module)."""

    return audio_state(path)[0]


@read_slot()
def audio_state(path: Path) -> tuple[bytes, tuple[bool | None, ...]]:
    """The audio digest and, for each Cluster in order, whether its stored Position (an old
    muxer's record of the Cluster's own place) names where it is: ``None`` without one."""

    size = path.stat().st_size
    with path.open("rb") as stream:
        layout = read_layout(stream, size)
        digest = hashlib.sha256(b"mp3-cleaner-matroska-audio-v1")
        tracks = layout.all(TRACKS)
        if len(tracks) != 1:
            raise MatroskaStructureError("The file has no single Tracks element.")
        for name, element_id, skip in (
            (b"tracks", TRACKS, frozenset({VOID_ID})),
            (b"info", INFO, frozenset({VOID_ID, TITLE})),
        ):
            for item in layout.all(element_id):
                digest.update(name)
                _digest_children(read_element(stream, item, MAX_OTHER_BYTES), skip, digest)
        positions: list[bool | None] = []
        for item in layout.elements:
            if item.id != CLUSTER:
                continue
            digest.update(b"cluster")
            positions.append(_digest_cluster(stream, item, digest, layout.relative(item.start)))
        digest.update(len(positions).to_bytes(8, "big"))
    return digest.digest(), tuple(positions)


_CLUSTER_SKIP: Final = frozenset({VOID_ID, CRC32_ID, CLUSTER_POSITION})


def _position_holds(stored: bytes | memoryview, expected: int) -> bool:
    try:
        return ebml.decode_uint(stored) == expected
    except EbmlError:
        return False


def _digest_cluster(
    stream: BinaryIO, item: TopElement, digest: hashlib._Hash, relative: int
) -> bool | None:
    holds: bool | None = None
    if item.size <= _WHOLE_CLUSTER:
        stream.seek(item.data_start)
        data = stream.read(item.size)
        if len(data) != item.size:
            raise MatroskaStructureError("A Cluster is cut short.", truncated=True)
        for part in ebml.children(data, limit=_MAX_CLUSTER_CHILDREN):
            if part.id == CLUSTER_POSITION:
                ok = _position_holds(memoryview(data)[part.data_start : part.end], relative)
                holds = ok if holds is None else holds and ok
            if part.id in _CLUSTER_SKIP:
                continue
            digest.update(len(data[part.start : part.end]).to_bytes(8, "big"))
            digest.update(data[part.start : part.end])
        return holds
    reader = HeaderReader(stream)
    position = item.data_start
    while position < item.end:
        child = reader.header(position, item.end)
        if child.size is None or child.end > item.end:
            raise MatroskaStructureError("A Cluster child extends beyond the Cluster.")
        if child.id == CLUSTER_POSITION and child.size <= 8:
            stream.seek(child.data_start)
            ok = _position_holds(stream.read(child.size), relative)
            holds = ok if holds is None else holds and ok
        elif child.id == CLUSTER_POSITION:
            holds = False
        if child.id not in _CLUSTER_SKIP:
            digest.update((child.end - child.start).to_bytes(8, "big"))
            remaining = child.end - child.start
            stream.seek(child.start)
            while remaining:
                chunk = stream.read(min(_CHUNK, remaining))
                if not chunk:
                    raise MatroskaStructureError("A Cluster is cut short.", truncated=True)
                digest.update(chunk)
                remaining -= len(chunk)
        position = child.end
    return holds


@read_slot()
def kept_digest(path: Path) -> bytes:
    """SHA-256 of the EBML header and every top-level element a tag write never changes
    (Chapters and elements BeatNeat does not know)."""

    managed = {SEEK_HEAD, VOID_ID, CUES, TAGS, ATTACHMENTS, INFO, TRACKS, CLUSTER}
    size = path.stat().st_size
    with path.open("rb") as stream:
        layout = read_layout(stream, size)
        digest = hashlib.sha256(b"mp3-cleaner-matroska-kept-v1")
        stream.seek(0)
        digest.update(stream.read(layout.header_end))
        for item in layout.elements:
            if item.id in managed:
                continue
            stored = read_element(stream, item, MAX_ATTACHMENTS_BYTES)
            digest.update(len(stored).to_bytes(8, "big"))
            digest.update(stored)
    return digest.digest()


# -- re-layout ------------------------------------------------------------------------------------


@dataclass(slots=True)
class _Slot:
    owner: TopElement | None
    voids: list[TopElement] = field(default_factory=list)
    start: int = 0
    end: int = 0
    # New bytes for the owner (None: kept as stored); b"" removes it.
    data: bytes | None = None
    # New elements placed in this slot's Void space, after the owner.
    inserted: list[tuple[int, bytes]] = field(default_factory=list)
    padding: int = 0

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass(frozen=True, slots=True)
class Change:
    """The new top-level elements of a write: ``replace`` maps an element's start (absolute) to
    its new stored bytes (``b""`` removes it); ``insert`` adds new elements before the first
    Cluster."""

    replace: Mapping[int, bytes] = field(default_factory=dict)
    insert: tuple[tuple[int, bytes], ...] = ()


@dataclass(frozen=True, slots=True)
class Piece:
    """One part of the new file: ``length`` bytes at ``new_start``, copied from ``old_start``
    of the old file or given as ``data``."""

    new_start: int
    length: int
    old_start: int | None = None
    data: bytes | None = None


@dataclass(frozen=True, slots=True)
class Plan:
    pieces: tuple[Piece, ...]
    new_size: int
    moved: bool
    # Bytes written over a moved Cluster after it is in place: its Position and CRC-32.
    patches: tuple[tuple[int, bytes], ...] = ()


def _fit(data: bytes, space: int) -> bytes | None:
    """``data`` followed by Void filling ``space`` exactly, else None."""

    if len(data) == space:
        return data
    if space - len(data) >= 2:
        return data + ebml.void(space - len(data))
    if space - len(data) == 1:
        # Store the element's size one byte wider: the same element in one more byte.
        head = ebml.read_header(data, 0)
        width = head.header_size - len(ebml.encode_id(head.id))
        if head.size is not None and width < ebml.MAX_SIZE_LENGTH:
            return (
                ebml.encode_id(head.id)
                + ebml.encode_size(head.size, width + 1)
                + data[head.data_start :]
            )
    return None


def _slots(layout: Layout) -> list[_Slot]:
    slots: list[_Slot] = []
    for item in layout.elements:
        if item.id == VOID_ID and slots:
            slots[-1].voids.append(item)
        elif item.id == VOID_ID:
            slots.append(_Slot(None, [item]))
        else:
            slots.append(_Slot(item))
    for slot in slots:
        first = slot.owner or slot.voids[0]
        last = slot.voids[-1] if slot.voids else first
        slot.start, slot.end = first.start, last.end
    return slots


def plan_relayout(layout: Layout, stream: BinaryIO, change: Change) -> Plan:
    """Where every byte of the new file comes from (see the module)."""

    if not layout.complete:
        raise MatroskaStructureError("A quick read of the file cannot be written from.")
    if layout.trailing_bytes:
        raise MatroskaStructureError(
            f"{layout.trailing_bytes:,} bytes follow the Matroska Segment; BeatNeat does not "
            "write files with data after the Segment."
        )
    slots = _slots(layout)
    by_start = {slot.owner.start: slot for slot in slots if slot.owner is not None}
    for start, data in change.replace.items():
        slot = by_start.get(start)
        if slot is None:
            raise MatroskaStructureError("A replaced element is not a top-level element.")
        slot.data = data
    front = [
        slot
        for slot in slots
        if (slot.owner is None or slot.owner.id != CLUSTER)
        and slot.start < (_first_cluster_start(layout))
    ]
    for element_id, data in change.insert:
        home = next(
            (
                slot
                for slot in front
                if slot.data is None and slot.voids and _fit(data, _free(slot)) is not None
            ),
            None,
        )
        if home is None:
            # Before the first Cluster, after the last element of the front.
            if not front:
                raise MatroskaStructureError("The Segment has no elements before its Clusters.")
            home = front[-1]
        home.inserted.append((element_id, data))
    # Positions of the old elements, in the new layout, for SeekHead and Cues.
    seek_heads = [slot for slot in slots if slot.owner is not None and slot.owner.id == SEEK_HEAD]
    cues = [slot for slot in slots if slot.owner is not None and slot.owner.id == CUES]
    stored: dict[int, bytes] = {}
    for slot in (*seek_heads, *cues):
        owner = _owner(slot)
        stored[owner.start] = (
            slot.data if slot.data is not None else read_element(stream, owner, MAX_OTHER_BYTES)
        )
    widen = 0
    previous: tuple[object, ...] | None = None
    removed = {start for start, data in change.replace.items() if not data}
    # The index elements' sizes move the positions they store: regenerate them until both the
    # layout and their bytes settle (eight-byte positions settle at once, the last resort).
    for _round in range(16):
        lengths = _slot_lengths(slots)
        state = (tuple(lengths), tuple(slot.data for slot in (*seek_heads, *cues)))
        if state == previous:
            break
        previous = state
        mapping = _mapping(layout, slots, lengths)
        additions = _additions(layout, slots, lengths, widen)
        for index, slot in enumerate(seek_heads):
            slot.data = remap_seek_head(
                _without_removed(stored[_owner(slot).start], layout, removed),
                mapping,
                widen=widen,
                add=additions if index == 0 else (),
            )
        for slot in cues:
            slot.data = remap_cues(stored[_owner(slot).start], mapping, widen=widen)
        if _round >= 10:
            widen = 8
    else:
        raise MatroskaStructureError("The new index positions did not settle.")
    lengths = _slot_lengths(slots)
    pieces, total, patches = _pieces(layout, stream, slots, lengths)
    moved = any(length != slot.length for length, slot in zip(lengths, slots, strict=True))
    return Plan(tuple(pieces), total, moved, tuple(patches))


def _owner(slot: _Slot) -> TopElement:
    if slot.owner is None:
        raise MatroskaStructureError("A layout slot has no element.")
    return slot.owner


def _first_cluster_start(layout: Layout) -> int:
    first = layout.first(CLUSTER)
    return layout.segment_end if first is None else first.start


def _free(slot: _Slot) -> int:
    """The Void bytes of a slot not taken by elements inserted there."""

    used = sum(len(data) for _id, data in slot.inserted)
    return sum(void.end - void.start for void in slot.voids) - used


def _content(slot: _Slot) -> list[bytes | None]:
    """The owner (None: as stored) and the inserted elements of a slot, in order."""

    owner: list[bytes | None] = []
    if slot.owner is not None:
        owner.append(slot.data if slot.data is not None else None)
    return owner + [data for _id, data in slot.inserted]


def _content_length(slot: _Slot) -> int:
    total = 0
    if slot.owner is not None:
        total += len(slot.data) if slot.data is not None else slot.owner.end - slot.owner.start
    return total + sum(len(data) for _id, data in slot.inserted)


def _changed(slot: _Slot) -> bool:
    return slot.data is not None or bool(slot.inserted)


def _slot_lengths(slots: Sequence[_Slot]) -> list[int]:
    lengths: list[int] = []
    for index, slot in enumerate(slots):
        if not _changed(slot):
            lengths.append(slot.length)
            continue
        content = _content_length(slot)
        if content == slot.length or slot.length - content >= 2:
            lengths.append(slot.length)
            continue
        if slot.length - content == 1 and _widenable(slot):
            lengths.append(slot.length)
            continue
        last = index == len(slots) - 1
        tags = slot.owner is not None and slot.owner.id == TAGS and bool(slot.data)
        inserted_tags = any(element_id == TAGS for element_id, _data in slot.inserted)
        padding = TAGS_PADDING if (tags or inserted_tags) and not last else 0
        lengths.append(content + padding)
    return lengths


def _widenable(slot: _Slot) -> bool:
    parts = [data for data in _content(slot) if data]
    if not parts:
        return False
    head = ebml.read_header(parts[-1], 0)
    return (
        head.size is not None
        and head.header_size - len(ebml.encode_id(head.id)) < ebml.MAX_SIZE_LENGTH
    )


def _mapping(
    layout: Layout, slots: Sequence[_Slot], lengths: Sequence[int]
) -> Callable[[int], int]:
    """Old relative position of each kept element -> its new relative position."""

    table: dict[int, int] = {}
    position = 0
    base = layout.segment_data_start
    for slot, length in zip(slots, lengths, strict=True):
        if slot.owner is not None and slot.data != b"":
            table[slot.owner.start - base] = position
        if not _changed(slot):
            for void in slot.voids:
                table[void.start - base] = position + (void.start - slot.start)
        position += length

    def mapped(value: int) -> int:
        try:
            return table[value]
        except KeyError:
            raise MatroskaStructureError(
                "An index position names no element; BeatNeat does not move this file's elements."
            ) from None

    return mapped


def _additions(
    layout: Layout, slots: Sequence[_Slot], lengths: Sequence[int], widen: int
) -> list[bytes]:
    """Seek entries for the elements inserted into the layout."""

    entries: list[bytes] = []
    position = 0
    for slot, length in zip(slots, lengths, strict=True):
        offset = position + (
            0
            if slot.owner is None
            else (len(slot.data) if slot.data is not None else slot.owner.end - slot.owner.start)
        )
        for element_id, data in slot.inserted:
            entries.append(seek_entry(element_id, offset, width=widen))
            offset += len(data)
        position += length
    return entries


def _without_removed(stored: bytes, layout: Layout, removed: set[int]) -> bytes:
    """A SeekHead without the entries of removed elements."""

    if not removed:
        return stored
    gone = {position - layout.segment_data_start for position in removed}
    head = ebml.read_header(stored, 0)
    crc = has_crc(stored)
    kept: list[bytes] = []
    for part_id, part in child_parts(stored):
        if part_id == SEEK and any(
            position in gone
            for _target, position in seek_entries(rebuild(SEEK_HEAD, [part], crc=False))
        ):
            continue
        kept.append(part)
    return rebuild(head.id, kept, crc=crc)


def _pieces(
    layout: Layout, stream: BinaryIO, slots: Sequence[_Slot], lengths: Sequence[int]
) -> tuple[list[Piece], int, list[tuple[int, bytes]]]:
    pieces: list[Piece] = [Piece(0, layout.segment_start, old_start=0)]
    segment_size = sum(lengths)
    id_bytes = ebml.encode_id(SEGMENT)
    if layout.segment_unknown_size:
        size_bytes = ebml.encode_unknown_size(layout.segment_size_width)
    else:
        width = max(layout.segment_size_width, ebml.size_width(segment_size))
        size_bytes = ebml.encode_size(segment_size, width)
    header = id_bytes + size_bytes
    pieces.append(Piece(layout.segment_start, len(header), data=header))
    position = layout.segment_start + len(header)
    base = position
    patches: list[tuple[int, bytes]] = []
    for slot, length in zip(slots, lengths, strict=True):
        if not _changed(slot):
            pieces.append(Piece(position, slot.length, old_start=slot.start))
            owner = slot.owner
            if (
                owner is not None
                and owner.id == CLUSTER
                and position - base != layout.relative(owner.start)
            ):
                patches.extend(_cluster_patches(stream, owner, position, position - base))
            position += slot.length
            continue
        parts: list[bytes | None] = _content(slot)
        written = 0
        for index, part in enumerate(parts):
            if part is None:
                owner = _owner(slot)
                size = owner.end - owner.start
                pieces.append(Piece(position + written, size, old_start=owner.start))
                written += size
                continue
            if not part:
                continue
            remaining = length - written - len(part)
            if index == len(parts) - 1 and remaining == 1:
                widened = _fit(part, len(part) + 1)
                if widened is None:
                    raise MatroskaStructureError("A one-byte gap could not be closed.")
                part = widened
            pieces.append(Piece(position + written, len(part), data=part))
            written += len(part)
        if length - written:
            pieces.append(
                Piece(position + written, length - written, data=ebml.void(length - written))
            )
        position += length
    return pieces, position, patches


def _cluster_patches(
    stream: BinaryIO, cluster: TopElement, new_start: int, new_relative: int
) -> list[tuple[int, bytes]]:
    """What changes in a moved Cluster: its Position (old muxers' record of the Cluster's own
    place in the Segment, for error recovery) takes the new value in its own width, or becomes
    a Void of the same size when the value no longer fits; a CRC-32 the Cluster holds is
    recalculated. The Cluster's size and every block's offset stay as they are. Only the
    children before the first block are looked at, where muxers write them; a Position after a
    block would refuse the write at its verification."""

    reader = HeaderReader(stream)
    position = cluster.data_start
    crc: Element | None = None
    changes: list[tuple[int, bytes]] = []
    first = True
    while position < cluster.end:
        child = reader.header(position, cluster.end)
        if child.size is None or child.end > cluster.end:
            raise MatroskaStructureError("A Cluster child extends beyond the Cluster.")
        if child.id in _BLOCKS:
            break
        if first and child.id == CRC32_ID:
            crc = child
        elif child.id == CLUSTER_POSITION:
            if 1 <= child.size <= 8 and new_relative < 1 << (8 * child.size):
                changes.append((child.data_start, ebml.encode_uint(new_relative, child.size)))
            else:
                changes.append((child.start, ebml.void(child.end - child.start)))
        first = False
        position = child.end
    if not changes:
        return []
    if crc is not None:
        if crc.size != 4:
            raise MatroskaStructureError("A Cluster's CRC-32 is damaged.")
        value = 0
        cursor = crc.end
        for offset, data in [*sorted(changes), (cluster.end, b"")]:
            value = _crc_range(stream, cursor, offset, value)
            value = zlib.crc32(data, value)
            cursor = offset + len(data)
        changes.append((crc.data_start, struct.pack("<I", value & 0xFFFFFFFF)))
    return [(new_start + offset - cluster.start, data) for offset, data in changes]


@read_slot()
def _crc_range(stream: BinaryIO, start: int, end: int, value: int) -> int:
    stream.seek(start)
    remaining = end - start
    while remaining > 0:
        chunk = stream.read(min(_CHUNK, remaining))
        if not chunk:
            raise MatroskaStructureError("A Cluster is cut short.", truncated=True)
        value = zlib.crc32(chunk, value)
        remaining -= len(chunk)
    return value


@read_slot()
def apply_plan(path: Path, plan: Plan) -> None:
    """Rewrite ``path`` (a staged copy) into the planned layout, in place.

    Copied ranges that move towards the start are moved first, in file order; those that move
    towards the end next, in reverse order; then the new bytes are written and the file is cut
    to its new size. No range is overwritten before it has been copied (the ranges keep their
    order), so the file needs no second copy.
    """

    with path.open("r+b") as stream:
        copies = [piece for piece in plan.pieces if piece.old_start is not None]
        for piece in copies:
            if piece.old_start is not None and piece.new_start < piece.old_start:
                _move(stream, piece.old_start, piece.new_start, piece.length)
        for piece in reversed(copies):
            if piece.old_start is not None and piece.new_start > piece.old_start:
                _move(stream, piece.old_start, piece.new_start, piece.length)
        for piece in plan.pieces:
            if piece.data is not None:
                stream.seek(piece.new_start)
                stream.write(piece.data)
        for offset, data in plan.patches:
            stream.seek(offset)
            stream.write(data)
        stream.truncate(plan.new_size)
        stream.flush()
        os.fsync(stream.fileno())


def _move(stream: BinaryIO, source: int, target: int, length: int) -> None:
    if source == target or not length:
        return
    if target < source:
        done = 0
        while done < length:
            step = min(_CHUNK, length - done)
            stream.seek(source + done)
            chunk = stream.read(step)
            if len(chunk) != step:
                raise MatroskaStructureError("The staged copy ended while it was rewritten.")
            stream.seek(target + done)
            stream.write(chunk)
            done += step
        return
    done = length
    while done > 0:
        step = min(_CHUNK, done)
        stream.seek(source + done - step)
        chunk = stream.read(step)
        if len(chunk) != step:
            raise MatroskaStructureError("The staged copy ended while it was rewritten.")
        stream.seek(target + done - step)
        stream.write(chunk)
        done -= step


def iter_top_level(path: Path) -> Iterator[TopElement]:
    """The top-level elements of a file (for tests and diagnostics)."""

    with path.open("rb") as stream:
        yield from read_layout(stream, path.stat().st_size).elements


__all__ = [
    "ATTACHMENTS",
    "CHAPTERS",
    "CLUSTER",
    "CUES",
    "INFO",
    "SEEK_HEAD",
    "TAGS",
    "TRACKS",
    "Change",
    "Layout",
    "MatroskaStructureError",
    "NotMatroskaError",
    "Plan",
    "TopElement",
    "apply_plan",
    "audio_digest",
    "body",
    "child_parts",
    "cue_records",
    "kept_digest",
    "plan_relayout",
    "read_element",
    "read_layout",
    "rebuild",
    "require_indexes",
    "seek_entries",
]
