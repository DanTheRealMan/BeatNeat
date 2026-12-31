"""Rebuild an MP3's playing-time header without touching its audio (0.8.x, part D1).

Readers take an MP3's length and bit rate from the first frame. With a Xing/Info (or VBRI) header
there, they read its frame count; without one they estimate from the first frame's bit rate,
which for a variable-bit-rate stream can be several times wrong. Plex, ffmpeg and fpcalc estimate
too. Damaged-looking files in one library were five kinds of the same problem:

* a VBR stream with no VBR header (the iPod "Guess Who Greatest Hits" rips): Mutagen estimated
  126.95 s, ffmpeg 157.27 s, and the 6,789 frames play 177.35 s;
* a first frame LAME reserved for its header but never filled ("LAME3.96U" where "Xing" belongs,
  at 32 kb/s): Mutagen estimated 1,355.67 s for 339.15 s of audio;
* a Xing header whose frame count is 0 (no playing time could be read) or whose byte count is 0
  (no bit rate could be read);
* 46 KB of bytes that are not frames between the ID3 tag and the first frame, where Mutagen found
  a false 11.025 kHz frame header.

This module reads the stream (:func:`read_layout`), says what is wrong (:func:`diagnose`) and
builds the repaired bytes (:func:`rebuild`): the ID3v2 tag (with any TLEN frame set to the decoded
length), one new Xing (or Info, for a constant bit rate) frame with the counted frames, bytes and a
seek table, then every playable audio frame, any bytes after them and the trailer tags. A VBR
frame decoders already skip is replaced. Normally the first audio frame is kept and the new
header goes in front. A VBR frame with a LAME/Lavf gapless tag or a supported VBRI layout is
patched in place. A version 1 VBRI metadata frame whose seek table won't fit can be replaced
with Xing or Info on manual confirmation. The manual repair can also correct a complete
frame's two-byte MPEG checksum, drop one unplayed broken first frame, or remove only zero
bytes between complete audio frames after checking recorded lengths.
The caller proves by decoding both files that the audio is identical. Nothing here reads or
writes a file.
"""

from __future__ import annotations

import io
import struct
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, Literal, cast

from beatneat.audio.mpeg_duration import FrameHeader, parse_frame_header, read_vbr_header
from beatneat.audio.mpeg_frame_damage import (
    FrameCheck,
    FrameDamage,
    LengthCheck,
    check_lengths,
    leading_damage,
)

# A sync point counts after this many consecutive frames of one stream (or a shorter run that
# ends exactly at the audio end), so tag or picture bytes are never mistaken for audio.
_CONFIRMED_FRAMES: Final = 4
# Damage that leaves the frames around it whole: lost or spliced frames, junk and zeros.
_BETWEEN_INTACT_FRAMES: Final = frozenset({"reservoir", "overlap", "damaged_bytes", "zero_gap"})
# The new header's fields: frames, bytes and a 100-entry seek table.
_XING_FLAGS: Final = 0x0000_0007
_TOC_ENTRIES: Final = 100
# The readers' tolerance: a header length within this of the frames' length is right.
LENGTH_TOLERANCE_SECONDS: Final = 1.0
# 0.9.10: audio in another format around the counted frames, from this length on, is the listener's.
OTHER_AUDIO_SECONDS: Final = 0.5
# Correct a short TLEN beyond this tolerance. A longer claim may signal lost audio.
TLEN_TOLERANCE_MS: Final = 1_000
# A VBR header's byte count this far from the stream's describes another stream.
CLAIM_TOLERANCE: Final = 0.10
_GAPLESS_ENCODERS: Final = (b"LAME", b"Lavf", b"Lavc")
_BITRATE_INDEXES: Final = range(1, 15)
_VBRI_OFFSET: Final = 36
_VBRI_COUNTS: Final = _VBRI_OFFSET + 10
_VBRI_TABLE: Final = _VBRI_OFFSET + 26
_MPEG_CHECKSUM_PROBLEM: Final = "mpeg_crc_mismatch"
type ManualRepair = Literal["replace_vbri", "drop_leading_frame", "remove_zero_gaps"]

Problem = Literal[
    "vbr_header_missing",
    "vbr_header_incomplete",
    "vbr_header_frames_wrong",
    "vbr_header_bytes_wrong",
    "leading_junk",
    "broken_leading_frame",
    "leading_zeros",
    "zero_gaps",
    "header_misread",
    "tlen_wrong",
    "vbri_seek_table_wrong",
    "mpeg_crc_mismatch",
]
Refusal = Literal[
    "not_mpeg_layer_3",
    "no_frame_stream",
    "header_claims_longer_stream",
    "header_claims_shorter_stream",
    "gapless_frame_count",
    "vbr_header_layout",
    "vbri_layout",
    "vbri_incomplete_stream",
    "mpeg_crc_incomplete_stream",
    "tag_block_before_audio",
    "damaged_audio_frames",
    "gap_borrowed_start",
    "gap_trailing_data",
    "leading_audio_unverified",
    "audio_missing",
    "length_unverified",
]

PROBLEM_TEXT: Final[dict[str, str]] = {
    "vbr_header_missing": "The stream changes bit rate but has no VBR header, so players "
    "estimate its length.",
    "vbr_header_incomplete": "The VBR header has no frame count or no byte count.",
    "vbr_header_frames_wrong": "The VBR header's frame count is not the stream's.",
    "vbr_header_bytes_wrong": "The VBR header's byte count is not the stream's.",
    "leading_junk": "There are stray bytes between the ID3 tag and the first MPEG frame.",
    "broken_leading_frame": "A broken or different first frame precedes the audio.",
    "zero_gaps": "Zero bytes separate complete frames.",
    "leading_zeros": "A long stretch of zero bytes precedes the first frame.",
    "header_misread": "Readers take a wrong length, bit rate or sample rate from the start of "
    "the file.",
    "tlen_wrong": "The ID3 length frame (TLEN) gives another playing time.",
    "vbri_seek_table_wrong": "The VBRI seek table does not match the MPEG frame positions.",
    "mpeg_crc_mismatch": "One or more MPEG frame checksums do not match their frame headers.",
}
REFUSAL_TEXT: Final[dict[str, str]] = {
    "not_mpeg_layer_3": "Not an MPEG Layer III stream.",
    "no_frame_stream": "No confirmed run of MPEG frames was found.",
    "header_claims_longer_stream": "The VBR header describes a longer stream than the file "
    "holds: the file may be cut short. Replace it from a backup copy instead.",
    "header_claims_shorter_stream": "The VBR header describes a shorter stream than the file "
    "holds: several recordings may be joined. Listen to it first.",
    "gapless_frame_count": "The header's gapless (LAME) data depends on its frame count, so a "
    "rewrite would change how players trim the end.",
    "vbr_header_layout": "The VBR header lacks the fields a gapless tag needs; it is not "
    "rewritten.",
    "vbri_layout": "The VBRI header or its seek table cannot be rebuilt within the original frame.",
    "vbri_incomplete_stream": "The VBRI repair needs complete, consecutive audio frames.",
    "mpeg_crc_incomplete_stream": "The MPEG checksum repair needs complete, consecutive frames.",
    "damaged_audio_frames": "The damaged frames may contain sound. Replace this file with a "
    "complete copy.",
    "gap_borrowed_start": "The first frames need data from before the start of this recording. "
    "BeatNeat cannot verify gap removal.",
    "gap_trailing_data": "Extra bytes after the last frame prevent verification of gap removal.",
    "leading_audio_unverified": "Removing the first frame could change what you hear. "
    "Keep this file or replace it with a complete copy.",
    "audio_missing": "Some audio appears to be missing. Replace this file with a complete copy.",
    "length_unverified": "The file's length information cannot be verified.",
    "decode_length_unverified": "The decoder did not play the expected samples cleanly. "
    "The file is left as it is.",
    "tag_block_before_audio": "A tag block lies between the ID3 tag and the first frame; it is "
    "not removed.",
}


