"""Upload and video labels in file names, which name no part of the song (0.8.x unreleased).

Files ripped from a video site carry the upload's labels after the song's title: "Alex Warren -
EMERALD EYES (Official Video).mp3", "Muse - Hush (feat. Ellie Goulding) [Official
Visualiser].mp3", "Aztec Camera - Oblivious (Official Video) (REMASTERED).mp3" or a codec tail
such as "_H264_AAC_360p". In one intake 13 of 18 such files conflicted with their correct
fingerprint matches ("Fingerprint candidates conflicted with the explicit Artist - Title
filename") because "EMERALD EYES (Official Video)" is not "EMERALD EYES".

:func:`without_upload_labels` takes them off a file name's stem before the name is compared with
anything (``proposal_quality.filename_stem_without_copy_marker``, so every reading of a file
name). It removes only these labels:

* a trailing bracket (round or square) whose words are all upload words
  (:data:`UPLOAD_LABEL_WORDS`) and that holds at least one of :data:`UPLOAD_LABEL_CORE_WORDS`,
  in any case and with a year beside them: "(Official Video)", "(official music video)",
  "[Official Visualiser]", "(Lyric Video)", "(Audio)", "(Official HD Video)", "(Official Video
  2019)"; several in a row, and between other brackets ("(Live) (Official Video)" keeps
  "(Live)");
* the same label after a dash at the end, when an artist-title separator remains before it
  ("Artist - Title - Official Video"; India.Arie "Video" keeps its title);
* a tail of codec tokens (:data:`CODEC_TOKENS`) holding a video codec, a resolution or a frame
  rate: "_H264_AAC_360p", " 720p" ("Magnum Opus" keeps "Opus").

A real version marker is never an upload label: the words of :data:`VERSION_WORDS` (live,
acoustic, remix, mix, edit, radio, demo, version, remaster ...) stop a bracket from counting as
one, so "(Live)", "(Acoustic)", "(Remix)", "(Radio Edit)", "(Demo)", "(Video Version)",
"(Live Video)" and "(REMASTERED)" stay where they are for the rules that read them. Only a
label's own span is cut; every other character keeps its place and spacing, a name without a
label is returned exactly, and a name that is nothing but a label keeps it.
"""

from __future__ import annotations

import re
from typing import Final

# Words an upload label is made of. A bracket counts as a label only when every word is one of
# these (a four-digit year aside) and one of them is a core word.
UPLOAD_LABEL_WORDS: Final[frozenset[str]] = frozenset(
    {
        "official",
        "officiel",
        "oficial",
        "ufficiale",
        "music",
        "musical",
        "video",
        "videos",
        "videoclip",
        "clip",
        "audio",
        "lyric",
        "lyrics",
        "with",
        "visualiser",
        "visualizer",
        "visualisation",
        "visualization",
        "hd",
        "hq",
        "uhd",
        "4k",
        "8k",
        "1080p",
        "720p",
        "480p",
        "360p",
        "high",
        "quality",
        "mv",
        "full",
        "new",
        "upload",
        "youtube",
        "vevo",
        "premiere",
    }
)
# At least one of these makes a bracket of upload words a label ("(Official)" alone counts;
# "(New)" or "(Full)" alone does not).
UPLOAD_LABEL_CORE_WORDS: Final[frozenset[str]] = frozenset(
    {
        "official",
        "officiel",
        "oficial",
        "ufficiale",
        "video",
        "videos",
        "videoclip",
        "clip",
        "audio",
        "lyric",
        "lyrics",
        "visualiser",
        "visualizer",
        "visualisation",
        "visualization",
        "hd",
        "hq",
        "uhd",
        "4k",
        "8k",
        "1080p",
        "720p",
        "480p",
        "360p",
        "mv",
        "vevo",
    }
)
# Words that name a version of the recording: a bracket holding one is never an upload label,
# whatever else it says ("(Live Video)", "(Video Version)", "(Radio Edit)").
VERSION_WORDS: Final[frozenset[str]] = frozenset(
    {
        "live",
        "acoustic",
        "unplugged",
        "remix",
        "remixed",
        "mix",
        "edit",
        "radio",
        "single",
        "demo",
        "version",
        "remaster",
        "remastered",
        "instrumental",
        "karaoke",
        "extended",
        "session",
        "sessions",
        "take",
        "reprise",
        "cover",
        "clean",
        "explicit",
        "mono",
        "stereo",
        "dub",
        "cut",
        "orchestral",
        "piano",
        "a",
        "cappella",
        "acapella",
    }
)
# Codec, container and resolution tokens of a file name's technical tail ("_H264_AAC_360p").
CODEC_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "h264",
        "h265",
        "x264",
        "x265",
        "avc",
        "hevc",
        "aac",
        "ac3",
        "opus",
        "vp9",
        "av1",
        "mp4",
        "webm",
        "hd",
        "hq",
        "4k",
        "60fps",
        "30fps",
        "24fps",
    }
)
# Tokens of which a codec tail needs at least one (so a title ending in "HD" keeps it).
# A video codec, a resolution or a frame rate: never a song title's last word ("Magnum Opus"
# keeps "Opus"; "aac", "opus" and the like count only inside a tail that has one of these).
_STRONG_CODEC_PATTERN = r"(?:h\.?26[45]|x26[45]|\d{3,4}p|\d{2}fps)"
_STRONG_CODEC = re.compile(rf"^{_STRONG_CODEC_PATTERN}$", re.IGNORECASE)
_POSSIBLE_CODEC_TAIL = re.compile(_STRONG_CODEC_PATTERN, re.IGNORECASE)
# An artist-title separator left of a trailing dash label ("Artist - Title - Official Video"):
# without one the dash part is the title itself (India.Arie "Video").
_TITLE_SEPARATOR = re.compile(r"\s[" + "-" + chr(0x2013) + chr(0x2014) + r"]\s")
_TRAILING_BRACKET = re.compile(r"\s*([\[(])([^\[\]()]*)([\])])\s*$")
# Dashes: the hyphen, the en dash and the em dash.
_DASHES = "-" + chr(0x2013) + chr(0x2014)
_TRAILING_DASH_LABEL = re.compile(r"\s+[" + _DASHES + r"|]\s+([^" + _DASHES + r"|()\[\]]+)$")
# Separators of a codec tail's tokens (a token itself may hold a dot: "h.264").
_TAIL_SEPARATOR = re.compile(r"[_\s-]+")
_YEAR = re.compile(r"^(?:19|20)\d\d$")
_LABEL_PUNCTUATION = re.compile("[" + _DASHES + r"_.,:;!|/\\'\"]+")


