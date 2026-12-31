"""Placeholder tags and the folder-artist rule: when an album's tags do not name what its files
are; 0.8.1.

Example: of the Plex albums whose poster Plex had lost, many embed no cover at all and most
carry wrong or placeholder tags: "[Unknown Album]" by one act in another act's folder, title
"title" by a duo, a track of one band in another band's folder, "Ana Rivera" in an "Ana Riviera"
folder, a Various Artists album whose title shares nothing with its folder's, a mixtape (titles
"Track 01" ...) split into 7 albums. Such an album is not repaired but researched
(``plex.posters.misidentified.audit`` -> ``library.deep_research``). Pure rules, no I/O:

* :func:`placeholder_value`: a tag value that names nothing ("[Unknown Album]", "Unknown Artist",
  "[unknown]", "title", "Track 01", "untitled", "artist", empty); :func:`placeholder_fields`
  says which of a file's title, artist, album (and album artist, when present) are such values.
* :func:`folder_artists`: the artist folder is the nearest ancestor of the album folder (the
  file's folder, or the folder above a disc folder such as "CD1") below the library root that is
  not a library container (0.8.59: the setting ``library_container_folders``, by default the
  generic :data:`DEFAULT_LIBRARY_CONTAINER_FOLDERS`; a container ends the search, what is above it
  is not an artist); an album folder named "Artist - Album" names its artist too
  (``album_folder_prefix``; a leading year is not one). The folder rule holds when one of them
  agrees with a tag.
* :func:`names_agree`: a folded identity or a containment of whole words ("Juniper Vale" in
  "Juniper Vale & The Harbor Lights", "The Beatles" and "Beatles, The"), never a loose
  similarity: "Ana Rivera" is not "Ana Riviera".
* :func:`misidentified_reasons`: ``placeholder_tags`` (which fields, which values) and
  ``folder_artist_disagrees`` (the folder's artist names no artist the tags name); for an album
  tagged Various Artists the album tag is compared with the album folder instead
  (``folder_album_disagrees``). ``plex_poster_misidentified_check`` chooses the rules:
  ``folder_and_placeholders`` (both), ``placeholders_only`` or ``off``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePath, PurePosixPath, PureWindowsPath
from typing import Any, Final, Literal

from beatneat.domain.name_lists import split_names
from beatneat.domain.naming_parts import names_a_year
from beatneat.domain.plex_album_duplicates import unify_punctuation
from beatneat.domain.various_artists import is_various_artists_name

# Folders that hold a library (or a part of one), never an artist: the search for an album's
# artist folder ends at the first of them. 0.8.59: the names are the setting
# ``library_container_folders`` (Library container folders); these generic names are its
# default, so a library's own bucket folders are the user's to add. A personal collection folder
# named "<Name>'s Music" (one person's copy of a library, e.g. inside a backup) is a container
# too, listed or not (:data:`_PERSONAL_COLLECTION`).
DEFAULT_LIBRARY_CONTAINER_FOLDERS: Final[tuple[str, ...]] = (
    "Music",
    "My Music",
    "Unsorted",
    "Downloads",
    "Backups",
)
# Folded tag values that name nothing (see :func:`placeholder_value`).
PLACEHOLDER_VALUES: Final = frozenset(
    {
        "unknown",
        "unknown album",
        "unknown artist",
        "unknown title",
        "unknown track",
        "unknown disc",
        "untitled",
        "untitled album",
        "untitled track",
        "no title",
        "no artist",
        "no album",
        "title",
        "artist",
        "album",
        "track",
        "album artist",
        "track title",
        "none",
        "null",
        "n a",
    }
)
MISIDENTIFIED_CHECKS: Final[tuple[str, ...]] = (
    "folder_and_placeholders",
    "placeholders_only",
    "off",
)
TAG_FIELDS: Final[tuple[str, ...]] = ("title", "artist", "album", "album_artist")

_WORDS: Final = re.compile(r"[^\W_]+", re.UNICODE)
_TRACK_STYLE: Final = re.compile(r"^(?:audio )?(?:track|untitled|piste|titel) ?\d{1,3}$")
_DISC_FOLDER: Final = re.compile(r"^(?:cd|disc|disk) ?\d{1,2}$")
# Words that say an album folder is a compilation's, not part of its title.
_COMPILATION_WORDS: Final = frozenset({"va", "various", "artists", "v", "a"})

FolderSource = Literal["artist_folder", "album_folder_prefix"]


def _fold(value: str | None) -> str:
    """Casefold, accents and typographic punctuation folded, apostrophes dropped."""

    text = unify_punctuation(value or "")
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.casefold().replace("'", "")


@lru_cache(maxsize=16)
def _container_names(names: tuple[str, ...]) -> frozenset[str]:
    return frozenset(" ".join(_WORDS.findall(_fold(name))) for name in names)


def library_containers(value: str | Iterable[str] | None) -> tuple[str, ...]:
    """The container folder names of ``library_container_folders`` (its text, see
    ``name_lists``, or names); ``None`` gives the generic defaults."""

    if value is None:
        return DEFAULT_LIBRARY_CONTAINER_FOLDERS
    parts = split_names(value) if isinstance(value, str) else value
    return tuple(name for name in (" ".join(str(part).split()) for part in parts) if name)


def generic_folder_names(
    container_folders: str | Iterable[str] | None, intake_folders: Iterable[str] = ()
) -> tuple[str, ...]:
    """The folder names that never name an artist, an album or a source (0.8.59): the library
    container folders (``library_container_folders``; ``None``: the generic defaults) and the
    configured intake folders' own names (``intake_folders``). A user's own bucket folders are
    theirs to list; the product names none of them."""

    names = list(library_containers(container_folders))
    for folder in intake_folders:
        text = str(folder).strip().rstrip("\\/")
        name = text.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if name and not name.endswith(":"):
            names.append(name)
    return tuple(dict.fromkeys(" ".join(name.split()) for name in names if name.strip()))


def name_tokens(value: str | None) -> tuple[str, ...]:
    """The words of a name for :func:`names_agree`: folded (case, accents, punctuation),
    "&"/"+" as "and", a leading "The" (or a trailing ", The") dropped."""

    text = _fold(value).strip()
    if text.endswith(", the"):
        text = "the " + text[: -len(", the")]
    text = text.replace("&", " and ").replace("+", " and ")
    words = _WORDS.findall(text)
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    return tuple(words)


def _contains(longer: Sequence[str], shorter: Sequence[str]) -> bool:
    size = len(shorter)
    return any(
        tuple(longer[start : start + size]) == tuple(shorter)
        for start in range(len(longer) - size + 1)
    )


def names_agree(left: str | None, right: str | None) -> bool:
    """One name is the other (folded) or holds it as whole consecutive words: "Juniper Vale" and
    "Juniper Vale & The Harbor Lights", "Metallica" and "Metallica feat. Lou Reed". "Ana Rivera"
    and "Ana Riviera" disagree (no similarity is ever enough)."""

    first, second = name_tokens(left), name_tokens(right)
    if not first or not second:
        return False
    if "".join(first) == "".join(second):
        return True
    shorter, longer = sorted((first, second), key=len)
    if len(shorter) == len(longer) or len("".join(shorter)) < 3:
        return False
    return _contains(longer, shorter)


def titles_agree(album: str | None, folder: str | None) -> bool:
    """An album tag and an album folder name the same album: every significant word of one is a
    word of the other ("Summer Hits: 1961" in "VA - Summer Hits 1961")."""

    first = {word for word in name_tokens(album) if word not in {"and", "the"}}
    second = {word for word in name_tokens(folder) if word not in {"and", "the"}}
    second -= _COMPILATION_WORDS
    first_significant = first - _COMPILATION_WORDS or first
    if not first_significant or not second:
        return False
    return first_significant <= second or second <= first_significant


def placeholder_value(value: str | None) -> bool:
    """A tag value that names nothing: empty (or only punctuation), "[Unknown Album]", "Unknown
    Artist", "[unknown]", "title", "untitled", "artist", "Track 01" and the like."""

    words = _WORDS.findall(_fold(value))
    if not words:
        return True
    folded = " ".join(words)
    return folded in PLACEHOLDER_VALUES or _TRACK_STYLE.match(folded) is not None


