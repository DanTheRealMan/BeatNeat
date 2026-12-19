"""Cut the start and end off an MP3 without encoding it again (0.9.1).

An MP3 is a row of frames, each worth 1,152 samples (576 at the lower sample rates). A frame can
only be kept or dropped whole, so the cut itself is two steps:

1. **Whole frames go.** Every frame the kept part needs stays, byte for byte.
2. **The header hides the rest.** A gapless player skips ``delay + 529`` samples at the start and
   ``padding - 529`` at the end (529 samples is the decoder's own delay). The new Xing/Info header
   holds a delay and a padding that make the skipped samples end exactly at the cut.

**What the kept part needs.** A decoder's output depends on what it decoded just before: half of
the previous granule (576 samples) is added into each granule, and the filterbank remembers 480
samples more. So the frames start at least :data:`WARM_UP_SAMPLES` before the first kept sample;
from there on a decoder that starts cold gives the same samples as one that played the whole file.

**The bit reservoir.** A frame's audio data can begin up to 511 bytes before the frame itself, in
the space earlier frames left free. When the first kept frame does that and its earlier frames are
dropped, its data would be gone. The lead-in frame solves it: a silent frame whose unused space
holds exactly those bytes, where a decoder looks for them. It is silent by itself (its granules
have no data) and the header hides it.

**A recording that begins in the middle of a stream** (a radio recorder's first file) starts with
frames whose data lies before the file. No decoder can play those. When the new start would begin
with one, silent frames take its place, so that nothing after it moves. When a player gets half of
such a frame right, neither keeping nor replacing it is exact: that cut is refused, with the
shortest start cut that works.

Everything is refused that cannot be exact: another layer, free format, joined streams, stray
bytes, a header that describes another stream, a delay or padding over the header's 12 bits.
Nothing here reads or writes a file; the caller proves the result by decoding both.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from beatneat.audio.mp3_frame_gain import _gain_offsets
from beatneat.audio.mpeg_duration import FrameHeader, parse_frame_header
from beatneat.audio.mpeg_header_repair import (
    MpegStreamLayout,
    _bitrate_table,
    _crc16_arc,
    _frame_length,
    _side_info_size,
    read_layout,
    seek_table,
)
from beatneat.audio.mpeg_stream_continuity import _LAYOUTS, _facts

# A decoder's own delay, which players add to the header's encoder delay (LAME's convention).
DECODER_DELAY: Final = 529
# The previous granule's half (576) and the filterbank's memory (480).
WARM_UP_SAMPLES: Final = 576 + 480
MAX_HEADER_SAMPLES: Final = 4_095  # delay and padding hold 12 bits each
_LAME_BYTES: Final = 36
_MPEG1: Final = 3
# Only the first frames can point back before the file: 511 bytes are at most nine small frames.
_MOST_UNPLAYABLE: Final = 64
_GAPLESS_ENCODERS: Final = (b"LAME", b"Lavf", b"Lavc")
# Written when the file had no gapless information: it names the kind of header, no encoder.
_PLAIN_ENCODER: Final = b"Lavf".ljust(9, b"\0")
_XING_FLAGS: Final = 0xF  # frames, bytes, seek table, quality
_TOC_BYTES: Final = 100
_NO_GAP_AFTER: Final = 0x40
_NO_GAP_BEFORE: Final = 0x80
# The first bytes after a frame's side information are where a reader looks for "Xing", and
# bytes 36-39 where it looks for "VBRI": in a lead-in frame they stay zero.
_MARKER_BYTES: Final = 8
_VBRI_END: Final = 40
# The volume an encoder gives a frame without sound. It changes nothing that is heard, and it
# leaves a lossless volume change (audio/mp3_frame_gain) room in both directions.
_SILENT_GAIN: Final = 210
_CRC_TABLE: Final = tuple(_crc16_arc(bytes((byte,))) for byte in range(256))


class Mp3TrimError(ValueError):
    """The MP3 cannot be cut exactly; nothing was changed."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class _Frame:
    offset: int
    length: int
    kbps: int
    # Where the frame's own main data starts, and how far before the frame its data begins.
    slot_start: int
    reservoir_bytes: int
    # The data bits of its first granule, both channels (0 when a frame has one granule).
    first_half_bits: int

    @property
    def end(self) -> int:
        return self.offset + self.length

    @property
    def slot_bytes(self) -> int:
        return self.end - self.slot_start