class HeaderRepairError(ValueError):
    """The header cannot be rebuilt safely; the file is unchanged."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class VbriSeekTable:
    entries: int
    scale: int
    width: int
    frames_per_entry: int
    data: bytes


@dataclass(frozen=True, slots=True)
class VbrFrame:
    """The first frame's Xing/Info or VBRI header."""

    offset: int
    length: int
    kind: Literal["Xing", "Info", "VBRI"]
    frames: int | None
    byte_count: int | None
    flags: int | None
    # A LAME/Lavf/Lavc tag follows: decoders trim the start by its encoder delay.
    gapless: bool
    # ffmpeg skips the frame (a frame or byte count is set); otherwise it decodes it as audio.
    skipped_by_decoders: bool
    vbri_seek: VbriSeekTable | None = None
    vbri_metadata_only: bool = False
    music_bytes: int | None = None
    trim_samples: int | None = None

    def document(self) -> dict[str, Any]:
        return {
            "offset": self.offset,
            "length": self.length,
            "kind": self.kind,
            "frames": self.frames,
            "bytes": self.byte_count,
            "gapless": self.gapless,
            "skipped_by_decoders": self.skipped_by_decoders,
            "lame_music_bytes": self.music_bytes,
            "gapless_trim_samples": self.trim_samples,
        }


@dataclass(frozen=True, slots=True)
class TlenFrame:
    """An ID3v2.3/2.4 TLEN frame: where it is and the milliseconds it gives (None: unreadable)."""

    offset: int
    size: int
    milliseconds: int | None
    patchable: bool
    # Where the tag's frames end (its zero padding follows, up to the tag's end).
    frames_end: int = 0


@dataclass(frozen=True, slots=True)
class MpegStreamLayout:
    """Where the tags, any VBR header and every audio frame of one MP3 are."""

    size: int
    audio_start: int
    audio_end: int
    first_frame: int
    vbr: VbrFrame | None
    frames_start: int
    frames_end: int
    frame_offsets: tuple[int, ...]
    samples_per_frame: int
    sample_rate: int
    channel_mode: int
    bitrates: frozenset[int]
    gap_bytes: int
    header_bytes: bytes
    lame_leftover: bool
    truncated_final_frame: bool
    tlen: TlenFrame | None = None
    leading_tag_block: bool = False
    leading_junk_nonzero: bool = False
    mpeg_crc_patches: tuple[tuple[int, bytes], ...] = ()
    damage: tuple[FrameDamage, ...] = ()
    damage_count: int = 0
    broken_leading_frame: bool = False
    ambiguous_tlen: bool = False
    retain_zero_gaps: bool = False
    # Read for a repair nobody asked for by name (Full Auto, Apply, duplicate cleanup).
    automatic: bool = False

    @property
    def frame_count(self) -> int:
        return len(self.frame_offsets)

    @property
    def samples(self) -> int:
        return self.frame_count * self.samples_per_frame

    @property
    def decoded_samples(self) -> int:
        return self.samples - ((self.vbr.trim_samples or 0) if self.vbr else 0)

    @property
    def seconds(self) -> float:
        return self.samples / self.sample_rate if self.sample_rate else 0.0

    @property
    def leading_junk(self) -> int:
        return self.first_frame - self.audio_start

    @property
    def leading_gap_bytes(self) -> int:
        if self.damage and self.damage[0].kind == "leading_zeros":
            return self.damage[0].size
        return 0

    @property
    def prefix_exceeds_one_remnant(self) -> bool:
        """A cut can leave part of even the longest padded frame for this stream."""
        if not self.leading_junk_nonzero:
            return False
        version = (self.header_bytes[1] >> 3) & 3
        longest = _frame_length(version, _bitrate_table(version)[-1], self.sample_rate) + 1
        return self.leading_junk >= longest

    @property
    def trailing_bytes(self) -> int:
        return self.audio_end - self.frames_end

    @property
    def variable_bitrate(self) -> bool:
        return len(self.bitrates) > 1

    @property
    def complete_stream(self) -> bool:
        return not (self.gap_bytes or self.trailing_bytes or self.truncated_final_frame)

    @property
    def manual_repair(self) -> ManualRepair | None:
        """Repairs that need their own explicit Repair duration header confirmation."""

        if self.broken_leading_frame:
            return "drop_leading_frame"
        if self.leading_gap_bytes or (
            not self.retain_zero_gaps and any(hit.kind == "zero_gap" for hit in self.damage)
        ):
            return "remove_zero_gaps"
        if self.vbr is not None and self.vbr.kind == "VBRI":
            table = self.vbr.vbri_seek
            if table is None or _updated_vbri_table(self, table) is None:
                return "replace_vbri"
        return None

    @property
    def stream_bytes(self) -> int:
        """The bytes a VBR header counts: its own frame onward, up to the trailer tags."""

        start = self.vbr.offset if self.vbr is not None else self.first_frame
        return self.audio_end - start

    def document(self) -> dict[str, Any]:
        return {
            "audio_start": self.audio_start,
            "audio_end": self.audio_end,
            "first_frame": self.first_frame,
            "leading_junk_bytes": self.leading_junk,
            "vbr_header": None if self.vbr is None else self.vbr.document(),
            "frames": self.frame_count,
            "seconds": round(self.seconds, 3),
            "sample_rate": self.sample_rate,
            "bitrates_kbps": sorted(self.bitrates),
            "variable_bitrate": self.variable_bitrate,
            "gap_bytes": self.gap_bytes + self.leading_gap_bytes,
            "trailing_bytes": self.trailing_bytes,
            "truncated_final_frame": self.truncated_final_frame,
            "lame_leftover_frame": self.lame_leftover,
            "tlen_ms": None if self.tlen is None else self.tlen.milliseconds,
            "mpeg_checksum_mismatches": len(self.mpeg_crc_patches),
            "damage_count": self.damage_count,
            "damage": [hit.document() for hit in self.damage],
        }


@dataclass(frozen=True, slots=True)
class ReaderView:
    """What a header reader (Mutagen) takes from the file's start."""

    seconds: float | None
    bitrate: int | None
    sample_rate: int | None

    def document(self) -> dict[str, Any]:
        return {
            "seconds": None if self.seconds is None else round(self.seconds, 3),
            "bitrate": self.bitrate,
            "sample_rate": self.sample_rate,
        }


@dataclass(frozen=True, slots=True)
class Diagnosis:
    """What is wrong with the header, or why it is not rebuilt."""

    problems: tuple[str, ...] = ()
    refusal: str | None = None
    reader: ReaderView | None = None
    length_message: str | None = None

    @property
    def repairable(self) -> bool:
        return bool(self.problems) and self.refusal is None

    def messages(self) -> list[str]:
        texts = [PROBLEM_TEXT.get(code, code) for code in self.problems]
        if self.length_message:
            texts.append(self.length_message)
        if self.refusal and not (
            self.length_message
            and self.refusal
            in {"audio_missing", "length_unverified", "header_claims_longer_stream"}
        ):
            texts.append(REFUSAL_TEXT.get(self.refusal, self.refusal))
        return texts


@dataclass(frozen=True, slots=True)
class Rebuild:
    """The repaired bytes and what changed."""

    data: bytes
    header_kind: Literal["Xing", "Info", "VBRI"] | None
    header_action: Literal["inserted", "replaced", "patched", "unchanged"]
    header_frames: int
    header_bytes: int
    dropped_leading_bytes: int
    tlen_before_ms: int | None
    tlen_after_ms: int | None
    # Where corresponding audio and trailers begin. Only listed MPEG checksum fields can differ.
    source_audio_from: int
    result_audio_from: int
    notes: tuple[str, ...] = field(default_factory=tuple)
    mpeg_checksums_repaired: int = 0
    manual_repair: ManualRepair | None = None
    damage: tuple[FrameDamage, ...] = ()
    length_evidence: str | None = None
    tlen_warning: str | None = None
    # 0.9.10: what the file plays besides the counted stream (``other_audio_seconds``).
    other_audio_seconds: float = 0.0

    def document(self) -> dict[str, Any]:
        return {
            "header": self.header_kind,
            "action": self.header_action,
            "frames": self.header_frames,
            "bytes": self.header_bytes,
            "dropped_leading_bytes": self.dropped_leading_bytes,
            "tlen_before_ms": self.tlen_before_ms,
            "tlen_after_ms": self.tlen_after_ms,
            "size_bytes": len(self.data),
            "notes": list(self.notes),
            "mpeg_checksums_repaired": self.mpeg_checksums_repaired,
            **({"manual_repair": self.manual_repair} if self.manual_repair else {}),
            **({"damage": [hit.document() for hit in self.damage]} if self.damage else {}),
            **({"length_evidence": self.length_evidence} if self.length_evidence else {}),
            **({"tlen_warning": self.tlen_warning} if self.tlen_warning else {}),
            **(
                {"other_audio_seconds": self.other_audio_seconds}
                if self.other_audio_seconds
                else {}
            ),
        }


