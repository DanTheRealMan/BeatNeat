"""Read-only album evidence shared by Review, Albums and the cover tool."""

from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.album_index import album_tracks, is_compilation_album, read_album_index
from beatneat.application.cover_facts import current_facts
from beatneat.application.mixed_covers import cover_decisions
from beatneat.domain.cover_facts import PictureFact, picture_groups


def album_covers(factory: sessionmaker[Session], key: str) -> dict[str, Any]:
    """Group current facts only. Keep the exact rendition on every track."""
    entry = read_album_index(factory).by_key.get(key)
    if entry is None:
        raise ValueError("Choose an album from the Library.")
    ids = entry.record_ids
    tracks = album_tracks(factory, ids)
    facts = current_facts(factory, set(ids))
    with factory() as session:
        reviewed, kept = cover_decisions(session, ids)
    pictures: list[PictureFact] = []
    songs: dict[str, list[dict[str, Any]]] = {}
    missing: list[dict[str, Any]] = []
    complete = len(tracks) == len(ids)
    for track in tracks:
        record = track.record_id
        fact = facts.get(record)
        song: dict[str, Any] = {
            "record_id": record,
            "path": track.path,
            "title": track.title,
            "kept": record in kept,
            "reviewed": record in reviewed,
            "status": fact.status if fact else "unchecked",
        }
        if fact is None or fact.picture is None:
            missing.append(song)
            if fact is None or fact.status != "no_picture":
                complete = False
            continue
        pictures.append(fact.picture)
        sha, _, width, height, size = fact.picture
        song.update(sha256=sha, width=width, height=height, bytes=size)
        songs.setdefault(sha, []).append(song)

    return {
        "read_only": True,
        "key": key,
        "album": entry.title,
        "album_artist": entry.owner,
        "compilation": is_compilation_album(entry.owner),
        "complete": complete,
        "tracks": len(ids),
        "covers": grouped_covers(pictures, songs),
        "without_picture": missing,
    }


def grouped_covers(
    pictures: list[PictureFact], songs: dict[str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """One tile per picture, always bound to its largest audited rendition."""
    covers = []
    for group in picture_groups(pictures):
        largest = max(group, key=lambda r: (r.pixels, r.byte_count))
        covers.append(
            {
                "sha256": largest.sha256,
                "width": largest.width,
                "height": largest.height,
                "bytes": largest.byte_count,
                "source_path": songs[largest.sha256][0]["path"],
                "songs": [song for item in group for song in songs[item.sha256]],
            }
        )
    return covers
