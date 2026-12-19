"""Locate structural damage while the duration repair walks an MP3.

The first 20 positions fit in a repair receipt. A repair may omit no position from its
preview or receipt. A frame's duration is known, the time a byte gap might cover is only
an estimate from the neighbouring bit rates. Positions count the frames actually found.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.audio.mpeg_duration import FrameHeader, parse_frame_header, read_vbr_header
from beatneat.audio.mpeg_stream_continuity import MIN_OVERLAP_BYTES, _facts

if TYPE_CHECKING:
    from beatneat.audio.mpeg_header_repair import MpegStreamLayout

_MAX_POSITIONS: Final = 20
_MAX_ZERO_PADDING: Final = 4096
_WORDS: Final = {
    "cut_short": "the first frame is cut short",
    "invalid_header": "the first frame has an impossible header",
    "other_rate": "the first frame uses a different sample rate",
    "other_layer": "the first frame belongs to a different MPEG layer",
    "ambiguous_prefix": "the start may contain more than one frame or a seek header",
    "channel_change": "the number of audio channels changes",
    "second_header": "a second stream may start here",
    "reservoir": "the frame needs audio from before the start",
    "overlap": "the frame borrows audio another frame uses",
    "side_info": "the frame's decoding information is damaged",
    "damaged_bytes": "these bytes do not make complete frames",
    "zero_gap": "zero bytes interrupt the frames",
    "leading_zeros": "zero bytes precede the first frame",
    "unconfirmed_tail": "there are too few frames after this point to confirm the stream",
}


@dataclass(frozen=True, slots=True)
class FrameDamage:
    kind: str
    offset: int
    size: int
    frame: int
    start: float
    duration: float
    estimated: bool = False

    @property
    def clock_time(self) -> str:
        minutes, milliseconds = divmod(round(self.start * 1_000), 60_000)
        return f"{minutes}:{milliseconds / 1000:06.3f}"

    def message(self) -> str:
        place = (
            "before frame"
            if self.kind in {"damaged_bytes", "zero_gap", "leading_zeros"}
            else "frame"
        )
        estimate = "about " if self.estimated else ""
        return (
            f"At {self.clock_time}, {place} {self.frame:,} ({self.size:,} bytes, "
            f"{estimate}{self.duration * 1_000:,.2f} ms), {_WORDS[self.kind]}."
        )

    def document(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "offset": self.offset,
            "bytes": self.size,
            "frame": self.frame,
            "start_seconds": round(self.start, 6),
            "duration_seconds": round(self.duration, 6),
            "estimated": self.estimated,
            "message": self.message(),
        }


def leading_damage(prefix: bytes, offset: int, stream: FrameHeader) -> FrameDamage | None:
    """One incomplete, impossible or incompatible frame. Ordinary leading junk is separate."""

    if not prefix:
        return None
    if len(prefix) > _MAX_ZERO_PADDING and bytes(_MAX_ZERO_PADDING + 1) in prefix:
        # A mixed prefix might contain playable data. Only an entirely zero span
        # can be removed as a gap after the listener chooses the file.
        kind = "ambiguous_prefix" if any(prefix) else "leading_zeros"
        return FrameDamage(
            kind, offset, len(prefix), 1, 0, len(prefix) * 8 / (stream.kbps * 1000), True
        )
    first = parse_frame_header(prefix)
    if first is None:
        # A broken sync byte is still recognisable if the other header bytes fit the stream.
        possible = parse_frame_header(b"\xff" + prefix[1:4])
        # FF on its own is not an MPEG sync (a JPEG remnant starts with FF D8).
        sync = len(prefix) >= 2 and prefix[0] == 0xFF and prefix[1] & 0xE0 == 0xE0
        if not sync and not (
            possible and possible.signature == stream.signature and len(prefix) == possible.length
        ):
            return None
        kind = "invalid_header"
    elif len(prefix) > first.length:
        kind = "ambiguous_prefix"
    elif first.layer != stream.layer:
        kind = "other_layer"
    elif first.sample_rate != stream.sample_rate:
        kind = "other_rate"
    else:
        kind = "cut_short"
    if len(prefix) > 2_048 or any(tag in prefix for tag in (b"Xing", b"Info", b"VBRI")):
        kind = "ambiguous_prefix"
    header = first or stream
    return FrameDamage(
        kind, offset, len(prefix), 1, 0, header.samples / header.sample_rate, first is None
    )


class FrameCheck:
    """Use the integrity audit's side-information parser and reservoir overlap tolerance."""

    def __init__(self, stream: FrameHeader) -> None:
        self.seconds = stream.samples / stream.sample_rate
        self.mono = stream.channel_mode == 3
        self.previous_kbps = stream.kbps
        self.available = 0
        self.previous_end: int | None = None
        self.count = 0
        self.damage: list[FrameDamage] = []

    def add(self, hit: FrameDamage) -> None:
        self.count += 1
        if self.count <= _MAX_POSITIONS:
            self.damage.append(hit)

    def tail(self, data: bytes, start: int, end: int, frames: int, stream: FrameHeader) -> None:
        """One final frame can locate the damage. It cannot establish another safe run."""
        for pos in range(max(start + 1, end - 2_048), end - 3):
            if data[pos] != 0xFF:
                continue
            last = parse_frame_header(data, pos)
            if last and last.signature == stream.signature and pos + last.length == end:
                self.gap(data, start, pos, frames, tail=True)
                return
        # Without a frame after them, these are trailing bytes (padding, Lyrics3,
        # another tag, etc.). Keep them verbatim with the stream.

    def gap(self, data: bytes, start: int, end: int, frames: int, *, tail: bool = False) -> None:
        after = parse_frame_header(data, end)
        rate = (self.previous_kbps + after.kbps) / 2 if after else self.previous_kbps
        kind = "zero_gap" if data.count(0, start, end) == end - start else "damaged_bytes"
        if tail:
            kind = "unconfirmed_tail"
        self.add(
            FrameDamage(
                kind,
                start,
                end - start,
                frames + 1,
                frames * self.seconds,
                (end - start) * 8 / (rate * 1_000),
                True,
            )
        )

    def frame(self, data: bytes, offset: int, header: FrameHeader, frames: int) -> None:
        start, size, begin, used, fits = _facts(data, offset, header)
        data_start = (self.available - begin) * 8
        kind = ""
        if (header.channel_mode == 3) != self.mono:
            kind = "channel_change"
        elif not fits:
            kind = "side_info"
        elif begin > self.available:
            kind = "reservoir"
        elif (
            self.previous_end is not None
            and self.previous_end - data_start >= 8 * MIN_OVERLAP_BYTES
        ):
            kind = "overlap"
        elif (
            frames
            and not begin
            and not used
            and read_vbr_header(data[offset : offset + header.length], header)
        ):
            kind = "second_header"
        if kind:
            self.add(
                FrameDamage(
                    kind, offset, header.length, frames + 1, frames * self.seconds, self.seconds
                )
            )
        self.previous_end = None if kind else data_start + used
        self.available += header.length - (start - offset) - size
        self.previous_kbps = header.kbps


