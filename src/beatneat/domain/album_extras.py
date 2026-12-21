"""Which files come with an album, and which folder is one album's own (0.9.2).

Files go along with an album only when its folder is clearly its own. Every doubt leaves them where
they are. The Help (docs/user-guide/review-and-apply.md) says these rules in plain words."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Final

from beatneat.domain.naming import DISC_FOLDER
from beatneat.domain.placeholder_tags import name_tokens
from beatneat.domain.plex_album_duplicates import unify_punctuation
from beatneat.domain.various_artists import is_various_artists_name

# Sheets, lists and checksums can name other files. The rest only says or shows something.
NAMING_SUFFIXES: Final = frozenset(
    {".cue", ".m3u", ".m3u8", ".pls", ".md5", ".sfv", ".ffp", ".st5", ".accurip"}
)
_DOCUMENTS: Final = frozenset({".log", ".txt", ".nfo", ".pdf"})
_PICTURES: Final = frozenset({".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp"})
ALBUM_FILE_SUFFIXES: Final = NAMING_SUFFIXES | _DOCUMENTS | _PICTURES
ALBUM_SUBFOLDERS: Final = frozenset(
    {
        "scan",
        "scans",
        "artwork",
        "artworks",
        "art",
        "album art",
        "cd art",
        "cover art",
        "cover",
        "covers",
        "booklet",
        "booklets",
        "inlay",
        "inlays",
        "image",
        "images",
        "info",
        "log",
        "logs",
        "cue",
        "playlist",
        "playlists",
        "checksum",
        "checksums",
    }
)
# Names of folders for anything: English, German, French and Spanish. Without accents, and with
# any year left out. They never count, also when an album below its artist has such a title.
_GENERIC_NAMES: Final = """
album, albums, archive, archives, audio, backup, backups, birthday, camera, camera roll,
christmas, collection, comedy, compilation, compilations, concert, concerts, cover, covers, demo,
demos, desktop, documents, document, download, downloads, easter, family, favorites, favourites,
files, holiday, holidays, home, images, incoming, inbox, itunes, itunes media, karaoke, kids,
letters, media, misc, miscellaneous, mix, mixes, mp3, mp3s, my documents, my music, my pictures,
my videos, music, new, new folder, new music, old, other, others, party, personal, phone, phone
backup, photo, photos, pictures, playlist, playlists, private, radio, recordings, rips, school, sd
card, songs, soundtracks, stuff, summer, temp, tmp, travel, trip, unknown, unknown album, unknown
artist, unsorted, untitled, untitled folder, usb, vacation, various, various artists, video,
videos, voice, wedding, winter, work, baby, babies, funeral, funerals, graduation, graduations,
kindergarten, kindergartens, lesson, lessons, meeting, meetings, piano lesson, piano lessons, tax,
taxes, therapies, therapy, voice memo, voice memos, alben, allerlei, alte musik, arbeit, archiv,
aufnahmen, bilder, briefe, datensicherung, dateien, dokument, dokumente, eigene bilder, eigene
dateien, eigene dokumente, eigene musik, eigene videos, familie, ferien, feier, filme, fotos,
geburtstag, handy, hochzeit, kinder, konzert, konzerte, lieder, meine musik, musik, neue musik,
neuer ordner, neu, ostern, privat, reise, sammlung, schule, sicherung, sommer, sonstiges,
unbekannt, urlaub, verschiedenes, weihnachten, winterurlaub, beerdigung, beerdigungen,
konfirmation, konfirmationen, steuer, steuern, anniversaire, chansons, dossier sans titre, ecole,
enfants, enregistrements, ete, famille, fichiers, hiver, ma musique, mariage, mes documents, mes
images, mes photos, mes videos, musique, noel, nouveau dossier, nouveau, paques, sauvegarde,
sauvegardes, telechargement, telechargements, travail, vacances, voyage, voyages, archivos, boda,
canciones, carpeta nueva, colegio, copia de seguridad, cumpleanos, descargas, documentos, escuela,
familia, fotografias, grabaciones, imagenes, invierno, mi musica, mis documentos, mis imagenes,
musica, navidad, ninos, nueva carpeta, nuevo, semana santa, trabajo, vacaciones, varios, verano,
viaje, viajes
"""
GENERIC_FOLDERS: Final = frozenset(" ".join(name.split()) for name in _GENERIC_NAMES.split(","))
# Usual titles of albums, in the same languages. They need the artist's own name directly above, or
# in the folder's name. A word that could also name a private folder belongs above.
USUAL_TITLES: Final = frozenset(
    {
        "best of", "greatest hits", "hits", "live", "singles", "soundtrack",
        "das beste", "die besten hits", "die grossten erfolge", "die grossten hits",
        "bande originale", "en concert", "en public", "le meilleur de", "les plus grands succes",
        "banda sonora", "en directo", "en vivo", "grandes exitos", "lo mejor de",
    }
)  # fmt: skip
_COMPILATION_FOLDERS: Final = frozenset(
    {("compilation",), ("compilations",), ("soundtrack",), ("soundtracks",)}
)
# Words that may stand in brackets behind a title. "(Live)" and "(2)" belong to the title.
_EDITION_OR_FORMAT: Final = """
anniversary deluxe edition expanded explicit mono reissue reissued remaster remastered remasters
remastering stereo version
aac aiff alac ape bandcamp cbr cd cdrip deezer dsd dsf dvd eac flac hires itunes kbps khz lossless
lp m4a mp3 ogg opus qobuz sacd tidal vbr vinyl wav wavpack web
"""
_EXTRA_WORDS: Final = frozenset(_EDITION_OR_FORMAT.split())
# These say nothing by themselves: "(Special Edition)" is one, "(Special)" isn't.
_WORDS_BESIDE: Final = frozenset(
    {
        "bit", "bonus", "collector", "collectors", "digital", "edited", "hi", "legacy", "limited",
        "original", "res", "rip", "ripped", "special", "super", "track", "tracks",
    }
)  # fmt: skip
_EXTRA_NUMBER: Final = re.compile(
    r"\d{1,3}(?:st|nd|rd|th)|v[02]|\d{1,2}(?:cd|lp|bit)s?|\d{2,4}(?:kbps|k|khz)"
)
_NUMBER_BESIDE: Final = re.compile(r"\d{1,4}")
_QUALITY: Final = re.compile(
    r"(?:16|24|32)(?: ?bit)?[-/ ](?:44|48|88|96|176|192)(?:[.]\d)?(?: ?khz)?"
)
# A year, and whatever makes it a date or a range: only a year by itself can be the album's.
_DATES: Final = re.compile(r"(?<!\d)(?:19|20)\d{2}(?:\s*[-./]\s*\d{1,4})*(?!\d)")
_YEAR: Final = re.compile(r"(?:19|20)\d{2}")
_YEAR_FIRST: Final = re.compile(r"((?:19|20)\d{2})[.]?\s+(?=\S)")
_BRACKETS: Final = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]|\{([^{}]*)\}")
_DISC: Final = re.compile(r"(?:cd|disc|disk) ?\d{1,2}", re.IGNORECASE)
_LAST_DISC: Final = re.compile(r"(?:\s*[-,]\s*|\s+)(?:cd|disc|disk) ?\d{1,2}\Z", re.IGNORECASE)
_PARTS: Final = re.compile(r"\s+-\s+")

type Words = tuple[str, ...]


def comes_with_an_album(name: str) -> bool:
    """Whether a file is of a kind that comes with an album. ``name`` is its way from the album's
    folder, with "/"."""

    *folders, file = name.split("/")
    if folders and DISC_FOLDER.match(folders[0]):
        del folders[0]
    return PurePosixPath(file).suffix.casefold() in ALBUM_FILE_SUFFIXES and all(
        " ".join(name_tokens(folder)) in ALBUM_SUBFOLDERS for folder in folders
    )


@dataclass(frozen=True, slots=True)
class AlbumNames:
    """What the songs say once the write is done: titles, album artists, artists of single songs.

    ``before`` are the artists the tags had until then: these can only speak against a folder.
    ``years`` are the songs' own years, before and after."""

    titles: frozenset[str]
    album_artists: frozenset[str]
    artists: frozenset[str]
    years: frozenset[str] = frozenset()
    before: frozenset[str] = frozenset()

    @property
    def compilation(self) -> bool:
        return any(is_various_artists_name(artist) for artist in self.album_artists)

    @property
    def acts(self) -> frozenset[Words]:
        """The album's artist. Without an album artist, the one artist of all its songs."""

        names = self.album_artists or (self.artists if len(self.artists) == 1 else frozenset())
        return frozenset(_words(names))