# -- reading ---------------------------------------------------------------------------------


def id3v2_end(data: bytes) -> int:
    """Where the audio region starts: after an ID3v2 tag (and its footer), else 0."""

    if len(data) < 10 or not data.startswith(b"ID3") or any(b & 0x80 for b in data[6:10]):
        return 0
    size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
    end = 10 + size + (10 if data[5] & 0x10 else 0)
    return end if end <= len(data) else 0


def trailer_start(data: bytes) -> int:
    """Where the audio region ends: before an ID3v1 trailer and an APEv2 tag before it."""

    end = len(data)
    if end >= 128 and data[end - 128 : end - 125] == b"TAG":
        end -= 128
    if end >= 32 and data[end - 32 : end - 24] == b"APETAGEX":
        size = int.from_bytes(data[end - 20 : end - 16], "little")
        flags = int.from_bytes(data[end - 12 : end - 8], "little")
        total = size + (32 if flags & (1 << 31) else 0)
        if 32 <= total <= end:
            end -= total
    return end


def _side_info_size(header: FrameHeader) -> int:
    mono = header.channel_mode == 3
    if header.version_bits == 3:
        return 17 if mono else 32
    return 9 if mono else 17


def _layer_iii(header: FrameHeader | None) -> bool:
    return header is not None and header.layer == 3


def _confirmed_sync(
    data: bytes, start: int, end: int, *, signature: tuple[int, int, int] | None = None
) -> int | None:
    """The first position where a confirmed run of same-stream Layer III frames begins."""

    candidate = data.find(b"\xff", start, max(start, end - 3))
    while candidate != -1:
        first = parse_frame_header(data, candidate)
        if _layer_iii(first) and first is not None:
            wanted = signature or first.signature
            position = candidate
            frames = 0
            while frames < _CONFIRMED_FRAMES and position + 4 <= end:
                header = parse_frame_header(data, position)
                if (
                    header is None
                    or header.signature != wanted
                    or header.layer != 3
                    or position + header.length > end
                ):
                    break
                frames += 1
                position += header.length
            if frames >= _CONFIRMED_FRAMES or (frames >= 2 and position == end):
                return candidate
        candidate = data.find(b"\xff", candidate + 1, max(candidate + 1, end - 3))
    return None


def _vbr_frame(data: bytes, offset: int, header: FrameHeader) -> VbrFrame | None:
    frame = data[offset : offset + header.length]
    xing = 4 + _side_info_size(header)
    tag = frame[xing : xing + 4]
    if tag in {b"Xing", b"Info"} and len(frame) >= xing + 8:
        flags = int.from_bytes(frame[xing + 4 : xing + 8], "big")
        position = xing + 8
        frames = byte_count = None
        if flags & 0x1 and len(frame) >= position + 4:
            frames = int.from_bytes(frame[position : position + 4], "big")
            position += 4
        if flags & 0x2 and len(frame) >= position + 4:
            byte_count = int.from_bytes(frame[position : position + 4], "big")
            position += 4
        if flags & 0x4:
            position += _TOC_ENTRIES
        if flags & 0x8:
            position += 4
        gapless = frame[position : position + 4] in _GAPLESS_ENCODERS
        music_bytes = trim_samples = None
        if gapless and position + 36 <= len(frame):
            delay, padding = divmod(int.from_bytes(frame[position + 21 : position + 24]), 4096)
            trim_samples = delay + padding
            music_bytes = int.from_bytes(frame[position + 28 : position + 32])
        return VbrFrame(
            offset=offset,
            length=header.length,
            kind="Xing" if tag == b"Xing" else "Info",
            frames=frames,
            byte_count=byte_count,
            flags=flags,
            gapless=gapless,
            skipped_by_decoders=bool(frames) or bool(byte_count),
            music_bytes=music_bytes,
            trim_samples=trim_samples,
        )
    if frame[_VBRI_OFFSET : _VBRI_OFFSET + 4] == b"VBRI":
        version_one = frame[40:42] == b"\x00\x01"
        byte_count, frames = (
            struct.unpack_from(">II", frame, _VBRI_COUNTS)
            if len(frame) >= _VBRI_COUNTS + 8
            else (0, 0)
        )
        return VbrFrame(
            offset=offset,
            length=header.length,
            kind="VBRI",
            frames=frames,
            byte_count=byte_count,
            flags=None,
            gapless=False,
            skipped_by_decoders=version_one and bool(frames or byte_count),
            vbri_seek=_read_vbri_table(frame) if version_one else None,
            # Replacement discards the old frame. Require an unprotected frame with
            # completely empty side information, not just the four marker bytes.
            vbri_metadata_only=bool(frame[1] & 1) and not any(frame[4:xing]),
        )
    return None


def _read_vbri_table(frame: bytes) -> VbriSeekTable | None:
    if len(frame) < _VBRI_TABLE:
        return None
    entries, scale, width, frames_per_entry = struct.unpack_from(">4H", frame, 54)
    end = _VBRI_TABLE + entries * width
    if not entries or not scale or not frames_per_entry or not 1 <= width <= 4 or end > len(frame):
        return None
    return VbriSeekTable(entries, scale, width, frames_per_entry, frame[_VBRI_TABLE:end])


def _updated_vbri_table(layout: MpegStreamLayout, table: VbriSeekTable) -> bytes | None:
    """Each entry spans consecutive audio frames, from the VBRI frame for the first entry."""
    step = table.frames_per_entry
    if table.entries != (layout.frame_count + step - 1) // step:
        return None
    start = layout.first_frame
    result = bytearray()
    for index in range(step, layout.frame_count + step, step):
        end = layout.frame_offsets[index] if index < layout.frame_count else layout.frames_end
        scaled, remainder = divmod(end - start, table.scale)
        if remainder or not 0 < scaled < 1 << (8 * table.width):
            return None
        result.extend(scaled.to_bytes(table.width, "big"))
        start = end
    return bytes(result)


def find_tlen(data: bytes, audio_start: int) -> TlenFrame | None:
    """The ID3v2.3/2.4 TLEN frame of the tag in front of the audio, if any."""

    if audio_start < 10 or not data.startswith(b"ID3"):
        return None
    major, flags = data[3], data[5]
    if major not in {3, 4}:
        return None
    position = 10
    tag_end = 10 + ((data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9])
    patchable_tag = not flags & 0x80 and not flags & 0x10
    if flags & 0x40:  # an extended header
        if position + 4 > tag_end:
            return None
        raw = data[position : position + 4]
        extended = (
            (raw[0] << 21) | (raw[1] << 14) | (raw[2] << 7) | raw[3]
            if major == 4
            else int.from_bytes(raw, "big") + 4
        )
        position += extended
    found: TlenFrame | None = None
    while position + 10 <= tag_end:
        frame_id = data[position : position + 4]
        if not frame_id.strip(b"\x00"):
            break  # the padding
        if not all(48 <= c <= 57 or 65 <= c <= 90 for c in frame_id):
            return None
        raw_size = data[position + 4 : position + 8]
        size = (
            (raw_size[0] << 21) | (raw_size[1] << 14) | (raw_size[2] << 7) | raw_size[3]
            if major == 4
            else int.from_bytes(raw_size, "big")
        )
        if size <= 0 or position + 10 + size > tag_end:
            return None
        if frame_id == b"TLEN" and found is None:
            frame_flags = data[position + 8 : position + 10]
            body = data[position + 10 : position + 10 + size]
            found = TlenFrame(
                offset=position,
                size=10 + size,
                milliseconds=_tlen_value(body),
                patchable=patchable_tag and frame_flags == b"\x00\x00",
            )
        position += 10 + size
    if found is None:
        return None
    padding_is_zero = not data[position:tag_end].strip(b"\x00")
    return TlenFrame(
        offset=found.offset,
        size=found.size,
        milliseconds=found.milliseconds,
        patchable=found.patchable and padding_is_zero,
        frames_end=position,
    )


