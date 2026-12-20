"""Display Rename and Apply folder notes without changing their English records."""

from __future__ import annotations

import re
from collections.abc import Mapping

from beatneat.application.album_name_parts import RENAME_LIMIT, AlbumYear, KeptAlbumFolder
from beatneat.application.folder_rest_plan import StayingFiles
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as words


def year_note(value: AlbumYear) -> str:
    if not viewing_draft():
        return value.message
    if value.folders > 1:
        return words.JOINALBUM_SPLIT(album=value.album, count=value.folders)
    if value.another is not None:
        omitted = {
            ("year",): words.JOINALBUM_OMIT_YEAR,
            ("genre",): words.JOINALBUM_OMIT_GENRE,
            ("year", "genre"): words.JOINALBUM_OMIT_BOTH,
        }.get(value.left_out)
        return value.message if omitted is None else omitted(album=value.another)
    if value.year is None:
        return value.message
    return words.JOINALBUM_YEAR(
        album=value.album,
        year=value.year,
        count=value.songs,
        total=value.dated_songs,
        stated_year=value.year,
    )


def year_document_note(document: Mapping[str, object]) -> str:
    """Preserve unfamiliar server notes, even when the structured fields look familiar."""

    original = str(document["message"])
    if not viewing_draft():
        return original
    match document:
        case {
            "album": str() as album,
            "year": (str() | None) as year,
            "songs": int() as songs,
            "dated_songs": int() as dated,
            "another_album": (str() | None) as another,
            "left_out": list() as omitted,
            "folders": int() as folders,
        } if all(type(n) is int and 0 <= n <= 2**63 - 1 for n in (songs, dated, folders)) and all(
            isinstance(key, str) for key in omitted
        ):
            value = AlbumYear(album, year, songs, dated, another, tuple(omitted), folders)
            if original == value.message:
                return year_note(value)
    return original


def kept_folder_note(value: KeptAlbumFolder) -> str:
    if value.held or not viewing_draft():
        return value.message
    if value.unscanned:
        return words.JOINALBUM_UNSCANNED(album=value.album, n=value.unscanned)
    if value.others:
        return words.JOINALBUM_OTHERS(album=value.album, n=value.others)
    if value.songs > RENAME_LIMIT:
        return words.JOINALBUM_LIMIT(album=value.album, count=value.songs, total=RENAME_LIMIT)
    if value.selected < value.songs:
        return words.JOINALBUM_PARTIAL(album=value.album, count=value.selected, total=value.songs)
    return words.JOINALBUM_BLOCKED(album=value.album)


def staying_files_note(value: StayingFiles) -> str:
    if value.reason or not viewing_draft():
        return value.message
    count = len(value.names)
    names = ", ".join(value.names[:3])
    if count > 3:
        names = words.JOINALBUM_REMAINING(names=names, count=count - 3)
    return words.JOINALBUM_STAYING(n=count, folder=value.folder.name, names=names)


def rename_failure(detail: str) -> str:
    """Only translate the complete, recognized detail from the Rename worker."""

    if not viewing_draft():
        return detail
    for message in (words.JOINALBUM_CHANGED, words.JOINALBUM_RESTORED):
        if detail == message.text:
            return message()
    match = re.match(r"These ([1-9][0-9]{0,2}) ", detail)
    if match and words.JOINALBUM_TOO_LARGE.text.format(count=match[1]) == detail:
        return words.JOINALBUM_TOO_LARGE(count=int(match[1]))
    return detail