# A full path in a line: at the start, or after a checksum, a key or a quote.
_FULL_PATH: Final = re.compile(
    r"""(?:^|[\s"*=])(?:file:/*)?((?:[a-z]:[\\/]|\\\\|/)[^"]*)""", re.IGNORECASE
)


def names_a_file_outside(text: str, suffix: str, *, depth: int, folder: str) -> bool:
    """Whether a playlist, cue sheet or checksum file leads to a file outside ``folder``. The list
    itself is ``depth`` folders below it."""

    only_files = suffix.casefold() in {".cue", ".pls"}  # their other lines hold titles
    return any(
        _leads_outside(line, depth, folder)
        for line in text.splitlines()
        if (
            line.lstrip().casefold().startswith("file")
            if only_files
            else not line.lstrip().startswith(("#", ";"))
        )
    )


def _leads_outside(line: str, depth: int, folder: str) -> bool:
    if (full := _FULL_PATH.search(line)) is not None:
        place, inside = (
            posixpath.normpath(path.replace("\\", "/")).casefold() for path in (full[1], folder)
        )
        return not place.startswith(inside.rstrip("/") + "/")
    *parts, _name = re.split(r"[\\/]", line)
    for part in parts:
        place = re.split(r"""[\s"*=]""", part)[-1]
        depth += {"..": -1, ".": 0, "": 0}.get(place, 1)
        if depth < 0:
            return True
    return False