def _tlen_value(body: bytes) -> int | None:
    if not body or len(body) > 128 or body[0] > 3:
        return None
    encoding, text = body[0], body[1:]
    try:
        if encoding in {1, 2}:
            value = text.decode("utf-16" if encoding == 1 else "utf-16-be")
        else:
            value = text.decode("latin-1")
    except UnicodeError:
        return None
    digits = value.strip("\x00").strip()
    return int(digits) if len(digits) <= 16 and digits.isascii() and digits.isdigit() else None


def read_layout(data: bytes, *, retain_zero_gaps: bool = False) -> MpegStreamLayout | None:
    """Walk the stream: tags, junk, the VBR frame and every complete audio frame (or None)."""

    audio_start = id3v2_end(data)
    audio_end = trailer_start(data)
    if audio_end <= audio_start:
        return None
    first = _confirmed_sync(data, audio_start, audio_end)
    if first is None:
        return None
    header = parse_frame_header(data, first)
    if header is None or header.layer != 3:
        return None
    if first > audio_start:
        initial = parse_frame_header(data, audio_start)
        if (
            initial is not None
            and initial.signature == header.signature
            and audio_start + initial.length <= first
        ):
            # A gap after one or two good frames (possibly the seek header) must not
            # turn those frames into disposable junk before the first confirmed run.
            first, header = audio_start, initial
    junk = data[audio_start:first]
    damage = FrameCheck(header)
    leading = leading_damage(junk, audio_start, header)
    if leading:
        damage.add(leading)
    vbr = _vbr_frame(data, first, header)
    frames_start = first + header.length if vbr is not None and vbr.skipped_by_decoders else first
    signature = header.signature
    offsets: list[int] = []
    crc_patches: list[tuple[int, bytes]] = []
    bitrates: set[int] = set()
    gap = 0
    position = frames_start
    truncated = False
    while position + 4 <= audio_end:
        current = parse_frame_header(data, position)
        if (
            current is not None
            and current.signature == signature
            and current.layer == 3
            and position + current.length <= audio_end
        ):
            damage.frame(data, position, current, len(offsets))
            offsets.append(position)
            bitrates.add(current.kbps)
            if not data[position + 1] & 1:
                side_end = position + 6 + _side_info_size(current)
                if side_end > position + current.length:
                    return None
                checksum = _mpeg_checksum(
                    data[position + 2 : position + 4] + data[position + 6 : side_end]
                )
                if data[position + 4 : position + 6] != checksum:
                    crc_patches.append((position + 4, checksum))
            position += current.length
            continue
        resume = _confirmed_sync(data, position + 1, audio_end, signature=signature)
        if resume is None:
            truncated = (
                current is not None
                and current.signature == signature
                and position + current.length > audio_end
            )
            break
        damage.gap(data, position, resume, len(offsets))
        gap += resume - position
        position = resume
    if len(offsets) < 2:
        return None
    if position < audio_end and not truncated:
        damage.tail(data, position, audio_end, len(offsets), header)
    first_audio = parse_frame_header(data, offsets[0])
    xing = 4 + _side_info_size(header)
    # A header frame never filled in has empty side information. LAME also writes its name as
    # padding into a silent first frame: that one is audio.
    lame_leftover = (
        vbr is None
        and data[first + xing : first + xing + 4] in _GAPLESS_ENCODERS
        and not any(data[first + 4 : first + xing])
    )
    tlen = find_tlen(data, audio_start)
    return MpegStreamLayout(
        size=len(data),
        audio_start=audio_start,
        audio_end=audio_end,
        first_frame=first,
        vbr=vbr,
        frames_start=frames_start,
        frames_end=position,
        frame_offsets=tuple(offsets),
        samples_per_frame=header.samples,
        sample_rate=header.sample_rate,
        channel_mode=header.channel_mode,
        bitrates=frozenset(bitrates),
        gap_bytes=gap,
        header_bytes=bytes(data[offsets[0] : offsets[0] + 4])
        if first_audio is not None
        else bytes(data[first : first + 4]),
        lame_leftover=lame_leftover,
        truncated_final_frame=truncated,
        tlen=tlen,
        # ID3v2.2 length frames use TLE. A tag version we cannot read, duplicate
        # TLEN frames or a TLEN we could not parse cannot validate a gap.
        ambiguous_tlen=(
            (audio_start > 0 and data[3] not in {3, 4})
            or data.count(b"TLEN", 0, audio_start) != int(tlen is not None)
        ),
        leading_tag_block=any(marker in junk for marker in (b"ID3", b"APETAGEX", b"TAG")),
        leading_junk_nonzero=any(junk),
        mpeg_crc_patches=tuple(crc_patches),
        damage=tuple(damage.damage),
        damage_count=damage.count,
        broken_leading_frame=leading is not None and leading.kind != "leading_zeros",
        # Automatic repairs have always left the audio region (including gaps) intact.
        # VBRI needs a complete stream, so it can only be combined with manual gap removal.
        retain_zero_gaps=retain_zero_gaps and not (vbr and vbr.kind == "VBRI"),
        automatic=retain_zero_gaps,
    )


def reader_view(data: bytes) -> ReaderView:
    """What Mutagen reads from the bytes (length, bit rate, sample rate); None where it cannot."""

    from mutagen.mp3 import MP3

    try:
        info = cast(Any, MP3)(fileobj=io.BytesIO(data)).info
    except Exception:
        return ReaderView(None, None, None)
    length = float(getattr(info, "length", 0) or 0)
    bitrate = int(getattr(info, "bitrate", 0) or 0)
    rate = int(getattr(info, "sample_rate", 0) or 0)
    return ReaderView(length or None, bitrate or None, rate or None)


# -- diagnosis -------------------------------------------------------------------------------