@dataclass(frozen=True, slots=True)
class Mp3Stream:
    """The frames of one intact MP3 and what its header says about the ends."""

    layout: MpegStreamLayout
    frames: tuple[_Frame, ...]
    samples_per_frame: int
    sample_rate: int
    channels: int
    # What a gapless player skips at the start (0: the file has no gapless information).
    skipped_start: int
    total_samples: int
    kind: Literal["Xing", "Info"]
    quality: int
    lame: bytes | None
    header_kbps: int | None

    def data_before(self, index: int) -> int:
        """The main-data bytes of the frames before ``index``, up to the most a frame can use."""

        total = 0
        for frame in reversed(self.frames[:index]):
            total += frame.slot_bytes
            if total >= 511:
                break
        return total

    def unplayable(self, index: int) -> bool:
        """The frame's data began before the file did."""

        return self.frames[index].reservoir_bytes > self.data_before(index)

    def half_playable(self, index: int) -> bool:
        """An unplayable frame whose second granule's data is in the file."""

        frame = self.frames[index]
        there = 8 * self.data_before(index) + frame.first_half_bits
        return frame.first_half_bits > 0 and there >= 8 * frame.reservoir_bytes

    def first_exact_start(self) -> int:
        """The earliest start cut whose samples do not depend on an unplayable frame."""

        index = 0
        while index < len(self.frames) and self.unplayable(index):
            index += 1
        if not index:
            return 0
        position = index * self.samples_per_frame + WARM_UP_SAMPLES - self.skipped_start
        return max(0, position)


@dataclass(frozen=True, slots=True)
class Mp3Cut:
    """Which frames stay and what the new header says: the whole plan, without the bytes."""

    keep_from: int
    keep_to: int
    first_frame: int
    last_frame: int
    lead_in_frames: int
    # Lead-in frames that stand where the recording's own first frames cannot be played.
    replaced_frames: int
    carried_bytes: int
    encoder_delay: int
    encoder_padding: int
    samples_per_frame: int
    skipped_before: int
    had_gapless_header: bool
    had_header_frame: bool

    @property
    def kept_frames(self) -> int:
        return self.last_frame - self.first_frame + 1

    @property
    def hidden_start(self) -> int:
        return self.encoder_delay + DECODER_DELAY

    def document(self) -> dict[str, Any]:
        silent = self.lead_in_frames * self.samples_per_frame
        count = self.lead_in_frames + self.kept_frames
        kept = self.keep_to - self.keep_from
        return {
            "method": "whole_frames",
            "first_frame": self.first_frame,
            "last_frame": self.last_frame,
            "kept_frames": self.kept_frames,
            "lead_in_frames": self.lead_in_frames,
            "replaced_frames": self.replaced_frames,
            "carried_bytes": self.carried_bytes,
            "encoder_delay": self.encoder_delay,
            "encoder_padding": self.encoder_padding,
            "gapless_header_added": not self.had_gapless_header,
            # What a player that ignores the header plays: silence and old audio before the new
            # start (it played ``before`` samples too early before the cut), old audio at the end.
            # It can play the header frame itself too, as silence; that is new only for a file
            # that had none.
            "header_ignored": {
                "header_samples": 0 if self.had_header_frame else self.samples_per_frame,
                "silent_samples": silent,
                "early_samples": self.hidden_start - silent,
                "early_samples_before": self.skipped_before,
                "late_samples": count * self.samples_per_frame - self.hidden_start - kept,
            },
        }


