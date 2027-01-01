"""What Undo asks after Review's Apply, for one song or several (0.9.10: in plain words, one row
per file with its name, what it holds now and what it goes back to)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from beatneat.application.activity_feed import field_changes
from beatneat.db.activity_repository import ActivityRepository
from beatneat.db.engine import SessionFactory
from beatneat.domain.release_identity import FIELD_LABELS, MusicBrainzTags
from beatneat.ui import review_messages as words
from beatneat.ui.path_words import path_end
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec


def _identifier_rows(document: str, track: str, target: str) -> tuple[ChangeRow, ...]:
    """Mirror Apply's set/removed groups. A journal does not promise the former IDs."""
    try:
        manifest = json.loads(json.loads(document)["manifest_document"])
        managed = manifest["managed_values"]
        if not isinstance(managed, dict) or "musicbrainz" not in managed:
            return ()
        fields = MusicBrainzTags.from_document(managed["musicbrainz"]).document()
    except (TypeError, ValueError, KeyError, RecursionError):
        return ()
    rows = []
    for present, action in ((True, "Set"), (False, "Removed")):
        names = [FIELD_LABELS[key] for key, ids in fields.items() if bool(ids) == present]
        if names:
            rows.append(
                ChangeRow(
                    track,
                    "MusicBrainz identifiers",
                    f"{action}: {', '.join(names)}",
                    words.ACTIVITY_BACKUP_TAGS(),
                    target,
                    kind="tags",
                    file=target,
                )
            )
    return tuple(rows)


def recorded_undo_rows(
    factory: SessionFactory | None, operations: Sequence[str]
) -> dict[str, tuple[ChangeRow, ...]]:
    """Only the exact writes in the preview. Missing snapshots keep the file-level question."""
    if not factory or not operations:
        return {}
    with factory() as session:
        repository = ActivityRepository(session)
        facts = repository.file_write_facts(operations)
        documents = repository.prepared_payloads(operations)
    result: dict[str, tuple[ChangeRow, ...]] = {}
    for operation, fact in facts.items():
        if not fact.target:
            continue
        document = documents.get(operation, "")
        changes = field_changes(document)
        title = next((c.after for c in changes if c.field == "title"), fact.title)
        track = " · ".join(filter(None, (title, path_end(fact.target))))
        rows = tuple(
            ChangeRow(
                track,
                change.label,
                change.after or words.ACTIVITY_TRACK_NONE(),
                change.before or words.ACTIVITY_TRACK_NONE(),
                fact.target,
                kind="tags",
                file=fact.target,
            )
            for change in changes
        ) + _identifier_rows(document, track, fact.target)
        if rows:
            result[operation] = rows
    return result


def apply_undo_question(
    songs: Sequence[tuple[Path, Path]],
    *,
    factory: SessionFactory | None = None,
    operations: Sequence[str] = (),
    pictures: Sequence[Path] = (),
    playlists: Sequence[Path] = (),
    lyrics: Sequence[Path] = (),
    covers: bool = False,
    tag_edit: bool = False,
    notes: Sequence[str] = (),
) -> WriteConfirmationSpec:
    """``songs``: each file as (where it is now, where it goes back to), in the order they are
    put back. ``pictures`` and ``lyrics``: files this Apply made. ``notes``: what else happens."""

    count = len(songs)

    def row(path: Path, field: str, before: str | None, after: str, whole: str = "") -> ChangeRow:
        return ChangeRow(path_end(path), field, before, after, whole or str(path), kind="tags")

    rows = [
        row(
            now,
            words.REVIEW_UNDO_SONG(),
            words.ACTIVITY_EDITED_TAGS() if tag_edit else words.ACTIVITY_BATCH_REVIEW(),
            words.ACTIVITY_UNDO_ORIGINAL_FILE()
            if now == then
            else words.REVIEW_UNDO_MOVES(path=path_end(then)),
            str(now) if now == then else f"{now} → {then}",
        )
        for now, then in songs
    ]
    if operations:
        values = recorded_undo_rows(factory, operations)
        expanded: list[ChangeRow] = []
        for operation, fallback, (now, then) in zip(operations, rows, songs, strict=True):
            details = values.get(operation, ())
            if not details or now != then:
                expanded.append(fallback)
            expanded.extend(details)
        rows = expanded
    rows.extend(
        row(path, words.REVIEW_UNDO_PICTURE(), words.REVIEW_UNDO_MADE(), words.REVIEW_UNDO_GOES())
        for path in pictures
    )
    rows.extend(
        row(path, words.REVIEW_UNDO_LYRICS(), words.REVIEW_UNDO_MADE(), words.REVIEW_UNDO_GOES())
        for path in lyrics
    )
    rows.extend(
        row(
            path,
            words.REVIEW_UNDO_PLAYLIST(),
            words.ACTIVITY_BATCH_REVIEW(),
            words.REVIEW_UNDO_PLAYLIST_BACK(),
        )
        for path in playlists
    )
    return WriteConfirmationSpec(
        title=words.LIBRARY_EDIT_UNDO_TITLE()
        if tag_edit
        else (words.REVIEW_UNDO_TITLE if count == 1 else words.ACTIVITY_BATCH_REVIEW_TITLE)(),
        summary=words.LIBRARY_EDIT_UNDO_SUMMARY()
        if tag_edit
        else words.REVIEW_UNDO_SUMMARY(n=count),
        rows=tuple(rows),
        steps=(
            words.LIBRARY_EDIT_UNDO_CHECK() if tag_edit else words.ACTIVITY_BATCH_CHECK_REVIEW(),
            *((words.REVIEW_UNDO_COVERS(),) if covers else ()),
            words.REVIEW_UNDO_BACK(),
            *notes,
            words.REVIEW_UNDO_STOP(),
            words.REVIEW_UNDO_RECORD(),
        ),
        confirm_label=words.ACTIVITY_BATCH_CONFIRM(n=count),
        unchanged=(words.REVIEW_UNDO_SAME(),),
        reversibility=words.LIBRARY_EDIT_UNDO_AGAIN() if tag_edit else words.REVIEW_UNDO_AGAIN(),
        item_heading=words.ACTIVITY_FILE_FIELD(),
    )


__all__ = ["apply_undo_question"]
