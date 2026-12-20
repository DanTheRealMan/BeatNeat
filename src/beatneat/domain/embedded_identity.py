"""A tagger's identity against the file's own name and folders (0.7.90 part B).

Example: files carried tags an automatic tagger wrote together with AcoustID and MusicBrainz ids
(Windows Media Center's "find album info"): "01 Heel",
a Sediment House song in the folder "Sediment House - Life, Love and the Pur$uit of Poverty", was
tagged as the Pimsleur lesson "French 2A Reading Lesson 16"; two tracks of the Scottish folk
compilation "A' The Best" were tagged Casual and Aimee Mann; "Sesame Street-Big Bird-Kermit
Stoned" was tagged The House of Commons. Deep Research searched the tags it found and proposed
the same identities at high recording confidence (0.95 for the lesson), although the file and
folder names contradicted them: the tags were only repeated.

:func:`identity_conflict` is the rule (pure): the file carries a tagger's ids (AcoustID or
MusicBrainz), the file name's title shares nothing with the tags' title, and the file name or
the folders name another act than the tags' artist (or, without an act in the file name, a
specific folder names neither the tags' artist nor their album). A file name of no evidence
("Track 01", only digits) and generic folders ("Music", "CD1", a letter range, and the user's
own library container and intake folders) never count. Deep Research
(``deep_research_service._with_embedded_identity_conflict``) then caps the recording confidence
of its proposals that repeat the tags and marks them for Review.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import PurePath
from typing import Final

from beatneat.domain.naming_parts import without_leading_year

EMBEDDED_IDENTITY_CONFLICT_MARKER: Final = (
    "embedded tagger identity conflicts with the file and folder names v1"
)
# The recording confidence a proposal that only repeats such tags keeps at most (the Review band).
CONFLICT_RECORDING_CONFIDENCE: Final = 0.70

_LEADING_NUMBER = re.compile(r"^\s*(?:\d{1,2}[-.]\s*)?\d{1,3}\s*(?:[-._)]\s*|\s+)")
_SEPARATOR = re.compile(r"\s+[-" + chr(0x2013) + chr(0x2014) + r"]\s+")
_TIGHT_SEPARATOR = re.compile(r"(?<=[^\W\d_])-(?=[^\W\d_])")
_NO_EVIDENCE_TITLE = re.compile(
    r"^(?:track|audiotrack|piste|titel|pista|unknown|untitled)?\s*\d*$",
    re.IGNORECASE,
)
_GENERIC_FOLDERS: Final = frozenset(
    {
        "music",
        "my music",
        "mp3",
        "mp3s",
        "audio",
        "media",
        "itunes",
        "itunes media",
        "downloads",
        "download",
        "misc",
        "miscellaneous",
        "various",
        "various artists",
        "compilations",
        "singles",
        "new folder",
        "unknown",
        "unknown artist",
        "unknown album",
        "comedy",
        "soundtracks",
        "playlists",
        "incoming",
        "temp",
    }
)
_GENERIC_FOLDER = re.compile(
    r"^(?:_|(?:cd|disc|disk)\s*\d+|[a-z0-9](?:\s*-\s*[a-z0-9])?|\d{4}|#|0-9|[^\w]+)$",
    re.IGNORECASE,
)
_STOP_WORDS: Final = frozenset({"the", "a", "an", "of", "and", "feat", "ft", "featuring", "with"})


def _tokens(value: str | None) -> frozenset[str]:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(part for part in text if not unicodedata.combining(part)).casefold()
    words = re.findall(r"[^\W_]+", text)
    return frozenset(word for word in words if word not in _STOP_WORDS)


def _agree(left: str | None, right: str | None) -> bool:
    """Whether two names share their words (one's significant words within the other's)."""

    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return False
    return a <= b or b <= a or len(a & b) / len(a | b) >= 0.5


@dataclass(frozen=True, slots=True)
class FileNameEvidence:
    """What a file name says: its act (``None``: none) and its title (``None``: no evidence)."""

    act: str | None
    title: str | None

    @classmethod
    def of(cls, filename: str) -> FileNameEvidence:
        # 0.9.2: a year a naming pattern wrote first is neither the act nor the title.
        stem = without_leading_year(PurePath(filename).stem.replace("_", " "))
        stem = _LEADING_NUMBER.sub("", stem, count=1).strip()
        parts = [part.strip() for part in _SEPARATOR.split(stem) if part.strip()]
        if len(parts) < 2:
            parts = [part.strip() for part in _TIGHT_SEPARATOR.split(stem) if part.strip()]
        act = parts[0] if len(parts) >= 2 else None
        title = parts[-1] if parts else None
        if title is not None and _NO_EVIDENCE_TITLE.fullmatch(title):
            title = None
        return cls(act=act, title=title)


def specific_folders(
    folders: Sequence[str], generic_folders: Collection[str] = ()
) -> tuple[str, ...]:
    """The folder names that can be evidence of an act or album (not "Music", "CD1", "M-P", nor
    the user's own container and intake folders, ``generic_folders``, compared casefolded)."""

    own = {" ".join(str(name).split()).casefold() for name in generic_folders}
    found: list[str] = []
    for folder in folders:
        name = " ".join(folder.split())
        folded = name.casefold()
        if (
            not name
            or folded in _GENERIC_FOLDERS
            or folded in own
            or _GENERIC_FOLDER.fullmatch(name)
        ):
            continue
        found.append(name)
    return tuple(found)


@dataclass(frozen=True, slots=True)
class IdentityConflict:
    """Why a tagger's identity disagrees with the file's own name and folders."""

    ids: tuple[str, ...]
    file_title: str
    file_act: str | None
    folders: tuple[str, ...]

    def sentence(self, *, title: str | None, artist: str | None) -> str:
        where = (
            f'the file name names "{self.file_act} - {self.file_title}"'
            if self.file_act
            else f'the file name names "{self.file_title}"'
        )
        if self.folders:
            where += " in the folder " + " / ".join(f'"{name}"' for name in self.folders)
        return (
            f'The tags name "{artist or "?"} - {title or "?"}" with a tagger\'s '
            f"{', '.join(self.ids)}, but {where}; the tags were identified automatically and "
            "may be wrong: proposals that only repeat them need Review."
        )


def identity_conflict(
    *,
    tag_title: str | None,
    tag_artist: str | None,
    tag_album: str | None,
    filename: str,
    folders: Sequence[str],
    ids: Sequence[str],
    generic_folders: Collection[str] = (),
) -> IdentityConflict | None:
    """The conflict between a tagger's identity and the file's name and folders, or ``None``
    (see the module). ``folders`` are the names of the file's folders, nearest first; ``ids``
    name the tagger ids the file carries ("AcoustID id", "MusicBrainz recording id" ...)."""

    if not ids or not (tag_title or "").strip():
        return None
    name = FileNameEvidence.of(filename)
    if name.title is None or _agree(name.title, tag_title):
        return None
    # The title names another song; does the name or a folder name another act or album?
    nearby = specific_folders(folders[:2], generic_folders)
    if name.act is not None:
        if _agree(name.act, tag_artist):
            return None
    else:
        if not nearby:
            return None
        if any(_agree(tag_artist, folder) or _agree(tag_album, folder) for folder in nearby):
            return None
        if any(_tokens(tag_artist) and _tokens(tag_artist) <= _tokens(folder) for folder in nearby):
            return None
    return IdentityConflict(
        ids=tuple(ids), file_title=name.title, file_act=name.act, folders=nearby
    )


def repeats_tags(
    *, title: str | None, artist: str | None, tag_title: str | None, tag_artist: str | None
) -> bool:
    """Whether a proposal names the tags' song and act (it only repeats them)."""

    return _agree(title, tag_title) and (
        not (tag_artist or "").strip() or _agree(artist, tag_artist)
    )


__all__ = [
    "CONFLICT_RECORDING_CONFIDENCE",
    "EMBEDDED_IDENTITY_CONFLICT_MARKER",
    "FileNameEvidence",
    "IdentityConflict",
    "identity_conflict",
    "repeats_tags",
    "specific_folders",
]