def read_stream(data: bytes) -> Mp3Stream:
    """The stream of an intact MP3, or :class:`Mp3TrimError` with the plain reason."""

    layout = read_layout(data)
    if layout is None:
        raise Mp3TrimError(
            "No run of MPEG Layer III frames was found (a free-format or another kind of file).",
            code="no_frame_stream",
        )
    _require_intact(data, layout)
    side = _side_info_size_at(data, layout.frame_offsets[0])
    frames: list[_Frame] = []
    mono = layout.channel_mode == 3
    for offset in layout.frame_offsets:
        header = parse_frame_header(data, offset)
        if header is None or (header.channel_mode == 3) != mono:
            raise Mp3TrimError(
                "The file changes between mono and stereo part-way.", code="changing_stream"
            )
        side_start, side_bytes, begin, used, fits = _facts(data, offset, header)
        if not fits or side_bytes != side:
            raise Mp3TrimError(
                "A frame's own description does not fit its size: the file is damaged.",
                code="damaged",
            )
        half = 0
        if begin and len(frames) < _MOST_UNPLAYABLE and header.version_bits == _MPEG1:
            half = used - _second_granule_bits(data[side_start : side_start + side_bytes], mono)
        frames.append(
            _Frame(offset, header.length, header.kbps, side_start + side_bytes, begin, half)
        )
    per_frame = layout.samples_per_frame
    skipped, kind, quality, lame, header_kbps = _header_facts(data, layout)
    total = len(frames) * per_frame
    if lame is not None:
        delay, padding = divmod(int.from_bytes(lame[21:24], "big"), 4096)
        total = min(total, total - padding + DECODER_DELAY) - delay - DECODER_DELAY
    if total <= 0:
        raise Mp3TrimError("The header leaves no audio to play.", code="no_audio")
    return Mp3Stream(
        layout=layout,
        frames=tuple(frames),
        samples_per_frame=per_frame,
        sample_rate=layout.sample_rate,
        channels=1 if mono else 2,
        skipped_start=skipped,
        total_samples=total,
        kind=kind,
        quality=quality,
        lame=lame,
        header_kbps=header_kbps,
    )


