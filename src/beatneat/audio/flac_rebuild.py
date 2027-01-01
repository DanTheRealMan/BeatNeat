"""Rebuild a FLAC file whose frames don't verify, keeping its tags and pictures (0.8.x, part D2).

Example: the five tracks of John Coltrane's "A Love Supreme. In Concert". After the
last metadata block (flagged *last*) sits a stray 65,540-byte PADDING block, so the first bytes
where a frame belongs are ``81 01 00 00 ...``: the writers refuse the file ("The first FLAC audio
frame header is invalid"), ffmpeg prints seven error lines ("invalid sync code", "invalid frame
header") and then decodes every one of the 16,167,060 samples STREAMINFO declares. Both backup
copies hold the same bytes.

:func:`inspect_flac_source` reads the layout (the metadata chain, where the first valid frame
header is, the bytes in front of it), STREAMINFO and an error-tolerant decode: how many samples
the decoder produced and how many it dropped (STREAMINFO's total minus the decoded count), and
whether the decoded samples still match STREAMINFO's MD5. It also chooses the method:

* **metadata-block repair** (the Coltrane case): the bytes between the metadata chain and the first
  frame are whole PADDING blocks the chain forgot (a block before them carries the *last* flag).
  :func:`repair_metadata_chain` moves the *last* flag to the final stray block, so the chain
  covers them and the first frame follows it: one or two flag bits change, every frame and tag stays
  byte for byte, and the result must decode to the same PCM with no error and pass the structure
  audit.
* **re-encode** (anything else): :func:`rebuild_flac` decodes once more, feeding both a new FLAC
  (same sample rate, bit depth and channels; bit-exact muxing) and a hash of the PCM, then:

* reads the new STREAMINFO back: rate, channels, depth, a total equal to the decoded samples and an
  MD5 equal to the decoded PCM's;
* decodes the new file: the same PCM (SHA-256), with no error;
* copies every Vorbis comment, picture, application and cue sheet block from the source byte for
  byte (a seek table is the new file's own) and compares the written blocks with them. Only a block
  whose size does not fit its content is made to fit (:func:`carried_blocks`);
* audits the new file's structure (``flac_media.audit_flac_structure``): no finding.

The source is only read; the caller promotes the staged file through its own journaled
transaction.
"""

from __future__ import annotations

import hashlib
import io
import os
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from beatneat.audio.decoded_audio import DecodedAudio, SampleFormat, decode_audio
from beatneat.audio.flac_media import (
    FlacStructureError,
    audit_flac_structure,
    parse_frame_header,
    read_flac_layout,
)
from beatneat.audio.lossless_codec import (
    LosslessCodecError,
    StreamingRunner,
    read_flac_streaminfo,
    run_streaming,
)
from beatneat.media_reads import read_song_bytes

_SCAN_LIMIT: Final = 16 * 1024 * 1024
_MINIMUM_TIMEOUT_SECONDS: Final = 300.0
_SECONDS_PER_MEBIBYTE: Final = 6.0
_KEPT_BLOCKS: Final = frozenset({0, 3})  # STREAMINFO and SEEKTABLE of the new file
_DROPPED_SOURCE_BLOCKS: Final = frozenset({0, 1, 3})  # STREAMINFO, PADDING, SEEKTABLE
_BLOCK_PADDING: Final = 1
_BLOCK_COMMENTS: Final = 4
_BLOCK_PICTURE: Final = 6
_MAX_CHAIN_BLOCKS: Final = 1_024


