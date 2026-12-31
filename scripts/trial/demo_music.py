"""The trial's made-up world: invented artists, albums and songs, and what is wrong with them.

Everything here is invented. ``ALBUMS`` is what the made-up MusicBrainz knows (``answers.py``)
and ``FILES`` is the demo library on disk (``demo_library.py``): most files agree with it, and the
others each give one tool something to find.
"""

# ruff: noqa: RUF001  (one invented artist is written in Cyrillic, on purpose)

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Final
from uuid import NAMESPACE_URL, uuid5

from scripts.trial.audio_sounds import Music

SECONDS: Final = 12


def made_up_id(kind: str, name: str) -> str:
    """The same made-up MusicBrainz ID every time, for one artist, album or song."""

    return str(uuid5(NAMESPACE_URL, f"beatneat-trial/{kind}/{name}"))


@dataclass(frozen=True, slots=True)
class Artist:
    name: str
    sort_name: str = ""
    aliases: tuple[tuple[str, str], ...] = ()  # (name, locale)
    genres: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        return made_up_id("artist", self.name)


@dataclass(frozen=True, slots=True)
class Album:
    artist: str
    title: str
    date: str
    songs: tuple[str, ...]
    kind: str = "Album"
    more_kinds: tuple[str, ...] = ()
    genre: str = "Indie Folk"
    song_artists: tuple[str, ...] = ()  # a compilation's

    @property
    def key(self) -> str:
        return f"{self.artist}/{self.title}"

    @property
    def group_id(self) -> str:
        return made_up_id("album", self.key)

    @property
    def release_id(self) -> str:
        return made_up_id("release", self.key)

    def song_artist(self, number: int) -> str:
        return self.song_artists[number - 1] if self.song_artists else self.artist

    def recording_id(self, number: int) -> str:
        return made_up_id("song", f"{self.song_artist(number)}/{self.songs[number - 1]}")


ARTISTS: Final = (
    Artist("Marlow Finchley", "Finchley, Marlow", genres=("Indie Folk",)),
    Artist("The Velvet Anchors", "Velvet Anchors, The", genres=("Indie Rock",)),
    Artist("Copper Kettle Club", genres=("Swing",)),
    Artist("Søren Halvik", "Halvik, Søren", genres=("Ambient",)),
    Artist("Вера Лунёва", "Luneva, Vera", (("Vera Luneva", "en"),), ("Chamber Pop",)),
    Artist("Juniper Vale", "Vale, Juniper", genres=("Dream Pop",)),
    Artist("Saltmarsh Choir", genres=("Choral",)),
    Artist("DJ Paperclip", "Paperclip, DJ", genres=("House",)),
    Artist("Orla Penhallow", "Penhallow, Orla", genres=("Folk",)),
    Artist("The Brass Tortoise", "Brass Tortoise, The", genres=("Jazz",)),
    Artist("Quiet Lighthouse", genres=("Post-Rock",)),
)
VARIOUS: Final = "Various Artists"
VARIOUS_ID: Final = "89ad4ac3-39f7-470e-963a-56509c546377"  # MusicBrainz's own, for everybody