@dataclass(frozen=True, slots=True)
class FileTags:
    """One file's path and the tags the rules read."""

    path: str
    title: str | None
    artist: str | None
    album: str | None
    album_artist: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "album_artist": self.album_artist,
        }


def placeholder_fields(tags: FileTags) -> tuple[str, ...]:
    """The fields of ``tags`` that hold a placeholder: title, artist and album always (a missing
    one names nothing), the album artist only when it is set."""

    found = [
        name for name in ("title", "artist", "album") if placeholder_value(getattr(tags, name))
    ]
    if (
        tags.album_artist is not None
        and tags.album_artist.strip()
        and placeholder_value(tags.album_artist)
    ):
        found.append("album_artist")
    return tuple(found)


def _pure(path: str | PurePath) -> PurePath:
    if isinstance(path, PurePath):
        return path
    text = str(path)
    if "\\" in text or re.match(r"^[A-Za-z]:", text):
        return PureWindowsPath(text)
    return PurePosixPath(text)


# A possessive name followed by "Music" ("Alex's Music", with a straight or typographic
# apostrophe), read from the raw folder name: folding drops the apostrophe, which is what tells a
# possessive apart from a band name.
_PERSONAL_COLLECTION: Final = re.compile(r"^\S.*['\u2019]s\s+music$", re.IGNORECASE)


