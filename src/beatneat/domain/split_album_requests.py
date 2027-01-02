"""What the operations that split an album in one file are asked (0.9.13)."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_ALBUM_SONGS: Final = 99
_Text = Field(default=None, max_length=1_000)


class SplitAlbumFindRequest(BaseModel):
    """``folder``: only the files in it. None: the whole Library."""

    model_config = ConfigDict(extra="forbid")

    folder: Path | None = None


class SplitAlbumValues(BaseModel):
    """What every song gets. None keeps what BeatNeat proposes; "" leaves the value out."""

    model_config = ConfigDict(extra="forbid")

    album: str | None = _Text
    album_artist: str | None = _Text
    date: str | None = Field(default=None, max_length=32)
    genre: str | None = _Text


class SplitAlbumSong(BaseModel):
    """What the person typed for one song. None keeps what BeatNeat proposes."""

    model_config = ConfigDict(extra="forbid")

    number: int = Field(ge=0, le=MAX_ALBUM_SONGS)
    title: str | None = _Text
    artist: str | None = _Text
    file_name: str | None = Field(default=None, max_length=255)


class SplitAlbumPreviewRequest(BaseModel):
    """``sheet`` and ``encoding``: another cue sheet and other letters than BeatNeat took."""

    model_config = ConfigDict(extra="forbid")

    path: Path
    sheet: str | None = Field(default=None, max_length=300)
    encoding: str | None = Field(default=None, max_length=20)
    folder: Path | None = None
    album: SplitAlbumValues = Field(default_factory=SplitAlbumValues)
    songs: tuple[SplitAlbumSong, ...] = Field(default=(), max_length=MAX_ALBUM_SONGS + 1)
    separate_intro: bool = False
    move_original: bool = False

    @model_validator(mode="after")
    def _each_song_once(self) -> SplitAlbumPreviewRequest:
        numbers = [song.number for song in self.songs]
        if len(set(numbers)) != len(numbers):
            raise ValueError("Name each song once.")
        return self


class SplitAlbumExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=64, max_length=64)


class SplitAlbumUndoRequest(BaseModel):
    """``run_id``: the ``split_run_id`` of the write, or the id of its run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1, max_length=64)


__all__ = [
    "MAX_ALBUM_SONGS",
    "SplitAlbumExecuteRequest",
    "SplitAlbumFindRequest",
    "SplitAlbumPreviewRequest",
    "SplitAlbumSong",
    "SplitAlbumUndoRequest",
    "SplitAlbumValues",
]