ALBUMS: Final = (
    Album(
        "Marlow Finchley",
        "Paper Lanterns",
        "2014-05-12",
        ("Paper Lanterns", "Kitchen Window", "Slow Ferry", "Two Umbrellas", "Goodnight, Harbor"),
    ),
    Album(
        "Marlow Finchley",
        "Slow Orchard",
        "2017-09-01",
        ("First Frost", "Ladder and Basket", "Windfall", "Slow Orchard"),
    ),
    # Research finds one song of it.
    Album(
        "Juniper Vale",
        "Weathervane",
        "2018-03-02",
        ("Weathervane", "Hay Loft", "Long Shadow", "Tin Roof"),
    ),
    # Not in the demo library: Missing albums names these.
    Album("Marlow Finchley", "Tin Weather", "2020-02-14", ("Tin Weather", "Gutters", "Clearing")),
    Album("Marlow Finchley", "Harbor Notes", "2015-11-20", ("Bell Buoy", "Low Tide"), kind="EP"),
    Album(
        "Marlow Finchley",
        "Live at the Old Mill",
        "2018-06-30",
        ("Paper Lanterns", "Windfall"),
        more_kinds=("Live",),
    ),
    Album(
        "The Velvet Anchors",
        "Undertow",
        "2009-03-03",
        ("Undertow", "Rope and Rust", "Signal Flags", "Dry Dock", "The Long Pier"),
        genre="Indie Rock",
    ),
    Album(
        "The Velvet Anchors",
        "Night Ferry",
        "2012-10-08",
        ("Night Ferry", "Salt on the Glass", "Engine Room", "Morning Call"),
        genre="Indie Rock",
    ),
    Album(
        "Copper Kettle Club",
        "Steam and Sugar",
        "2006-04-18",
        ("Steam and Sugar", "Tea at Nine", "The Whistling Song", "Copper Shoes"),
        genre="Swing",
    ),
    Album(
        "Copper Kettle Club",
        "Second Pot",
        "2008-04-22",
        ("Second Pot", "Half a Spoon", "Saucer Waltz"),
        genre="Swing",
    ),
    Album(
        "Søren Halvik",
        "Glass Meadow",
        "2016-01-29",
        ("Glass Meadow", "Pale Moss", "Eleven Swans", "Thaw"),
        genre="Ambient",
    ),
    Album(
        "Søren Halvik",
        "Fjord Letters",
        "2019-08-16",
        ("Letter One", "Letter Two", "Letter Three"),
        genre="Ambient",
    ),
    Album(
        "Вера Лунёва",
        "Winter Garden",
        "2011-12-02",
        ("Winter Garden", "Snow on the Piano", "The Last Tram"),
        genre="Chamber Pop",
    ),
    Album(
        "Вера Лунёва",
        "Paper Boats",
        "2013-04-05",
        ("Paper Boats", "River Street", "Lamplighter"),
        genre="Chamber Pop",
    ),
    Album(
        "Juniper Vale",
        "Glasshouse",
        "2019-03-01",
        ("Glasshouse", "Ember", "Fern Room", "Condensation"),
        genre="Dream Pop",
    ),
    Album(
        "Juniper Vale",
        "Northern Shore",
        "2015-06-12",
        ("Northern Shore", "Driftwood Radio", "Tide Table", "Lantern Rock"),
        genre="Dream Pop",
    ),
    Album("Juniper Vale", "Ember Tides", "2021-05-07", ("Ember Tides", "Ashore"), genre="Pop"),
    Album(
        "Saltmarsh Choir",
        "Evensong for Gulls",
        "2004-09-14",
        ("Processional", "Evensong for Gulls", "Reed and Water"),
        genre="Choral",
    ),
    Album(
        "DJ Paperclip",
        "Office Hours",
        "2010-07-07",
        ("Office Hours", "Stapler", "Lunch Break", "Reply All"),
        genre="House",
    ),
    Album(
        "Orla Penhallow",
        "The Tin Whistle Year",
        "2001-03-17",
        ("January Road", "Peat and Smoke", "The Tin Whistle Year"),
        genre="Folk",
    ),
    Album(
        "Orla Penhallow",
        "Harvest Letters",
        "2003-09-23",
        ("Harvest Letters", "Twine", "Barn Lamp"),
        genre="Folk",
    ),
    Album(
        "The Brass Tortoise",
        "Brass Monkeys",
        "2002-05-05",
        ("Brass Monkeys", "Cold Spoon"),
        genre="Jazz",
    ),
    Album(
        "The Brass Tortoise",
        "Slow Parade",
        "1998-10-10",
        ("Slow Parade", "Shell Game", "Carapace Blues"),
        genre="Jazz",
    ),
    Album(
        "Quiet Lighthouse",
        "Beam",
        "2013-02-02",
        ("Beam", "Fog Signal", "Keeper", "Lens"),
        genre="Post-Rock",
    ),
    Album(
        VARIOUS,
        "Harbor Town Sampler",
        "2016-06-06",
        ("Signal Flags", "Kitchen Window", "Stapler", "Shell Game"),
        more_kinds=("Compilation",),
        genre="Indie Rock",
        song_artists=(
            "The Velvet Anchors",
            "Marlow Finchley",
            "DJ Paperclip",
            "The Brass Tortoise",
        ),
    ),
)
BY_KEY: Final = {album.key: album for album in ALBUMS}


