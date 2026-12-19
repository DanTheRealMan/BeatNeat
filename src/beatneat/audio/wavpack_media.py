"""WavPack inventory and payload-preserving APEv2 rewrites."""

from __future__ import annotations

import struct
from io import BytesIO
from os import fstat
from pathlib import Path
from typing import Any, BinaryIO, Final, cast

from mutagen.wavpack import WavPack, WavPackInfo

from beatneat.audio.ape_media import ApeLayout, ApeStructureError, read_ape_layout
from beatneat.audio.ape_tagged_media import ApeTaggedBackend, PacketStructure
from beatneat.domain.audio_quality import HeaderFacts

_HEADER: Final = struct.Struct("<4sIHBBIIIII")
_HYBRID: Final = 0x8
_INITIAL: Final = 0x800
_FINAL: Final = 0x1000
_MAX_BLOCKS: Final = 65_536
HYBRID_REFUSAL: Final = (
    "Changing this WavPack path could detach or attach a separate .wvc correction file. "
    "Keep the WavPack file at its current path."
)


def _validate(
    stream: BinaryIO, layout: ApeLayout, *, for_path_change: bool = False
) -> PacketStructure:
    cursor = layout.audio_start
    blocks = 0
    samples = 0
    declared: int | None = None
    pending_group = 0
    hybrid = False
    while cursor < layout.audio_end:
        if blocks >= _MAX_BLOCKS:
            raise ApeStructureError("Too many WavPack blocks to verify safely.")
        stream.seek(cursor)
        head = stream.read(_HEADER.size)
        if len(head) != _HEADER.size or cursor + _HEADER.size > layout.audio_end:
            raise ApeStructureError("The final WavPack block header is cut short.")
        marker, size, version, high_index, high_total, total, index, count, flags, _ = (
            _HEADER.unpack(head)
        )
        if marker != b"wvpk" or not 0x402 <= version <= 0x410:
            raise ApeStructureError("The WavPack 4/5 block signature or version is invalid.")
        cursor += size + 8
        if size < 24 or size % 2 or cursor > layout.audio_end:
            raise ApeStructureError("A WavPack block extends outside the audio data.")
        blocks += 1
        if not count:
            continue
        if version >= 0x410:
            index += high_index << 32
            # 0xffffffff is reserved as an unknown total for all high-byte values.
            if total != 0xFFFFFFFF:
                total += high_total * 0xFFFFFFFF
        if index != samples or bool(flags & _INITIAL) == bool(pending_group):
            raise ApeStructureError("WavPack blocks do not form consecutive sample groups.")
        if pending_group not in {0, count}:
            raise ApeStructureError("WavPack channels disagree on their sample count.")
        if declared is None and total not in {0, 0xFFFFFFFF}:
            declared = total
        # WavPack permits a stream to switch between lossless and hybrid blocks.
        hybrid |= bool(flags & _HYBRID)
        pending_group = count
        if flags & _FINAL:
            samples += count
            pending_group = 0
    if not samples or pending_group or (declared is not None and declared != samples):
        raise ApeStructureError("The WavPack stream has an incomplete sample count.")
    # A tag write preserves every block and returns to the same path. Only path-changing
    # operations would detach the correction stream, which the single-file journal cannot move.
    return PacketStructure(
        blocks, blocks * _HEADER.size, HYBRID_REFUSAL if for_path_change and hybrid else None
    )


def wavpack_decode_header(path: Path) -> HeaderFacts:
    """Only for measuring a decode. A complete header can precede a cut-short first block.

    Read the stream's own sample total, never a sum of the surviving blocks (Mutagen's
    estimate when the total is unknown). Writes and duplicate ranking still require the
    complete block through their normal layout checks.
    """

    raw, _complete = _first_sample_header(path)
    _, _, version, high_index, high_total, total, index, count, flags, _ = _HEADER.unpack(raw)
    info = cast(Any, WavPackInfo)(BytesIO(raw))
    seconds = None
    if version >= 0x410:
        index += high_index << 32
        if total != 0xFFFFFFFF:
            total += high_total * 0xFFFFFFFF
    if not index and flags & _INITIAL and total != 0xFFFFFFFF and total >= count:
        seconds = round(total / info.sample_rate, 3)
    return HeaderFacts(
        codec="wavpack",
        lossless=not flags & _HYBRID,
        sample_rate=int(info.sample_rate),
        channels=int(info.channels),
        duration_seconds=seconds,
    )


def _first_sample_header(path: Path) -> tuple[bytes, bool]:
    """The first sample block header and whether its entire payload is present."""

    with path.open("rb") as stream:
        layout = read_ape_layout(stream, fstat(stream.fileno()).st_size)
        cursor = layout.audio_start
        # Standard WavPack starts with audio or a small run of metadata-only blocks.
        for _ in range(32):
            if cursor + _HEADER.size > layout.audio_end:
                break
            stream.seek(cursor)
            raw = stream.read(_HEADER.size)
            if len(raw) != _HEADER.size:
                break
            marker, size, version, _, _, _, _, count, _, _ = _HEADER.unpack(raw)
            if marker != b"wvpk" or not 0x402 <= version <= 0x410 or size < 24 or size % 2:
                break
            cursor += size + 8
            if count:
                return raw, cursor <= layout.audio_end
    raise ApeStructureError("No WavPack audio block was found near the beginning of the file.")


def wavpack_is_hybrid(path: Path) -> bool:
    """Read the first complete sample block's codec flags without loading any audio data."""

    raw, complete = _first_sample_header(path)
    if not complete:
        raise ApeStructureError("The first WavPack audio block is cut short.")
    return bool(_HEADER.unpack(raw)[8] & _HYBRID)


def wavpack_is_lossless(path: Path) -> bool:
    """Confirm self-contained lossless WavPack from the stream header."""

    try:
        return not wavpack_is_hybrid(path)
    except (OSError, ApeStructureError):
        return False


def wavpack_path_change_refusal(path: Path, target: Path | None = None) -> str | None:
    """Prevent single-file moves from dropping a source or adopting a target correction file."""

    if path.suffix.casefold() != ".wv" and (target is None or target.suffix.casefold() != ".wv"):
        return None
    try:
        for candidate in (path, target):
            if candidate is not None:
                try:
                    candidate.with_suffix(".wvc").lstat()
                except FileNotFoundError:
                    continue
                return HYBRID_REFUSAL
        with path.open("rb") as stream:
            layout = read_ape_layout(stream, fstat(stream.fileno()).st_size)
            return _validate(stream, layout, for_path_change=True).read_only_reason
    except (OSError, ApeStructureError):
        return "The WavPack block flags could not be verified before changing the path."


BACKEND = ApeTaggedBackend("WavPack", ".wv", cast(Any, WavPack), _validate).backend()
