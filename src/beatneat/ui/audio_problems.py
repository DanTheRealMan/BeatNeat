"""Translate decoder diagnostics once at the point of display. Keep evidence for support."""

from __future__ import annotations

import logging
import re
from typing import Final

from beatneat.ui import messages_tools_audio as words

_LOG = logging.getLogger(__name__)
_RULES: Final = (
    (r"decoder skipped a faulty spot", words.SOUND_SKIP),
    (
        r"content_mismatch|file extension|wrong extension|named as another format|"
        r"does not match (?:its |the )?(?:file )?(?:name|format)",
        words.SOUND_NAME,
    ),
    (r"media.data box|mp4.container|mdat|moov atom", words.SOUND_MP4),
    (
        r"two consecutive MPEG|no audio decoded|decode any audio|holds no sound|"
        r"empty file|no audio stream",
        words.SOUND_EMPTY,
    ),
    (r"crc.8|first flac audio frame|invalid header|header missing", words.SOUND_START),
    (
        r"repair frames|truncated.final.frame|last (?:mp3 |mpeg )?frame|cut.short (?:mp3 |"
        r"mpeg )?frame",
        words.SOUND_END,
    ),
    (r"md5|checksum mismatch", words.SOUND_CHANGED),
    (
        r"duration.header|wrong (?:length|duration|playing time)|first MP3 frame|Xing|VBRI",
        words.SOUND_LENGTH,
    ),
    (
        r"impossible side information|invalid frame|crc|bad frame|"
        r"damaged (?:audio )?frames|corrupt.*packet",
        words.SOUND_BROKEN,
    ),
)
_TECHNICAL: Final = re.compile(
    r"\[[^\]]+ @ |\b(?:audio|library)\.\w+\.|\b(?:decoder|ffmpeg|ffprobe|mpeg|bitstream|"
    r"audio parser|audit finding|STREAMINFO|ogg page|audio frames?|ID3v?2?|"
    r"codec|stderr|exit code|frame header|fpcalc|flac frame)\b|invalid data found|"
    r"error (?:while |submitting |opening |decoding )|0x[\da-f]{5,}",
    re.I,
)


def audio_problem(raw: str, *, diagnostic: bool = False) -> str:
    """Keep ordinary tool notices. Unrecognised diagnostics always get the safe fallback."""
    if not raw:
        return ""
    for pattern, message in _RULES:
        if re.search(pattern, raw, re.I):
            _LOG.warning("Audio diagnostic %r", raw)
            return message()
    if not diagnostic and not _TECHNICAL.search(raw):
        return raw
    _LOG.warning("Audio diagnostic %r", raw)
    return words.SOUND_UNKNOWN()