def diagnose(
    layout: MpegStreamLayout,
    reader: ReaderView,
    *,
    decoded_seconds: float | None = None,
    repair_checksums: bool = True,
) -> Diagnosis:
    """What is wrong with the header (``problems``) or why it is left alone (``refusal``).

    ``decoded_seconds`` (the decoded length, when known) settles the TLEN check; otherwise the
    counted frames do.
    """

    problems: list[str] = []
    length = check_lengths(layout, decoded_seconds=decoded_seconds)
    refusal = _refusal(layout, length, repair_checksums=repair_checksums)
    if layout.manual_repair == "remove_zero_gaps":
        if layout.leading_gap_bytes:
            problems.append("leading_zeros")
        if layout.gap_bytes:
            problems.append("zero_gaps")
        return Diagnosis(
            problems=tuple(problems),
            refusal=refusal,
            reader=reader,
            length_message=length.message,
        )
    counted = layout.seconds
    vbr = layout.vbr
    complete_stream = layout.complete_stream
    if layout.broken_leading_frame:
        problems.append("broken_leading_frame")
    elif complete_stream and layout.audio_start and layout.leading_junk_nonzero:
        problems.append("leading_junk")
    if vbr is None or not vbr.skipped_by_decoders:
        if layout.variable_bitrate:
            problems.append("vbr_header_missing")
        if vbr is not None:
            problems.append("vbr_header_incomplete")
    else:
        if not vbr.frames or not vbr.byte_count:
            problems.append("vbr_header_incomplete")
        if vbr.frames and abs(vbr.frames - layout.frame_count) > (0 if vbr.kind == "VBRI" else 1):
            problems.append("vbr_header_frames_wrong")
        if vbr.byte_count:
            stream_bytes = layout.stream_bytes
            if complete_stream and vbr.kind in {"Xing", "Info"}:
                # Accept byte counts starting at the header frame or at the first audio frame.
                wrong_bytes = vbr.byte_count not in (stream_bytes, stream_bytes - vbr.length)
            elif vbr.kind == "VBRI":
                wrong_bytes = vbr.byte_count != stream_bytes
            else:
                wrong_bytes = abs(vbr.byte_count - stream_bytes) > max(4096, stream_bytes // 100)
            if wrong_bytes:
                problems.append("vbr_header_bytes_wrong")
    if vbr is not None and vbr.kind == "VBRI":
        table = vbr.vbri_seek
        if table is None or table.data != _updated_vbri_table(layout, table):
            problems.append("vbri_seek_table_wrong")
    if (
        reader.seconds is None
        or abs(reader.seconds - counted) > LENGTH_TOLERANCE_SECONDS
        or not reader.bitrate
        or reader.sample_rate != layout.sample_rate
    ):
        problems.append("header_misread")
    length_ms = round((decoded_seconds if decoded_seconds else counted) * 1000)
    if (
        layout.tlen is not None
        and not length.keep_tlen
        and (
            layout.tlen.milliseconds is None
            or abs(layout.tlen.milliseconds - length_ms) > TLEN_TOLERANCE_MS
        )
    ):
        problems.append("tlen_wrong")
    if repair_checksums and layout.mpeg_crc_patches:
        problems.append(_MPEG_CHECKSUM_PROBLEM)
    if refusal == "damaged_audio_frames" and _damage_allows_the_header(
        layout, problems, repair_checksums=repair_checksums
    ):
        refusal = _refusal(layout, length, repair_checksums=repair_checksums, damage_allowed=True)
    return Diagnosis(
        problems=tuple(dict.fromkeys(problems)),
        refusal=refusal,
        reader=reader,
        length_message=length.message
        if length.keep_tlen or (refusal and refusal == length.refusal)
        else None,
    )


def _kept_by_header_repair(layout: MpegStreamLayout) -> bool:
    """A header-only rebuild keeps every byte from the first audio frame to EOF.

    A recording cut from a live stream may start with a remnant followed by
    frames that depend on earlier audio. Intervening bytes of any size stay
    between the intact runs. Staging still requires identical decoded sound.
    """
    if layout.manual_repair or layout.mpeg_crc_patches or layout.damage_count != len(layout.damage):
        return False
    for index, hit in enumerate(layout.damage):
        if hit.kind == "reservoir":
            continue
        if hit.kind == "zero_gap" and layout.retain_zero_gaps and hit.frame > 1:
            continue
        if hit.frame <= _CONFIRMED_FRAMES or (layout.vbr is None and not layout.variable_bitrate):
            return False
        if hit.kind == "damaged_bytes":
            continue
        # The walk did not count the bytes of an unparseable frame toward the
        # reservoir. Only the first frame after that span can show this overlap.
        if index and hit.kind == "overlap":
            prior = layout.damage[index - 1]
            if prior.kind == "damaged_bytes" and prior.offset + prior.size == hit.offset:
                continue
        return False
    return True


def _damage_allows_the_header(
    layout: MpegStreamLayout, problems: Sequence[str], *, repair_checksums: bool
) -> bool:
    """Whether a wrong header may be written although the audio further on is damaged.

    Every byte from the first audio frame to the end stays then, and staging still requires the
    same decoded sound, so damage is no reason for an automatic repair to stop (or to hold up the
    write that asked for it). A person who looks at a file whose header needs nothing is told
    where it is damaged; with a header to write, lost or spliced frames, junk and kept zeros
    don't hinder it either.
    """

    if layout.manual_repair or (repair_checksums and layout.mpeg_crc_patches):
        return False
    if layout.automatic:
        return True
    return (
        bool(problems)
        and layout.damage_count == len(layout.damage)
        and all(hit.kind in _BETWEEN_INTACT_FRAMES for hit in layout.damage)
    )


def _refusal(
    layout: MpegStreamLayout,
    length: LengthCheck,
    *,
    repair_checksums: bool,
    damage_allowed: bool = False,
) -> str | None:
    vbr = layout.vbr
    if layout.leading_tag_block:
        return "tag_block_before_audio"
    if layout.manual_repair == "remove_zero_gaps":
        if length.refusal:
            return length.refusal
        if any(hit.kind == "reservoir" for hit in layout.damage):
            return "gap_borrowed_start"
        if layout.trailing_bytes and not layout.truncated_final_frame:
            return "gap_trailing_data"
        if (
            vbr
            and vbr.kind == "VBRI"
            and (
                not vbr.skipped_by_decoders
                or not vbr.vbri_metadata_only
                or layout.stream_bytes > 0xFFFF_FFFF
            )
        ):
            return "vbri_layout"
        if (
            layout.damage_count > len(layout.damage)
            or any(
                hit.kind != "leading_zeros" and (hit.kind != "zero_gap" or hit.frame <= 1)
                for hit in layout.damage
            )
            or layout.leading_junk != layout.leading_gap_bytes
            or layout.truncated_final_frame
            or layout.mpeg_crc_patches
        ):
            return "damaged_audio_frames"
        return None
    if layout.damage_count > int(layout.broken_leading_frame) and not (
        damage_allowed or _kept_by_header_repair(layout)
    ):
        return "damaged_audio_frames"
    if layout.broken_leading_frame and (
        layout.damage[0].kind == "ambiguous_prefix" or not layout.complete_stream or vbr is not None
    ):
        return "leading_audio_unverified"
    if vbr is not None and vbr.kind == "VBRI":
        if not layout.complete_stream:
            return "vbri_incomplete_stream"
        if (
            not vbr.skipped_by_decoders
            or (layout.manual_repair == "replace_vbri" and not vbr.vbri_metadata_only)
            or layout.stream_bytes > 0xFFFF_FFFF
        ):
            return "vbri_layout"
    if length.refusal:
        return length.refusal
    if repair_checksums and layout.mpeg_crc_patches and not layout.complete_stream:
        return "mpeg_crc_incomplete_stream"
    if vbr is None or not vbr.skipped_by_decoders:
        return None
    actual = layout.stream_bytes
    if vbr.byte_count and not (vbr.kind == "VBRI" and vbr.byte_count == actual - vbr.length):
        if vbr.byte_count > actual * (1 + CLAIM_TOLERANCE):
            return "header_claims_longer_stream"
        if vbr.byte_count < actual * (1 - CLAIM_TOLERANCE):
            return "header_claims_shorter_stream"
        if _lost_frames_left_their_place(layout, vbr):
            return "header_claims_longer_stream"
    if vbr.frames and (not vbr.byte_count or vbr.kind == "VBRI"):
        drift = layout.frame_count * CLAIM_TOLERANCE
        if vbr.kind == "VBRI":
            drift = max(1, drift)
        if vbr.frames > layout.frame_count + drift:
            return "header_claims_longer_stream"
        if vbr.frames < layout.frame_count - drift:
            return "header_claims_shorter_stream"
    if vbr.gapless:
        if vbr.frames is not None and vbr.frames != layout.frame_count:
            return "gapless_frame_count"
        if vbr.kind == "VBRI" or vbr.flags is None or vbr.flags & 0x3 != 0x3:
            return "vbr_header_layout"
    return None


def _lost_frames_left_their_place(layout: MpegStreamLayout, vbr: VbrFrame) -> bool:
    """The header counts more frames than there are, and bytes that hold no audio stand where they
    were (an unfinished download, blocks a disk lost): writing the count that is left would hide
    that audio is missing. A count that is wrong without such bytes is only a wrong header."""

    if not vbr.frames or vbr.frames <= layout.frame_count + 2:
        return False
    audio = layout.frames_end - layout.frames_start - layout.gap_bytes
    lost = (vbr.frames - layout.frame_count) * audio / max(1, layout.frame_count)
    return layout.gap_bytes + layout.trailing_bytes >= lost / 2


# -- rebuilding ------------------------------------------------------------------------------


def _frame_length(version_bits: int, kbps: int, sample_rate: int) -> int:
    mpeg1 = version_bits == 3
    return (144 if mpeg1 else 72) * kbps * 1000 // sample_rate


def _bitrate_table(version_bits: int) -> tuple[int, ...]:
    if version_bits == 3:
        return (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
    return (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)


def seek_table(offsets: Sequence[int], total_bytes: int) -> bytes:
    """The Xing seek table: for each percent of the frames, its byte position out of 256."""

    count = len(offsets)
    table = bytearray()
    previous = 0
    for percent in range(_TOC_ENTRIES):
        index = min(count - 1, percent * count // _TOC_ENTRIES)
        value = min(255, offsets[index] * 256 // max(1, total_bytes))
        value = max(value, previous)
        table.append(value)
        previous = value
    return bytes(table)


def build_xing_frame(
    header_bytes: bytes,
    *,
    kind: Literal["Xing", "Info"],
    frames: int,
    stream_bytes_after: int,
    audio_offsets: Sequence[int],
) -> bytes:
    """A silent Layer III frame carrying a Xing/Info header with frames, bytes and a seek table.

    ``header_bytes`` is the first audio frame's header (its version, sample rate and channel
    mode are kept); ``stream_bytes_after`` the bytes from the first audio frame to the trailer
    tags; ``audio_offsets`` each audio frame's position relative to the first one.
    """

    header = parse_frame_header(header_bytes, 0)
    if header is None or header.layer != 3:
        raise HeaderRepairError("The stream's first frame is not Layer III.", code="not_layer_3")
    side = _side_info_size(header)
    needed = 4 + side + 8 + 8 + _TOC_ENTRIES
    table = _bitrate_table(header.version_bits)
    index = next(
        (
            position
            for position in _BITRATE_INDEXES
            if _frame_length(header.version_bits, table[position - 1], header.sample_rate) >= needed
        ),
        None,
    )
    if index is None:  # pragma: no cover - every sample rate fits a 160 kb/s frame
        raise HeaderRepairError("No frame size fits the header.", code="no_frame_size")
    length = _frame_length(header.version_bits, table[index - 1], header.sample_rate)
    second = 0xE0 | (header.version_bits << 3) | (0b01 << 1) | 0x01  # Layer III, no CRC
    sample_index = (header_bytes[2] >> 2) & 0x03
    third = (index << 4) | (sample_index << 2)
    fourth = (header_bytes[3] & 0xC0) | (header_bytes[3] & 0x0F)  # mode, no mode extension
    total = length + stream_bytes_after
    toc = seek_table([length + offset for offset in audio_offsets], total)
    body = bytearray(length)
    body[0:4] = bytes((0xFF, second, third, fourth))
    position = 4 + side
    body[position : position + 4] = kind.encode("ascii")
    body[position + 4 : position + 8] = _XING_FLAGS.to_bytes(4, "big")
    body[position + 8 : position + 12] = frames.to_bytes(4, "big")
    body[position + 12 : position + 16] = total.to_bytes(4, "big")
    body[position + 16 : position + 16 + _TOC_ENTRIES] = toc
    return bytes(body)


def _crc16_arc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _mpeg_crc_table() -> tuple[int, ...]:
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ (0x8005 if crc & 0x8000 else 0)) & 0xFFFF
        table.append(crc)
    return tuple(table)


_MPEG_CRC_TABLE: Final = _mpeg_crc_table()


def _mpeg_checksum(header_and_side_info: bytes) -> bytes:
    """Unreflected MPEG CRC-16, distinct from the LAME tag's reflected CRC."""
    crc = 0xFFFF
    for byte in header_and_side_info:
        crc = ((crc << 8) & 0xFFFF) ^ _MPEG_CRC_TABLE[(crc >> 8) ^ byte]
    return crc.to_bytes(2, "big")


def _patch_vbri_frame(data: bytes, layout: MpegStreamLayout, vbr: VbrFrame) -> bytes:
    table = vbr.vbri_seek
    if table is None or (new_table := _updated_vbri_table(layout, table)) is None:
        raise HeaderRepairError(REFUSAL_TEXT["vbri_layout"], code="vbri_layout")
    frame = bytearray(data[vbr.offset : vbr.offset + vbr.length])
    struct.pack_into(">II", frame, _VBRI_COUNTS, layout.stream_bytes, layout.frame_count)
    frame[_VBRI_TABLE : _VBRI_TABLE + len(new_table)] = new_table
    return bytes(frame)


def patch_vbr_frame(
    frame: bytes,
    header: FrameHeader,
    *,
    frames: int,
    total_bytes: int,
    toc: bytes,
) -> bytes:
    """Set an existing Xing/Info frame's frame count, byte count and seek table in place.

    The LAME tag keeps its bytes; its CRC (over the frame up to the CRC) is recomputed when it
    was valid before.
    """

    xing = 4 + _side_info_size(header)
    flags = int.from_bytes(frame[xing + 4 : xing + 8], "big")
    if flags & 0x3 != 0x3:
        raise HeaderRepairError("The VBR header lacks frame or byte fields.", code="vbr_layout")
    patched = bytearray(frame)
    position = xing + 8
    patched[position : position + 4] = frames.to_bytes(4, "big")
    patched[position + 4 : position + 8] = total_bytes.to_bytes(4, "big")
    position += 8
    if flags & 0x4:
        patched[position : position + _TOC_ENTRIES] = toc
        position += _TOC_ENTRIES
    if flags & 0x8:
        position += 4
    lame = position
    crc_at = lame + 34
    if frame[lame : lame + 4] in _GAPLESS_ENCODERS and crc_at + 2 <= len(frame):
        stored = int.from_bytes(frame[crc_at : crc_at + 2], "big")
        if _crc16_arc(frame[:crc_at]) == stored:
            patched[crc_at : crc_at + 2] = _crc16_arc(bytes(patched[:crc_at])).to_bytes(2, "big")
    return bytes(patched)


def _patched_tag(data: bytes, layout: MpegStreamLayout, milliseconds: int) -> bytes:
    """The ID3v2 tag with its TLEN frame set to ``milliseconds`` (same total size when the
    padding allows; otherwise the tag grows)."""

    tlen = layout.tlen
    tag = data[: layout.audio_start]
    if tlen is None or not tlen.patchable:
        return tag
    major = data[3]
    text = str(milliseconds).encode("latin-1")
    body = b"\x00" + text
    size = len(body)
    size_field = (
        bytes(((size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F))
        if major == 4
        else size.to_bytes(4, "big")
    )
    frame = b"TLEN" + size_field + b"\x00\x00" + body
    before = tag[: tlen.offset]
    frames_after = tag[tlen.offset + tlen.size : tlen.frames_end]
    padding = len(tag) - tlen.frames_end
    delta = len(frame) - tlen.size
    if delta <= padding:
        return before + frame + frames_after + b"\x00" * (padding - delta)
    rebuilt_body = (before + frame + frames_after)[10:]
    new_size = len(rebuilt_body)
    header = bytearray(tag[:10])
    header[6:10] = bytes(
        ((new_size >> 21) & 0x7F, (new_size >> 14) & 0x7F, (new_size >> 7) & 0x7F, new_size & 0x7F)
    )
    return bytes(header) + rebuilt_body


def _seconds_between(data: bytes, start: int, end: int) -> float:
    """The seconds of every MPEG frame between two positions, whatever its format: such a stretch
    can hold pieces of several. A frame counts when another one stands right before or behind it,
    because single bytes can look like a frame. Xing, Info and VBRI headers play nothing."""

    seconds, position, behind = 0.0, start, -1
    while (position := data.find(b"\xff", position, end - 3)) >= 0:
        header = parse_frame_header(data, position)
        follows = position == behind  # a counted frame ends here
        after = position + (header.length if header is not None else 1)
        if header is None or not (
            follows or (after + 4 <= end and parse_frame_header(data, after) is not None)
        ):
            position += 1
            continue
        if read_vbr_header(data[position:after], header) is None:
            seconds += header.samples / header.sample_rate
        position = behind = after
    return seconds


def other_audio_seconds(data: bytes, layout: MpegStreamLayout) -> float:
    """0.9.10: the seconds of MPEG audio around the counted frames, in any other format: a few mono
    frames of a jingle before a stereo song, or more recordings behind the first. The header would
    not count them, and players then show, and may play, only the shorter length."""

    around = [(layout.audio_start, layout.first_frame), (layout.frames_end, layout.audio_end)]
    if layout.gap_bytes:
        end = layout.frames_start
        for offset in layout.frame_offsets:
            if offset > end:
                around.append((end, offset))
            header = parse_frame_header(data, offset)
            end = offset + (header.length if header is not None else 0)
    seconds = sum(_seconds_between(data, start, end) for start, end in around if start < end)
    return round(seconds, 1) if seconds >= OTHER_AUDIO_SECONDS else 0.0


def rebuild(
    data: bytes,
    layout: MpegStreamLayout,
    *,
    decoded_seconds: float | None = None,
    repair_checksums: bool = True,
) -> Rebuild:
    """The repaired bytes (see the module); raises ``HeaderRepairError`` for a refused file. A
    file that plays more than the new header counts needs the listener's choice."""

    rebuilt = _rebuild(
        data, layout, decoded_seconds=decoded_seconds, repair_checksums=repair_checksums
    )
    if other := other_audio_seconds(data, layout):
        return replace(rebuilt, other_audio_seconds=other, length_evidence="unknown")
    return rebuilt


def _rebuild(
    data: bytes,
    layout: MpegStreamLayout,
    *,
    decoded_seconds: float | None,
    repair_checksums: bool,
) -> Rebuild:
    length = check_lengths(layout, decoded_seconds=decoded_seconds)
    refusal = _refusal(layout, length, repair_checksums=repair_checksums)
    if refusal == "damaged_audio_frames":  # only the whole diagnosis knows whether it matters
        refusal = diagnose(
            layout,
            reader_view(data),
            decoded_seconds=decoded_seconds,
            repair_checksums=repair_checksums,
        ).refusal
    if refusal is not None:
        reason = length.message if refusal == length.refusal else REFUSAL_TEXT[refusal]
        raise HeaderRepairError(reason, code=refusal)
    if layout.manual_repair == "remove_zero_gaps":
        return _remove_zero_gaps(data, layout, length)
    checksums = layout.mpeg_crc_patches if repair_checksums else ()
    if checksums and diagnose(
        layout, reader_view(data), decoded_seconds=decoded_seconds
    ).problems == (_MPEG_CHECKSUM_PROBLEM,):
        vbr = layout.vbr
        tlen = None if layout.tlen is None else layout.tlen.milliseconds
        rebuilt = Rebuild(
            data=data,
            header_kind=vbr.kind if vbr is not None else None,
            header_action="unchanged",
            header_frames=layout.frame_count,
            header_bytes=layout.stream_bytes,
            dropped_leading_bytes=0,
            tlen_before_ms=tlen,
            tlen_after_ms=tlen,
            source_audio_from=layout.frames_start,
            result_audio_from=layout.frames_start,
        )
    else:
        rebuilt = _rebuild_duration(
            data, layout, decoded_seconds=decoded_seconds, keep_tlen=length.keep_tlen
        )
    if length.keep_tlen:
        # Replacing VBRI discards its counts. A longer surviving tag requires
        # the listener's choice even when the VBRI frame contains no audio.
        rebuilt = replace(
            rebuilt,
            tlen_warning=length.message,
            length_evidence="unknown" if layout.manual_repair == "replace_vbri" else None,
        )
    if not checksums:
        return rebuilt
    patched = bytearray(rebuilt.data)
    shift = rebuilt.result_audio_from - rebuilt.source_audio_from
    for offset, value in checksums:
        patched[offset + shift : offset + shift + 2] = value
    return replace(rebuilt, data=bytes(patched), mpeg_checksums_repaired=len(checksums))


def _remove_zero_gaps(data: bytes, layout: MpegStreamLayout, length: LengthCheck) -> Rebuild:
    """Keep tags and audio frames. Build any needed header from the final frame positions."""

    parts: list[memoryview] = []
    source = memoryview(data)
    start = 0
    for hit in layout.damage:
        stop = hit.offset + hit.size
        if hit.offset < start or data.count(0, hit.offset, stop) != hit.size:
            raise HeaderRepairError("The gap no longer matches the preview.", code="gap_changed")
        parts.append(source[start : hit.offset])
        start = stop
    parts.append(source[start:])
    tlen = layout.tlen.milliseconds if layout.tlen else None
    cleaned = b"".join(parts)
    stream = read_layout(cleaned)
    if (
        stream is None
        or not stream.complete_stream
        or stream.frame_count != layout.frame_count
        or stream.frames_start != layout.frames_start - layout.leading_gap_bytes
        or stream.damage_count
    ):
        raise HeaderRepairError(REFUSAL_TEXT["damaged_audio_frames"], code="damaged_audio_frames")
    # A header added by a previous repair can count the gap bytes, and a VBRI
    # table may need to be rebuilt or replaced. No tag edit is part of this repair.
    stream = replace(stream, tlen=None)
    if diagnose(stream, reader_view(cleaned)).problems:
        rebuilt = _rebuild_duration(cleaned, stream, decoded_seconds=None)
        return replace(
            rebuilt,
            dropped_leading_bytes=layout.leading_gap_bytes,
            source_audio_from=layout.frames_start,
            tlen_before_ms=tlen,
            tlen_after_ms=tlen,
            manual_repair="remove_zero_gaps",
            damage=layout.damage,
            length_evidence=length.evidence,
        )
    return Rebuild(
        data=cleaned,
        header_kind=layout.vbr.kind if layout.vbr else None,
        header_action="unchanged",
        header_frames=layout.frame_count,
        header_bytes=layout.stream_bytes - layout.gap_bytes,
        dropped_leading_bytes=layout.leading_gap_bytes,
        tlen_before_ms=tlen,
        tlen_after_ms=tlen,
        source_audio_from=layout.frames_start,
        result_audio_from=stream.frames_start,
        manual_repair="remove_zero_gaps",
        damage=layout.damage,
        length_evidence=length.evidence,
    )


def _rebuild_duration(
    data: bytes, layout: MpegStreamLayout, *, decoded_seconds: float | None, keep_tlen: bool = False
) -> Rebuild:
    frames = layout.frame_count
    xing_kind: Literal["Xing", "Info"] = "Xing" if layout.variable_bitrate else "Info"
    kind: Literal["Xing", "Info", "VBRI"] = xing_kind
    length_ms = round((decoded_seconds if decoded_seconds else layout.seconds) * 1000)
    tlen_before = None if layout.tlen is None else layout.tlen.milliseconds
    tag = data[: layout.audio_start]
    tlen_after = tlen_before
    notes: list[str] = []
    if (
        layout.tlen is not None
        and not keep_tlen
        and (tlen_before is None or abs(tlen_before - length_ms) > TLEN_TOLERANCE_MS)
    ):
        if layout.tlen.patchable:
            tag = _patched_tag(data, layout, length_ms)
            tlen_after = length_ms
        else:
            notes.append("The TLEN frame uses frame flags or an unsynchronised tag; it is kept.")
    vbr = layout.vbr
    first_audio = layout.frame_offsets[0]
    manual = layout.manual_repair
    if vbr is not None and vbr.kind == "VBRI" and manual != "replace_vbri":
        frame = _patch_vbri_frame(data, layout, vbr)
        source_from = vbr.offset + vbr.length
        result = tag + frame + data[source_from:]
        action: Literal["inserted", "replaced", "patched"] = "patched"
        header_bytes_total = layout.stream_bytes
        kind = vbr.kind
    elif vbr is not None and vbr.skipped_by_decoders and vbr.gapless:
        header = parse_frame_header(data, vbr.offset)
        if header is None:  # pragma: no cover - read_layout parsed it
            raise HeaderRepairError("The VBR frame no longer parses.", code="vbr_layout")
        total = layout.audio_end - vbr.offset
        toc = seek_table([offset - vbr.offset for offset in layout.frame_offsets], total)
        frame = patch_vbr_frame(
            data[vbr.offset : vbr.offset + vbr.length],
            header,
            frames=frames,
            total_bytes=total,
            toc=toc,
        )
        result = tag + frame + data[vbr.offset + vbr.length :]
        action = "patched"
        source_from = vbr.offset + vbr.length
        header_bytes_total = total
        kind = vbr.kind
    else:
        if manual == "replace_vbri":
            notes.append(
                f"Replace the damaged VBRI seek table and header frame with {xing_kind}. "
                "The VBRI delay and quality fields do not carry over. Keep every audio frame."
            )
        source_from = (
            vbr.offset + vbr.length
            if vbr is not None and vbr.skipped_by_decoders
            else layout.first_frame
        )
        if source_from != first_audio and not (vbr is not None and vbr.skipped_by_decoders):
            # Junk or zeros right behind a header frame stay where they are. Without one, the kept
            # first frame is always the first audio frame.
            raise HeaderRepairError(
                "The audio does not start where the header would go.", code="vbr_layout"
            )
        frame = build_xing_frame(
            layout.header_bytes,
            kind=xing_kind,
            frames=frames,
            stream_bytes_after=layout.audio_end - source_from,
            audio_offsets=[offset - source_from for offset in layout.frame_offsets],
        )
        result = tag + frame + data[source_from:]
        action = "replaced" if vbr is not None and vbr.skipped_by_decoders else "inserted"
        header_bytes_total = len(frame) + layout.audio_end - source_from
    dropped = layout.leading_junk
    return Rebuild(
        data=result,
        header_kind=kind,
        header_action=action,
        header_frames=frames,
        header_bytes=header_bytes_total,
        dropped_leading_bytes=dropped,
        tlen_before_ms=tlen_before,
        tlen_after_ms=tlen_after,
        source_audio_from=source_from,
        result_audio_from=len(tag) + len(frame),
        notes=tuple(notes),
        manual_repair=manual,
        damage=layout.damage,
    )


def verify_rebuild(source: bytes, layout: MpegStreamLayout, rebuilt: Rebuild) -> dict[str, Any]:
    """Verify audio bytes outside the planned checksums, counts and resulting reader length."""

    checks: dict[str, bool] = {}
    data = rebuilt.data
    after = read_layout(data)
    checks["layout_reads"] = after is not None
    if rebuilt.manual_repair == "remove_zero_gaps":
        checks["only_zero_gaps_removed"] = (
            after is not None
            and after.complete_stream
            and not after.leading_junk
            and rebuilt.dropped_leading_bytes == layout.leading_gap_bytes
            and not after.damage_count
            and not rebuilt.mpeg_checksums_repaired
            and len(source) - layout.frames_start - (len(data) - after.frames_start)
            == layout.gap_bytes
            and source[: layout.audio_start] == data[: after.audio_start]
            and source[layout.frames_end :] == data[after.frames_end :]
            and _matching_frames(source, layout, data, after)
        )
        if after and (vbr := after.vbr) and vbr.kind == "VBRI":
            table = vbr.vbri_seek
            checks["vbri_seek_table_verified"] = (
                table is not None and table.data == _updated_vbri_table(after, table)
            )
    elif rebuilt.mpeg_checksums_repaired:
        checks["audio_bytes_except_checksums_identical"] = _verify_checksum_patches(
            source, layout, rebuilt
        )
        checks["mpeg_checksums_match"] = after is not None and not after.mpeg_crc_patches
    else:
        checks["audio_bytes_identical"] = (
            source[rebuilt.source_audio_from :] == data[rebuilt.result_audio_from :]
        )
    if after is not None:
        if rebuilt.tlen_warning:
            checks["long_tlen_kept"] = source[: layout.audio_start] == data[: after.audio_start]
        checks["manual_repair_matches"] = rebuilt.manual_repair == layout.manual_repair
        checks["damage_matches"] = rebuilt.damage == layout.damage and (
            rebuilt.header_action == "unchanged"
            or rebuilt.dropped_leading_bytes == layout.leading_junk
        )
        checks["same_frames"] = after.frame_count == layout.frame_count
        checks["audio_start_verified"] = (
            rebuilt.source_audio_from == layout.frames_start
            and rebuilt.result_audio_from == after.frames_start
        )
        if rebuilt.header_action == "unchanged":
            checks["prefix_identical"] = (
                source[: layout.audio_start]
                + source[layout.audio_start + layout.leading_gap_bytes : layout.frames_start]
                == data[: after.frames_start]
            )
        else:
            checks["header_counts_frames"] = (
                after.vbr is not None
                and after.vbr.skipped_by_decoders
                and after.vbr.frames == layout.frame_count
            )
            checks["header_counts_bytes"] = (
                after.vbr is not None and after.vbr.byte_count == rebuilt.header_bytes
            )
            checks["leading_junk_removed"] = after.leading_junk == 0
            if rebuilt.manual_repair == "remove_zero_gaps":
                # Recompute the expected header independently of the proposed bytes.
                # This also checks every seek entry, even when the counts look right.
                expected_header = _remove_zero_gaps(source, layout, check_lengths(layout))
                checks["gap_header_verified"] = (
                    rebuilt.header_action == expected_header.header_action
                    and rebuilt.header_kind == expected_header.header_kind
                    and data[: after.frames_start]
                    == expected_header.data[: expected_header.result_audio_from]
                )
            elif layout.manual_repair == "replace_vbri":
                kind: Literal["Xing", "Info"] = "Xing" if layout.variable_bitrate else "Info"
                expected = build_xing_frame(
                    layout.header_bytes,
                    kind=kind,
                    frames=layout.frame_count,
                    stream_bytes_after=layout.audio_end - layout.frames_start,
                    audio_offsets=[offset - layout.frames_start for offset in layout.frame_offsets],
                )
                checks["vbri_replacement_verified"] = (
                    rebuilt.header_kind == kind
                    and rebuilt.header_action == "replaced"
                    and data[after.first_frame : after.frames_start] == expected
                )
            elif (vbr := layout.vbr) is not None and vbr.kind == "VBRI":
                checks["vbri_frame_verified"] = (
                    after.vbr is not None
                    and after.vbr.kind == "VBRI"
                    and data[after.vbr.offset : after.frames_start]
                    == _patch_vbri_frame(source, layout, vbr)
                )
    reader = reader_view(data)
    checks["reader_length"] = (
        reader.seconds is not None
        and abs(reader.seconds - layout.seconds) <= LENGTH_TOLERANCE_SECONDS
    )
    checks["reader_bitrate"] = bool(reader.bitrate)
    checks["reader_sample_rate"] = reader.sample_rate == layout.sample_rate
    return {
        "verified": all(checks.values()),
        "checks": checks,
        "reader_after": reader.document(),
    }


def _matching_frames(
    source: bytes, before: MpegStreamLayout, data: bytes, after: MpegStreamLayout
) -> bool:
    if before.frame_count != after.frame_count:
        return False
    for old, new in zip(before.frame_offsets, after.frame_offsets, strict=True):
        frame = parse_frame_header(source, old)
        if frame is None or source[old : old + frame.length] != data[new : new + frame.length]:
            return False
    return True


def _verify_checksum_patches(source: bytes, layout: MpegStreamLayout, rebuilt: Rebuild) -> bool:
    if rebuilt.mpeg_checksums_repaired != len(layout.mpeg_crc_patches):
        return False
    before = memoryview(source)
    after = memoryview(rebuilt.data)
    position = rebuilt.source_audio_from
    shift = rebuilt.result_audio_from - position
    for offset, checksum in layout.mpeg_crc_patches:
        if offset < position or before[position:offset] != after[position + shift : offset + shift]:
            return False
        if after[offset + shift : offset + shift + 2] != checksum:
            return False
        position = offset + 2
    return before[position:] == after[position + shift :]


__all__ = [
    "CLAIM_TOLERANCE",
    "LENGTH_TOLERANCE_SECONDS",
    "PROBLEM_TEXT",
    "REFUSAL_TEXT",
    "TLEN_TOLERANCE_MS",
    "Diagnosis",
    "HeaderRepairError",
    "MpegStreamLayout",
    "ReaderView",
    "Rebuild",
    "TlenFrame",
    "VbrFrame",
    "build_xing_frame",
    "diagnose",
    "find_tlen",
    "id3v2_end",
    "patch_vbr_frame",
    "read_layout",
    "reader_view",
    "rebuild",
    "seek_table",
    "trailer_start",
    "verify_rebuild",
]