def excludes_album_title(folder: str, title: str) -> bool:
    """Only rule out a plain name that has no alternative reading in _has_the_title."""
    folder, title = _plain(folder).strip(), _plain(title).strip()
    for value in (folder, title):
        if (
            not re.fullmatch(r"[\w ]+", value)
            or _YEAR_FIRST.match(value)
            or _LAST_DISC.search(value)
        ):
            return False
    return name_tokens(folder) != name_tokens(title)


def is_an_albums_folder(
    name: str, above: str, names: AlbumNames, *, generic: Collection[str] = ()
) -> bool:
    """Whether a folder with this name is clearly this album's own.

    It has the album's title, and the artist is in its name or is the folder ``above``. A year in
    the name has to be the songs' own. An artist's folder and a name for anything never count,
    also the person's own names in ``generic``. A usual title needs the artist's exact name."""

    below_artist = _is_the_artists(above, names)
    if not below_artist and _is_an_artists_folder(name, names):
        return False
    readings = {_plain(name), _without_brackets(name), *_readings(name, names.years, names)}
    own = {" ".join(name_tokens(folder)) for folder in generic}
    plain = {_without_years(reading) for reading in readings}
    if plain & (GENERIC_FOLDERS | own):
        return False
    if plain & USUAL_TITLES:
        below_artist = name_tokens(above) in names.acts or (
            names.compilation and is_various_artists_name(above)
        )
    return _has_the_title(name, names) and (below_artist or _names_the_artist(name, names))


def _has_the_title(name: str, names: AlbumNames) -> bool:
    if any(_plain(title) == _plain(name) for title in names.titles if not name_tokens(title)):
        return True  # symbols only: just the whole name counts
    titles = _words(
        text for title in names.titles for text in (title, *_readings(title, names.years))
    )
    return bool(titles & _words((name, *_readings(name, names.years, names))))