def _second_granule_bits(side_info: bytes, mono: bool) -> int:
    """How many data bits an MPEG-1 frame's second granule uses (``part2_3_length``)."""

    layout = _LAYOUTS[True, mono]
    side = int.from_bytes(side_info, "big")
    second = layout.blocks[len(layout.blocks) // 2 :]
    return sum((side >> length_shift) & 0xFFF for length_shift, _big in second)


def _side_info_size_at(data: bytes, offset: int) -> int:
    header = parse_frame_header(data, offset)
    if header is None:  # pragma: no cover - read_layout parsed it
        raise Mp3TrimError("The first frame no longer reads.", code="no_frame_stream")
    return _side_info_size(header)


def _require_intact(data: bytes, layout: MpegStreamLayout) -> None:
    if layout.truncated_final_frame:
        raise Mp3TrimError(
            "The last frame is cut short. Repair the final frames first, then trim.",
            code="truncated_final_frame",
        )
    if layout.leading_tag_block or layout.leading_junk_nonzero:
        raise Mp3TrimError(
            "There are stray bytes before the music. Repair the length header first, then trim.",
            code="leading_junk",
        )
    trailing = data[layout.frames_end : layout.audio_end]
    if b"LYRICSBEGIN" in trailing:
        raise Mp3TrimError(
            "A Lyrics3 tag follows the music; its lyrics can carry times.", code="timed_lyrics"
        )
    if layout.gap_bytes or trailing.strip(b"\0"):
        raise Mp3TrimError(
            "There are bytes inside or after the music that are not audio: the file is damaged "
            "or several recordings are joined.",
            code="damaged",
        )
    vbr = layout.vbr
    if vbr is None:
        # Without a header's mark (Xing, Info, VBRI) in its place the first frame is audio: every
        # decoder plays it. The name of the encoder there (``layout.lame_leftover``) says nothing:
        # LAME fills each silent frame with it, so also the first of a song that starts silent.
        return
    # Encoders count the header's own frame and bytes or leave them out.
    frames = {layout.frame_count} if vbr.gapless else {layout.frame_count, layout.frame_count + 1}
    counted = vbr.byte_count or layout.stream_bytes
    if (
        not vbr.skipped_by_decoders
        or vbr.frames not in frames
        or abs(counted - layout.stream_bytes) > vbr.length
    ):
        raise Mp3TrimError(
            "The file's length header does not match its audio. Repair the length header first, "
            "then trim.",
            code="header_mismatch",
        )


def _header_facts(
    data: bytes, layout: MpegStreamLayout
) -> tuple[int, Literal["Xing", "Info"], int, bytes | None, int | None]:
    """(samples skipped at the start, kind, quality, the LAME block, the header frame's rate)."""

    fallback: Literal["Xing", "Info"] = "Xing" if layout.variable_bitrate else "Info"
    vbr = layout.vbr
    if vbr is None or vbr.kind == "VBRI" or vbr.flags is None:
        return 0, fallback, 0, None, None
    header = parse_frame_header(data, vbr.offset)
    if header is None:  # pragma: no cover - read_layout parsed it
        raise Mp3TrimError("The header frame no longer reads.", code="header_mismatch")
    position = vbr.offset + 4 + _side_info_size(header) + 8
    position += 4 * bool(vbr.flags & 1) + 4 * bool(vbr.flags & 2) + _TOC_BYTES * bool(vbr.flags & 4)
    quality = 0
    if vbr.flags & 8:
        quality = int.from_bytes(data[position : position + 4], "big")
        position += 4
    kind: Literal["Xing", "Info"] = "Info" if vbr.kind == "Info" else "Xing"
    if not vbr.gapless:
        return 0, kind, quality, None, header.kbps
    lame = bytes(data[position : position + _LAME_BYTES])
    if position + _LAME_BYTES > vbr.offset + vbr.length:
        raise Mp3TrimError(
            "The gapless information in the header is cut short.", code="header_mismatch"
        )
    delay = int.from_bytes(lame[21:24], "big") >> 12
    return delay + DECODER_DELAY, kind, quality, lame, header.kbps


def plan_cut(stream: Mp3Stream, keep_from: int, keep_to: int) -> Mp3Cut:
    """The frames and the header that play exactly ``[keep_from, keep_to)`` of the stream."""

    if not 0 <= keep_from < keep_to <= stream.total_samples:
        raise Mp3TrimError("The cut lies outside the file's audio.", code="outside_audio")
    per_frame, frames = stream.samples_per_frame, stream.frames
    start = stream.skipped_start + keep_from  # positions in what the decoder puts out
    end = stream.skipped_start + keep_to
    last = len(frames) - 1 if keep_to == stream.total_samples else (end - 1) // per_frame
    first = 0 if keep_from == 0 else max(0, (start - WARM_UP_SAMPLES) // per_frame)
    hidden = start - first * per_frame
    # A new header frame always goes in front, and some players (Windows' own decoder) play it as
    # audio. The first kept frame must therefore find its data in frames made for it, also when
    # it was the file's first: else it takes the header's bytes for its own, a burst of noise.
    replaced = _unplayable_from(stream, first, last)
    kept_first = first + replaced
    if kept_first > last:
        raise Mp3TrimError("No playable frame is left between the cuts.", code="no_audio")
    carried = frames[kept_first].reservoir_bytes
    # One more silent frame when the data needs a place or the header could not hide so little.
    extra = int(hidden < DECODER_DELAY or (carried > 0 and not replaced))
    lead_in = replaced + extra
    hidden += extra * per_frame
    delay = hidden - DECODER_DELAY
    count = lead_in + last - kept_first + 1
    padding = count * per_frame - delay - (keep_to - keep_from)
    if not 0 <= delay <= MAX_HEADER_SAMPLES or not 0 <= padding <= MAX_HEADER_SAMPLES:
        raise Mp3TrimError(
            "The cut needs more hidden samples than an MP3 header can hold.", code="header_limit"
        )
    return Mp3Cut(
        keep_from=keep_from,
        keep_to=keep_to,
        first_frame=kept_first,
        last_frame=last,
        lead_in_frames=lead_in,
        replaced_frames=replaced,
        carried_bytes=carried,
        encoder_delay=delay,
        encoder_padding=padding,
        samples_per_frame=per_frame,
        skipped_before=stream.skipped_start,
        had_gapless_header=stream.lame is not None,
        had_header_frame=stream.layout.vbr is not None,
    )


def _unplayable_from(stream: Mp3Stream, first: int, last: int) -> int:
    """How many frames from ``first`` on no decoder can play (silence takes their place)."""

    count = 0
    while first + count <= last and stream.unplayable(first + count):
        if stream.half_playable(first + count):
            needed = stream.first_exact_start() / stream.sample_rate
            raise Mp3TrimError(
                "The recording starts in the middle of a stream, so its very first moment "
                f"cannot be kept exactly. Cut at least {needed:.2f} seconds from the start.",
                code="starts_mid_stream",
            )
        count += 1
    return count


def build_cut(data: bytes, stream: Mp3Stream, cut: Mp3Cut) -> bytes:
    """The new audio region: the header frame, the lead-in frames and the kept frames."""

    kept = stream.frames[cut.first_frame : cut.last_frame + 1]
    carried = _reservoir(data, stream.frames, cut.first_frame, cut.carried_bytes)
    head = data[kept[0].offset : kept[0].offset + 4]
    header = parse_frame_header(head)
    if header is None:  # pragma: no cover - read_stream parsed it
        raise Mp3TrimError("The first kept frame no longer reads.", code="no_frame_stream")
    rates = {frame.kbps for frame in kept}
    preferred = next(iter(rates)) if len(rates) == 1 else None
    lead_in = [
        _lead_in_frame(
            head, header, carried if number == cut.lead_in_frames - 1 else b"", preferred
        )
        for number in range(cut.lead_in_frames)
    ]
    body = b"".join((*lead_in, data[kept[0].offset : kept[-1].end]))
    offsets = _offsets([len(frame) for frame in lead_in], kept)
    return _header_frame(stream, head, header, body, offsets, cut, preferred) + body


def kept_bytes(data: bytes, stream: Mp3Stream, cut: Mp3Cut) -> bytes:
    """The kept frames as the file stores them."""

    return data[stream.frames[cut.first_frame].offset : stream.frames[cut.last_frame].end]


def _offsets(lead_in: Sequence[int], kept: Sequence[_Frame]) -> list[int]:
    """Where each frame begins after the header frame."""

    offsets: list[int] = []
    position = 0
    for length in lead_in:
        offsets.append(position)
        position += length
    offsets.extend(position + frame.offset - kept[0].offset for frame in kept)
    return offsets


def _reservoir(data: bytes, frames: Sequence[_Frame], index: int, wanted: int) -> bytes:
    """The ``wanted`` main-data bytes right before frame ``index``'s own."""

    parts: list[bytes] = []
    missing = wanted
    for frame in reversed(frames[:index]):
        if missing <= 0:
            break
        piece = data[max(frame.slot_start, frame.end - missing) : frame.end]
        parts.append(piece)
        missing -= len(piece)
    if missing > 0:  # pragma: no cover - unplayable frames are never kept behind a lead-in
        raise Mp3TrimError("The first kept frame's data is not in the file.", code="damaged")
    return b"".join(reversed(parts))


def _rates_for(header: FrameHeader, needed: int, preferred: int | None) -> list[int]:
    """The bit rates whose frame holds ``needed`` bytes: the stream's own first, then upward."""

    fitting = [
        kbps
        for kbps in _bitrate_table(header.version_bits)
        if _frame_length(header.version_bits, kbps, header.sample_rate) >= needed
    ]
    if preferred in fitting:
        fitting.remove(preferred)
        fitting.insert(0, preferred)
    return fitting


def _empty_frame(
    header_bytes: bytes, header: FrameHeader, needed: int, preferred: int | None
) -> bytearray:
    """A silent frame of at least ``needed`` bytes: no checksum, no data, the stream's kind."""

    rates = _rates_for(header, needed, preferred)
    if not rates:
        raise Mp3TrimError(
            "No frame of this stream is large enough for the data the cut needs.",
            code="reservoir_limit",
        )
    kbps = rates[0]
    frame = bytearray(_frame_length(header.version_bits, kbps, header.sample_rate))
    index = _bitrate_table(header.version_bits).index(kbps) + 1
    frame[0] = 0xFF
    frame[1] = header_bytes[1] | 0x01
    frame[2] = (index << 4) | (header_bytes[2] & 0x0C)
    frame[3] = header_bytes[3] & 0xCF  # the channel mode; no joint-stereo flags
    return frame


def _lead_in_frame(
    header_bytes: bytes, header: FrameHeader, carried: bytes, preferred: int | None
) -> bytes:
    fixed = max(4 + _side_info_size(header) + _MARKER_BYTES, _VBRI_END)
    frame = _empty_frame(header_bytes, header, fixed + len(carried), preferred)
    for bit in _gain_offsets(header):
        at, shift = 4 + bit // 8, 8 - bit % 8
        value = int.from_bytes(frame[at : at + 2], "big") | _SILENT_GAIN << shift
        frame[at : at + 2] = value.to_bytes(2, "big")
    if carried:
        frame[-len(carried) :] = carried
    return bytes(frame)


def _header_frame(
    stream: Mp3Stream,
    header_bytes: bytes,
    header: FrameHeader,
    body: bytes,
    offsets: Sequence[int],
    cut: Mp3Cut,
    preferred: int | None,
) -> bytes:
    marker = 4 + _side_info_size(header)
    frame = _empty_frame(
        header_bytes,
        header,
        marker + 8 + 8 + _TOC_BYTES + 4 + _LAME_BYTES,
        stream.header_kbps or preferred,
    )
    total = len(frame) + len(body)
    position = marker
    for value in (
        stream.kind.encode("ascii"),
        _XING_FLAGS.to_bytes(4, "big"),
        len(offsets).to_bytes(4, "big"),
        total.to_bytes(4, "big"),
        seek_table([len(frame) + offset for offset in offsets], total),
        stream.quality.to_bytes(4, "big"),
    ):
        frame[position : position + len(value)] = value
        position += len(value)
    lame = bytearray(stream.lame or _PLAIN_ENCODER.ljust(_LAME_BYTES, b"\0"))
    lame[11:19] = bytes(8)  # the peak and the two gains describe the whole old audio
    if cut.keep_from > 0:
        lame[19] &= ~_NO_GAP_BEFORE & 0xFF
    if cut.keep_to < stream.total_samples:
        lame[19] &= ~_NO_GAP_AFTER & 0xFF
    lame[21:24] = ((cut.encoder_delay << 12) | cut.encoder_padding).to_bytes(3, "big")
    lame[28:32] = total.to_bytes(4, "big")
    lame[32:34] = _music_checksum(body).to_bytes(2, "big")
    frame[position : position + _LAME_BYTES] = lame
    checked = position + _LAME_BYTES - 2
    frame[checked : checked + 2] = _crc16_arc(bytes(frame[:checked])).to_bytes(2, "big")
    return bytes(frame)


def _music_checksum(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc = (crc >> 8) ^ _CRC_TABLE[(crc ^ byte) & 0xFF]
    return crc


__all__ = [
    "DECODER_DELAY",
    "MAX_HEADER_SAMPLES",
    "WARM_UP_SAMPLES",
    "Mp3Cut",
    "Mp3Stream",
    "Mp3TrimError",
    "build_cut",
    "kept_bytes",
    "plan_cut",
    "read_stream",
]