class FlacRebuildError(ValueError):
    """The rebuild was refused or failed a check; the source is unchanged."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class FlacSourceFacts:
    """What the rebuild needs to know about a FLAC source."""

    size_bytes: int
    sample_rate: int
    channels: int
    bits_per_sample: int
    total_samples: int
    streaminfo_md5: str
    audio_offset: int
    first_frame_offset: int | None
    structure_findings: tuple[str, ...]
    decode: DecodedAudio
    id3_prefix: bool
    # The forgotten PADDING blocks before the first frame (offset, length) and the header of the
    # block that wrongly carries the *last* flag; set only when they exactly fill the gap and the
    # repaired chain passes the structure audit.
    stray_padding: tuple[tuple[int, int], ...] = ()
    last_block_header: int | None = None

    @property
    def method(self) -> str:
        return "metadata_block_repair" if self.stray_padding else "re_encode"

    @property
    def junk_bytes(self) -> int:
        if self.first_frame_offset is None:
            return 0
        return self.first_frame_offset - self.audio_offset

    @property
    def dropped_samples(self) -> int:
        if not self.total_samples:
            return 0
        return max(0, self.total_samples - self.decode.sample_frames)

    @property
    def md5_matches(self) -> bool:
        return self.decode.md5 == self.streaminfo_md5

    @property
    def needs_rebuild(self) -> bool:
        return bool(self.structure_findings) or not self.decode.clean

    def document(self) -> dict[str, Any]:
        return {
            "size_bytes": self.size_bytes,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "bits_per_sample": self.bits_per_sample,
            "total_samples": self.total_samples,
            "decoded_samples": self.decode.sample_frames,
            "dropped_samples": self.dropped_samples,
            "dropped_seconds": round(self.dropped_samples / self.sample_rate, 3)
            if self.sample_rate
            else 0.0,
            "streaminfo_md5_matches": self.md5_matches,
            "junk_bytes_before_first_frame": self.junk_bytes,
            "stray_padding_blocks": len(self.stray_padding),
            "method": self.method,
            "structure_findings": list(self.structure_findings),
            "decode": self.decode.document(),
        }


def sample_format_for(bits: int) -> SampleFormat:
    if bits <= 16:
        return "s16le"
    if bits <= 24:
        return "s24le"
    return "s32le"


def inspect_flac_source(
    path: Path,
    *,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> FlacSourceFacts:
    """The source's layout, STREAMINFO and error-tolerant decode (read-only)."""

    size = path.stat().st_size
    with path.open("rb") as stream:
        prefix = stream.read(3) == b"ID3"
        try:
            layout = read_flac_layout(stream, size)
        except FlacStructureError as exc:
            raise FlacRebuildError(
                f"The FLAC metadata cannot be read: {exc}", code="metadata_unreadable"
            ) from exc
        stream.seek(0)
        structure = audit_flac_structure(stream, size)
        stream.seek(layout.audio_offset)
        window = stream.read(min(_SCAN_LIMIT, size - layout.audio_offset))
    info = read_flac_streaminfo(path) if not prefix else None
    if info is None:
        raise FlacRebuildError(
            "An ID3 tag sits in front of the FLAC stream; the rebuild does not carry it.",
            code="id3_before_flac",
        )
    first: int | None = None
    position = window.find(b"\xff")
    while position != -1:
        header = parse_frame_header(window, position)
        if header is not None and header.number == 0:
            first = layout.audio_offset + position
            break
        position = window.find(b"\xff", position + 1)
    decode = decode_audio(
        path,
        ffmpeg=ffmpeg,
        sample_format=sample_format_for(info.bits_per_sample),
        channels=info.channels,
        sample_rate=info.sample_rate,
        is_cancelled=is_cancelled,
        runner=runner,
    )
    stray: tuple[tuple[int, int], ...] = ()
    last_header: int | None = None
    if first is not None and first > layout.audio_offset and structure.findings:
        found = _stray_padding(window[: first - layout.audio_offset], layout.audio_offset)
        if found:
            last_header = _last_block_header(path, layout.marker_offset)
            if last_header is not None and _sizes_fit(path):
                patched = repair_metadata_chain(read_song_bytes(path), found, last_header)
                audit = audit_flac_structure(io.BytesIO(patched), len(patched))
                stray = found if not audit.findings else ()
    return FlacSourceFacts(
        size_bytes=size,
        sample_rate=info.sample_rate,
        channels=info.channels,
        bits_per_sample=info.bits_per_sample,
        total_samples=info.total_samples,
        streaminfo_md5=info.md5,
        audio_offset=layout.audio_offset,
        first_frame_offset=first,
        structure_findings=tuple(finding.summary for finding in structure.findings),
        decode=decode,
        id3_prefix=prefix,
        stray_padding=stray,
        last_block_header=last_header if stray else None,
    )