@dataclass(frozen=True, slots=True)
class LengthCheck:
    evidence: Literal["matches", "unknown", "missing", "conflicting"]
    message: str
    refusal: str | None = None
    keep_tlen: bool = False


def _gaps_can_account_for_header(gaps: list[FrameDamage], header_size: int) -> bool:
    """A later gap may have appeared after a writer counted earlier gaps but no header."""
    totals = {0}
    for gap in gaps:
        # Bounded by one frame length and the 20 locations in the preview.
        totals |= {size + gap.size for size in totals if size + gap.size <= header_size}
    return header_size in totals


def check_lengths(layout: MpegStreamLayout, *, decoded_seconds: float | None = None) -> LengthCheck:
    """Check every length claim before dropping bytes or changing a header or length tag.

    TLEN can rule out a repair but cannot prove that a gap is padding. Allow two frames
    for delay and padding in total. Neither a dropped frame nor zeros add to that allowance.
    """

    vbr = layout.vbr
    repair = layout.manual_repair
    gaps = [hit for hit in layout.damage if hit.kind in {"zero_gap", "leading_zeros"}]
    seconds = layout.samples_per_frame / layout.sample_rate
    missing = 0.0
    known = False
    # Adding a header can retain an old unsupported ID3 tag and all gaps intact.
    # Never take an unreadable length as authority to remove anything.
    conflict = bool(
        layout.ambiguous_tlen and (repair or (gaps and (layout.tlen or layout.leading_junk)))
    )
    if vbr and (repair or gaps or vbr.kind == "VBRI"):
        conflict |= bool(gaps and not vbr.skipped_by_decoders)
        if vbr.frames:
            difference = vbr.frames - layout.frame_count
            if difference > (0 if vbr.gapless else 1):
                missing = difference * seconds
            conflict |= bool(gaps and difference < 0)
        if vbr.gapless:
            conflict |= vbr.trim_samples is None or layout.decoded_samples <= 0
        if vbr.flags is not None:
            conflict |= bool(vbr.flags & ~0xF)
        actual = layout.stream_bytes - layout.gap_bytes
        # A byte count written after the zeros appeared cannot establish that the
        # missing bytes were padding. Some writers count from the seek header,
        # others from the first audio frame. Require unambiguous agreement even
        # when the size of the gap happens to equal the size of the seek header.
        # What follows the last frame (a second ID3v1 tag, Lyrics3, zeros) may be left out too.
        tails = {0} if layout.truncated_final_frame else {0, layout.trailing_bytes}
        left_out = {tail + header for tail in tails for header in (0, vbr.length)}
        known = (
            vbr.frames == layout.frame_count
            and vbr.byte_count is not None
            and actual - vbr.byte_count in left_out
        )
        for claim in (vbr.byte_count, vbr.music_bytes):
            if not claim:
                continue
            if gaps and (
                layout.stream_bytes - claim in left_out
                or (actual - claim in tails and _gaps_can_account_for_header(gaps, vbr.length))
            ):
                known = False
                continue
            if claim > actual:
                if not missing:
                    per_byte = (
                        gaps[0].duration / gaps[0].size
                        if gaps
                        else layout.seconds / max(1, actual - vbr.length)
                    )
                    missing = (claim - actual) * per_byte
            elif gaps and actual - claim not in left_out:
                conflict = True
    header_longer = bool(missing and not gaps)
    warning = ""
    if layout.tlen:
        expected = layout.tlen.milliseconds
        if (repair or gaps) and (expected is None or not layout.tlen.patchable):
            conflict = True
        if expected is not None:
            kept = (
                decoded_seconds
                if decoded_seconds is not None
                else layout.decoded_samples / layout.sample_rate
            )
            if expected > round((kept + 2 * seconds) * 1000):
                if (
                    repair in {"drop_leading_frame", "remove_zero_gaps"}
                    or layout.prefix_exceeds_one_remnant
                ):
                    missing = max(missing, expected / 1000 - kept)
                else:
                    warning = (
                        f"May be missing audio. The length tag (TLEN) says {expected:,} ms. "
                        f"The audio plays for {round(kept * 1000):,} ms."
                    )
    if missing:
        duration = f"{missing:.1f} s" if missing >= 1 else f"{missing:.2f} s"
        if missing < 0.1:
            duration = f"{missing * 1000:.2f} ms"
        place = ""
        if gaps:
            where = "at" if len(gaps) == 1 else "across the gaps starting at"
            place = f" {where} {gaps[0].clock_time}"
        return LengthCheck(
            "missing",
            f"About {duration} of audio appears to be missing{place}. "
            "Replace this file with a complete copy.",
            "header_claims_longer_stream" if header_longer else "audio_missing",
        )
    if conflict:
        return LengthCheck(
            "conflicting", "The file's length information cannot be verified.", "length_unverified"
        )
    if warning:
        return LengthCheck("unknown", warning, keep_tlen=True)
    if not gaps or (known and not layout.leading_gap_bytes):
        return LengthCheck("matches", "The recorded length agrees with the remaining audio.")
    return LengthCheck(
        "unknown",
        "May be missing audio. No recorded length confirms the gaps are padding. "
        "Gap times are estimates from the neighbouring bit rates.",
    )
