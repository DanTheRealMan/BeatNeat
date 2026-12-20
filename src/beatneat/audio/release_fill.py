"""Dispatch an in-place release fill to the same verified native writers as Apply."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.tag_preservation import TagSnapshot, WriteScope
from beatneat.domain.tag_editor import TagPatch

if TYPE_CHECKING:
    from beatneat.domain.sort_names import SortNames

type Native = Literal["id3", "mp4", "vorbis", "apev2"]


def _values(patch: TagPatch) -> tuple[str | None, SortNames | None]:
    if not patch.release_fill:
        raise ID3WriteError("Choose an approved release before filling missing tags.")
    fields = {key: value[0] for key, value in patch.fields}
    disc = fields.pop("disc_title", None)
    if not fields:
        return disc, None
    from beatneat.domain.sort_names import SortNames

    return disc, SortNames(
        artist_sort=fields.get("artist_sort"), album_artist_sort=fields.get("album_artist_sort")
    )


def fill_scope(patch: TagPatch) -> WriteScope:
    disc, sorts = _values(patch)
    fields = sorts.fields() if sorts else frozenset()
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
    if fields := scope.fields - DISC_TITLE_FIELDS:
        from beatneat.audio.sort_names import require_empty_sort_fields

        if extension == ".ape":
            raise ID3WriteError("Filling sort names is not supported for this format.")
        require_empty_sort_fields(before, fields)


def require_empty_id3_fill(path: Path, fields: frozenset[str]) -> None:
    """An MPEG file may keep personal names in another tag beside its ID3 frames."""
    from beatneat.audio.disc_titles import DISC_TITLE_FIELDS, require_empty_id3_disc_title

    if fields & DISC_TITLE_FIELDS:
        require_empty_id3_disc_title(path)
    if sorts := fields - DISC_TITLE_FIELDS:
        from beatneat.audio.sort_names import require_empty_id3_sort_fields

        require_empty_id3_sort_fields(path, sorts)


def write_fill(tags: Any, patch: TagPatch, *, kind: Native) -> None:
    disc, sorts = _values(patch)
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
    disc, sorts = _values(patch)
    if disc is not None:
        from beatneat.audio.disc_titles import require_disc_title_written

        require_disc_title_written(tags, disc, kind=native)
    if sorts is not None:
        from beatneat.audio.sort_names import require_sort_names_written

        if native == "apev2":
            raise ID3WriteError("Cannot verify sort names in this format.")
        require_sort_names_written(tags, sorts, kind=native)
