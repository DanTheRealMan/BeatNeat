"""Duplicate copies of one recording: proof, versions, ranking and the kept copy (0.7.61).

The duplicate-copies rule: for duplicate copies of the same track, keep the copy with the best
audio. Compare playback damage before format, bit rate and the structural check.
On a tie prefer the copy under the first folder
of the location priority (for example an ``Albums`` folder, then every other folder, then a
``Device Backups`` folder last; :data:`DEFAULT_LOCATION_PRIORITY` is only ``*``, which prefers no
folder), then the copy whose tags
BeatNeat wrote or a reviewer verified, then the standard-named file (no "-Copy(1)", " (2)" or
" - Copy" marker). Every other copy goes to managed recovery (never permanently deleted).

0.7.63: within one location of that priority, the copy whose folder fits its own tags comes
before the reviewed tags, the standard name and the shorter path (:func:`folder_fit`, setting
``duplicate_copies_prefer_fitting_folders``): the album's folder below its artist's folder, then
the album's folder, then the artist's folder, then a folder named for neither, and last a
scrambled iPod folder (``F00``-``F99``) or the folder of another album or artist. Without it, a
pilot kept "Player A\\F05\\REO Speedwagon - Tough Guys.mp3" over "...\\REO Speedwagon\\Hi
Infidelity\\06 Tough Guys.mp3" by the standard name, and Oasis' "Champagne Supernova" in Barenaked
Ladies' "Stunt" folder by the shorter path.

This module holds the pure rules (no I/O):

* **Proof** that two files are copies of one recording, strongest first: ``identical_file``
  (whole-file SHA-256), ``identical_audio`` (the audio payload digest of one container family,
  every tag excluded), ``same_fingerprint`` (the same stored Chromaprint fingerprint, durations
  within the tolerance, the same version words and channel count), ``matching_fingerprint``
  (0.7.85: two Chromaprint fingerprints that differ in at most ``domain/chromaprint``'s
  ``MATCH_BIT_ERROR_RATE`` of their bits, for look-alikes whose durations, version words and
  channel counts agree: two rips of one recording, another encoder, bit rate or format) and
  ``same_recording`` (the same reviewed MusicBrainz recording id, durations within the
  tolerance, folded title and primary artist agreeing, the same version words and channel
  count).
* **Versions**: the words that name another version of a song (live, remix, edit, remaster,
  explicit/clean, mono/stereo, acoustic, demo, instrumental, part numbers ...) are compared; two
  files whose words differ are never grouped by a fingerprint or recording-id proof and are
  reported ``keep_separate``. Identical audio is the same recording whatever its tags say.
* **Ranking** (:func:`rank_copies`) with the reason each copy was kept or not.
* **Compilation albums** (0.7.68, :func:`compilation_reasons`, setting
  ``duplicate_copies_carry_skip_compilations``): why a reviewed album the removal would carry to
  the kept copy is a compilation: album artist Various Artists, a compilation release type, or a
  recognized DJ/promo/compilation series (:data:`COMPILATION_SERIES`).
"""

from __future__ import annotations

import hashlib
import ntpath
import os
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import PurePosixPath, PureWindowsPath
from typing import Final, Literal

from beatneat.domain import audio_quality as aq
from beatneat.domain.artist_names import (
    artist_spelling_key,
    repair_lookalikes,
    split_featured_credit,
    unify_typography,
)
from beatneat.domain.audio_quality import QualityProfile, QualitySettings
from beatneat.domain.lossy_origin import cutoffs_decide, early_end, resolution_is_real
from beatneat.domain.naming_parts import names_without_year
from beatneat.domain.sound_note import WorkshopSound

ProofKind = Literal[
    "identical_file",
    "identical_audio",
    "same_fingerprint",
    "matching_fingerprint",
    "same_recording",
]
PROOF_KINDS: Final[tuple[ProofKind, ...]] = (
    "identical_file",
    "identical_audio",
    "same_fingerprint",
    "matching_fingerprint",
    "same_recording",
)
PROOF_STRENGTH: Final[Mapping[str, int]] = {kind: index for index, kind in enumerate(PROOF_KINDS)}
PROOF_LABELS: Final[Mapping[str, str]] = {
    "identical_file": "identical files (whole-file SHA-256)",
    "identical_audio": "identical audio (the audio payload digest, tags excluded)",
    "same_fingerprint": "the same stored acoustic fingerprint (Chromaprint)",
    # 0.7.85: two rips of one recording (another encoder, bit rate or format).
    "matching_fingerprint": "matching acoustic fingerprints (Chromaprint, a few bits differ)",
    "same_recording": "the same reviewed MusicBrainz recording",
}

# Setting ``duplicate_copies_required_proof``: the weakest proof a removal accepts.
RequiredProof = Literal["identical_audio", "fingerprint", "recording"]
REQUIRED_PROOF_KINDS: Final[Mapping[str, frozenset[str]]] = {
    "identical_audio": frozenset({"identical_file", "identical_audio"}),
    "fingerprint": frozenset(
        {"identical_file", "identical_audio", "same_fingerprint", "matching_fingerprint"}
    ),
    "recording": frozenset(PROOF_KINDS),
}

# Setting ``duplicate_copies_quality_order``: whether the bit rate or the integrity verdict
# decides first after lossless.
QualityOrder = Literal["lossless_bitrate_integrity", "lossless_integrity_bitrate"]
QUALITY_ORDERS: Final[tuple[QualityOrder, ...]] = (
    "lossless_bitrate_integrity",
    "lossless_integrity_bitrate",
)

# Setting ``duplicate_copies_album_scope``: whether a removal is limited to copies of one album
# (one folder, or the same album title) or removes copies across albums too.
AlbumScope = Literal["same_album", "any_album"]

# 0.7.85, setting ``duplicate_copies_keep_per_format_class`` (the format-class rule):
# when a song's copies include a lossless (uncompressed: FLAC, WAV, AIFF, APE, ALAC, WMA
# Lossless) and a lossy (compressed: MP3, AAC, Ogg Vorbis, WMA, MP2) one, the best copy of each
# class is kept and the others removed (``per_format_class``); ``single_best`` keeps one copy.
FormatClassRule = Literal["per_format_class", "single_best"]
FORMAT_CLASS_RULES: Final[tuple[FormatClassRule, ...]] = ("per_format_class", "single_best")
FormatClass = Literal["lossless", "lossy"]
FORMAT_CLASS_LABELS: Final[Mapping[str, str]] = {
    "lossless": "lossless (uncompressed)",
    "lossy": "lossy (compressed)",
}


def format_class(lossless: bool) -> FormatClass:
    """A copy's format class: ``lossless`` (uncompressed) or ``lossy`` (compressed)."""

    return "lossless" if lossless else "lossy"


# The marker of "every other folder" in ``duplicate_copies_location_priority``.
OTHER_FOLDERS: Final = "*"
# By default no folder is preferred: only "*", so every folder ranks equal on location until the
# library's own folders are listed (machine paths, which settings profiles never carry).
DEFAULT_LOCATION_PRIORITY: Final[tuple[str, ...]] = (OTHER_FOLDERS,)
MAX_LOCATION_ENTRIES: Final = 32

# The integrity verdicts in order of preference (``domain/source_damage`` classes): a pass,
# attention, a repairable or plain fail, a damaged source. A file not yet audited counts as
# passing until it would be kept; the audit then checks it (bounded, in memory) and ranks again.
INTEGRITY_ORDER: Final[Mapping[str, int]] = {
    "pass": 5,  # nosec B105 # an integrity verdict, not a password
    "not_checked": 5,
    # 0.8.63: checked by an older version of the audit: unknown, like never checked
    # (the audit checks it in memory before it is kept).
    "outdated": 5,
    "attention": 3,
    "repairable": 2,
    "fail": 1,
    "damaged": 0,
}
INTEGRITY_LABELS: Final[Mapping[str, str]] = {
    "pass": "passes the integrity check",  # nosec B105 # an integrity verdict, not a password
    "not_checked": "integrity not checked",
    "outdated": "integrity checked by an older version",
    "attention": "integrity: attention",
    "repairable": "integrity: fail (repairable)",
    "fail": "integrity: fail",
    "damaged": "damaged source",
}
TagStatus = Literal["written", "verified", "none"]
TAG_STATUS_ORDER: Final[Mapping[str, int]] = {"written": 2, "verified": 2, "none": 0}

# Container families whose audio payload digests are comparable (``audio.media``).
_FAMILIES: Final[Mapping[str, str]] = {
    ".mp3": "mpeg",
    ".mp2": "mpeg",
    ".flac": "flac",
    ".m4a": "mp4",
    ".mp4": "mp4",
    ".ogg": "ogg",
    ".oga": "ogg",
    ".opus": "opus",
    ".ape": "ape",
    ".wma": "asf",
    ".aif": "aiff",
    ".aiff": "aiff",
    ".aifc": "aiff",
    ".wv": "wavpack",
    ".mpc": "musepack",
    ".mp+": "musepack",
    ".dsf": "dsf",
    ".dff": "dff",
    # 0.8.62: Matroska and WebM audio (the codec decides whether it is lossless).
    ".mka": "matroska",
    ".mkv": "matroska",
    ".webm": "matroska",
}
# The families whose ending doesn't say whether a file is lossless: its header does.
ASKED_FAMILIES: Final = frozenset({"mp4", "asf", "wavpack", "matroska", "ogg"})
# WAV and supported AIFF encodings carry uncompressed audio.
_LOSSLESS_SUFFIXES: Final = frozenset(
    {".flac", ".ape", ".wav", ".aif", ".aiff", ".aifc", ".dsf", ".dff"}
)

