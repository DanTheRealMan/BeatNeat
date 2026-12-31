"""Why a file the Plex follow-up could not finish still needs you, and what can work (0.9.7).

A sync's attention items (``AutomationService._plex_attention_items``) say, per file, the reason
in plain words, which file, and what to do, and carry ``steps``: the steps that can work, in the
order to offer them. The automatic follow-up keeps them as notes (``AttentionNote`` in memory,
stored as ``PlexAttentionNote``), so the desktop's "Plex wasn't updated" banner, Activity and
``plex.followup.get`` say the same words and offer only steps that can change something:

* an artist difference Plex keeps (``plex_artist_mismatch``) offers **Open in Review** (fix the
  song's artist tags) and **Keep Plex's artist**. Comparing again comes first when it can pass:
  Plex did not answer, refused a request, or the update could not change the album artist, or
  Plex also differs in other tags (``other_fields``; Keep then waits until only the artist
  differs). Once comparing again came back with the same words (``earlier``), it is no longer
  offered;
* a file Plex has not found offers **Check now** (look through the whole Plex music library) and
  the Plex settings; a file Plex lists more than once offers **Synchronize now** once the extra
  item is gone, and an item whose path is another file's the Plex settings;
* any other difference, a cover Plex did not take and a request that failed offer **Synchronize
  now**.

Keeping Plex's artist (``keep_artists``) is a decision about the follow-up only: no file and
nothing in Plex changes, and the sync's own result still lists the difference. It answers the
artist only: if Plex later differs in another tag too, the file needs you again for that tag.
``reopen_artists`` is its Undo. Nothing here reads or writes; ``application/plex_followup``
applies the kept artists to a sync's result and the callers store the document.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Final, cast

from beatneat.application.home_overview import plural
from beatneat.db.plex_followup_repository import (
    FOLLOW_UP_STEPS,
    MAX_KEPT_ARTISTS,
    MAX_OTHER_FIELDS,
    MAX_PENDING_PATHS,
    FollowUpStep,
    PlexAttentionDocument,
    PlexAttentionNote,
    PlexKeptArtist,
)
from beatneat.filesystem.path_identity import library_key


@dataclass(frozen=True, slots=True)
class AttentionNote:
    """Why a file of the follow-up still needs you (``PlexAttentionNote``'s fields, without its
    validation: a sync can name many thousands of files, read on the desktop's GUI thread).
    ``stored`` validates it for the follow-up's document."""

    path: Path
    kind: str
    message: str
    steps: tuple[FollowUpStep, ...] = ()
    plex_artist: str | None = None
    expected_album_artist: str | None = None
    other_fields: tuple[str, ...] = ()

    def stored(self) -> PlexAttentionNote:
        return PlexAttentionNote(
            path=self.path,
            kind=self.kind,
            message=self.message,
            steps=self.steps,
            plex_artist=self.plex_artist,
            expected_album_artist=self.expected_album_artist,
            other_fields=self.other_fields,
        )

    @classmethod
    def of(cls, note: PlexAttentionNote, path: Path | None = None) -> AttentionNote:
        return cls(
            path=path or note.path,
            kind=note.kind,
            message=note.message,
            steps=note.steps,
            plex_artist=note.plex_artist,
            expected_album_artist=note.expected_album_artist,
            other_fields=note.other_fields,
        )


ARTIST_MISMATCH: Final = "plex_artist_mismatch"
NOT_IN_PLEX: Final = "not_in_plex"
# A file Plex lists more than one item for, and a Plex item whose path is not this file's (both
# reported with the status ``not_in_plex``).
SEVERAL_IN_PLEX: Final = "several_plex_items"
OTHER_PLEX_PATH: Final = "other_plex_path"
DIFFERENT: Final = "different"
REQUEST_FAILED: Final = "request_failed"
POSTER_NOT_APPLIED: Final = "poster_not_applied"
ORPHANED_ALBUM_ARTIST: Final = "orphaned_album_artist"

# Why BeatNeat left an artist difference (the reported reason code), in plain words, and whether
# comparing again can pass. Codes stay in the result's ``plex_artist_mismatch`` data only.
_ARTIST_REASONS: Final[dict[str, tuple[str, bool]]] = {
    "mixed_container": (
        "That Plex artist also holds songs tagged with other artists, so BeatNeat leaves it.",
        False,
    ),
    "container_has_unknown_tracks": (
        "That Plex artist also holds songs that are not in your library, so BeatNeat leaves it.",
        False,
    ),
    "container_membership_unavailable": (
        "Plex did not list that artist's songs, so BeatNeat could not check it.",
        True,
    ),
    "not_an_online_agent_match": (
        "Plex did not match that artist online, so there is no match to remove.",
        False,
    ),
    "various_artists_expected": (
        "The tags make it a Various Artists album, which BeatNeat does not move in Plex.",
        False,
    ),
    "various_artists_container": (
        "Plex keeps it under Various Artists, which BeatNeat does not change.",
        False,
    ),
    "album_artist_not_authorized": (
        "That update was not allowed to change the album artist.",
        True,
    ),
    "unmatch_rejected": ("Plex refused to remove its online match.", True),
    "still_unrelated_after_unmatch": (
        "Plex still showed that artist after its online match was removed.",
        False,
    ),
}
_UNKNOWN_ARTIST_REASON: Final = ("BeatNeat left the Plex artist as it is.", False)
ARTIST_STEPS: Final[tuple[FollowUpStep, ...]] = ("review_tags", "keep_plex_artist")
RETRY_STEPS: Final[tuple[FollowUpStep, ...]] = ("synchronize",)
NOT_FOUND_STEPS: Final[tuple[FollowUpStep, ...]] = ("check_now", "plex_settings")
OTHER_PATH_STEPS: Final[tuple[FollowUpStep, ...]] = ("plex_settings", "synchronize")
RETRY_ARTIST_STEPS: Final[tuple[FollowUpStep, ...]] = (*RETRY_STEPS, *ARTIST_STEPS)
# Plex also differs in other tags: compare again first; Keep waits until only the artist differs.
OTHER_FIELDS_ARTIST_STEPS: Final[tuple[FollowUpStep, ...]] = ("synchronize", "review_tags")


def artist_reason(code: object) -> tuple[str, bool]:
    """The plain words for a reported artist-difference reason, and whether a retry can pass."""

    text = str(code or "")
    return _ARTIST_REASONS.get(text.partition(":")[0].strip(), _UNKNOWN_ARTIST_REASON)


def artist_mismatch(
    filename: str,
    plex_artist: object,
    expected: object,
    reason: object,
    other_fields: Sequence[str],
) -> tuple[str, tuple[FollowUpStep, ...]]:
    """One artist difference: the message (which song, the two artists, why it stays, what to
    do) and the steps that can work."""

    words, retry = artist_reason(reason)
    if other_fields:
        return (
            f"Plex lists {filename} under \u201c{plex_artist}\u201d, but its tags say "
            f"\u201c{expected}\u201d. {words} Plex also differs in {field_words(other_fields)}: "
            "synchronize it again, or fix the song's tags in Review."
        ), OTHER_FIELDS_ARTIST_STEPS
    return (
        f"Plex lists {filename} under \u201c{plex_artist}\u201d, but its tags say "
        f"\u201c{expected}\u201d. {words} Fix the song's artist tags in Review, repair the artist "
        "with Plex artist items in Tools, or keep Plex's artist."
    ), (RETRY_ARTIST_STEPS if retry else ARTIST_STEPS)


def field_words(fields: Iterable[str]) -> str:
    """Tag field names in plain words (``album_artist`` is "album artist")."""

    return ", ".join(str(field).replace("_", " ") for field in fields)


def not_found_message(filename: str) -> str:
    return (
        f"Plex has no item for {filename}, even after scanning its folder. Look for it in the "
        "whole Plex music library (Check now); if it is still missing, check the Plex music "
        "library and folder mapping in Settings."
    )


def several_items_message(filename: str) -> str:
    return (
        f"Plex lists more than one item for {filename}, so BeatNeat cannot tell which one to "
        "update. Remove or merge the extra item in Plex, then synchronize it again."
    )


def other_path_message(filename: str) -> str:
    return (
        f"The item Plex returned for {filename} belongs to another file path, so BeatNeat "
        "changed nothing. Check the Plex folder mapping in Settings, then synchronize it again."
    )


def sentence_cut(text: str, limit: int) -> str:
    """``text`` cut to at most ``limit`` characters at the end of a sentence (else of a word,
    with an ellipsis), never in the middle of one."""

    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = max(head.rfind(". "), head.rfind("? "), head.rfind("! "))
    if end > 0:
        return head[: end + 1]
    if head.endswith((".", "?", "!")):
        return head
    space = head[: limit - 1].rfind(" ")
    return (head[:space] if space > 0 else head[: limit - 1]).rstrip(" ,;:") + "\u2026"


def still_different_message(filename: str, fields: str) -> str:
    return (
        f"Plex still differs in {fields} for {filename} after the update was sent and checked "
        "again. Synchronize it again."
    )


# Why Plex does not show an uploaded cover (the cover check's status), in plain words.
_POSTER_WORDS: Final[dict[str, str]] = {
    "poster_missing": "Plex shows no cover",
    "different_image": "Plex shows another image",
    "folder_art_override": "Plex shows the folder's image instead",
}


def poster_not_applied_message(filename: str, status: object) -> str:
    words = _POSTER_WORDS.get(str(status or ""), "Plex does not show the cover")
    return (
        f"{words} for {filename} after the upload. Synchronize it again to upload it once "
        "more, or use the Plex poster repair for its album."
    )


def request_failed_message(detail: str) -> str:
    return detail or "Plex could not complete the update."


UNFINISHED: Final = "unfinished"


def unfinished_note(path: Path) -> AttentionNote:
    """A file of the follow-up whose reason was not kept (an earlier version, a stopped
    update): what is known, and the step that can work."""

    return AttentionNote(
        path=path,
        kind=UNFINISHED,
        message=f"Plex has not finished the earlier update for {path.name}. Synchronize it again.",
        steps=RETRY_STEPS,
    )


def first_reason(items: Sequence[Mapping[str, Any]]) -> str:
    """The first item's message and how many more files need you, to end a sync's Activity
    row with (empty for none)."""

    messages = [str(item.get("message") or "") for item in items if item.get("message")]
    if not messages:
        return ""
    more = len(messages) - 1
    need = "needs" if more == 1 else "need"
    return f" {messages[0]}" + (f" {plural(more, 'more file')} {need} you too." if more else "")


def note_kind(item: Mapping[str, Any]) -> str:
    """The kind of an attention or failure item (``kind``, else from its status)."""

    kind = item.get("kind")
    if isinstance(kind, str) and kind:
        return kind
    status = item.get("status")
    if status == NOT_IN_PLEX:
        return NOT_IN_PLEX
    if status == DIFFERENT:
        return DIFFERENT
    return REQUEST_FAILED


def default_steps(kind: str) -> tuple[FollowUpStep, ...]:
    if kind == ARTIST_MISMATCH:
        return ARTIST_STEPS
    if kind == NOT_IN_PLEX:
        return NOT_FOUND_STEPS
    if kind == OTHER_PLEX_PATH:
        return OTHER_PATH_STEPS
    return RETRY_STEPS


_KIND = re.compile(r"[a-z_]{1,40}")
_STEPS: Final = frozenset(FOLLOW_UP_STEPS)


def note_from_item(item: Mapping[str, Any], path: Path) -> AttentionNote:
    """The follow-up's note for one of a sync's attention or failure items, to the stored
    note's limits (``path`` is one of the follow-up's paths)."""

    kind = note_kind(item)
    if not _KIND.fullmatch(kind):
        kind = REQUEST_FAILED
    listed = item.get("steps")
    steps = tuple(
        dict.fromkeys(
            step
            for step in (listed if isinstance(listed, list | tuple) else default_steps(kind))
            if step in _STEPS
        )
    )[: len(FOLLOW_UP_STEPS)]
    message = str(item.get("message") or "").strip()
    if not message:
        message = (
            not_found_message(path.name)
            if kind == NOT_IN_PLEX
            else request_failed_message("")
            if kind == REQUEST_FAILED
            else still_different_message(path.name, "some tags")
        )
    plex_artist = item.get("plex_artist")
    expected = item.get("expected_album_artist")
    others = item.get("other_fields")
    return AttentionNote(
        path=path,
        kind=kind,
        message=message[:2000],
        steps=cast(tuple[FollowUpStep, ...], steps),
        plex_artist=str(plex_artist)[:500] if plex_artist else None,
        expected_album_artist=str(expected)[:500] if expected else None,
        other_fields=(
            tuple(dict.fromkeys(str(field)[:40] for field in others if field))[:MAX_OTHER_FIELDS]
            if isinstance(others, list | tuple)
            else ()
        ),
    )


def kept_remainder(note: AttentionNote) -> AttentionNote | None:
    """What still needs you once Plex's artist was kept for this file: nothing, or the other
    tags Plex still differs in (Synchronize now)."""

    if not note.other_fields:
        return None
    return AttentionNote(
        path=note.path,
        kind=DIFFERENT,
        message=still_different_message(note.path.name, field_words(note.other_fields)),
        steps=RETRY_STEPS,
    )


def after_same_retry(note: AttentionNote, earlier: AttentionNote | None) -> AttentionNote:
    """An artist difference that came back from comparing again in the same words no longer
    offers to compare again: Review and Keep Plex's artist are what can work."""

    if (
        earlier is None
        or note.kind != ARTIST_MISMATCH
        or "synchronize" not in note.steps
        or earlier.kind != ARTIST_MISMATCH
        or earlier.message != note.message
    ):
        return note
    return replace(note, steps=tuple(step for step in note.steps if step != "synchronize"))


def _artist_key(name: str | None) -> str:
    return " ".join((name or "").split()).casefold()


type KeptIndex = frozenset[tuple[str, str, str]]


def kept_index(kept: Iterable[PlexKeptArtist]) -> KeptIndex:
    """The kept artists by file identity and the two artist names (folded), for ``is_kept``."""

    return frozenset(
        (
            library_key(entry.path),
            _artist_key(entry.plex_artist),
            _artist_key(entry.expected_album_artist),
        )
        for entry in kept
    )


def is_kept(note: AttentionNote, kept: Iterable[PlexKeptArtist] | KeptIndex) -> bool:
    """Whether you kept Plex's artist for this file with the same two artists."""

    if note.kind != ARTIST_MISMATCH or not note.plex_artist or not note.expected_album_artist:
        return False
    index = kept if isinstance(kept, frozenset) else kept_index(kept)
    if not index:
        return False
    return (
        library_key(note.path),
        _artist_key(note.plex_artist),
        _artist_key(note.expected_album_artist),
    ) in index


def can_keep(note: AttentionNote) -> bool:
    """Keep Plex's artist answers an artist difference only when nothing else differs."""

    return (
        note.kind == ARTIST_MISMATCH
        and "keep_plex_artist" in note.steps
        and not note.other_fields
        and bool(note.plex_artist)
        and bool(note.expected_album_artist)
    )


def keep_artists(
    document: PlexAttentionDocument,
    notes: Mapping[Path, AttentionNote],
    paths: Iterable[Path],
    now: datetime,
) -> tuple[PlexAttentionDocument, tuple[Path, ...], dict[Path, str]]:
    """Keep Plex's artist for these files of the follow-up.

    ``notes`` are the follow-up's notes by path. Returns the document (the kept artists added,
    their notes removed), the kept paths and, per path left as it is, why.
    """

    by_key = {library_key(path): note for path, note in notes.items()}
    kept: list[PlexKeptArtist] = []
    skipped: dict[Path, str] = {}
    for path in dict.fromkeys(paths):
        note = by_key.get(library_key(path))
        if note is None:
            skipped[path] = "This file does not wait in the Plex follow-up."
            continue
        if note.kind == ARTIST_MISMATCH and note.other_fields:
            skipped[path] = (
                f"Plex also differs in {field_words(note.other_fields)} for this file: "
                "synchronize it first."
            )
            continue
        if not can_keep(note):
            skipped[path] = "Plex does not list this file under another artist."
            continue
        kept.append(
            PlexKeptArtist(
                path=note.path,
                plex_artist=str(note.plex_artist),
                expected_album_artist=str(note.expected_album_artist),
                message=note.message,
                kept_at=now,
            )
        )
    done = {library_key(entry.path) for entry in kept}
    earlier = tuple(entry for entry in document.kept if library_key(entry.path) not in done)
    updated = document.model_copy(
        update={
            "notes": tuple(note for note in document.notes if library_key(note.path) not in done),
            "kept": (*earlier, *kept)[-MAX_KEPT_ARTISTS:],
        }
    )
    return updated, tuple(entry.path for entry in kept), skipped


def reopen_artists(
    document: PlexAttentionDocument, paths: Iterable[Path]
) -> tuple[PlexAttentionDocument, tuple[AttentionNote, ...]]:
    """Undo of Keep Plex's artist: forget the kept artists of these files and give back their
    notes, so the follow-up asks about them again."""

    wanted = {library_key(path) for path in paths}
    reopened = tuple(
        AttentionNote(
            path=entry.path,
            kind=ARTIST_MISMATCH,
            message=entry.message,
            steps=ARTIST_STEPS,
            plex_artist=entry.plex_artist,
            expected_album_artist=entry.expected_album_artist,
        )
        for entry in document.kept
        if library_key(entry.path) in wanted
    )
    again = {library_key(note.path) for note in reopened}
    updated = document.model_copy(
        update={
            "kept": tuple(entry for entry in document.kept if library_key(entry.path) not in again),
            "notes": (
                *(note for note in document.notes if library_key(note.path) not in again),
                *(note.stored() for note in reopened),
            ),
        }
    )
    return updated, reopened


def replace_notes(
    document: PlexAttentionDocument,
    compared: Iterable[Path],
    notes: Mapping[Path, AttentionNote],
) -> PlexAttentionDocument:
    """After a sync of ``compared``: their earlier notes go and ``notes`` (the files that still
    need you) take their place. Kept artists stay as they are."""

    replaced = {library_key(path) for path in compared} | {library_key(path) for path in notes}
    earlier = tuple(note for note in document.notes if library_key(note.path) not in replaced)
    added = tuple(note.stored() for note in notes.values())
    return document.model_copy(update={"notes": (*earlier, *added)[-MAX_PENDING_PATHS:]})


def notes_for(
    document: PlexAttentionDocument | None, paths: Iterable[Path]
) -> dict[Path, AttentionNote]:
    """The stored notes of these paths (by their library identity), keyed by the given paths."""

    if document is None:
        return {}
    by_key = {library_key(note.path): note for note in document.notes}
    found: dict[Path, AttentionNote] = {}
    for path in paths:
        note = by_key.get(library_key(path))
        if note is not None:
            found[path] = AttentionNote.of(note, path)
    return found


# At most this many notes are stored with the desktop's follow-up (``plex.followup.get`` lists
# at most 1,000): the files only a person can settle first. A file without a stored note shows
# what is known after a restart (``unfinished_note``) and can be compared again.
MAX_STORED_NOTES: Final = 2_000
_RETRY: Final = frozenset({"synchronize", "check_now"})


def stored_notes(
    notes: Mapping[Path, AttentionNote], paths: Iterable[Path], limit: int = MAX_STORED_NOTES
) -> tuple[PlexAttentionNote, ...]:
    """The notes of these paths, validated for the follow-up's document: at most ``limit``,
    those only a person can settle first (a note that is not valid is left out)."""

    found = [(path, note) for path in paths if (note := notes.get(path)) is not None]
    found.sort(key=lambda entry: bool(_RETRY.intersection(entry[1].steps)))
    stored: list[PlexAttentionNote] = []
    for path, note in found:
        if len(stored) >= limit:
            break
        try:
            stored.append((note if note.path == path else replace(note, path=path)).stored())
        except ValueError:
            continue
    return tuple(stored)
