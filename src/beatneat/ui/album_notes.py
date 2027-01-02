"""Display Rename and Apply folder notes without changing their English records."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace

from beatneat.application.album_name_parts import RENAME_LIMIT, AlbumYear, KeptAlbumFolder
from beatneat.application.folder_image_owners import RecoveredCover
from beatneat.application.folder_rest_plan import StayingFiles
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.messages_inbox_run import INBOX_RUN_AWAY
from beatneat.ui.system_error_words import plain_words

_RELEASE_NOTES = {
    "too_long": words.JOINALBUM_LONG_EDITION,
    "path_limit": words.JOINALBUM_PATH_LIMIT,
    "disputed": words.JOINALBUM_DISPUTED,
}
# A Rename's Undo that several files stopped, and one that stopped at a file (0.9.12).
_UNDO_ALSO = re.compile(
    r"(?P<first>.+) Undo would also stop at (?P<n>[0-9,]+) more files?: (?P<files>.+)\."
)
_UNDO_STOPPED = re.compile(
    r'Nothing was undone\. "(?P<file>[^"]+)" could not get its earlier name back\. (?P<reason>.+)'
)


def year_note(value: AlbumYear) -> str:
    if not viewing_draft():
        return value.message
    if value.release_note:
        note = _RELEASE_NOTES[value.release_note]()
        if value.another is not None or value.folders > 1 or value.dated_songs:
            return f"{year_note(replace(value, release_note=''))} {note}"
        return f'"{value.album}" — {note}'
    if value.folders > 1:
        return words.JOINALBUM_SPLIT(album=value.album, count=value.folders)
    if value.another is not None:
        omitted = {
            ("year",): words.JOINALBUM_OMIT_YEAR,
            ("genre",): words.JOINALBUM_OMIT_GENRE,
            ("edition",): words.JOINALBUM_OMIT_EDITION,
            ("release type",): words.JOINALBUM_OMIT_TYPE,
            ("year", "genre"): words.JOINALBUM_OMIT_BOTH,
        }.get(value.left_out)
        if omitted is None and set(value.left_out) & {"edition", "release type"}:
            omitted = words.JOINALBUM_OMIT_DETAILS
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
    if not viewing_draft() or document.get("folder_notice"):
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
            note = document.get("release_note", "")
            if not isinstance(note, str) or (note and note not in _RELEASE_NOTES):
                return original
            value = AlbumYear(album, year, songs, dated, another, tuple(omitted), folders, note)
            if original == value.message:
                return year_note(value)
    return original


def full_auto_album_notes(document: object) -> tuple[str, ...]:
    """The run supplies one note per album, for the confirmation and the activity feed."""
    if not isinstance(document, dict):
        return ()
    notes = document.get("album_years")
    warnings = document.get("folder_image_notes")
    return tuple(
        year_document_note(note)
        for note in (notes if isinstance(notes, list) else ())
        if isinstance(note, dict)
        and (note.get("release_note") or note.get("deferred_folder") or note.get("folder_notice"))
        and isinstance(note.get("message"), str)
    ) + tuple(
        warning
        for warning in (warnings if isinstance(warnings, list) else ())
        if isinstance(warning, str)
    )


def recovered_cover_note(value: RecoveredCover) -> str:
    if not viewing_draft():
        return value.message
    note = words.JOINALBUM_COPY(songs=value.songs, folder=value.folder, picture=value.picture)
    if value.original_folder and value.moved_back:
        note += " " + words.JOINALBUM_MOVED_BACK(folder=value.original_folder)
    elif value.original_folder:
        note += " " + words.JOINALBUM_COPY_ORIGINAL(folder=value.original_folder)
    return note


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
    if detail == INBOX_RUN_AWAY.text:
        return INBOX_RUN_AWAY()
    for message in (
        words.RENAME_UNDO_OCCUPIED,
        words.RENAME_UNDO_CHANGED,
        words.RENAME_UNDO_BACKUP,
    ):
        before, after = message.text.split("{file}")
        file = detail[len(before) : -len(after)]
        if detail.startswith(before) and detail.endswith(after) and '"' not in file:
            return message(file=file)
    if also := _UNDO_ALSO.fullmatch(detail):
        others = words.RENAME_UNDO_ALSO(n=int(also["n"].replace(",", "")), files=also["files"])
        return f"{rename_failure(also['first'])} {others}"
    if stopped := _UNDO_STOPPED.fullmatch(detail):
        back = words.RENAME_UNDO_STOPPED(file=stopped["file"])
        return f"{back} {plain_words(stopped['reason'])}"
    recovery = words.RENAME_RECOVERY
    if detail == recovery.text or detail.startswith(recovery.text + " "):
        return recovery() + detail[len(recovery.text) :]
    for message in (
        words.JOINALBUM_CHANGED,
        words.JOINALBUM_RESTORED,
        words.RENAME_UNDO_TWICE,
        words.RENAME_UNDO_UNFINISHED,
    ):
        if detail == message.text:
            return message()
    match = re.match(r"These ([1-9][0-9]{0,2}) ", detail)
    if match and words.JOINALBUM_TOO_LARGE.text.format(count=match[1]) == detail:
        return words.JOINALBUM_TOO_LARGE(count=int(match[1]))
    return detail