def is_library_container(name: str, containers: Iterable[str] | None = None) -> bool:
    """Whether a folder name is a library container: one of ``containers`` (the setting
    ``library_container_folders``; ``None``: the generic defaults), compared folded, or a
    personal collection ("Alex's Music")."""

    names = DEFAULT_LIBRARY_CONTAINER_FOLDERS if containers is None else tuple(containers)
    words = " ".join(_WORDS.findall(_fold(name)))
    return words in _container_names(names) or bool(_PERSONAL_COLLECTION.match(name.strip()))


def album_folder(path: str | PurePath) -> PurePath:
    """The album folder of a file: its folder, or the folder above a disc folder ("CD1",
    "Disc 2")."""

    folder = _pure(path).parent
    if _DISC_FOLDER.match(" ".join(_WORDS.findall(_fold(folder.name)))) and folder.parent != folder:
        return folder.parent
    return folder


@dataclass(frozen=True, slots=True)
class FolderArtist:
    """The artist a file's folders name, and where it was found."""

    name: str
    folder: str
    source: FolderSource


def _within(folder: PurePath, root: PurePath | None) -> bool:
    """A folder below the drive (and below ``root`` when given)."""

    if not folder.name.strip():
        return False
    if root is None:
        return True
    folded = [part.casefold() for part in folder.parts]
    root_parts = [part.casefold() for part in root.parts]
    return len(folded) > len(root_parts) and folded[: len(root_parts)] == root_parts


def folder_artists(
    path: str | PurePath,
    *,
    root: str | PurePath | None = None,
    containers: Iterable[str] | None = None,
) -> tuple[FolderArtist, ...]:
    """The artists a file's folders name (see the module): the artist folder, then the "Artist"
    of an album folder named "Artist - Album" (a leading year is not an artist). ``containers``:
    the library container folder names (``None``: the generic defaults).

    0.9.2: in "Artist\\1969\\Album" the artist folder is the one above the year."""

    names = None if containers is None else tuple(containers)
    album = album_folder(path)
    base = None if root is None else _pure(root)
    found: list[FolderArtist] = []
    parent = album.parent
    above = parent.parent
    if (
        names_a_year(parent.name)
        and above != parent
        and _within(above, base)
        and not is_library_container(above.name, names)
    ):
        parent = above
    if parent != album and _within(parent, base) and not is_library_container(parent.name, names):
        found.append(FolderArtist(parent.name.strip(), str(parent), "artist_folder"))
    if _within(album, base) and not is_library_container(album.name, names):
        left, separator, right = album.name.partition(" - ")
        left = left.strip()
        if separator and left and right.strip() and not names_a_year(left):
            found.append(FolderArtist(left, str(album), "album_folder_prefix"))
    return tuple(found)


