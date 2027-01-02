"""What each song of a one-file album becomes: its tags, its name and its place (0.9.13).

The album's values come from the big file's own tags, else from the cue sheet. Where both say
something else, the person sees both. Title and artist of a song come from the sheet. What neither
says is filled in only where a song can't do without it (its title), and marked as a proposal. The
person can change every value before the split; what the preview shows is what is written.

Values that belong to one song (lyrics, a rating) or to the whole file (its loudness, its
MusicBrainz numbers) don't go along. They are named.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median
from typing import Final

from beatneat.application.album_name_parts import NamedSong, SessionSource, with_album_parts
from beatneat.application.companion_files import path_present
from beatneat.application.cue_segments import CueAlbum
from beatneat.application.format_conversion_preview import _write_problem
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.over_long_paths import naming_metadata
from beatneat.application.path_readiness import filename_limits, settings_max_path
from beatneat.audio.album_split import AlbumAudio
from beatneat.audio.format_conversion_tags import ConversionTags, Fields, _parse_position
from beatneat.config import UserSettings
from beatneat.domain.decode_verify import clock
from beatneat.domain.naming import render_relative_media_path, windows_segment_is_safe
from beatneat.domain.path_limits import path_limit_violations
from beatneat.domain.tag_editor import validate_tag_date

# The big file's values that every song of its album has too.
_SHARED: Final = (
    "album",
    "album artist",
    "genre",
    "date",
    "original date",
    "disc",
    "disc subtitle",
    "publisher",
    "compilation",
    "composer",
    "composer sort",
    "conductor",
    "copyright",
    "language",
    "album sort",
    "album artist sort",
)
# What the person can change for the whole album, by the names of a request.
ALBUM_VALUES: Final = {
    "album": "album",
    "album_artist": "album artist",
    "date": "date",
    "genre": "genre",
}
_NOT_LEFT: Final = frozenset({"Cue sheet inside the file", "CUESHEET", "cuesheet"})
_MOST_CHARACTERS: Final = 1_000
# A FLAC grows a little when it is encoded again with less effort; tags and cover come on top.
_FLAC_GROWS: Final = 1.05
_TAGS_BYTES: Final = 32 * 1024

BAD_NAME: Final = "Windows can't use this file name. Choose another one that ends in .flac."
SAME_NAME: Final = "Two songs would get the same file name."
TAKEN: Final = "A file with this name is there already. Choose another name or folder."
TOO_LONG: Final = "This text is too long."
BAD_DATE: Final = "Write the year as 1999, or a date as 1999-12-31."


@dataclass(frozen=True, slots=True)
class SongWish:
    """What the person typed for one song; None: what BeatNeat proposes."""

    title: str | None = None
    artist: str | None = None
    file_name: str | None = None


@dataclass(frozen=True, slots=True)
class Difference:
    """The big file's tags and the cue sheet say something else. The file's value is used."""

    value: str
    in_file: str
    in_sheet: str


@dataclass(frozen=True, slots=True)
class PlannedSong:
    number: int
    start: int
    end: int
    fields: Fields
    target: Path
    # The sheet has no title for this song, so BeatNeat proposes one.
    title_proposed: bool
    after_pause: bool
    # Why this song, and with it the album, can't be written.
    problem: str | None = None

    @property
    def title(self) -> str:
        return self.fields["title"][0]

    @property
    def artist(self) -> str | None:
        return ", ".join(self.fields.get("artist", ())) or None


@dataclass(frozen=True, slots=True)
class SplitPlan:
    songs: tuple[PlannedSong, ...]
    album: Mapping[str, str | None]
    differences: tuple[Difference, ...]
    left_behind: tuple[str, ...]
    new_bytes: int

    @property
    def problem(self) -> str | None:
        return next((song.problem for song in self.songs if song.problem is not None), None)

    def last_song_note(self, sample_rate: int) -> str | None:
        """A sheet can end between two songs. Compare samples before rounding for display."""

        # The sound before song 1 is no song: its few seconds would pull the median down.
        songs = [song for song in self.songs if song.number]
        if len(songs) < 3:
            return None
        last = songs[-1].end - songs[-1].start
        if last <= 600 * sample_rate:
            return None
        typical = median(song.end - song.start for song in songs[:-1])
        if last <= 3 * typical:
            return None
        from beatneat.ui.messages_tools_split import SPLIT_LONG_LAST

        return SPLIT_LONG_LAST(
            last=clock(round(last / sample_rate)), typical=clock(round(typical / sample_rate))
        )


def clean(text: str | None) -> str | None:
    """A typed or read value on one line; None for an empty one."""

    if text is None:
        return None
    return " ".join("".join(char if char.isprintable() else " " for char in text).split()) or None


def _valid_date(text: str | None) -> str | None:
    if text is not None:
        try:
            validate_tag_date(text)
        except ValueError:
            return None
    return text


def album_values(
    big: ConversionTags, cue: CueAlbum, wishes: Mapping[str, str | None]
) -> tuple[Fields, tuple[Difference, ...]]:
    """The values that all songs share. ``wishes``: what the person typed; "" leaves a value out."""

    fields = {name: big.fields[name] for name in _SHARED if big.fields.get(name)}
    sheet = {
        "album": clean(cue.title),
        "album artist": clean(cue.performer),
        "date": _valid_date(clean(cue.date)),
        "genre": clean(cue.genre),
    }
    differences: list[Difference] = []
    for request, name in ALBUM_VALUES.items():
        said, here = sheet[name], ", ".join(fields.get(name, ()))
        if request in wishes and wishes[request] is not None:
            typed = clean(wishes[request])
            if typed is None:
                fields.pop(name, None)
                continue
            if len(typed) > _MOST_CHARACTERS:
                raise ValueError(TOO_LONG)
            if name == "date" and _valid_date(typed) is None:
                raise ValueError(BAD_DATE)
            if typed != here:
                fields[name] = (typed,)
        elif said is not None and not here:
            fields[name] = (said,)
        elif said is not None and said.casefold() != here.casefold():
            differences.append(Difference(request, here, said))
    if "disc" not in fields and cue.disc_number is not None:
        total = cue.disc_total if (cue.disc_total or 0) >= cue.disc_number else None
        fields["disc"] = (f"{cue.disc_number}/{total}" if total else str(cue.disc_number),)
    return fields, tuple(differences)


def plan_songs(
    big: ConversionTags,
    cue: CueAlbum,
    audio: AlbumAudio,
    *,
    source: Path,
    source_bytes: int,
    folder: Path,
    library_root: Path,
    settings: UserSettings,
    sessions: SessionSource | None,
    album: Mapping[str, str | None],
    wishes: Mapping[int, SongWish],
) -> SplitPlan:
    """Every song with its tags and its place. Nothing is written or created."""

    shared, differences = album_values(big, cue, album)
    if unknown := sorted(set(wishes) - {song.number for song in cue.songs}):
        raise ValueError(f"The cue sheet has no song {unknown[0]}.")
    from beatneat.ui.messages_tools_split import SPLIT_BEFORE, SPLIT_SONG_FALLBACK

    # The optional song zero does not renumber the disc. Keep the last printed track number.
    total = cue.songs[-1].number
    songs: list[PlannedSong] = []
    names: dict[str, int] = {}
    for song in cue.songs:
        wish = wishes.get(song.number, SongWish())
        title = clean(wish.title) or clean(song.title)
        artist = (
            clean(wish.artist)
            if wish.artist is not None
            else clean(song.performer)
            or clean(cue.performer)
            or clean(", ".join(shared.get("album artist", ())))
        )
        fields = dict(shared)
        if song.number == 0:
            title = title or SPLIT_BEFORE()
        fields["title"] = (title or SPLIT_SONG_FALLBACK(number=song.number),)
        if artist is not None:
            fields["artist"] = (artist,)
        elif wish.artist is None and big.fields.get("artist"):
            fields["artist"] = big.fields["artist"]
        fields["track"] = (f"{song.number}/{total}",)
        proposed = _name_by_the_rules(
            fields,
            folder,
            song_zero=song.number == 0,
            library_root=library_root,
            settings=settings,
            sessions=sessions,
        )
        target = folder / (proposed if wish.file_name is None else wish.file_name.strip())
        songs.append(
            PlannedSong(
                song.number,
                song.start_sample,
                song.end_sample,
                fields,
                target,
                title_proposed=title is None,
                after_pause=song.number in cue.after_pause,
                problem=_problem(target, folder, settings, title, artist),
            )
        )
        names[_key(target)] = names.get(_key(target), 0) + 1
    songs = [
        replace(song, problem=SAME_NAME)
        if song.problem is None and names[_key(song.target)] > 1
        else song
        for song in songs
    ]
    return SplitPlan(
        tuple(songs),
        {
            request: ", ".join(shared.get(name, ())) or None
            for request, name in ALBUM_VALUES.items()
        },
        differences,
        left_behind(big),
        _new_bytes(big, audio, source, source_bytes, len(songs)),
    )


def _key(path: Path) -> str:
    return os.path.normcase(str(path)).casefold()


def _name_by_the_rules(
    fields: Fields,
    folder: Path,
    *,
    song_zero: bool,
    library_root: Path,
    settings: UserSettings,
    sessions: SessionSource | None,
) -> str:
    """Use the usual safe renderer, including its length limits, for the intro too."""

    def text(name: str) -> str | None:
        return ", ".join(fields.get(name, ())) or None

    # Ordinary track numbers start at one. Keep zero in the tags and spell it out in the name.
    template = "00 - {title}.mp3" if song_zero else settings.naming_template
    track, tracks = _parse_position(fields["track"][0])
    disc, discs = _parse_position(fields["disc"][0]) if "disc" in fields else (None, None)
    limits = filename_limits(settings, library_root)
    metadata = with_album_parts(
        sessions,
        NamedSong(
            folder / "song.flac",
            naming_metadata(
                title=text("title"),
                artist=text("artist"),
                album_artist=text("album artist"),
                album=text("album"),
                track_number=track,
                track_total=tracks,
                disc_number=disc,
                disc_total=discs,
            ),
            text("date"),
            text("genre"),
        ),
        template=template,
        library_root=library_root,
        limits=limits,
    )
    return render_relative_media_path(
        template,
        metadata,
        source_suffix=".flac",
        include_disc_when_single=settings.include_disc_when_single,
        limits=limits,
    ).name


def _problem(
    target: Path, folder: Path, settings: UserSettings, title: str | None, artist: str | None
) -> str | None:
    if max(len(title or ""), len(artist or "")) > _MOST_CHARACTERS:
        return TOO_LONG
    if (
        target.parent != folder
        or target.suffix.casefold() != ".flac"
        or not windows_segment_is_safe(target.name, file_name=True)
    ):
        return BAD_NAME
    # The hidden folder of a new file has a longer name than most songs.
    stage = folder / f".convert-{'0' * 32}" / ".audio.flac"
    for path in (target, stage):
        if violations := path_limit_violations(
            path, role="new song", max_path=settings_max_path(settings)
        ):
            return violations[0].summary()
    try:
        _assert_no_reparse_components(folder)
        if path_present(target):
            return TAKEN
    except (MetadataMutationError, OSError) as error:
        return str(error)
    return None


def folder_problem(folder: Path) -> str | None:
    """Why no new file can be made in this folder."""

    return _write_problem(folder) or None


def left_behind(big: ConversionTags) -> tuple[str, ...]:
    """The big file's values that no song gets, in plain names."""

    names = {name for name in big.fields if name not in {*_SHARED, "title", "artist", "track"}}
    names |= {name for name in big.unmapped if name not in _NOT_LEFT}
    if big.musicbrainz is not None and big.musicbrainz.managed_fields():
        names.add("MusicBrainz numbers")
    if big.loudness:
        names.add("loudness values")
    if big.chapters:
        names.add("chapters")
    return tuple(sorted(names, key=str.casefold))


def song_tags(big: ConversionTags, fields: Fields) -> ConversionTags:
    """The tags of one new file: the planned fields and the big file's cover."""

    return ConversionTags(dict(fields), None, big.cover, (), {})


def _new_bytes(
    big: ConversionTags, audio: AlbumAudio, source: Path, source_bytes: int, songs: int
) -> int:
    """At most this much for all new files. A WAV's songs get smaller; how much, nobody knows."""

    sound = (
        round(source_bytes * _FLAC_GROWS)
        if source.suffix.casefold() == ".flac"
        else audio.total_samples * audio.frame_bytes
    )
    cover = len(big.cover.data) if big.cover is not None else 0
    return sound + songs * (_TAGS_BYTES + cover)


__all__ = [
    "ALBUM_VALUES",
    "BAD_DATE",
    "BAD_NAME",
    "SAME_NAME",
    "TAKEN",
    "Difference",
    "PlannedSong",
    "SongWish",
    "SplitPlan",
    "album_values",
    "clean",
    "folder_problem",
    "left_behind",
    "plan_songs",
    "song_tags",
]