def artist(name: str) -> Artist:
    for known in ARTISTS:
        if known.name == name:
            return known
    return Artist(name)


@dataclass(frozen=True, slots=True)
class Song:
    """One file of the demo library, as it lies on disk before anybody tidies it."""

    folder: str
    name: str
    title: str
    artist: str
    album: str
    number: int
    total: int
    known: tuple[str, int] | None = None  # the made-up MusicBrainz's album and song number
    album_artist: str | None = None
    date: str = ""
    genre: tuple[str, ...] = ()
    cover: str | None = None  # a picture of ``demo_library.pictures``, None without one
    sound: str = ""  # what plays; the same words are the same recording
    ids: bool = True
    extra: dict[str, str] = field(default_factory=dict)
    kind: str = ""  # the audio inside, when the name's extension says something else
    note: str = ""  # what is special about it, for the checklist and the tests
    music: Music | None = None  # a workshop song's own music (``workshop.py``)
    codec: str = ""  # how it is encoded, when not as its kind usually is
    fault: str = ""  # one of ``audio_faults.FAULTS``

    @property
    def path(self) -> str:
        return f"{self.folder}/{self.name}"


def file_name(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", text).rstrip(". ")


def album_files(
    key: str,
    *,
    folder: str | None = None,
    extension: str = "mp3",
    cover: str | None = "own",
    **changes: object,
) -> list[Song]:
    """The files of one known album. ``changes`` replaces fields in every song."""

    album = BY_KEY[key]
    where = folder or f"{file_name(album.artist)}/{file_name(album.title)}"
    songs = []
    for number, title in enumerate(album.songs, start=1):
        song = Song(
            folder=where,
            name=f"{number:02d} {file_name(title)}.{extension}",
            title=title,
            artist=album.song_artist(number),
            album=album.title,
            number=number,
            total=len(album.songs),
            known=(key, number),
            album_artist=album.artist,
            date=album.date[:4],
            genre=(album.genre,),
            cover=f"{album.title}" if cover == "own" else cover,
            sound=f"{album.song_artist(number)}/{title}",
        )
        songs.append(replace(song, **changes))  # type: ignore[arg-type]
    return songs


def _change(songs: list[Song], number: int, **changes: object) -> None:
    songs[number - 1] = replace(songs[number - 1], **changes)  # type: ignore[arg-type]


REMOVED: Final = "Old player/Marlow Finchley - Paper Lanterns"


def _library() -> tuple[Song, ...]:
    files: list[Song] = []

    # Whole and tidy, so that not everything is a finding.
    files += album_files("Marlow Finchley/Paper Lanterns")
    # The same album once more: ``demo_database.py`` removes this copy, for Undo to bring back.
    files += album_files("Marlow Finchley/Paper Lanterns", folder=REMOVED, cover=None)
    files += album_files("Quiet Lighthouse/Beam", extension="flac")

    # One artist in two spellings, and one written with and without its accent.
    files += album_files("The Velvet Anchors/Undertow")
    files += album_files(
        "The Velvet Anchors/Night Ferry",
        folder="Velvet Anchors/Night Ferry",
        artist="Velvet Anchors",
        album_artist="Velvet Anchors",
    )
    files += album_files("Søren Halvik/Glass Meadow")
    files += album_files(
        "Søren Halvik/Fjord Letters",
        folder="Soren Halvik/Fjord Letters",
        artist="Soren Halvik",
        album_artist="Soren Halvik",
    )
    # One artist in another alphabet.
    files += album_files("Вера Лунёва/Winter Garden", folder="Vera Luneva/Winter Garden")
    files += album_files(
        "Вера Лунёва/Paper Boats",
        folder="Vera Luneva/Paper Boats",
        artist="Vera Luneva",
        album_artist="Vera Luneva",
    )

    # Covers: small, two in one album, none, and one that only the folder has.
    files += album_files("Copper Kettle Club/Steam and Sugar", cover="small Steam and Sugar")
    pot = album_files("Copper Kettle Club/Second Pot")
    _change(pot, 3, cover="other Second Pot")
    files += pot
    files += album_files("Orla Penhallow/The Tin Whistle Year", cover=None)
    files += album_files("The Brass Tortoise/Slow Parade", cover=None, extension="m4a")

    # What earlier versions wrote wrongly: ``demo_database.py`` writes these files the old way.
    files += album_files("Marlow Finchley/Slow Orchard", folder="Sorted earlier/Slow Orchard")
    for song in files[-4:]:
        files[files.index(song)] = replace(
            song, album="Harbor Town Sampler", album_artist=VARIOUS, note="release ids"
        )
    files += album_files(
        "Juniper Vale/Ember Tides", folder="Sorted earlier/Ember Tides", note="credits"
    )
    files += album_files(
        "The Brass Tortoise/Brass Monkeys", folder="Sorted earlier/Brass Monkeys", note="comment"
    )
    files += album_files(
        "Orla Penhallow/Harvest Letters", folder="Sorted earlier/Harvest Letters", note="put back"
    )

    # An album whose last songs lie in a second folder, tagged a little differently.
    shore = album_files("Juniper Vale/Northern Shore")
    for number in (3, 4):
        _change(
            shore,
            number,
            folder="Juniper Vale/Northern Shore (disc 1)",
            album="Northern Shore ",
            date="2016",
        )
    files += shore
    files += album_files("Juniper Vale/Glasshouse", extension="flac")
    # The same songs again, as MP3 files from an old player.
    files += album_files(
        "Juniper Vale/Glasshouse", folder="Old player/Juniper Vale - Glasshouse", cover=None
    )

    # Genres: none, spelled in two ways, and several in one.
    choir = album_files("Saltmarsh Choir/Evensong for Gulls", genre=())
    files += choir
    office = album_files("DJ Paperclip/Office Hours", genre=("House",))
    _change(office, 2, genre=("house music",))
    _change(office, 3, genre=("House; Electronic",))
    _change(office, 4, genre=("Other",))
    files += office

    # A sampler, and songs that still carry the sampler's release.
    files += album_files("Various Artists/Harbor Town Sampler")

    # Names that say another format than the audio inside.
    files += [
        Song(
            "Mixed bag",
            "Wrong name (AAC inside).mp3",
            "Wrong Name",
            "DJ Paperclip",
            "Loose Songs",
            1,
            3,
            sound="wrong name",
            ids=False,
            kind="m4a",
            genre=("House",),
        ),
        Song(
            "Mixed bag",
            "Another wrong name (FLAC inside).mp3",
            "Another Wrong Name",
            "Copper Kettle Club",
            "Attic Finds",
            3,
            3,
            sound="another wrong name",
            ids=False,
            kind="flac",
            genre=("House",),
        ),
        # Research has not found out what this is.
        Song(
            "Mixed bag",
            "Track 07.mp3",
            "Track 07",
            "",
            "",
            7,
            0,
            sound="nobody knows",
            ids=False,
            note="research",
        ),
        Song(
            "Mixed bag",
            "hay loft.mp3",
            "hay loft",
            "Juniper Vale",
            "",
            0,
            0,
            known=("Juniper Vale/Weathervane", 2),
            sound="Juniper Vale/Weathervane/Hay Loft",
            ids=False,
            note="research",
        ),
        # Damaged in the middle: only a full decode notices.
        Song(
            "Mixed bag/Damaged",
            "Scratched record.flac",
            "Scratched Record",
            "Copper Kettle Club",
            "Attic Finds",
            1,
            2,
            sound="scratched",
            ids=False,
            genre=("Swing",),
            note="damaged",
        ),
        Song(
            "Mixed bag/Damaged",
            "Broken tape.mp3",
            "Broken Tape",
            "Copper Kettle Club",
            "Attic Finds",
            2,
            2,
            sound="broken tape",
            ids=False,
            genre=("Swing",),
            note="damaged",
        ),
        Song(
            "Mixed bag",
            "Big old wave.wav",
            "Big Old Wave",
            "DJ Paperclip",
            "Loose Songs",
            3,
            3,
            sound="wave",
            ids=False,
        ),
    ]
    return tuple(files)


FILES: Final = _library()