def folder_artist(
    path: str | PurePath,
    *,
    root: str | PurePath | None = None,
    containers: Iterable[str] | None = None,
) -> FolderArtist | None:
    """The first artist a file's folders name (:func:`folder_artists`), or None."""

    found = folder_artists(path, root=root, containers=containers)
    return found[0] if found else None


def _names(files: Iterable[FileTags]) -> list[str]:
    found: list[str] = []
    for tags in files:
        for value in (tags.artist, tags.album_artist):
            if value and not placeholder_value(value) and value not in found:
                found.append(value)
    return found


def _various(files: Sequence[FileTags]) -> bool:
    return any(is_various_artists_name(tags.album_artist) for tags in files)


def misidentified_reasons(
    files: Sequence[FileTags],
    *,
    check: str = "folder_and_placeholders",
    root: str | PurePath | None = None,
    containers: Iterable[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Why one album's files look misidentified (see the module); empty when nothing says so or
    ``check`` is ``off``. ``containers``: the library container folder names (``None``: the
    generic defaults)."""

    if check not in MISIDENTIFIED_CHECKS:
        raise ValueError(f"check is one of: {', '.join(MISIDENTIFIED_CHECKS)}.")
    if check == "off" or not files:
        return ()
    reasons: list[dict[str, Any]] = []
    placeholders: dict[tuple[str, str | None], int] = {}
    for tags in files:
        for name in placeholder_fields(tags):
            value = getattr(tags, name)
            key = (name, None if value is None or not str(value).strip() else str(value))
            placeholders[key] = placeholders.get(key, 0) + 1
    if placeholders:
        reasons.append(
            {
                "reason": "placeholder_tags",
                "fields": [
                    {"field": name, "value": value, "files": count}
                    for (name, value), count in sorted(
                        placeholders.items(),
                        key=lambda pair: (TAG_FIELDS.index(pair[0][0]), pair[0][1] or ""),
                    )
                ],
            }
        )
    if check == "placeholders_only":
        return tuple(reasons)
    by_folder: dict[str, list[FileTags]] = {}
    for tags in files:
        by_folder.setdefault(str(album_folder(tags.path)), []).append(tags)
    for folder_key in sorted(by_folder):
        members = by_folder[folder_key]
        candidates = folder_artists(members[0].path, root=root, containers=containers)
        various = _various(members) or any(
            is_various_artists_name(candidate.name) for candidate in candidates
        )
        if various:
            folder_name = _pure(folder_key).name
            albums = sorted(
                {tags.album for tags in members if tags.album and not placeholder_value(tags.album)}
            )
            if (
                albums
                and folder_name
                and not any(titles_agree(album, folder_name) for album in albums)
            ):
                reasons.append(
                    {
                        "reason": "folder_album_disagrees",
                        "folder": folder_key,
                        "folder_album": folder_name,
                        "tag_albums": albums[:20],
                        "files": len(members),
                    }
                )
            continue
        names = _names(members)
        if not candidates or not names:
            continue
        if any(names_agree(item.name, name) for item in candidates for name in names):
            continue
        # 0.9.2: a folder named with a year only names an act when the tags say so.
        candidates = tuple(item for item in candidates if not names_a_year(item.name))
        if candidates:
            found = candidates[0]
            reasons.append(
                {
                    "reason": "folder_artist_disagrees",
                    "folder": found.folder,
                    "folder_artist": found.name,
                    "folder_source": found.source,
                    "folder_artists": [item.name for item in candidates],
                    "tag_artists": names[:20],
                    "files": len(members),
                }
            )
    return tuple(reasons)


__all__ = [
    "DEFAULT_LIBRARY_CONTAINER_FOLDERS",
    "MISIDENTIFIED_CHECKS",
    "PLACEHOLDER_VALUES",
    "TAG_FIELDS",
    "FileTags",
    "FolderArtist",
    "album_folder",
    "folder_artist",
    "folder_artists",
    "is_library_container",
    "library_containers",
    "misidentified_reasons",
    "name_tokens",
    "names_agree",
    "placeholder_fields",
    "placeholder_value",
    "titles_agree",
]
