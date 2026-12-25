"""The workshop: the part of the demo library that gives the audio tools something to find.

One folder for each tool, below ``Workshop``. A song's title says what is wrong with it, or that
nothing is. ``audio_sounds.py`` plays the music and ``audio_faults.py`` spoils the files.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Final

from scripts.trial.audio_sounds import Music
from scripts.trial.demo_music import FILES, Song

WORKSHOP: Final = "Workshop"
REPAIRS: Final = f"{WORKSHOP}/Repairs"
LOUDNESS: Final = f"{WORKSHOP}/Loud and quiet"
PAUSES: Final = f"{WORKSHOP}/Long starts and ends"
RADIO: Final = f"{WORKSHOP}/From the radio"
CLOCKWORK: Final = f"{WORKSHOP}/Tempo and mood"
COPIES: Final = f"{WORKSHOP}/Copies"
SAFE: Final = f"{WORKSHOP}/Backups"
LOST: Final = f"{WORKSHOP}/Lost album"
OVERNIGHT: Final = f"{WORKSHOP}/Changed overnight"
FORMATS: Final = f"{WORKSHOP}/Formats"


def _album(
    folder: str, artist: str, album: str, *songs: tuple[str, Music, dict[str, object]]
) -> list[Song]:
    """Songs of one invented album: for each its title with the extension, its sound, the rest."""

    made = []
    for number, (name, music, more) in enumerate(songs, start=1):
        title, _dot, _extension = name.rpartition(".")
        song = Song(
            folder=folder,
            name=f"{number:02d} {name}",
            title=title,
            artist=artist,
            album=album,
            number=number,
            total=len(songs),
            album_artist=artist,
            date="2022",
            genre=("Folk",),
            cover=album,
            sound=f"{artist}/{title}",
            ids=False,
            music=replace(music, name=f"{artist}/{title}"),
        )
        made.append(replace(song, **more))  # type: ignore[arg-type]
    return made


def _music(bpm: float = 100, key: str = "C major", seconds: float = 14, **more: object) -> Music:
    return Music("", seconds, bpm, key, **more)  # type: ignore[arg-type]


def _repairs() -> list[Song]:
    keys = ("C major", "G major", "D major", "A minor", "E minor", "F major", "D minor")
    songs = (
        ("Last frame cut short.mp3", "cut last frame", ""),
        ("Wrong length.mp3", "wrong length", "mp3 plain"),
        ("Needs two repairs.mp3", "both", "mp3 plain"),
        ("Forgotten block.flac", "lost block", ""),
        ("Junk before the sound.flac", "junk", ""),
        ("Checksum of other sound.flac", "other checksum", ""),
        ("Film track removed.m4a", "removed video", "m4a fast"),
        ("Healthy MP3.mp3", "", "mp3 best"),
        ("Healthy FLAC.flac", "", ""),
        ("Healthy M4A.m4a", "", "m4a fast"),
    )
    return _album(
        REPAIRS,
        "The Mending Room",
        "Repair Bench",
        *(
            (name, _music(90 + 5 * at, keys[at % 7]), {"fault": fault, "codec": codec})
            for at, (name, fault, codec) in enumerate(songs)
        ),
    )


def _loudness() -> list[Song]:
    songs = (
        ("Whisper.mp3", -31.0, "mp3 best"),
        ("Low Voice.mp3", -25.0, "mp3 best"),
        ("Just Right.mp3", -18.0, "mp3 best"),
        ("Shout.mp3", -10.0, "mp3 best"),
        ("Brick Wall.m4a", -7.0, "m4a fast"),
        ("Quiet Room.flac", -28.0, ""),
    )
    return _album(
        LOUDNESS,
        "Harlan Quillfeather",
        "Loud and Quiet",
        *(
            (name, _music(96 + 4 * at, "G major", level=level), {"codec": codec})
            for at, (name, level, codec) in enumerate(songs)
        ),
    )


def _pauses() -> list[Song]:
    def between(before: str, after: str, *lengths: float) -> dict[str, object]:
        parts: dict[str, object] = {}
        if before:
            parts["before"] = ((before, lengths[0]),)
        if after:
            parts["after"] = ((after, lengths[-1]),)
        return parts

    songs = (
        ("Long start.mp3", between("silence", "", 5)),
        ("Long end.mp3", between("", "silence", 8)),
        ("Long start and end.flac", between("silence", "silence", 4, 6)),
        ("Hissing end.mp3", between("", "hiss", 7)),
        ("Two clicks at the end.flac", between("", "clicks", 9)),
        ("Humming end.flac", between("", "hum", 7)),
        ("Long start in a wave file.wav", between("silence", "", 4)),
        ("Starts and ends at once.mp3", {}),
        # Its name says that the silence belongs to it.
        ("A Minute of Silence.mp3", between("", "silence", 10)),
    )
    return _album(
        PAUSES,
        "Tessa Marrowby",
        "Late Starters",
        *(
            (name, _music(104 + 3 * at, "D major", 18, **parts), {})
            for at, (name, parts) in enumerate(songs)
        ),
    )


def _radio() -> list[Song]:
    """One song twice: whole, and from the radio with the end of another song before it."""

    clean = _album(
        RADIO,
        "Tessa Marrowby",
        "Evening Programme",
        (
            "Evening Programme.mp3",
            _music(112, "G major", 64, before=(quiet := ("silence", 0.4),), after=(quiet,)),
            {},
        ),
    )[0]
    assert clean.music is not None
    taped = replace(clean.music, before=(("song", 8.0), quiet))
    return [
        clean,
        replace(
            clean,
            name="Taped - Evening Programme.mp3",
            album="",
            album_artist=None,
            number=0,
            total=0,
            sound="from the radio",
            music=taped,
        ),
    ]


# Two of each mood that the trial's stand-in for the measuring reads out of tempo and key, and
# one it cannot place (``mood_stand_in.py``).
MOODS: Final = (
    ("Market Morning.mp3", 128, "G major"),
    ("Tin Drum Parade.flac", 140, "C major"),
    ("Last Train Out.mp3", 134, "E minor"),
    ("Storm Shutters.m4a", 146, "C minor"),
    ("Boat at Anchor.mp3", 92, "F major"),
    ("Sunday Porch.flac", 94, "D major"),
    ("Empty Platform.mp3", 91, "D minor"),
    ("Rain on Slate.mp3", 96, "A minor"),
    ("Neither Nor.mp3", 108, "A major"),
    ("One Long Breath.mp3", 0, "E major"),
)


def _clockwork() -> list[Song]:
    return _album(
        CLOCKWORK,
        "Ninepin Clockwork Band",
        "Clockwork",
        *((name, _music(bpm, key, 32), {}) for name, bpm, key in MOODS),
    )


def _copies() -> list[Song]:
    """Two songs, each as four files. They sound alike and are of different quality."""

    songs: list[Song] = []
    for number, (title, key, seconds) in enumerate(
        (("Copper Rain", "D major", 16), ("Window Seat", "A minor", 18)), start=1
    ):
        base = _album(
            f"{COPIES}/Best",
            "Wren and Wickett",
            "Twice Told",
            (f"{title}.flac", _music(0, key, seconds, air=-68.0), {}),
        )[0]
        base = replace(base, name=f"{number:02d} {title}.flac", number=number, total=2)
        songs += [
            base,
            replace(base, folder=f"{COPIES}/Phone", name=f"{number:02d} {title}.mp3"),
            replace(
                base,
                folder=f"{COPIES}/Old player",
                name=f"{title} (old).mp3",
                codec="mp3 poor",
            ),
            replace(base, folder=f"{COPIES}/Phone", name=f"{number:02d} {title} (1).mp3"),
        ]
    return songs


def _backups() -> list[Song]:
    names = (
        "Same in both.mp3",
        "Better in the backup.mp3",
        "Poorer in the backup.mp3",
        "Gone from the library.mp3",
        "Empty in the library.mp3",
        "Scratched in the library.flac",
    )
    songs = _album(
        SAFE,
        "Odd Lanternfish",
        "Safe Keeping",
        *((name, _music(98 + 6 * at, "F major"), {}) for at, name in enumerate(names)),
    )
    songs += _album(
        LOST,
        "Odd Lanternfish",
        "Lost Shelf",
        *(
            (name, _music(118 + 6 * at, "B minor"), {})
            for at, name in enumerate(("Top Row.mp3", "Middle Row.mp3", "Bottom Row.mp3"))
        ),
    )
    return songs


def _overnight() -> list[Song]:
    names = (
        "Other bytes, same date.mp3",
        "Half of it left.mp3",
        "Other sound saved.mp3",
        "Title changed elsewhere.mp3",
        "Nothing happened.mp3",
    )
    return _album(
        OVERNIGHT,
        "Pebble Street Sleepers",
        "Overnight",
        *((name, _music(101 + 7 * at, "E minor"), {}) for at, name in enumerate(names)),
    )


def _formats() -> list[Song]:
    songs = (
        ("Wave.wav", ""),
        ("AIFF.aiff", ""),
        ("FLAC of 24 bits.flac", "flac 24"),
        ("Apple Lossless.m4a", "alac"),
        ("Ogg Vorbis.ogg", ""),
        ("Opus.opus", ""),
        ("AAC.m4a", "m4a fast"),
    )
    return _album(
        FORMATS,
        "Gus Marlinspoon",
        "Seven Formats",
        *(
            (name, _music(99 + 5 * at, "A major"), {"codec": codec})
            for at, (name, codec) in enumerate(songs)
        ),
    )


def _workshop() -> tuple[Song, ...]:
    return tuple(
        song
        for songs in (
            _repairs(),
            _loudness(),
            _pauses(),
            _radio(),
            _clockwork(),
            _copies(),
            _backups(),
            _overnight(),
            _formats(),
        )
        for song in songs
    )


SONGS: Final = _workshop()
ALL_FILES: Final = (*FILES, *SONGS)


def song(folder: str, words: str) -> Song:
    """The one song of a workshop folder whose name holds these words."""

    (found,) = (one for one in SONGS if one.folder == folder and words in one.name)
    return found