def _is_an_artists_folder(name: str, names: AlbumNames) -> bool:
    """Whether nothing but an artist's name is left without brackets, dates and the disc. The
    songs' own year makes it an album named as its artist."""

    dates = _DATES.findall(_plain(name))
    if dates and all(date in names.years for date in dates):
        return False
    bare = _LAST_DISC.sub("", _DATES.sub(" ", _without_brackets(name)).strip(" -,"))
    everyone = names.album_artists | names.artists | names.before
    return bool(_words((name, bare)) & _words(everyone))


def _is_the_artists(above: str, names: AlbumNames) -> bool:
    words = _words((above, _without_brackets(above)))
    if names.compilation:
        return is_various_artists_name(above) or bool(words & _COMPILATION_FOLDERS)
    return bool(words & names.acts)


def _names_the_artist(name: str, names: AlbumNames) -> bool:
    if names.compilation and is_various_artists_name(_PARTS.split(_plain(name))[0]):
        return True
    words = name_tokens(name)
    return any(
        words[start : start + len(act)] == act
        for act in names.acts
        for start in range(len(words) - len(act) + 1)
    )


def _readings(name: str, years: Collection[str], names: AlbumNames | None = None) -> set[str]:
    """The name without what may stand beside a title: one of the ``years``, the number of the
    disc, an edition, a format, "EP" or "Single" in brackets, and with ``names`` the artist.
    Something is always left."""

    found: set[tuple[str, bool]] = set()
    waiting = [(_plain(name), names is not None)]
    while waiting:
        text, with_act = waiting.pop()
        text = text.strip(" -,")
        if not text or (text, with_act) in found:
            continue
        found.add((text, with_act))
        short = _BRACKETS.sub(lambda match: " " if _is_extra(match, years) else match[0], text)
        waiting.append((short, with_act))
        waiting.append((_LAST_DISC.sub("", text), with_act))
        if (first := _YEAR_FIRST.match(text)) is not None and first[1] in years:
            waiting.append((text[first.end() :], with_act))  # "1969 Pier", "1969. Pier"
        parts = _PARTS.split(text)
        for part, rest in ((parts[0], parts[1:]), (parts[-1], parts[:-1])):
            act = with_act and names is not None and _is_the_act(part, names)
            if rest and (act or part in years or _DISC.fullmatch(part)):
                waiting.append((" - ".join(rest), with_act and not act))
    return {text for text, _with_act in found}


def _is_the_act(part: str, names: AlbumNames) -> bool:
    return name_tokens(part) in names.acts or (names.compilation and is_various_artists_name(part))


def _is_extra(match: re.Match[str], years: Collection[str]) -> bool:
    text = next(group for group in match.groups() if group is not None).strip().casefold()
    if text in {*years, "ep", "single"} or _DISC.fullmatch(text) or _QUALITY.fullmatch(text):
        return True
    words = re.findall(r"[^\W_]+", text)
    known = {word for word in words if word in _EXTRA_WORDS or _EXTRA_NUMBER.fullmatch(word)}
    return bool(known) and all(
        word in known or word in _WORDS_BESIDE or _NUMBER_BESIDE.fullmatch(word) for word in words
    )


def _without_years(name: str) -> str:
    return " ".join(word for word in name_tokens(name) if not _YEAR.fullmatch(word))


def _without_brackets(name: str) -> str:
    return _BRACKETS.sub(" ", _plain(name))


def _words(names: Iterable[str]) -> set[Words]:
    return set(filter(None, map(name_tokens, names)))


def _plain(name: str) -> str:
    return unify_punctuation(name.replace("_", " ")).casefold()


__all__ = [
    "ALBUM_FILE_SUFFIXES",
    "ALBUM_SUBFOLDERS",
    "GENERIC_FOLDERS",
    "NAMING_SUFFIXES",
    "USUAL_TITLES",
    "AlbumNames",
    "comes_with_an_album",
    "excludes_album_title",
    "is_an_albums_folder",
    "names_a_file_outside",
]