_VERSION_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (label, re.compile(pattern, re.IGNORECASE))
    for label, pattern in (
        ("live", r"\blive\b|\bin concert\b"),
        ("remix", r"\bre-?mix(?:ed|es)?\b|\brmx\b"),
        ("mix", r"\b(?:club|dance|dub|extended|original|radio|single|album|12\"?|12-inch)\s+mix\b"),
        ("edit", r"\bedit(?:ed)?\b"),
        ("remaster", r"\bre-?master(?:ed)?\b"),
        ("explicit", r"\bexplicit\b|\bdirty\b|\buncensored\b"),
        ("clean", r"\bclean\b|\bcensored\b"),
        ("mono", r"\bmono\b"),
        ("stereo", r"\bstereo\b"),
        ("acoustic", r"\bacoustic\b|\bunplugged\b"),
        ("demo", r"\bdemo\b"),
        ("instrumental", r"\binstrumental\b"),
        ("karaoke", r"\bkaraoke\b"),
        ("extended", r"\bextended\b"),
        ("reprise", r"\breprise\b"),
        ("acappella", r"\ba\s?cappella\b|\bacapella\b"),
        ("rerecorded", r"\bre-?recorded\b|\bre-?recording\b"),
        ("alternate", r"\balternate\b|\balt\.?\s+take\b|\bouttake\b"),
        ("radio", r"\bradio\b"),
        ("single_version", r"\bsingle\s+version\b"),
        ("medley", r"\bmedley\b"),
    )
)
_PART: Final = re.compile(r"\bpart\s*([ivx]+|\d+)\b|\bpt\.?\s*(\d+)\b", re.IGNORECASE)
_BRACKETS: Final = re.compile(r"[\(\[\{][^\(\)\[\]\{\}]*[\)\]\}]")
_TRAILING_DASH_LABEL: Final = re.compile(r"\s+-\s+[^-]+$")
_STRONG_COPY_MARKER: Final = re.compile(
    r"(?:-\s*copy\s*\(\d+\)|\s-\scopy(?:\s*\(\d+\))?|\scopy(?:\s*\(\d+\))?|\s\(\d+\))$",
    re.IGNORECASE,
)
_LEADING_TRACK: Final = re.compile(r"^\s*(?:\d{1,3}(?:[-.]\d{1,3})?)[\s._-]+")
# 0.7.63: an iPod's own music folders (iPod_Control\Music\F00 ... F49): a copy there is filed by a
# hash, not by its tags.
_SCRAMBLED_FOLDER: Final = re.compile(r"^F\d{2,3}$", re.IGNORECASE)
# A folder name cut short by a path limit still names its album when it keeps this many of the
# album's letters and digits.
_TRUNCATED_MINIMUM: Final = 24
_DISC_FOLDER: Final = re.compile(r"^(?:disc|disk|cd)\s*\d{1,2}$", re.IGNORECASE)
_YEAR_BETWEEN: Final = re.compile(r"\s+-\s+[\(\[]?(?:19|20)\d{2}[\)\]]?(?=\s+-\s+)")
_YEAR_AFFIX: Final = re.compile(
    r"^\s*[\(\[]?(?:19|20)\d{2}[\)\]]?\s*-?\s+|\s+-?\s*[\(\[]?(?:19|20)\d{2}[\)\]]?\s*$"
)


def family(suffix: str) -> str | None:
    """The container family whose audio digests compare (``None``: not a library format)."""

    return _FAMILIES.get(suffix.casefold())


def lossless_suffix(suffix: str) -> bool:
    """FLAC, Monkey's Audio, WAV and AIFF are lossless by format; an M4A is lossless only as
    ALAC, a WMA only as WMA Lossless (the auditor reads the codec)."""

    return suffix.casefold() in _LOSSLESS_SUFFIXES


# 0.8.12: the text keys below are pure functions of their text; one Compare copies computed
# them about 2.3 million times for some hundred thousand distinct values on a production-size
# library, so each keeps its recent answers (bounded; the same answers, computed once).
KEY_MEMORY: Final = 1 << 17
# 0.9.10: what a ranking asks again and again of the same few paths, while it ranks one group.
_GROUP_MEMORY: Final = 1 << 10


