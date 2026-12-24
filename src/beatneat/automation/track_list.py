"""Paste a track list (0.9.8): ``library.tags.track_list.preview``.

The person selects the songs of one album in Library and pastes its track list (or an AI app
sends the parsed ``entries``). ``domain/track_list.py`` reads the text and pairs each line with
a song; the person's own ``matches`` win. Each paired song gets ordinary tag-editor actions:
the line's title, track number, disc and artist, the track total of its disc and the album
details typed once (``album_fields``, whose disc wins over a line's). The exact preview, its
confirmation (spent by ``library.tags.apply``), the backup, the verification and the Undo are the
tag editor's own; nothing here writes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.tag_editor import SetTag, TagAction
from beatneat.domain.track_list import (
    TrackListPreviewRequest,
    TrackListSong,
    match_track_list,
    positions,
    song_disc,
    track_total,
    track_totals,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

TRACK_LIST_PREVIEW: Final = "library.tags.track_list.preview"


def preview_track_list(
    service: AutomationService, request: TrackListPreviewRequest
) -> dict[str, Any]:
    """Pair the list with the selected songs and preview the tags it proposes (see the module)."""

    parsed = request.parsed()
    entries = parsed.entries
    with service.session_factory() as session:
        records = InventoryRepository(session).get_by_ids(
            [track.inventory_id for track in request.tracks]
        )
    songs: list[TrackListSong] = []
    for track in request.tracks:
        record = records.get(track.inventory_id)
        if record is None or str(record.path) != track.path:
            raise ValueError("Choose available scanned songs with their exact Library ID and path.")
        songs.append(
            TrackListSong(
                inventory_id=record.id,
                path=track.path,
                track_number=record.track_number,
                duration_seconds=record.duration_seconds,
                title=record.title,
                disc_number=record.disc_number,
            )
        )
    pairs = match_track_list(
        entries, songs, {choice.inventory_id: choice.line for choice in request.matches}
    )
    numbers = positions(entries)
    totals = track_totals(entries)
    album = request.album_fields.values() if request.album_fields is not None else {}
    fields = set(request.fields)
    lengths = {song.inventory_id: song.duration_seconds for song in songs}
    edits: list[TagEditTrack] = []
    for pair, song in zip(pairs, songs, strict=True):
        if pair.line is None:
            continue
        entry = entries[pair.line - 1]
        actions: list[TagAction] = []
        if "title" in fields:
            actions.append(SetTag(field="title", value=entry.title))
        if "artist" in fields and entry.artist is not None:
            actions.append(SetTag(field="artist", value=entry.artist))
        if "track_number" in fields:
            actions.append(SetTag(field="track_number", value=str(numbers[pair.line - 1])))
        if "track_total" in fields:
            actions.append(SetTag(field="track_total", value=str(totals[pair.line - 1])))
        if "disc_number" in fields and entry.disc is not None and "disc_number" not in album:
            actions.append(SetTag(field="disc_number", value=str(entry.disc)))
        actions.extend(SetTag(field=field, value=value) for field, value in album.items())
        if actions:
            edits.append(
                TagEditTrack(inventory_id=song.inventory_id, path=song.path, actions=tuple(actions))
            )
    used = {pair.line for pair in pairs if pair.line is not None}
    document: dict[str, Any] = {
        "entries": [
            {
                "line": line,
                "position": numbers[line - 1],
                "track_total": totals[line - 1],
                **entry.model_dump(mode="json"),
            }
            for line, entry in enumerate(entries, start=1)
        ],
        "artist_first": parsed.artist_first,
        "skipped_lines": list(parsed.skipped_lines),
        # One total for a one-disc list; with several discs each entry has its own.
        "track_total": track_total(entries),
        "pairs": [
            {
                **pair.document(),
                "path": song.path,
                "disc": song_disc(song),
                "file_length_seconds": lengths[song.inventory_id],
            }
            for pair, song in zip(pairs, songs, strict=True)
        ],
        "paired_count": len(used),
        "unpaired_lines": [line for line in range(1, len(entries) + 1) if line not in used],
    }
    if edits:
        preview = TagEditorOperations(service).preview_tracks(
            edits, source="track_list", navidrome_write_now=request.navidrome_write_now
        )
    else:
        # Nothing to preview, but the same settings rule applies.
        TagEditorOperations(service)._settings("track_list", len(request.tracks))
        preview = {
            "status": "no_changes",
            "write_count": 0,
            "items": [],
            "refusals": [],
            "unchanged": [],
        }
    return {**preview, **document, "selection_count": len(request.tracks)}


__all__ = ["TRACK_LIST_PREVIEW", "preview_track_list"]