def _label_words(text: str) -> list[str]:
    folded = text.casefold().replace("m/v", "mv")
    return _LABEL_PUNCTUATION.sub(" ", folded).split()


def is_upload_label(text: str) -> bool:
    """Whether a bracket's (or a trailing dash part's) text is only an upload label."""

    words = [word for word in _label_words(text) if not _YEAR.match(word)]
    if not words or any(word in VERSION_WORDS for word in words):
        return False
    return all(word in UPLOAD_LABEL_WORDS for word in words) and any(
        word in UPLOAD_LABEL_CORE_WORDS for word in words
    )


def _without_codec_tail(stem: str) -> str:
    """``stem`` without a trailing run of codec tokens holding at least one strong one.

    One linear pass over the separators, from the right (no backtracking pattern: a name of
    many short dotted words is read in time proportional to its length). The first token, the
    title's own first word, always stays.
    """

    if _POSSIBLE_CODEC_TAIL.search(stem) is None:
        return stem
    tokens: list[tuple[int, str]] = []
    position = 0
    for separator in _TAIL_SEPARATOR.finditer(stem):
        if separator.start() > position:
            tokens.append((position, stem[position : separator.start()]))
        position = separator.end()
    if position < len(stem):
        tokens.append((position, stem[position:]))
    kept: list[tuple[int, str]] = []
    for start, token in reversed(tokens[1:]):
        if token.casefold() in CODEC_TOKENS or _STRONG_CODEC.match(token):
            kept.append((start, token))
        else:
            break
    if not kept or not any(_STRONG_CODEC.match(token) for _start, token in kept):
        return stem
    return stem[: kept[-1][0]].rstrip(" _.-") or stem


def without_upload_labels(stem: str) -> str:
    """``stem`` without its trailing upload labels (see the module); unchanged otherwise."""

    original = stem.rstrip()
    text = _without_codec_tail(original)
    # The trailing brackets, right to left, as spans of ``text``; only the labels among them
    # are cut out, every other character (spacing included) stays as it was.
    cuts: list[tuple[int, int]] = []
    end = len(text)
    while True:
        match = _TRAILING_BRACKET.search(text, 0, end)
        if match is None:
            break
        if is_upload_label(match.group(2)):
            cuts.append((match.start(), end))
        end = match.start()
    head = text[:end]
    dash = _TRAILING_DASH_LABEL.search(head)
    if (
        dash is not None
        and _TITLE_SEPARATOR.search(head, 0, dash.start()) is not None
        and is_upload_label(dash.group(1))
    ):
        cuts.append((dash.start(), end))
    if not cuts and text == original:
        return stem
    for start, stop in cuts:  # right to left: earlier spans keep their offsets
        tail = text[stop:]
        text = text[:start].rstrip() + ((" " + tail.lstrip()) if tail.strip() else "")
    result = text.rstrip(" _.-")
    return result or stem


__all__ = [
    "CODEC_TOKENS",
    "UPLOAD_LABEL_CORE_WORDS",
    "UPLOAD_LABEL_WORDS",
    "VERSION_WORDS",
    "is_upload_label",
    "without_upload_labels",
]
