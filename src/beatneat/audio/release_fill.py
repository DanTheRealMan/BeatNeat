"""Dispatch an in-place release fill to the same verified native writers as Apply."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from beatneat.audio.classical_credits import apply_credit, credit_key, require_credit_written
from beatneat.audio.conductor import apply_conductor, conductor_key, require_conductor_written
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.song_artists import artist_list_key, verify_filled_artists, write_song_artists
from beatneat.audio.tag_preservation import TagSnapshot, WriteScope
from beatneat.domain.tag_editor import TagPatch

if TYPE_CHECKING:
    from beatneat.domain.sort_names import SortNames

type Native = Literal["id3", "mp4", "vorbis", "apev2"]
_CREDITS = ("orchestra", "soloists")


def _credits(patch: TagPatch) -> dict[str, tuple[str, ...]]:
    """The orchestra and soloist values of a release fill, each a complete ordered list."""
    return {name: values for name, values in patch.fields if name in _CREDITS}


def _values(patch: TagPatch) -> tuple[str | None, SortNames | None, tuple[str, ...], str | None]:
    if not patch.release_fill:
        raise ID3WriteError("Choose an approved release before filling missing tags.")
    values = dict(patch.fields)
    artists = values.pop("song_artists", ())
    for name in _CREDITS:
        values.pop(name, None)
    fields = {key: value[0] for key, value in values.items()}
    disc = fields.pop("disc_title", None)
    conductor = fields.pop("conductor", None)
    if not fields:
        return disc, None, artists, conductor
    from beatneat.domain.sort_names import SortNames

    return (
        disc,
        SortNames(
            artist_sort=fields.get("artist_sort"), album_artist_sort=fields.get("album_artist_sort")
        ),
        artists,
        conductor,
    )


def fill_scope(patch: TagPatch) -> WriteScope:
    disc, sorts, artists, conductor = _values(patch)
    fields = sorts.fields() if sorts else frozenset()
    if conductor:
        fields = fields | {"conductor"}
    fields = fields | frozenset(_credits(patch))
    if artists:
        fields = fields | {"song_artists"}
    if disc is not None:
        from beatneat.audio.disc_titles import DISC_TITLE_FIELDS

        fields = fields | DISC_TITLE_FIELDS
    return WriteScope(fields, "release_fill", keep_malformed=True)


def require_empty_fill_fields(suffix: str, scope: WriteScope, before: TagSnapshot) -> None:
    from beatneat.audio.disc_titles import DISC_TITLE_FIELDS, require_empty_disc_title

    extension = suffix.casefold()
    if extension not in {".mp3", ".mp2", ".m4a", ".mp4", ".flac", ".ogg", ".opus", ".ape"}:
        raise ID3WriteError("Filling missing release tags is not supported for this format.")
    if scope.fields & DISC_TITLE_FIELDS:
        require_empty_disc_title(before)
    if "song_artists" in scope.fields and (
        extension == ".ape" or any(artist_list_key(item.key) for item in before.items)
    ):
        raise ID3WriteError("Separate song artists need an empty, supported native field.")
    if "conductor" in scope.fields and (
        extension == ".ape" or any(conductor_key(item.key) for item in before.items)
    ):
        raise ID3WriteError("A conductor needs an empty, supported native field.")
    for role in _CREDITS:
        if role in scope.fields and (
            extension == ".ape" or any(credit_key(role, item.key) for item in before.items)
        ):
            raise ID3WriteError("These credits need an empty, supported native field.")
    if fields := scope.fields - DISC_TITLE_FIELDS - {"song_artists", "conductor", *_CREDITS}:
        from beatneat.audio.sort_names import require_empty_sort_fields

        if extension == ".ape":
            raise ID3WriteError("Filling sort names is not supported for this format.")
        require_empty_sort_fields(before, fields)


def require_empty_id3_fill(path: Path, fields: frozenset[str]) -> None:
    """An MPEG file may keep personal names in another tag beside its ID3 frames."""
    from beatneat.audio.disc_titles import DISC_TITLE_FIELDS, require_empty_id3_disc_title

    if fields & DISC_TITLE_FIELDS:
        require_empty_id3_disc_title(path)
    if sorts := fields - DISC_TITLE_FIELDS - {"song_artists", "conductor", *_CREDITS}:
        from beatneat.audio.sort_names import require_empty_id3_sort_fields

        require_empty_id3_sort_fields(path, sorts)


def write_fill(tags: Any, patch: TagPatch, *, kind: Native) -> None:
    disc, sorts, artists, conductor = _values(patch)
    if conductor:
        if kind == "apev2":
            raise ID3WriteError("Cannot fill a conductor in this format.")
        apply_conductor(tags, conductor, kind=kind)
    for role, credit in _credits(patch).items():
        if kind == "apev2":
            raise ID3WriteError("Cannot fill these credits in this format.")
        apply_credit(tags, role, credit, kind=kind)
    if artists:
        write_song_artists(tags, artists, kind=kind, fill=True)
    if disc is not None:
        from beatneat.audio.disc_titles import apply_disc_title

        apply_disc_title(tags, disc, kind=kind)
    if sorts is not None:
        from beatneat.audio.sort_names import apply_sort_names

        if kind == "apev2":
            raise ID3WriteError("Filling sort names is not supported for this format.")
        apply_sort_names(tags, sorts, kind=kind)


def verify_fill(tags: Any, patch: TagPatch, *, kind: str) -> None:
    if kind not in ("id3", "mp4", "vorbis", "apev2"):
        raise ID3WriteError("Cannot verify a release fill in this format.")
    native = cast(Native, kind)
    disc, sorts, artists, conductor = _values(patch)
    if conductor:
        require_conductor_written(tags, conductor, kind=kind)
    for role, credit in _credits(patch).items():
        require_credit_written(tags, role, credit, kind=kind)
    if artists:
        verify_filled_artists(tags, artists, kind=kind)
    if disc is not None:
        from beatneat.audio.disc_titles import require_disc_title_written

        require_disc_title_written(tags, disc, kind=native)
    if sorts is not None:
        from beatneat.audio.sort_names import require_sort_names_written

        if native == "apev2":
            raise ID3WriteError("Cannot verify sort names in this format.")
        require_sort_names_written(tags, sorts, kind=native)