def frames_pass(
    path: Path,
    facts: FlacSourceFacts,
    *,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> bool:
    """0.9.9: whether the audio is what was encoded: by the file's own MD5, else by the checksum of
    each frame. An ordinary decode says nothing about a changed byte."""

    if facts.md5_matches:
        return True
    return decode_audio(
        path,
        ffmpeg=ffmpeg,
        sample_format=sample_format_for(facts.bits_per_sample),
        channels=facts.channels,
        sample_rate=facts.sample_rate,
        require_valid_frame_checksums=True,
        is_cancelled=is_cancelled,
        runner=runner,
    ).clean


def _stray_padding(gap: bytes, offset: int) -> tuple[tuple[int, int], ...]:
    """The PADDING blocks (offset, total length) that exactly fill ``gap``, else ()."""

    blocks: list[tuple[int, int]] = []
    position = 0
    while position < len(gap):
        if position + 4 > len(gap) or gap[position] & 0x7F != _BLOCK_PADDING:
            return ()
        length = int.from_bytes(gap[position + 1 : position + 4], "big")
        if position + 4 + length > len(gap):
            return ()
        blocks.append((offset + position, 4 + length))
        position += 4 + length
    return tuple(blocks)


def _last_block_header(path: Path, marker: int) -> int | None:
    """The offset of the metadata block header that carries the *last* flag."""

    with path.open("rb") as stream:
        position = marker + 4
        for _ in range(_MAX_CHAIN_BLOCKS):
            stream.seek(position)
            header = stream.read(4)
            if len(header) != 4:
                return None
            if header[0] & 0x80:
                return position
            position += 4 + int.from_bytes(header[1:4], "big")
    return None


def repair_metadata_chain(
    data: bytes, stray: tuple[tuple[int, int], ...], last_header: int
) -> bytes:
    """Move the *last* flag from ``last_header`` to the final stray block (two bits at most)."""

    patched = bytearray(data)
    patched[last_header] &= 0x7F
    for offset, _length in stray:
        patched[offset] &= 0x7F
    patched[stray[-1][0]] |= 0x80
    return bytes(patched)


def repair_flac_metadata(
    source: Path,
    staged: Path,
    facts: FlacSourceFacts,
    *,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> FlacRebuildResult:
    """Write the metadata-block repair to ``staged`` (which must not exist) and check it: the
    frames and tags byte for byte, the same decoded PCM with no error, a clean structure audit
    and STREAMINFO's MD5 still the decoded audio's (when it was before)."""

    from mutagen import MutagenError

    from beatneat.audio import tag_preservation
    from beatneat.audio.id3_writer import ID3WriteError

    if not facts.stray_padding or facts.last_block_header is None:
        raise FlacRebuildError("No forgotten metadata block to repair.", code="not_applicable")
    if staged.exists():
        raise FlacRebuildError("The staging name is taken.", code="staging_exists")
    data = read_song_bytes(source)
    patched = repair_metadata_chain(data, facts.stray_padding, facts.last_block_header)
    with staged.open("xb") as handle:
        handle.write(patched)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        checks: dict[str, bool] = {}
        first = facts.first_frame_offset or 0
        checks["frames_identical"] = data[first:] == patched[first:]
        checks["changed_bytes_only_flags"] = (
            sum(
                1
                for left, right in zip(data[:first], patched[:first], strict=True)
                if left != right
            )
            <= 2
        )
        with staged.open("rb") as stream:
            audit = audit_flac_structure(stream, len(patched))
        checks["structure_audit"] = not audit.findings
        after = decode_audio(
            staged,
            ffmpeg=ffmpeg,
            sample_format=sample_format_for(facts.bits_per_sample),
            channels=facts.channels,
            sample_rate=facts.sample_rate,
            is_cancelled=is_cancelled,
            runner=runner,
        )
        checks["decoded_audio_identical"] = after.sha256 == facts.decode.sha256
        checks["decodes_cleanly"] = after.clean
        checks["streaminfo_md5"] = not facts.md5_matches or after.md5 == facts.streaminfo_md5
        try:
            tag_preservation.require_preserved(
                tag_preservation.capture(source),
                tag_preservation.capture(staged, ".flac"),
                tag_preservation.WriteScope(frozenset(), "flac metadata repair"),
                label="repaired",
            )
            checks["tags_preserved"] = True
        except (ID3WriteError, MutagenError):
            checks["tags_preserved"] = False
        if not all(checks.values()):
            failed = ", ".join(name for name, ok in checks.items() if not ok)
            raise FlacRebuildError(f"The repaired FLAC failed: {failed}.", code="verification")
    except (FlacRebuildError, LosslessCodecError, OSError, ValueError) as exc:
        staged.unlink(missing_ok=True)  # the staged file made here, never the source
        if isinstance(exc, FlacRebuildError):
            raise
        raise FlacRebuildError(str(exc)[:300], code="verification") from exc
    return FlacRebuildResult(
        staged=staged,
        sha256=hashlib.sha256(patched).hexdigest(),
        size_bytes=len(patched),
        decoded_samples=after.sample_frames,
        dropped_samples=facts.dropped_samples,
        checks=checks,
        carried_blocks={"stray_padding_blocks_joined": len(facts.stray_padding)},
    )


@dataclass(frozen=True, slots=True)
class FlacRebuildResult:
    staged: Path
    sha256: str
    size_bytes: int
    decoded_samples: int
    dropped_samples: int
    checks: dict[str, bool]
    carried_blocks: dict[str, int]

    def document(self) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "decoded_samples": self.decoded_samples,
            "dropped_samples": self.dropped_samples,
            "checks": dict(self.checks),
            "carried_blocks": dict(self.carried_blocks),
        }


def rebuild_flac(
    source: Path,
    staged: Path,
    facts: FlacSourceFacts,
    *,
    ffmpeg: str,
    compression_level: int,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> FlacRebuildResult:
    """Write the rebuilt FLAC to ``staged`` (which must not exist) and check it (see the module).

    A failed check removes the staged file (made here) and raises ``FlacRebuildError``.
    """

    if staged.exists():
        raise FlacRebuildError("The staging name is taken.", code="staging_exists")
    if not 0 <= compression_level <= 8:
        raise FlacRebuildError("The FLAC compression level is 0-8.", code="settings")
    sample_format = sample_format_for(facts.bits_per_sample)
    codec = {"s16le": "pcm_s16le", "s24le": "pcm_s24le", "s32le": "pcm_s32le"}[sample_format]
    sha = hashlib.sha256()
    count = 0

    def consume(chunk: bytes) -> None:
        nonlocal count
        sha.update(chunk)
        count += len(chunk)

    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-n",
        "-v",
        "error",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-fflags",
        "+bitexact",
        "-flags:a",
        "+bitexact",
        "-c:a",
        "flac",
        "-compression_level",
        str(compression_level),
        "-f",
        "flac",
        str(staged),
        "-map",
        "0:a:0",
        "-c:a",
        codec,
        "-f",
        sample_format,
        "pipe:1",
    ]
    try:
        completed = runner(
            command, timeout=_timeout_for(source), on_stdout=consume, is_cancelled=is_cancelled
        )
    except OSError as exc:
        raise FlacRebuildError(f"ffmpeg could not start: {exc}", code="ffmpeg") from exc
    try:
        if completed.cancelled or completed.timed_out:
            raise FlacRebuildError(
                "The rebuild was cancelled or ran out of time.", code="cancelled"
            )
        if not staged.is_file():
            raise FlacRebuildError(
                "ffmpeg wrote no FLAC: " + " ".join(completed.stderr.split())[:300],
                code="encode_failed",
            )
        width = facts.channels * int(sample_format[1:3]) // 8
        decoded_samples = count // width if width else 0
        checks: dict[str, bool] = {}
        checks["same_decode_as_inspection"] = sha.hexdigest() == facts.decode.sha256
        info = read_flac_streaminfo(staged)
        checks["sample_rate"] = info.sample_rate == facts.sample_rate
        checks["channels"] = info.channels == facts.channels
        checks["bits_per_sample"] = info.bits_per_sample == facts.bits_per_sample
        checks["total_samples"] = info.total_samples == decoded_samples
        after = decode_audio(
            staged,
            ffmpeg=ffmpeg,
            sample_format=sample_format,
            channels=facts.channels,
            sample_rate=facts.sample_rate,
            is_cancelled=is_cancelled,
            runner=runner,
        )
        checks["streaminfo_md5"] = info.md5 == after.md5
        checks["decoded_audio_identical"] = after.sha256 == facts.decode.sha256
        checks["decodes_cleanly"] = after.clean
        carried = carry_flac_metadata(source, staged)
        checks["tags_preserved"] = True
        with staged.open("rb") as stream:
            audit = audit_flac_structure(stream, staged.stat().st_size)
        checks["structure_audit"] = not audit.findings
        if not all(checks.values()):
            failed = ", ".join(name for name, ok in checks.items() if not ok)
            raise FlacRebuildError(f"The rebuilt FLAC failed: {failed}.", code="verification")
        data = read_song_bytes(staged)
    except (FlacRebuildError, LosslessCodecError, OSError, ValueError) as exc:
        staged.unlink(missing_ok=True)  # the staged file made here, never the source
        if isinstance(exc, FlacRebuildError):
            raise
        raise FlacRebuildError(str(exc)[:300], code="verification") from exc
    return FlacRebuildResult(
        staged=staged,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        decoded_samples=decoded_samples,
        dropped_samples=facts.dropped_samples,
        checks=checks,
        carried_blocks=carried,
    )


def read_flac_blocks(path: Path) -> list[tuple[int, bytes]]:
    """Every metadata block as (type, content), byte for byte. mutagen's own reading loses what
    it cannot decode: a Latin-1 comment, a comment without a name."""

    blocks: list[tuple[int, bytes]] = []
    with path.open("rb") as stream:
        layout = read_flac_layout(stream, path.stat().st_size)
        stream.seek(layout.marker_offset + 4)
        for _ in range(layout.metadata_blocks):
            header = stream.read(4)
            blocks.append((header[0] & 0x7F, stream.read(int.from_bytes(header[1:4], "big"))))
    return blocks


def write_flac_blocks(path: Path, blocks: list[tuple[int, bytes]]) -> None:
    """Give ``path`` (a staged file) exactly these metadata blocks, and padding after them."""

    from mutagen import MutagenError
    from mutagen.flac import FLAC, MetadataBlock

    chain: list[Any] = []
    for code, content in blocks:
        block: Any = cast(Any, MetadataBlock)(content)
        block.code = code
        chain.append(block)
    try:
        audio: Any = cast(Any, FLAC)(path)
        audio.metadata_blocks, audio.cuesheet, audio.seektable = chain, None, None
        audio.save(padding=lambda _info: 8192)
    except MutagenError as exc:
        raise FlacRebuildError(
            f"The metadata could not be written: {exc}"[:300], code="tags_not_preserved"
        ) from exc
    if [block for block in read_flac_blocks(path) if block[0] != _BLOCK_PADDING] != blocks:
        raise FlacRebuildError(
            "The metadata blocks are not the original's.", code="tags_not_preserved"
        )


def flac_comments(content: bytes) -> tuple[bytes, list[bytes]]:
    """A comment block's vendor string and its comments, each with its size in front; what follows
    the last one belongs to no tag and is left out."""

    position = 0

    def sized() -> bytes:
        nonlocal position
        start = position
        stop = len(content) + 1
        if start + 4 <= len(content):
            stop = start + 4 + int(struct.unpack_from("<I", content, start)[0])
        if stop > len(content):
            raise FlacRebuildError(
                "The tags in the file are damaged: a comment is cut short.", code="tags_damaged"
            )
        position = stop
        return content[start:stop]

    vendor = sized()
    if position + 4 > len(content):
        raise FlacRebuildError(
            "The tags in the file are damaged: the comments are cut short.", code="tags_damaged"
        )
    (count,) = struct.unpack_from("<I", content, position)
    position += 4
    return vendor, [sized() for _ in range(count)]


def _fitting_picture(content: bytes) -> bytes:
    """The picture block, as long as its picture: the bytes after it go, and the size of a picture
    that is cut short becomes the size of what is there."""

    position = 4
    try:
        for _ in range(2):  # the type and the description
            position += 4 + int(struct.unpack_from(">I", content, position)[0])
        size = int(struct.unpack_from(">I", content, position + 16)[0])
    except struct.error as error:
        raise FlacRebuildError(
            "A picture in the file is damaged. Replace the cover first.", code="picture_damaged"
        ) from error
    image = content[position + 20 : position + 20 + size]
    return content[: position + 16] + struct.pack(">I", len(image)) + image


def carried_blocks(source: Path) -> list[tuple[int, bytes]]:
    """The metadata a new file takes over from ``source``, byte for byte: everything but STREAMINFO,
    the padding and the seek table.

    Most programs look for the next block where the comments or the picture end, not where their
    block does. After a block with a stray byte, or with another size than its picture, they find
    nothing more. In the source that can go unnoticed (it is the last block), but in the new file
    padding follows. So such a block gets the size of its content; what cannot be read is refused.
    """

    blocks = []
    for code, content in read_flac_blocks(source):
        if code in _DROPPED_SOURCE_BLOCKS:
            continue
        if code == _BLOCK_COMMENTS:
            vendor, comments = flac_comments(content)
            content = vendor + struct.pack("<I", len(comments)) + b"".join(comments)
        elif code == _BLOCK_PICTURE:
            content = _fitting_picture(content)
        blocks.append((code, content))
    return blocks


def _sizes_fit(source: Path) -> bool:
    """Whether every block ends where its content does, so that the blocks can stay as they are."""

    try:
        carried = carried_blocks(source)
    except FlacRebuildError:
        return False
    return carried == [
        block for block in read_flac_blocks(source) if block[0] not in _DROPPED_SOURCE_BLOCKS
    ]


def carry_flac_metadata(source: Path, staged: Path) -> dict[str, int]:
    """Give ``staged`` the source's comments, pictures and other blocks (:func:`carried_blocks`) and
    keep its own STREAMINFO and seek table. Raises ``FlacRebuildError`` unless exactly they are
    written and the usual readers find every one of them."""

    from mutagen import MutagenError
    from mutagen.flac import FLAC

    with source.open("rb") as stream:
        if stream.read(3) == b"ID3":
            raise FlacRebuildError(
                "An ID3 tag sits in front of the FLAC stream and would be lost.",
                code="tags_not_preserved",
            )
    kept = [block for block in read_flac_blocks(staged) if block[0] in _KEPT_BLOCKS]
    carried = carried_blocks(source)
    write_flac_blocks(staged, kept + carried)
    try:
        found = [int(block.code) for block in cast(Any, FLAC)(staged).metadata_blocks]
    except MutagenError as exc:
        raise FlacRebuildError(
            "The tags of the new file cannot be read back.", code="tags_not_preserved"
        ) from exc
    if [code for code in found if code != _BLOCK_PADDING] != [code for code, _ in kept + carried]:
        raise FlacRebuildError(
            "The tags of the new file cannot all be read back.", code="tags_not_preserved"
        )
    counts: dict[str, int] = {}
    names = {2: "application", 4: "vorbis_comment", 5: "cuesheet", 6: "picture"}
    for code, _content in carried:
        name = names.get(code, f"block{code}")
        counts[name] = counts.get(name, 0) + 1
    return counts


def _timeout_for(path: Path) -> float:
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return max(_MINIMUM_TIMEOUT_SECONDS, size / (1024 * 1024) * _SECONDS_PER_MEBIBYTE)


__all__ = [
    "FlacRebuildError",
    "FlacRebuildResult",
    "FlacSourceFacts",
    "carried_blocks",
    "carry_flac_metadata",
    "flac_comments",
    "frames_pass",
    "inspect_flac_source",
    "read_flac_blocks",
    "rebuild_flac",
    "repair_flac_metadata",
    "repair_metadata_chain",
    "sample_format_for",
    "write_flac_blocks",
]