def _folded_text(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", repair_lookalikes(" ".join((value or "").split())))
    return unify_typography(text).casefold()


def _alphanumeric(text: str) -> str:
    # 0.8.12: ``filter`` keeps the same characters, without a Python step per character.
    return "".join(filter(str.isalnum, text.replace("&", " and ")))


@lru_cache(maxsize=KEY_MEMORY)
def title_key(value: str | None) -> str:
    """The folded title two copies must agree on: case, typography, spacing and punctuation
    do not count, words and bracketed labels do ("Love Shack" = "LOVE SHACK!")."""

    return _alphanumeric(_folded_text(value))


def bracket_labels(value: str | None) -> frozenset[str]:
    """The labels in brackets, folded as :func:`title_key` folds a title."""

    return frozenset(
        _alphanumeric(match.group(0)) for match in _BRACKETS.finditer(_folded_text(value))
    )


@lru_cache(maxsize=KEY_MEMORY)
def loose_title_key(value: str | None) -> str:
    """The title without bracketed labels or a trailing " - label": candidates only."""

    text = _folded_text(value)
    text = _BRACKETS.sub(" ", text)
    text = _TRAILING_DASH_LABEL.sub("", text)
    return _alphanumeric(text) or _alphanumeric(_folded_text(value))


@lru_cache(maxsize=KEY_MEMORY)
def artist_key(value: str | None) -> str:
    """The folded primary act ("The B-52's" = "The B<U+2010>52<U+2019>s" = "B-52's, The"; a
    featured guest or a second joined value does not count)."""

    text = (value or "").split(";")[0]
    credit = split_featured_credit(text)
    primary = credit.primary if credit is not None else text
    return artist_spelling_key(primary)


@lru_cache(maxsize=KEY_MEMORY)
def version_words(
    title: str | None, *, album_live: bool = False, album_remix: bool = False
) -> frozenset[str]:
    """The version a title (and its album) names: ``{"live"}``, ``{"remaster"}``, ``{"part:2"}``.

    Two files are only grouped by a fingerprint or recording-id proof when these agree.
    """

    text = _folded_text(title)
    # Only a title's labels name a version ("Song (Live)", "Song - 2011 Remaster"): the words
    # of the title itself do not ("Live and Let Die", "Radio Ga Ga").
    labels = " ".join(
        [match.group(0) for match in _BRACKETS.finditer(text)]
        + [match.group(0) for match in _TRAILING_DASH_LABEL.finditer(_BRACKETS.sub(" ", text))]
    )
    words: set[str] = {label for label, pattern in _VERSION_PATTERNS if pattern.search(labels)}
    for match in _PART.finditer(text):
        number = (match.group(1) or match.group(2) or "").casefold()
        words.add(f"part:{_roman(number)}")
    if album_live:
        words.add("live")
    if album_remix:
        words.add("remix")
    return frozenset(words)


def _roman(value: str) -> str:
    numerals = {"i": 1, "v": 5, "x": 10}
    if not value or not all(character in numerals for character in value):
        return value.lstrip("0") or value
    total = 0
    for index, character in enumerate(value):
        number = numerals[character]
        following = numerals[value[index + 1]] if index + 1 < len(value) else 0
        total += -number if number < following else number
    return str(total)


def copy_marked(stem: str) -> bool:
    """A name an operating system or a copy tool gave a second copy ("X-Copy(1)", "X (2)",
    "X - Copy", "X copy")."""

    return bool(_STRONG_COPY_MARKER.search(stem.strip()))


# 0.7.98 part B (rule dh): a title repeated inside one show or album is
# numbered on its later copies ("Saint Stephen (2)"), which is also how a file manager names a
# second copy of a file.
_NUMBERED_TITLE: Final = re.compile(r"^(?P<base>.*\S)\s\((?P<number>\d{1,2})\)$")


@lru_cache(maxsize=KEY_MEMORY)
def title_number(title: str | None) -> tuple[str, int | None]:
    """A title's base and its ruling-(dh) number ("Saint Stephen (2)" -> ("Saint Stephen", 2));
    the number is None for an unnumbered title (and for "(0)" / "(1)")."""

    text = " ".join((title or "").split())
    match = _NUMBERED_TITLE.match(text)
    if match is None or int(match["number"]) < 2:
        return text, None
    return match["base"], int(match["number"])


STANDARD_NAME_LABELS: Final[Mapping[int, str]] = {
    4: "the standard name",
    3: "holds the standard name",
    2: "no copy marker",
    1: "name with typographic characters",
    0: "copy-marked name",
}


@lru_cache(maxsize=_GROUP_MEMORY)
def name_standardness(name: str, rendered: str | None = None) -> int:
    """How standard a file name is (higher is better):

    4: exactly the name the naming template renders from the copy's tags (``rendered``);
    3: holds that name's words (a track number before it, "_" for "/" ...);
    2: no copy marker and plain typography (no look-alike or typographic dash, apostrophe or
    quote); 1: no copy marker; 0: a copy-marked name ("X-Copy(1).mp3").
    """

    stem = PureWindowsPath(name).stem
    # 0.7.98 part B: the name the template renders from the copy's own tags is
    # standard even when it ends in " (N)": a numbered title (ruling dh) is not a copy marker.
    if rendered and name.casefold() == rendered.casefold():
        return 4
    if copy_marked(stem):
        return 0
    if rendered:
        wanted = _alphanumeric(_folded_text(PureWindowsPath(rendered).stem))
        if wanted and wanted in _alphanumeric(_folded_text(stem)):
            return 3
    plain = unify_typography(repair_lookalikes(stem))
    return 2 if plain == stem else 1


@lru_cache(maxsize=KEY_MEMORY)
def filename_key(name: str) -> str:
    """A file name without its extension, leading track number and copy marker, folded: two
    names in one folder with this key are copy candidates ("01 Hells Bells" and
    "Hells Bells-Copy(1)")."""

    stem = PureWindowsPath(name).stem
    stem = _STRONG_COPY_MARKER.sub("", stem.strip())
    stem = _LEADING_TRACK.sub("", stem)
    return _alphanumeric(_folded_text(stem))


def durations_agree(left: float | None, right: float | None, tolerance: float) -> bool:
    """Both durations known and at most ``tolerance`` seconds apart."""

    return left is not None and right is not None and abs(left - right) <= tolerance + 1e-6


def group_id(paths: Iterable[str]) -> str:
    """A group's id from its members' normalized paths: the same files, the same id."""

    joined = "\n".join(sorted({path.casefold() for path in paths}))
    return "dup-" + hashlib.sha256(joined.encode("utf-8")).hexdigest()[:20]


def display_folder(path: str) -> str:
    """The folder of ``path`` as reports show it: a Windows path's folder in Windows spelling
    on every host, and on a POSIX host (CI) a POSIX path's folder in POSIX spelling."""

    if os.name != "nt" and path.startswith("/"):
        return str(PurePosixPath(path).parent)
    return str(PureWindowsPath(path).parent)


# -- location priority -----------------------------------------------------------------------


def validate_location_priority(entries: Sequence[str]) -> tuple[str, ...]:
    """The setting's folders: absolute Windows folders (on a POSIX host, such as CI, absolute
    POSIX folders too) and exactly one ``*`` (every other folder), each named once, at most 32."""

    cleaned = tuple(" ".join(str(entry).split()) for entry in entries)
    if not 1 <= len(cleaned) <= MAX_LOCATION_ENTRIES:
        raise ValueError(f"The location priority names 1-{MAX_LOCATION_ENTRIES} entries.")
    if cleaned.count(OTHER_FOLDERS) != 1:
        raise ValueError("The location priority holds exactly one '*' (every other folder).")
    seen: set[str] = set()
    for entry in cleaned:
        if entry == OTHER_FOLDERS:
            continue
        if not _absolute_folder(entry):
            raise ValueError(f"Location priority folders are absolute: {entry!r}.")
        key = _folder_key(entry)
        if key in seen:
            raise ValueError(f"The location priority names {entry!r} twice.")
        seen.add(key)
    return cleaned


def _absolute_folder(entry: str) -> bool:
    folder = PureWindowsPath(entry)
    if (folder.drive and folder.root) or entry.startswith("\\\\"):
        return True
    # A POSIX host's library folders have no drive; Windows keeps refusing them.
    return os.name != "nt" and PurePosixPath(entry).is_absolute()


@lru_cache(maxsize=_GROUP_MEMORY)
def _folder_key(value: str) -> str:
    return str(PureWindowsPath(value)).rstrip("\\").casefold()


@lru_cache(maxsize=_GROUP_MEMORY)
def _file_name(path: str) -> str:
    return PureWindowsPath(path).name


def location_rank(path: str, priority: Sequence[str]) -> tuple[int, str]:
    """``(rank, entry)``: the position of the most specific priority folder holding ``path``
    (``*`` when none does); lower is preferred."""

    key = _folder_key(path)
    best: tuple[int, int, str] | None = None
    for index, entry in enumerate(priority):
        if entry == OTHER_FOLDERS:
            continue
        folder = _folder_key(entry)
        if key == folder or key.startswith(folder + "\\"):
            length = len(folder)
            if best is None or length > best[1]:
                best = (index, length, entry)
    if best is not None:
        return best[0], best[2]
    other = priority.index(OTHER_FOLDERS) if OTHER_FOLDERS in priority else len(priority)
    return other, OTHER_FOLDERS


# -- folder fit (0.7.63) ----------------------------------------------------------------------

FolderFitCode = Literal[
    "artist_album",
    "album",
    "artist",
    "neutral",
    "scrambled_ipod_folder",
    "other_album",
    "sync_backup_folder",
]
FOLDER_FIT_RANK: Final[Mapping[str, int]] = {
    "artist_album": 4,
    "album": 3,
    "artist": 2,
    "neutral": 1,
    "scrambled_ipod_folder": 0,
    "other_album": 0,
    "sync_backup_folder": 0,
}
FOLDER_FIT_LABELS: Final[Mapping[str, str]] = {
    "artist_album": "its album's folder below its artist's folder",
    "album": "its album's folder",
    "artist": "its artist's folder",
    "neutral": "a folder named for neither its album nor its artist",
    "scrambled_ipod_folder": "a scrambled iPod folder",
    "other_album": "the folder of another album or artist",
    "sync_backup_folder": "a sync tool's version or backup folder",
}

# 0.7.66 (setting ``duplicate_copies_rank_sync_backups_last``): folders where sync and backup
# tools keep earlier versions, deleted files or snapshots. A copy below one of them (at any depth)
# ranks last in the folder fit, like a scrambled iPod folder. Example: many duplicate copies
# sat in GoodSync's version folders (``...\_gsdata_\_saved_\...``).
SYNC_BACKUP_FOLDERS: Final[Mapping[str, str]] = {
    "_gsdata_": "GoodSync's data folder",
    "_saved_": "GoodSync's saved versions",
    ".stversions": "Syncthing's file versions",
    "#recycle": "a Synology recycle bin",
    "@recycle": "a QNAP recycle bin",
    "$recycle.bin": "the Windows Recycle Bin",
    "recycler": "the Windows Recycle Bin (XP)",
    "#snapshot": "a Synology snapshot",
    "@recently-snapshot": "a QNAP snapshot",
    ".snapshot": "a NAS snapshot",
    "~snapshot": "a NAS snapshot",
    "backups.backupdb": "a Time Machine backup",
}


def sync_backup_folder(path: str) -> str | None:
    """The sync tool's version or backup folder ``path`` lies below (its name as written), or
    ``None``. Only folders count, never the file's own name."""

    for part in PureWindowsPath(path).parent.parts:
        if part.strip().casefold() in SYNC_BACKUP_FOLDERS:
            return part
    return None


@dataclass(frozen=True, slots=True)
class FolderNeighbours:
    """The files directly in one folder: how many carry each folded album and album artist."""

    files: int = 0
    albums: Mapping[str, int] = field(default_factory=dict)
    artists: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FolderFit:
    """How a copy's folder fits its own tags (higher ``rank`` is preferred)."""

    code: FolderFitCode
    folder: str

    @property
    def rank(self) -> int:
        return FOLDER_FIT_RANK[self.code]

    @property
    def label(self) -> str:
        return f"{FOLDER_FIT_LABELS[self.code]} ({self.folder})"


def neighbour_keys(
    album: str | None, artist: str | None, album_artist: str | None
) -> tuple[str, str]:
    """The folded album and album artist a file adds to its folder's :class:`FolderNeighbours`."""

    return loose_title_key(album) if album else "", artist_key(album_artist or artist)


def _folder_names(name: str) -> set[str]:
    # 0.9.2: the year a naming pattern adds, also before a title that ends with one ("1999 -
    # Summer Hits 1961") or between the artist and the album ("Talking Heads - 1984 - ...").
    undated = (_YEAR_AFFIX.sub("", name), *names_without_year(name)[1:])
    keys = {title_key(name), title_key(_YEAR_BETWEEN.sub("", name))}
    return {key for key in (*keys, *map(loose_title_key, undated)) if key}


def _album_names(album: str | None) -> set[str]:
    return {key for key in (title_key(album), loose_title_key(album)) if key} if album else set()


def _names_album(name: str, albums: set[str], artists: set[str]) -> bool:
    """The folder name is the album ("Hi Infidelity", "Hi Infidelity (1980)", "(What's The
    Story) Morning Glory_"), the album cut short by a path limit ("What I Like About You (And
    Other Romanti"), or the artist and the album ("Talking Heads Stop Making Sense")."""

    names = _folder_names(name)
    if names & albums:
        return True
    if any(
        len(candidate) >= _TRUNCATED_MINIMUM and album.startswith(candidate)
        for candidate in names
        for album in albums
    ):
        return True
    return any(
        candidate.startswith(artist) and candidate[len(artist) :] in albums
        for candidate in names
        for artist in artists
        if artist
    )


def folder_fit(
    path: str,
    *,
    album: str | None,
    artist: str | None,
    album_artist: str | None,
    neighbours: FolderNeighbours | None = None,
    rank_sync_backups_last: bool = False,
) -> FolderFit:
    """How the folder of ``path`` fits the copy's own tags.

    ``artist_album``: the folder is named for the album (or for the artist and the album) and
    its parent for the artist or album artist; ``album``: the folder is named for the album;
    ``artist``: for the artist; ``scrambled_ipod_folder``: an iPod's hashed music folder
    (``F00``-``F99``); ``other_album``: the folder is named for the album (or album artist) most
    of its other files carry, and this copy's tags name another; else ``neutral``. A disc folder
    ("CD1", "Disc 2") counts as its album's folder. Names fold case, typography and punctuation
    ("AC_DC" is "AC/DC"); a year before or after an album folder's name is left out.

    0.7.66: with ``rank_sync_backups_last``, a copy below a sync tool's version or backup folder
    (:data:`SYNC_BACKUP_FOLDERS`) is ``sync_backup_folder`` whatever its folder's name.
    """

    if rank_sync_backups_last:
        backup = sync_backup_folder(path)
        if backup is not None:
            return FolderFit("sync_backup_folder", backup)
    parts = PureWindowsPath(path).parent.parts
    folder = parts[-1] if parts else ""
    if len(parts) >= 2 and _DISC_FOLDER.match(folder.strip()):
        parts = parts[:-1]
        folder = parts[-1]
    parent = parts[-2] if len(parts) >= 2 else ""
    shown = f"{parent}\\{folder}" if parent else folder
    if _SCRAMBLED_FOLDER.match(folder.strip()):
        return FolderFit("scrambled_ipod_folder", folder)
    albums = _album_names(album)
    artist_keys = {key for key in (artist_key(artist), artist_key(album_artist)) if key}
    plain_artists = {
        key for key in (title_key(artist), title_key(album_artist)) if key
    } | artist_keys
    if albums and _names_album(folder, albums, plain_artists):
        if parent and artist_spelling_key(parent) in artist_keys:
            return FolderFit("artist_album", shown)
        return FolderFit("album", folder)
    if artist_spelling_key(folder) in artist_keys:
        return FolderFit("artist", folder)
    if neighbours is not None and _another_albums_folder(
        folder, neighbours, album=album, artist=artist, album_artist=album_artist
    ):
        return FolderFit("other_album", shown)
    return FolderFit("neutral", folder)


def _another_albums_folder(
    folder: str,
    neighbours: FolderNeighbours,
    *,
    album: str | None,
    artist: str | None,
    album_artist: str | None,
) -> bool:
    """Most of the folder's other files carry one album (or album artist) the folder is named
    for, and this copy's tags name another."""

    own_album, own_artist = neighbour_keys(album, artist, album_artist)
    others = neighbours.files - 1
    if others < 2:
        return False
    names = _folder_names(folder)
    for counts, own in ((neighbours.albums, own_album), (neighbours.artists, own_artist)):
        for key, count in counts.items():
            count -= 1 if key == own else 0
            if key and key != own and count * 2 > others and count >= 2 and key in names:
                return True
    return False


# -- ranking -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CopyFacts:
    """What ranking needs of one copy."""

    path: str
    lossless: bool
    bitrate: int | None
    integrity: str
    tag_status: TagStatus
    sample_rate: int | None = None
    channels: int | None = None
    size_bytes: int = 0
    # The file name the naming template renders from this copy's tags (None: not rendered).
    rendered_name: str | None = None
    # 0.7.63: how the copy's folder fits its tags (None: not judged, every copy alike).
    folder_fit: FolderFit | None = None
    # 0.7.88 part B: the copy's audio-quality profile (None: neither cached nor read), its
    # length, and its fingerprint's mean bit error rate against the group's other copies (None:
    # not compared). Both models read saved evidence of playback damage.
    quality: QualityProfile | None = field(default=None, compare=False)
    duration: float | None = None
    fingerprint_ber: float | None = None
    # 0.7.96 part A, ruling dc (``duplicate_copies_quality_remaster``): the copy is
    # from a remaster (its title or album names one) and remasters count as better audio when
    # the measured factors tie; False when the setting is off.
    remaster: bool = False
    # The lossy file this lossless file was made from, when that is known. Such a copy ranks as
    # that file (:func:`ranked_as`): ``lossless`` is then False and ``bitrate`` its source's.
    # 0.9.11: also a lossy file made from another one, which counts as the smaller of the two.
    origin: aq.LossyOrigin | None = None
    # 0.9.11: what the Sound workshop did to it.
    sound: WorkshopSound | None = None
    repair_codes: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return _file_name(self.path)

    @property
    def standard_name(self) -> int:
        """``name_standardness`` of this copy's name (0-4)."""

        return name_standardness(self.name, self.rendered_name)

    @property
    def bitrate_kbps(self) -> int:
        return 0 if not self.bitrate else round(self.bitrate / 1000)


@dataclass(frozen=True, slots=True)
class RankedCopy:
    """One copy's place in its group and why."""

    facts: CopyFacts
    rank: int
    kept: bool
    location: str
    location_rank: int
    reasons: tuple[str, ...]
    # The criterion that put the kept copy ahead of this one (for a removed copy), or that made
    # the kept copy win over the runner-up (for the kept copy).
    decided_by: str | None = None
    key: tuple[object, ...] = field(default=(), compare=False)
    # 0.7.85: the kept copy a removed copy is removed in favour of (the best copy of its own
    # format class when both classes are kept); None for a kept copy.
    successor: str | None = None
    # The detailed model's short summary and the reason a copy lost. Both models
    # explain a loss on playback damage.
    quality_summary: str | None = None
    quality_reason: str | None = None
    # 0.8.36 part DQ: a kept copy whose only integrity findings are repairable (a truncated final
    # frame, a wrong duration header) has its repair planned with the removal: why it was kept
    # with the finding (``audio_quality.REPAIR_REASON_LABELS``: ``bitrate``, ``transcode``,
    # ``always``; ``repairable``: no copy without a finding was better); None otherwise.
    repair: str | None = None
    # A detailed factor can have several steps, such as the integrity verdict and decoder errors.
    deciding_stage: str | None = None
    # 0.9.10: the copy that ruled this one out at that step, when the kept copy alone wouldn't
    # have: it was never measured there, or its value is within the band. None otherwise.
    decided_against: str | None = None

    @property
    def repair_planned(self) -> bool:
        return self.kept and self.repair is not None


def ranked_as(facts: CopyFacts) -> CopyFacts:
    """The copy as every ranking compares it.

    A lossless file that BeatNeat's journals know was made from a lossy one (``origin``) counts as
    that file: lossy, with its source's bit rate, never its own. Every other copy is returned as
    it is: a measured cutoff takes no file out of its class (:func:`unproven_replacement`).
    """

    if facts.origin is None:
        return facts
    kbps = facts.origin.bitrate_kbps
    bitrate = None if not kbps else round(kbps * 1000)
    if facts.origin.lossy_file and facts.bitrate:
        bitrate = facts.bitrate if bitrate is None else min(facts.bitrate, bitrate)
    if not facts.lossless and facts.bitrate == bitrate:
        return facts
    return replace(facts, lossless=False, bitrate=bitrate)


# Two copies whose audio ends within this much of each other tie before the path decides: their
# lines name the same frequency.
REACH_TIE_HZ: Final = 100.0
FORMAT_CLASS_SETTING: Final = "Duplicate copies: formats"


_CRITERIA_LABELS: Final[Mapping[str, str]] = {
    "lossless": "lossless audio",
    "bitrate": "a higher effective bit rate",
    "integrity": "a better integrity verdict",
    "origin": "not been made from another file (the other copy was)",
    # 0.8.36 part DQ: the measured quality tied; the other copy's finding needs a repair.
    "repair": "no repair needed (the other copy's finding is repairable)",
    "location": "the preferred location",
    "folder_fit": "a folder that fits its tags (its album's or artist's folder)",
    "tags": "tags BeatNeat wrote or a reviewer verified",
    "standard_name": "the standard file name (the name the naming template renders)",
    "reach": "audio that reaches a higher frequency",
    "path": "the shorter path, then A to Z (last tie-break)",
    # 0.7.96 (ruling dc): a remaster, which typically has better audio.
    "remaster": "a remaster (remasters typically have better audio)",
    # 0.7.66: a copy kept or removed by the whole-album rule rather than by its own audio.
    "album": "the whole-album rule (whole albums are kept together)",
    # 0.8.10: the kept copy the user chose instead of the ranked one.
    "chosen": "been chosen by you",
    # 0.7.85: the second copy kept as the best of its format class.
    "format_class": (
        f"the best copy of its format class under your {FORMAT_CLASS_SETTING} setting"
    ),
}


def criteria(
    order: QualityOrder, *, prefer_fitting_folders: bool = True, remaster: bool = False
) -> tuple[str, ...]:
    """The ranking criteria in order (0.7.63: the folder fit after the location; 0.7.96, ruling
    dc: with ``remaster`` a remaster after the measured quality, before the location)."""

    quality = (
        ("lossless", "bitrate", "integrity")
        if order == "lossless_bitrate_integrity"
        else ("lossless", "integrity", "bitrate")
    )
    fit = ("folder_fit",) if prefer_fitting_folders else ()
    preferred = ("remaster",) if remaster else ()
    return (*quality, *preferred, "location", *fit, "tags", "standard_name", "path")


def _value(facts: CopyFacts, criterion: str, priority: Sequence[str]) -> object:
    if criterion == "lossless":
        return 1 if facts.lossless else 0
    if criterion == "bitrate":
        # Lossless copies compare by format, not by their compressed rate.
        return 0 if facts.lossless else facts.bitrate_kbps
    if criterion == "integrity":
        return INTEGRITY_ORDER.get(facts.integrity, INTEGRITY_ORDER["not_checked"])
    if criterion == "location":
        return -location_rank(facts.path, priority)[0]
    if criterion == "folder_fit":
        return FOLDER_FIT_RANK["neutral"] if facts.folder_fit is None else facts.folder_fit.rank
    if criterion == "tags":
        return TAG_STATUS_ORDER.get(facts.tag_status, 0)
    if criterion == "standard_name":
        return facts.standard_name
    if criterion == "remaster":
        return 1 if facts.remaster else 0
    # 0.9.10: the names as Windows compares them, then the exact path: two files never tie.
    return (-len(facts.path), _reverse(ntpath.normcase(facts.path)), _reverse(facts.path))


def _reverse(text: str) -> tuple[int, ...]:
    # Descending sort key of a string: the smaller path sorts first after negation.
    return tuple(-ord(character) for character in text)


def describe(facts: CopyFacts, priority: Sequence[str]) -> tuple[str, ...]:
    """The copy's facts as words, in ranking order."""

    location = location_rank(facts.path, priority)[1]
    return (
        facts.origin.phrase
        if facts.origin is not None
        else "lossless"
        if facts.lossless
        else f"{facts.bitrate_kbps} kbps"
        if facts.bitrate
        else "bit rate unknown",
        INTEGRITY_LABELS.get(facts.integrity, facts.integrity),
        "every other folder" if location == OTHER_FOLDERS else f"under {location}",
        *(() if facts.folder_fit is None else (f"in {facts.folder_fit.label}",)),
        {"written": "tags written by BeatNeat", "verified": "tags verified by a reviewer"}.get(
            facts.tag_status, "tags not reviewed"
        ),
        STANDARD_NAME_LABELS[facts.standard_name],
    )


def copy_sort_key(
    facts: CopyFacts,
    *,
    order: QualityOrder = "lossless_bitrate_integrity",
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
) -> tuple[object, ...]:
    """The key :func:`rank_copies` sorts by (higher is better)."""

    facts = ranked_as(facts)
    names = criteria(order, prefer_fitting_folders=prefer_fitting_folders, remaster=facts.remaster)
    return (
        aq.playback_rank(quality_view(facts)),
        _value(facts, names[0], priority),
        _basic_value(facts, "origin.sound", priority, frozenset()),
        *(_value(facts, name, priority) for name in names[1:3]),
        1 if facts.origin is None else 0,
        *(_value(facts, name, priority) for name in names[3:]),
    )


def deciding_criterion(
    winner: CopyFacts,
    other: CopyFacts,
    *,
    order: QualityOrder = "lossless_bitrate_integrity",
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
    quality: QualitySettings | None = None,
) -> str:
    """The factor on which a winner outranks another copy."""

    return aq.factor_of(
        deciding_step(
            winner,
            other,
            order=order,
            priority=priority,
            prefer_fitting_folders=prefer_fitting_folders,
            quality=quality,
        )
    )


def deciding_step(
    winner: CopyFacts,
    other: CopyFacts,
    *,
    order: QualityOrder = "lossless_bitrate_integrity",
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
    quality: QualitySettings | None = None,
) -> str:
    """The first criterion on which ``winner`` and ``other`` differ (``path``: none).

    0.7.88 part B: under the detailed quality model, the stage at which ``other`` drops out when
    only the two compete."""

    if quality is not None and quality.detailed:
        loss = detailed_pairwise(
            winner,
            other,
            quality=quality,
            priority=priority,
            prefer_fitting_folders=prefer_fitting_folders,
        )
        return "path" if loss is None else loss.stage
    winner, other = ranked_as(winner), ranked_as(other)
    if aq.playback_rank(quality_view(winner)) != aq.playback_rank(quality_view(other)):
        return aq.playback_step(quality_view(other))
    names = _with_origin(
        criteria(
            order,
            prefer_fitting_folders=prefer_fitting_folders,
            remaster=winner.remaster or other.remaster,
        ),
        (winner, other),
    )
    own_source = _with_own_source((winner, other))
    for name in names:
        if _basic_value(winner, name, priority, own_source) != _basic_value(
            other, name, priority, own_source
        ):
            return name
    return "path"


ORIGIN_STEPS: Final = ("origin.source", "origin.sound", "origin.original")


def _changed(facts: CopyFacts) -> bool:
    return facts.sound is not None and facts.sound.changed


def _with_origin(names: tuple[str, ...], copies: Sequence[CopyFacts]) -> tuple[str, ...]:
    """The basic model's criteria with the origin ones, when a copy was made from a lossy file:
    its own source first, and after the quality criteria the original file. With a changed sound
    (0.9.11): the source first too, and within a format class the copies with their own sound."""

    lossy = any(facts.origin is not None for facts in copies)
    changed = any(_changed(facts) for facts in copies)
    if not lossy and not changed:
        return names
    first, sound, last = ORIGIN_STEPS
    position = max(names.index("integrity"), names.index("bitrate")) + 1
    return (
        first,
        names[0],
        *((sound,) if changed else ()),
        *names[1:position],
        *((last,) if lossy else ()),
        *names[position:],
    )


def _with_own_source(copies: Sequence[CopyFacts]) -> frozenset[str]:
    return aq.with_own_source({facts.path: aq.made_of(facts) for facts in copies})


def _basic_value(
    facts: CopyFacts, name: str, priority: Sequence[str], own_source: frozenset[str]
) -> object:
    if name == "origin.source":
        return 0 if facts.path in own_source else 1
    if name == "origin.sound":
        return 2 if facts.sound is None else facts.sound.rank
    if name == "origin.original":
        return 0 if facts.origin is not None else 1
    return _value(facts, name, priority)


def rank_copies(
    copies: Sequence[CopyFacts],
    *,
    order: QualityOrder = "lossless_bitrate_integrity",
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
    per_format_class: bool = False,
    quality: QualitySettings | None = None,
) -> tuple[RankedCopy, ...]:
    """Rank a group's copies; the first is kept. Each says which criterion decided.

    0.7.85 (``per_format_class``, the format-class rule): when the copies include both
    a lossless and a lossy copy, the best copy of each class is kept (the second with
    ``decided_by`` ``format_class``); every other copy is removed in favour of the kept copy of
    its own class (``successor``).

    0.7.88 part B: with ``quality`` of the detailed model, :func:`rank_copies_detailed` ranks
    (``order`` is then not read). Both models compare playback damage first.
    """

    if len(copies) < 2:
        raise ValueError("A duplicate group has at least two copies.")
    if quality is not None and quality.detailed:
        return rank_copies_detailed(
            copies,
            quality=quality,
            priority=priority,
            prefer_fitting_folders=prefer_fitting_folders,
            per_format_class=per_format_class,
        )
    copies = [ranked_as(facts) for facts in copies]
    names, value, repaired = _basic_steps(
        copies,
        order=order,
        priority=priority,
        prefer_fitting_folders=prefer_fitting_folders,
        quality=quality,
    )

    def key(facts: CopyFacts) -> tuple[object, ...]:
        return tuple(value(facts, name) for name in names)

    ordered = sorted(copies, key=key, reverse=True)
    winner = ordered[0]
    keepers: dict[FormatClass, CopyFacts] = {format_class(winner.lossless): winner}
    if per_format_class:
        for facts in ordered[1:]:
            keepers.setdefault(format_class(facts.lossless), facts)

    def deciding(first: CopyFacts, other: CopyFacts) -> str:
        for name, mine, theirs in zip(names, key(first), key(other), strict=True):
            if mine != theirs:
                if name == "integrity.playback":
                    return aq.playback_step(quality_view(other))
                return name
        return "path"

    kept_paths = {facts.path for facts in keepers.values()}
    runner_up = next((facts for facts in ordered[1:] if facts.path not in kept_paths), ordered[1])
    ranked: list[RankedCopy] = []
    for index, facts in enumerate(ordered):
        location, entry = location_rank(facts.path, priority)
        kept = facts.path in kept_paths
        successor = None if kept else keepers.get(format_class(facts.lossless), winner)
        decided = (
            deciding(winner, runner_up)
            if index == 0
            else "format_class"
            if kept or successor is None
            else deciding(successor, facts)
        )
        reasons = describe(facts, priority)
        reason = None
        if decided in {"integrity.playback", "integrity.errors"} and successor is not None:
            reason = loss_reason(aq.playback_loss(quality_view(successor), quality_view(facts)))
        ranked.append(
            RankedCopy(
                facts=facts,
                rank=index + 1,
                kept=kept,
                location=entry,
                location_rank=location,
                reasons=reasons,
                quality_reason=reason,
                decided_by=decided if decided == "format_class" else aq.factor_of(decided),
                key=key(facts),
                deciding_stage=decided,
                successor=None if successor is None else successor.path,
                repair=_repair_of(facts.path, facts.integrity, repaired) if kept else None,
            )
        )
    return tuple(ranked)


def basic_repaired(copies: Sequence[CopyFacts], quality: QualitySettings | None) -> dict[str, str]:
    """0.8.36 part DQ, the basic model: the repairable copies (only a truncated final frame or a
    wrong duration header) that count as passing because their bit rate is at least
    ``repair_bitrate_steps`` steps of the MP3 ladder above every clean copy of their format
    class (``always`` with 0 steps); empty under ``prefer_no_repair`` or without settings."""

    if quality is None or not quality.repairs_better_copies:
        return {}
    clean_floor = INTEGRITY_ORDER["attention"]
    found: dict[str, str] = {}
    for copy in copies:
        if copy.integrity != "repairable":
            continue
        clean = [
            other
            for other in copies
            if other.path != copy.path
            and other.lossless == copy.lossless
            and INTEGRITY_ORDER.get(other.integrity, INTEGRITY_ORDER["not_checked"]) >= clean_floor
        ]
        if not clean:
            continue
        if quality.repair_bitrate_steps <= 0:
            found[copy.path] = "always"
            continue
        best = max(other.bitrate_kbps for other in clean)
        mine = copy.bitrate_kbps
        if (
            not copy.lossless
            and mine
            and best
            and mine > best
            and aq.ladder_step(mine) - aq.ladder_step(best) >= quality.repair_bitrate_steps
        ):
            found[copy.path] = "bitrate"
    return found


# -- the detailed quality model (0.7.88 part B) ---------------------------------------------------

_SUFFIX_CODECS: Final[Mapping[str, str]] = {
    ".mp3": "mp3",
    ".mp2": "mp2",
    ".flac": "flac",
    ".ape": "ape",
    ".wav": "wav",
    ".aif": "aiff",
    ".aiff": "aiff",
    ".aifc": "aiff",
    ".wv": "wavpack",
    ".mpc": "musepack",
    ".mp+": "musepack",
    ".dsf": "dsf",
    ".dff": "dff",
    ".ogg": "vorbis",
    ".oga": "vorbis",
    ".opus": "opus",
    ".wma": "wma",
    ".m4a": "aac",
    ".mp4": "aac",
    ".m4p": "aac",
}


def suffix_codec(path: str, *, lossless: bool) -> str:
    """The codec a file's suffix (and its lossless flag) implies when no profile says."""

    codec = _SUFFIX_CODECS.get(PureWindowsPath(path).suffix.casefold(), "unknown")
    if lossless and codec == "aac":
        return "alac"
    if lossless and codec == "wma":
        return "wma_lossless"
    return codec


def _made_lossless(origin: aq.LossyOrigin | None) -> bool:
    """Whether a file made from a lossy one is in a lossless format itself."""

    return origin is not None and not origin.lossy_file


def quality_view(facts: CopyFacts) -> aq.CopyQuality:
    """One copy as the detailed model compares it: the profile's header completed with the
    inventory's facts (a ``.m4p`` file is DRM-protected whatever its profile says)."""

    origin = facts.origin
    header = aq.merged_header(
        facts.quality,
        codec=suffix_codec(facts.path, lossless=facts.lossless or _made_lossless(origin)),
        lossless=facts.lossless,
        bitrate=facts.bitrate,
        sample_rate=facts.sample_rate,
        channels=facts.channels,
        duration=facts.duration,
    )
    if PureWindowsPath(facts.path).suffix.casefold() == ".m4p" and not header.drm:
        header = replace(header, drm=True)
    own_header = header if origin is not None and origin.lossy_file else None
    if origin is not None:
        header = aq.source_header(header, origin)
    return aq.CopyQuality(
        key=facts.path,
        profile=facts.quality,
        header=header,
        integrity=facts.integrity,
        duration=facts.duration,
        fingerprint_ber=facts.fingerprint_ber,
        origin=origin,
        own_header=own_header,
        sound=facts.sound,
        source=facts,
        repair_codes=facts.repair_codes,
    )


def audio_reach(copy: aq.CopyQuality) -> float | None:
    """How high a lossless copy's audio was measured to reach (lossy ones all tie)."""

    if not copy.header.lossless:
        return 0.0
    return None if copy.decoded is None else copy.decoded.cutoff_hz


def _reach_text(copy: aq.CopyQuality) -> str:
    reach = audio_reach(copy)
    return f"{reach / 1000:.1f} kHz" if reach else ""


def _tie_stages(
    priority: Sequence[str],
    *,
    quality: QualitySettings,
    prefer_fitting_folders: bool,
    remaster: bool = False,
) -> list[aq.Stage]:
    """The 0.7.61-0.7.63 tie-breaks after the quality factors (the path is a total order);
    0.7.96 (ruling dc): with ``remaster`` a remaster first. 0.9.9: before the path decides, the
    lossless copy whose audio was measured to reach higher, where cutoffs count."""

    names = [*(["remaster"] if remaster else []), "location"]
    names += [*(["folder_fit"] if prefer_fitting_folders else []), "tags"]
    names.append("standard_name")

    def stage(name: str) -> aq.Stage:
        return aq.Stage(
            name,
            lambda copy: _value(copy.source, name, priority),
            describe=lambda copy: _ranking_value(copy.source, name, priority),
        )

    stages = [stage(name) for name in names]
    if cutoffs_decide(quality):
        stages.append(aq.Stage("reach", audio_reach, absolute=REACH_TIE_HZ, describe=_reach_text))
    return [*stages, stage("path")]


def _basic_steps(
    copies: Sequence[CopyFacts],
    *,
    order: QualityOrder,
    priority: Sequence[str],
    prefer_fitting_folders: bool,
    quality: QualitySettings | None,
) -> tuple[tuple[str, ...], Callable[[CopyFacts, str], object], Mapping[str, str]]:
    remaster = any(facts.remaster for facts in copies)
    names = criteria(order, prefer_fitting_folders=prefer_fitting_folders, remaster=remaster)
    repaired = basic_repaired(copies, quality)
    if quality is not None and quality.repairs_better_copies:
        position = max(names.index("integrity"), names.index("bitrate")) + 1
        names = (*names[:position], "repair", *names[position:])
    names = _with_origin(names, copies)
    own_source = _with_own_source(copies)
    playback = {facts.path: aq.playback_rank(quality_view(facts)) for facts in copies}
    if len(set(playback.values())) > 1:
        names = ("integrity.playback", *names)

    def value(facts: CopyFacts, name: str) -> object:
        if name == "integrity.playback":
            return playback[facts.path]
        if name == "integrity" and facts.path in repaired:
            return INTEGRITY_ORDER["pass"]
        if name == "repair":
            return 0 if facts.integrity == "repairable" else 1
        if name in ORIGIN_STEPS:
            return _basic_value(facts, name, priority, own_source)
        return _value(facts, name, priority)

    return names, value, repaired


def _class_stage() -> aq.Stage:
    return aq.Stage("lossless", lambda copy: 1 if copy.header.lossless else 0)


def quality_summary(facts: CopyFacts, quality: QualitySettings, *, brief: bool = False) -> str:
    """A copy's quality in a few words, as the ranking counts it (``audio_quality.summary``)."""

    return _view_summary(quality_view(ranked_as(facts)), quality, brief=brief)


def _view_summary(view: aq.CopyQuality, quality: QualitySettings, *, brief: bool) -> str:
    return aq.summary(
        view.header,
        view.decoded,
        quality,
        brief=brief,
        origin=view.origin,
        container=(
            ""
            if view.origin is None
            else suffix_codec(view.key, lossless=_made_lossless(view.origin))
        ),
    )


def _view_key(view: aq.CopyQuality) -> str:
    return view.key


def detailed_pairwise(
    winner: CopyFacts,
    other: CopyFacts,
    *,
    quality: QualitySettings,
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
) -> aq.Loss | None:
    """The stage at which ``other`` drops out against ``winner`` alone (detailed model)."""

    winner, other = ranked_as(winner), ranked_as(other)
    views = [quality_view(winner), quality_view(other)]
    context = aq.group_context(views, quality)
    stages = [
        aq.drm_stage(),
        *aq.ordered_stages(quality, context, format_stages=[_class_stage()]),
        *_tie_stages(
            priority,
            quality=quality,
            prefer_fitting_folders=prefer_fitting_folders,
            remaster=winner.remaster or other.remaster,
        ),
    ]
    loss = aq.pairwise(views[0], views[1], stages, key=_view_key)
    if loss is not None and loss.stage == "integrity.playback":
        return aq.playback_loss(views[0], views[1])
    return _class_loss(views[1]) if loss is not None and loss.stage == "lossless" else loss


def _class_loss(view: aq.CopyQuality) -> aq.Loss:
    """Why a lossy copy, or one made from a lossy file, loses to a real lossless one."""

    if view.origin is not None and not view.origin.lossy_file:
        return aq.Loss("authenticity.source", 0, 1, view.origin.phrase, "real lossless audio")
    return aq.Loss("lossless", 0, 1, FORMAT_CLASS_LABELS["lossy"], FORMAT_CLASS_LABELS["lossless"])


def unproven_resolution(
    kept: CopyFacts,
    removed: CopyFacts,
    *,
    quality: QualitySettings | None,
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
    deciding_stage: str | None = None,
) -> bool:
    """Whether a lossless copy would be removed only because the kept one claims a higher bit
    depth or sample rate, and nothing measured shows that the extra detail is real.

    A file never analysed can hold padded 16-bit audio or a decoded MP3, so such a pair is a
    person's to decide (:func:`lossy_origin.resolution_is_real`). ``deciding_stage``: where the
    removed copy lost, when the ranking already said it."""

    if quality is None or not quality.detailed:
        return False
    kept, removed = ranked_as(kept), ranked_as(removed)
    if not kept.lossless or not removed.lossless:
        return False
    if deciding_stage is None:
        loss = detailed_pairwise(
            kept,
            removed,
            quality=quality,
            priority=priority,
            prefer_fitting_folders=prefer_fitting_folders,
        )
        deciding_stage = None if loss is None else loss.stage
    return deciding_stage == "resolution.depth" and not resolution_is_real(
        kept.quality, quality.transcode_sensitivity
    )


UnprovenCode = Literal[
    "kept_copy_flawed",
    "kept_copy_lossy",
    "kept_copy_origin_unclear",
    "kept_copy_detail_unproven",
    "kept_copy_unmeasured",
    "sound_changed_copy",
]


def _sound_undecided(kept: CopyFacts, removed: CopyFacts) -> bool:
    """0.9.11: whether a person decides because the Sound workshop changed one of the two.

    A changed copy never takes the place of a real one by itself. The other way round, a changed
    copy goes for its own source or for a lossless one that nobody changed; against a lossy one,
    or while only a note in the file says what was done, nobody can tell which is better."""

    if not _changed(kept) and not _changed(removed):
        return False
    if kept.path in aq.made_of(removed):
        return False
    if _changed(kept):
        return not _changed(removed) or removed.path in aq.made_of(kept)
    return not kept.lossless or (removed.sound is not None and not removed.sound.certain)


def unproven_replacement(
    kept: CopyFacts,
    removed: CopyFacts,
    *,
    order: QualityOrder = "lossless_bitrate_integrity",
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
    quality: QualitySettings | None = None,
    possible_origin: aq.LossyOrigin | None = None,
    deciding_stage: str | None = None,
) -> UnprovenCode | None:
    """Why a person decides before ``removed`` goes for ``kept``, or None.

    - ``kept_copy_flawed``: an album or format decision would displace a better copy.
    - ``kept_copy_lossy``: a lossless copy would go for a lossy one.
    - ``kept_copy_origin_unclear``: the kept lossless copy may come from a lossy file, and the
      removed one would win if it did. Either ``possible_origin`` names that file (the journal
      knows it, but not whether the file is still the same), or the kept copy's audio ends early
      (:func:`lossy_origin.early_end`) and the removed one wasn't measured to end there too.
      Or both count as lossy, the journal knows what one of them was made from, and the removed
      one would win by the known bit rates: only a measured cutoff speaks against it, and that
      can be where the recording itself ends.
    - ``kept_copy_detail_unproven``: :func:`unproven_resolution`.
    - ``kept_copy_unmeasured``: choosing between the copies would require a missing decode.
    - ``sound_changed_copy``: :func:`_sound_undecided`.
    """

    kept, removed = ranked_as(kept), ranked_as(removed)
    stays, goes = quality_view(kept), quality_view(removed)
    if doubt_code := playback_hold(stays, goes):
        return doubt_code
    if _sound_undecided(kept, removed):
        return "sound_changed_copy"

    def loses(kept: CopyFacts, quality: QualitySettings | None) -> bool:
        first = rank_copies(
            [kept, removed],
            order=order,
            priority=priority,
            prefer_fitting_folders=prefer_fitting_folders,
            quality=quality,
        )[0]
        return first.facts.path == removed.path

    # The detailed model without what the cutoffs say: a copy's known bit rate counts in full.
    by_known_rates = (
        replace(quality, transcode_sensitivity="off")
        if quality is not None and quality.detailed
        else None
    )
    if not kept.lossless:
        noted = removed.origin
        if removed.lossless or (noted is not None and noted.from_note and not noted.lossy_file):
            return "kept_copy_lossy"
        journaled = kept.origin is not None or removed.origin is not None
        if by_known_rates is not None and journaled and loses(kept, by_known_rates):
            return "kept_copy_origin_unclear"
        if kept.origin is not None and kept.origin.from_note and loses(kept, quality):
            # The note was read after the ranking, which took the file for what its format says.
            return "kept_copy_origin_unclear"
        return None
    doubt = possible_origin
    if doubt is None and (early := early_end(kept.quality, quality)) is not None:
        measured = None if removed.quality is None else removed.quality.decoded
        # Where both copies end is the recording's own end: it says nothing of either.
        if measured is None or not aq.same_band(early.cutoff_hz, measured.cutoff_hz):
            doubt = aq.LossyOrigin(bitrate_kbps=early.implied_kbps)
    if doubt is not None:
        counted = replace(kept, origin=doubt)
        if loses(counted, quality) or (
            possible_origin is not None
            and by_known_rates is not None
            and loses(counted, by_known_rates)
        ):
            return "kept_copy_origin_unclear"
    if unproven_resolution(
        kept,
        removed,
        quality=quality,
        priority=priority,
        prefer_fitting_folders=prefer_fitting_folders,
        deciding_stage=deciding_stage,
    ):
        return "kept_copy_detail_unproven"
    return None


def playback_hold(stays: aq.CopyQuality, goes: aq.CopyQuality) -> UnprovenCode | None:
    """Even identical payloads cannot explain conflicting evidence about playback."""

    if not stays.analysed and (goes.analysed or aq.damage_known(goes)):
        return "kept_copy_unmeasured"
    if not goes.analysed and aq.playback_rank(stays) <= 0 and not aq.damage_known(goes):
        return "kept_copy_unmeasured"
    if goes.analysed and aq.playback_rank(stays) < aq.playback_rank(goes):
        return "kept_copy_flawed"
    return None


def detailed_best(
    copies: Sequence[CopyFacts],
    *,
    quality: QualitySettings,
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
) -> CopyFacts:
    """The best of some copies under the detailed model (DRM last, lossless first)."""

    copies = [ranked_as(facts) for facts in copies]
    views = [quality_view(facts) for facts in copies]
    context = aq.group_context(views, quality)
    stages = [
        aq.drm_stage(),
        *aq.ordered_stages(quality, context, format_stages=[_class_stage()]),
        *_tie_stages(
            priority,
            quality=quality,
            prefer_fitting_folders=prefer_fitting_folders,
            remaster=any(facts.remaster for facts in copies),
        ),
    ]
    winner = aq.eliminate(views, stages, key=_view_key).remaining[0]
    return winner.source  # type: ignore[no-any-return]


_Bucket = tuple[bool, int, bool]


def _quality_bucket(view: aq.CopyQuality) -> _Bucket:
    return view.header.drm, -aq.playback_rank(view), not view.header.lossless


def rank_copies_detailed(
    copies: Sequence[CopyFacts],
    *,
    quality: QualitySettings,
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
    per_format_class: bool = False,
) -> tuple[RankedCopy, ...]:
    """Rank a group's copies with the detailed quality model (0.7.88 part B).

    The buckets compare DRM protection, playback damage and finally format class.
    A protected copy never replaces an unprotected one. Within a bucket the
    copies pass the quality factors in the order of ``duplicate_copies_quality_factors`` and then
    the location priority, folder fit, reviewed tags, standard name and path
    (:func:`audio_quality.eliminate`); each dropped copy keeps the stage and both values. The
    first copy is kept; with ``per_format_class`` also the best copy of the other format class
    (not DRM-protected). Every other copy is removed in favour of the kept copy of its own class.
    """

    copies = [ranked_as(facts) for facts in copies]
    views = [quality_view(facts) for facts in copies]
    ties = _tie_stages(
        priority,
        quality=quality,
        prefer_fitting_folders=prefer_fitting_folders,
        remaster=any(facts.remaster for facts in copies),
    )

    buckets: dict[_Bucket, list[aq.CopyQuality]] = {}
    for view in views:
        buckets.setdefault(_quality_bucket(view), []).append(view)
    order: list[aq.CopyQuality] = []
    losses: dict[str, aq.Loss] = {}
    stages_of: dict[_Bucket, list[aq.Stage]] = {}
    first_of: dict[_Bucket, str] = {}
    repaired: dict[str, str] = {}
    for number in sorted(buckets):
        members = buckets[number]
        context = aq.group_context(members, quality)
        repaired.update(context.repaired)
        stages = [*aq.ordered_stages(quality, context), *ties]
        stages_of[number] = stages
        ranked_members, first_losses = aq.full_order(members, stages, key=_view_key)
        first_of[number] = ranked_members[0].key
        order.extend(ranked_members)
        losses.update(first_losses)
    winner = order[0]
    keepers: dict[str, aq.CopyQuality] = {format_class(winner.header.lossless): winner}
    if per_format_class:
        for view in order[1:]:
            if view.header.drm and not winner.header.drm:
                continue
            keepers.setdefault(format_class(view.header.lossless), view)
    kept_keys = {view.key for view in keepers.values()}
    runner_up = next((view for view in order[1:] if view.key not in kept_keys), order[1])

    def successor_of(view: aq.CopyQuality) -> aq.CopyQuality:
        own = keepers.get(format_class(view.header.lossless))
        if own is None or (own.header.drm and not view.header.drm):
            return winner
        return own

    def loss_against(view: aq.CopyQuality, kept: aq.CopyQuality) -> aq.Loss | None:
        """Where ``view`` dropped out in its bucket's first round, told against ``kept`` when
        that copy is the better there, else against the one that was (``best_key``); across
        buckets DRM or the class."""

        number = _quality_bucket(view)
        if number == _quality_bucket(kept):
            found = losses.get(view.key)
            if found is None or first_of[number] != kept.key:
                context = aq.group_context([kept, view], quality)
                return aq.pairwise(
                    kept, view, [*aq.ordered_stages(quality, context), *ties], key=_view_key
                )
            stage = next(item for item in stages_of[number] if item.name == found.stage)
            value = stage.value(kept)
            if value is None or stage.within(found.value, value):
                return found
            return replace(found, best=value, best_detail=stage.describe(kept), best_key=kept.key)
        if view.header.drm and not kept.header.drm:
            return aq.Loss("drm", 0, 1, "DRM-protected", "not protected")
        if aq.playback_rank(view) != aq.playback_rank(kept):
            return aq.playback_loss(kept, view)
        return _class_loss(view)

    summaries = {view.key: _view_summary(view, quality, brief=True) for view in views}
    ranked: list[RankedCopy] = []
    for index, view in enumerate(order):
        facts = view.source
        location, entry = location_rank(facts.path, priority)
        kept = view.key in kept_keys
        successor = None if kept else successor_of(view)
        reason: str | None = None
        against: str | None = None
        if index == 0:
            decided_loss = loss_against(runner_up, winner)
            stage = "path" if decided_loss is None else decided_loss.stage
        elif kept:
            stage = "format_class"
        else:
            loss = loss_against(view, cast_view(successor))
            stage = "path" if loss is None else loss.stage
            if loss is not None and loss.best_key not in {"", cast_view(successor).key}:
                against = loss.best_key
            reason = _loss_reason(loss, third=against is not None)
        ranked.append(
            RankedCopy(
                facts=facts,
                rank=index + 1,
                kept=kept,
                location=entry,
                location_rank=location,
                reasons=(summaries[view.key], *describe(facts, priority)[1:]),
                decided_by=aq.factor_of(stage),
                deciding_stage=stage,
                key=(),
                successor=None if successor is None else successor.key,
                quality_summary=summaries[view.key],
                quality_reason=reason,
                repair=_repair_of(view.key, view.integrity, repaired) if kept else None,
                decided_against=against,
            )
        )
    return tuple(ranked)


@dataclass(frozen=True, slots=True)
class RankingStep:
    id: str
    label: str
    state: aq.StepState
    values: tuple[str | None, ...]
    # 0.9.10: the paths of the copies that this step ruled out; later steps never compared them.
    out: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RankingRound:
    paths: tuple[str, ...]
    steps: tuple[RankingStep, ...]
    kept: str


_STEP_LABELS: Final[Mapping[str, str]] = {
    "drm": "Not copy-protected",
    "lossless": "Lossless audio",
    "integrity": "Plays cleanly",
    "completeness": "Complete audio",
    "authenticity": "Real quality, not a transcode",
    "resolution": "Stereo and resolution",
    "bitrate": "Bit rate",
    "origin": "Original file",
    "encoding": "Encoding",
    "level": "Level and dynamic range",
    "fingerprint": "Fingerprint closest to the others",
    "integrity.repair": "Needs a lossless repair",
    "repair": "Needs a lossless repair",
    "remaster": "Remaster",
    "location": "Your folder order",
    "folder_fit": "Folder fits its tags",
    "tags": "Reviewed tags",
    "standard_name": "Standard file name",
    "reach": "Audio reaches higher",
    "path": "Shorter path, then A to Z",
}
_LABELLED_TIES: Final = ("remaster", "location", "folder_fit", "tags", "standard_name", "path")


def _ranking_value(facts: CopyFacts, name: str, priority: Sequence[str]) -> str:
    if name == "bitrate":
        return f"{facts.bitrate_kbps} kbps" if facts.bitrate else ""
    if name == "integrity":
        return INTEGRITY_LABELS.get(facts.integrity, "")
    if name == "repair":
        return "Repair needed" if facts.integrity == "repairable" else "No repair needed"
    if name == "location":
        place, folder = location_rank(facts.path, priority)
        return f"{place + 1}. {folder}" if folder != OTHER_FOLDERS else "Every other folder"
    if name == "folder_fit":
        return facts.folder_fit.label if facts.folder_fit is not None else ""
    if name == "path":
        return f"{len(facts.path)} characters"
    if name == "tags":
        return "Reviewed" if facts.tag_status != "none" else "Unreviewed"
    if name == "standard_name":
        return STANDARD_NAME_LABELS[facts.standard_name]
    if name == "remaster":
        return "Yes" if facts.remaster else "No"
    if name != "lossless" and facts.sound is not None and facts.sound.changed:
        phrase = facts.sound.phrase
        return phrase[0].upper() + phrase[1:]
    if facts.origin is not None:
        phrase = facts.origin.phrase
        return phrase[0].upper() + phrase[1:]
    if name == "origin" or name in ORIGIN_STEPS:
        return "Original file"
    return "Lossless" if facts.lossless else "Lossy"


def ranking_evidence(
    ranked: Sequence[RankedCopy],
    *,
    order: QualityOrder = "lossless_bitrate_integrity",
    priority: Sequence[str] = DEFAULT_LOCATION_PRIORITY,
    prefer_fitting_folders: bool = True,
    quality: QualitySettings | None = None,
) -> tuple[RankingRound, ...]:
    """Replay the same stages for the copies that competed for each actual keeper."""
    copies = [ranked_as(entry.facts) for entry in ranked]
    counted = {facts.path: facts for facts in copies}
    detailed = quality is not None and quality.detailed
    rounds: list[RankingRound] = []
    for entry in ranked:
        if not entry.kept:
            continue
        winner = entry.facts.path
        round_facts = [
            counted[copy.facts.path]
            for copy in ranked
            if copy.facts.path == winner or copy.successor == winner
        ]
        views = [quality_view(facts) for facts in round_facts]
        if detailed and quality is not None:
            bucket = _quality_bucket(quality_view(counted[winner]))
            context = aq.group_context(
                [view for view in views if _quality_bucket(view) == bucket], quality
            )
            factors = ("drm", *quality.factors, *_LABELLED_TIES)
            stages = [
                aq.drm_stage(),
                *aq.ordered_stages(quality, context, format_stages=_class_stages(counted[winner])),
                *_tie_stages(
                    priority,
                    quality=quality,
                    prefer_fitting_folders=prefer_fitting_folders,
                    remaster=any(facts.remaster for facts in copies),
                ),
            ]
        else:
            factors, stage_value, _repaired = _basic_steps(
                copies,
                order=order,
                priority=priority,
                prefer_fitting_folders=prefer_fitting_folders,
                quality=quality,
            )
            stages = _basic_evidence_stages(factors, stage_value, priority)
        observed: dict[str, aq.StepState] = {}
        losses = aq.eliminate(views, stages, key=_view_key, observed=observed).losses
        if observed.get("integrity.repair") == "decides":
            position = factors.index("remaster")
            factors = (*factors[:position], "integrity.repair", *factors[position:])
        if observed.get("reach") == "decides":
            factors = (*factors[:-1], "reach", "path")
        if detailed and observed.get("lossless") == "decides":
            factors = (factors[0], "lossless", *factors[1:])
        factors = _origin_row(factors, observed)
        factors = tuple(name for name in factors if name != "integrity.playback")
        if observed.get("integrity.playback") == "decides":
            factors = tuple(name for name in factors if name != "integrity")
            position = 1 if detailed else 0
            factors = (*factors[:position], "integrity", *factors[position:])
        rows = [
            _ranking_row(factor, views, stages, observed, priority, losses) for factor in factors
        ]
        rounds.append(RankingRound(tuple(view.key for view in views), tuple(rows), winner))
    return tuple(rounds)


def _class_stages(winner: CopyFacts) -> list[aq.Stage]:
    """The format-class step of an explanation. Beside a real lossless winner, a copy made from a
    lossy file drops out for its origin, not for its format: the reason its row shows."""

    if not winner.lossless:
        return [_class_stage()]
    return [
        aq.Stage(
            "lossless",
            lambda copy: 1 if copy.header.lossless or _made_lossless(copy.origin) else 0,
        ),
        aq.Stage(
            "authenticity.source",
            lambda copy: 1 if copy.header.lossless else 0,
            describe=lambda copy: (
                "real lossless audio" if copy.origin is None else copy.origin.phrase
            ),
        ),
    ]


def _origin_row(factors: Sequence[str], observed: Mapping[str, aq.StepState]) -> tuple[str, ...]:
    """The steps with the origin ones as one row, where it was compared; no row without them."""

    names = [name for name in factors if name not in ORIGIN_STEPS]
    if not any(name in observed for name in ORIGIN_STEPS):
        return tuple(names)
    detailed = "drm" in names
    if observed.get("origin.source") == "decides":
        position = 1 if detailed else 0
    elif observed.get("origin.sound") == "decides":
        position = names.index("lossless") + 1 if "lossless" in names else 1
    elif detailed:
        place = names.index("bitrate") + 1 if "bitrate" in names else 0
        position = place or min(names.index(name) for name in _LABELLED_TIES if name in names)
    else:
        position = max(names.index("integrity"), names.index("bitrate")) + 1
    return (*names[:position], "origin", *names[position:])


def _basic_evidence_stages(
    factors: Sequence[str],
    value: Callable[[CopyFacts, str], object],
    priority: Sequence[str],
) -> list[aq.Stage]:
    def stage_for(name: str) -> aq.Stage:
        if name == "integrity.playback":
            return aq.playback_stage()
        return aq.Stage(
            name,
            lambda view: value(view.source, name),
            describe=lambda view: _ranking_value(view.source, name, priority),
        )

    return [stage_for(name) for name in factors]


def _ranking_row(
    factor: str,
    views: Sequence[aq.CopyQuality],
    stages: Sequence[aq.Stage],
    observed: Mapping[str, aq.StepState],
    priority: Sequence[str],
    losses: Mapping[str, aq.Loss],
) -> RankingStep:
    matching = [
        stage
        for stage in stages
        if (
            stage.name == factor
            or (aq.factor_of(stage.name) == factor and stage.name != "integrity.repair")
        )
    ]
    decisive = next((stage for stage in matching if observed.get(stage.name) == "decides"), None)
    tied = next((stage for stage in reversed(matching) if observed.get(stage.name) == "tie"), None)
    stage = decisive or tied or (matching[0] if matching else None)
    state: aq.StepState = "decides" if decisive else "tie" if tied else "not_needed"
    if factor == "lossless" or stage is None or factor == "origin":
        values: tuple[str | None, ...] = tuple(
            _ranking_value(view.source, factor, priority) for view in views
        )
    else:
        values = tuple(
            (stage.describe(view) or None) if stage.value(view) is not None else None
            for view in views
        )
    names = {stage.name for stage in matching}
    out = tuple(
        view.key for view in views if view.key in losses and losses[view.key].stage in names
    )
    return RankingStep(factor, _STEP_LABELS[factor], state, values, out)


def _repair_of(key: str, integrity: str, repaired: Mapping[str, str]) -> str | None:
    """0.8.36 part DQ: why a kept copy keeps its repairable finding (None: it has none)."""

    if integrity != "repairable":
        return None
    return repaired.get(key, "repairable")


def loss_reason(loss: aq.Loss | None) -> str:
    """A removed copy's reason against the copy it is removed for (0.8.36 part DQ: public, for
    the album rules' successor)."""

    return _loss_reason(loss)


def _loss_reason(loss: aq.Loss | None, *, third: bool = False) -> str:
    """A removed copy's reason: the quality stage it lost, or the tie-break after every quality
    factor tied. ``third``: another copy of the group was better there, not the kept one."""

    if loss is None:
        return "the copies tie on every quality factor and every tie-break"
    if loss.stage == "lossless":
        return f"the kept copy is {loss.best_detail} ({loss.detail} here)"
    if loss.stage in {"drm", *ORIGIN_STEPS} or aq.factor_of(loss.stage) in aq.QUALITY_FACTORS:
        return aq.loss_sentence(loss, "another copy" if third else "the kept copy")
    return (
        "the copies tie on every quality factor; the kept copy wins the tie-break: "
        f"{criterion_label(loss.stage)}"
    )


def cast_view(view: aq.CopyQuality | None) -> aq.CopyQuality:
    if view is None:  # pragma: no cover - a removed copy always has a successor
        raise ValueError("A removed copy has a kept copy.")
    return view


def detailed_kept_because(ranked: Sequence[RankedCopy]) -> str:
    """Why the detailed model kept the first copy: "Kept FLAC 16/44.1 kHz, no transcode signs;
    removed FLAC 16/44.1 kHz, ends at about 16 kHz (an old recording or a converted MP3): the
    kept copy has no transcode signs."""

    winner = ranked[0]
    kept = [entry for entry in ranked if entry.kept]
    parts = [
        "Kept "
        + "; and ".join(
            f"{entry.quality_summary or PureWindowsPath(entry.facts.path).name}"
            + (
                f" (the best copy of its format class under your {FORMAT_CLASS_SETTING} setting)"
                if entry is not winner
                else ""
            )
            for entry in kept
        )
    ]
    for entry in ranked:
        if entry.kept:
            continue
        parts.append(
            f"removed {entry.quality_summary or PureWindowsPath(entry.facts.path).name}"
            + (f": {entry.quality_reason}" if entry.quality_reason else "")
        )
    return "; ".join(parts) + "."


TIE_BREAK_CRITERIA: Final = frozenset(
    {"location", "folder_fit", "tags", "standard_name", "reach", "path"}
)


def _quality_decided(ranked: Sequence[RankedCopy]) -> bool:
    """Whether a quality factor (not only the tie-breaks) decided a detailed ranking: a second
    copy kept, or a removed copy that lost on a quality factor, DRM or the format class."""

    if sum(1 for entry in ranked if entry.kept) > 1:
        return True
    return any(
        not entry.kept and (entry.decided_by or "path") not in TIE_BREAK_CRITERIA
        for entry in ranked
    )


def repair_sentence(ranked: Sequence[RankedCopy]) -> str:
    """0.8.36 part DQ: the planned repair of kept copies with a repairable finding ("" when
    none)."""

    planned = [entry for entry in ranked if entry.repair_planned]
    if not planned:
        return ""
    names = ", ".join(PureWindowsPath(entry.facts.path).name for entry in planned)
    why = next(
        (
            aq.REPAIR_REASON_LABELS[entry.repair]
            for entry in planned
            if entry.repair is not None and entry.repair in aq.REPAIR_REASON_LABELS
        ),
        None,
    )
    return (
        f" The kept copy {names} has a repairable finding (a cut-short last frame or a wrong "
        "length header); it is repaired losslessly with the removal"
        + (f" (it is kept for {why})." if why else ".")
    )


def origin_sentence(ranked: Sequence[RankedCopy], explained: str = "") -> str:
    """The copies made from a lossy file and what they count as ("" when none, or when
    ``explained``, the sentence before it, already says so)."""

    changed = "".join(
        f" {entry.facts.name}: {entry.facts.sound.phrase}."
        for entry in ranked
        if entry.facts.sound is not None
        and entry.facts.sound.changed
        and entry.facts.sound.phrase not in explained
    )
    made = [entry.facts for entry in ranked if entry.facts.origin is not None]
    if not made or "made from" in explained:
        return changed
    return changed + "".join(
        f" {facts.name} was {facts.origin.phrase}, so it counts as that file."
        for facts in made
        if facts.origin is not None
    )


def kept_because(ranked: Sequence[RankedCopy]) -> str:
    """Why the first copy is kept, as a sentence (0.8.36 part DQ: with the planned repair)."""

    sentence = _kept_because(ranked)
    return sentence + origin_sentence(ranked, sentence) + repair_sentence(ranked)


def _kept_because(ranked: Sequence[RankedCopy]) -> str:
    winner = ranked[0]
    if (winner.quality_summary is not None and _quality_decided(ranked)) or any(
        entry.quality_reason and entry.quality_summary is None for entry in ranked
    ):
        return detailed_kept_because(ranked)
    criterion = winner.decided_by or "path"
    label = _CRITERIA_LABELS.get(criterion, criterion)
    if winner.deciding_stage == "origin.sound":
        label = aq.stage_label(winner.deciding_stage)
    second = next((entry for entry in ranked[1:] if entry.kept), None)
    if second is not None:
        # 0.7.85: the best copy of each format class is kept.
        return (
            f"Your {FORMAT_CLASS_SETTING} setting keeps the best copy of each format class. "
            "That keeps this "
            f"{FORMAT_CLASS_LABELS[format_class(winner.facts.lossless)]} copy and the "
            f"{FORMAT_CLASS_LABELS[format_class(second.facts.lossless)]} copy "
            f"{PureWindowsPath(second.facts.path).name}."
        )
    if criterion == "folder_fit" and len(ranked) > 1:
        kept, other = winner.facts.folder_fit, ranked[1].facts.folder_fit
        if kept is not None and other is not None:
            return (
                "The copies' audio and location rank equal; this copy is in "
                f"{kept.label}, the next copy in {other.label}."
            )
    if criterion in {"location", "folder_fit", "tags", "standard_name", "path"}:
        return f"The copies' audio ranks equal; this copy has {label}."
    return f"This copy has {label}."


def criterion_label(criterion: str | None) -> str:
    """A ranking criterion in words (0.7.88 part B: the detailed model's stages too)."""

    name = criterion or ""
    if name in _CRITERIA_LABELS:
        return _CRITERIA_LABELS[name]
    return aq.stage_label(name) or name


# -- compilation albums (0.7.68) -----------------------------------------------------------------

# The album-artist names of a various-artists compilation (folded: case, typography, spacing).
VARIOUS_ARTISTS_NAMES: Final = frozenset(
    {"various artists", "various artist", "various", "va", "v.a.", "v/a", "v. a."}
)
# Recognized DJ, promo and compilation series, matched on the folded album title (case,
# typography, look-alikes and spacing do not count). Deliberately small: an artist's own
# "Greatest Hits" is not here (a hits album can debut a new song), nor a soundtrack.
COMPILATION_SERIES: Final[tuple[tuple[str, str, re.Pattern[str]], ...]] = (
    ("promo_only", "Promo Only", re.compile(r"\bpromo only\b")),
    (
        "now_thats_what_i_call",
        "Now That's What I Call...",
        re.compile(r"\bnow that'?s what i call\b"),
    ),
    ("billboard", "Billboard (Top/Hot 100 and other hits series)", re.compile(r"\bbillboard\b")),
    (
        "hits_of",
        "Hits of the 50s-90s / Hits of 19xx",
        re.compile(
            r"\bhits of (?:the )?(?:'?\d0'?s\b|(?:19|20)\d{2}\b|"
            r"(?:fifties|sixties|seventies|eighties|nineties)\b)"
        ),
    ),
    ("totally_hits", "Totally Hits", re.compile(r"\btotally hits\b")),
    ("kidz_bop", "Kidz Bop", re.compile(r"\bkidz bop\b")),
    ("ministry_of_sound", "Ministry of Sound", re.compile(r"\bministry of sound\b")),
    # 0.7.69: chart series Full Auto had kept as albums ("Top of the Pops: 2002,
    # Volume 3", "200 Original Jukebox Hits", "Jukebox Hits Of 1961", "Dance Mix USA Vol. 3").
    ("top_of_the_pops", "Top of the Pops", re.compile(r"\btop of the pops\b")),
    ("jukebox_hits", "Jukebox Hits", re.compile(r"\bjukebox hits\b")),
    ("dance_mix_usa", "Dance Mix USA", re.compile(r"\bdance mix u\.?\s?s\.?\s?a\b")),
    (
        "dj_mix",
        "a DJ or continuous mix",
        re.compile(r"\b(?:dj[ -]?mix(?:ed)?|mixed by|continuous mix|non-?stop mix)\b"),
    ),
)
# MusicBrainz release types (album type tag, release-group secondary types) of a compilation.
COMPILATION_RELEASE_TYPES: Final = frozenset({"compilation", "dj-mix", "mixtape/street"})
COMPILATION_REASON_MESSAGES: Final[Mapping[str, str]] = {
    "various_artists": "the album artist is Various Artists",
    "compilation_release": "the release type is a compilation",
    "compilation_series": "the album is a DJ, promo or compilation series",
}


def is_various_artists(name: str | None) -> bool:
    """Whether an album-artist value names a various-artists compilation."""

    return _folded_text(name).strip() in VARIOUS_ARTISTS_NAMES


def compilation_series(album: str | None) -> tuple[str, str] | None:
    """The recognized series an album title belongs to: (code, label), else ``None``."""

    text = _folded_text(album)
    if not text:
        return None
    for code, label, pattern in COMPILATION_SERIES:
        if pattern.search(text):
            return code, label
    return None


def compilation_reasons(
    *, album: str | None, album_artist: str | None, release_types: Iterable[str] = ()
) -> tuple[str, ...]:
    """Why an album is a compilation (``various_artists``, ``compilation_release``,
    ``compilation_series``, in that order); ``()`` when nothing says so."""

    reasons: list[str] = []
    if is_various_artists(album_artist):
        reasons.append("various_artists")
    if {str(kind).strip().casefold() for kind in release_types} & COMPILATION_RELEASE_TYPES:
        reasons.append("compilation_release")
    if compilation_series(album) is not None:
        reasons.append("compilation_series")
    return tuple(reasons)


__all__ = [
    "COMPILATION_REASON_MESSAGES",
    "COMPILATION_RELEASE_TYPES",
    "COMPILATION_SERIES",
    "DEFAULT_LOCATION_PRIORITY",
    "FOLDER_FIT_LABELS",
    "FOLDER_FIT_RANK",
    "FORMAT_CLASS_LABELS",
    "FORMAT_CLASS_RULES",
    "INTEGRITY_LABELS",
    "INTEGRITY_ORDER",
    "ORIGIN_STEPS",
    "OTHER_FOLDERS",
    "PROOF_KINDS",
    "PROOF_LABELS",
    "PROOF_STRENGTH",
    "QUALITY_ORDERS",
    "REQUIRED_PROOF_KINDS",
    "STANDARD_NAME_LABELS",
    "SYNC_BACKUP_FOLDERS",
    "VARIOUS_ARTISTS_NAMES",
    "AlbumScope",
    "CopyFacts",
    "FolderFit",
    "FolderFitCode",
    "FolderNeighbours",
    "FormatClass",
    "FormatClassRule",
    "ProofKind",
    "QualityOrder",
    "RankedCopy",
    "RequiredProof",
    "TagStatus",
    "artist_key",
    "basic_repaired",
    "compilation_reasons",
    "compilation_series",
    "copy_marked",
    "copy_sort_key",
    "criteria",
    "criterion_label",
    "deciding_criterion",
    "describe",
    "display_folder",
    "durations_agree",
    "family",
    "filename_key",
    "folder_fit",
    "format_class",
    "group_id",
    "is_various_artists",
    "kept_because",
    "location_rank",
    "loose_title_key",
    "loss_reason",
    "lossless_suffix",
    "name_standardness",
    "neighbour_keys",
    "origin_sentence",
    "quality_summary",
    "rank_copies",
    "ranked_as",
    "repair_sentence",
    "sync_backup_folder",
    "title_key",
    "unproven_resolution",
    "validate_location_priority",
    "version_words",
]
