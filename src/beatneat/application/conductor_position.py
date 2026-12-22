"""Find an independent recording position in the tags saved before a Full Auto write."""

import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.credits_audit import snapshot_from_before_state
from beatneat.audio.tag_preservation import TagSnapshot, item_texts
from beatneat.audio.tag_support import parse_position
from beatneat.db.file_transaction_repository import TAG_BEFORE_STATE_KEY
from beatneat.db.models import FileTransactionEventModel
from beatneat.db.undone_applies import newest_apply
from beatneat.domain.metadata import normalize_position
from beatneat.domain.release_identity import canonical_uuid
from beatneat.domain.tag_editor import validate_tag_date


@dataclass(frozen=True, slots=True)
class OriginalPosition:
    album: str
    disc: int | None
    track: int
    disc_total: int | None
    track_total: int | None
    year: str | None = None
    album_id: str | None = None
    group_id: str | None = None
    recording_id: str | None = None
    recording_digest: str | None = None
    track_id: str | None = None

    def agrees_with(self, release: str, group: str | None, recording: str) -> bool:
        """Picard's recording UFID is binary. Its original bytes survive only as a digest."""
        return (
            self.album_id in (None, release)
            and self.group_id in (None, group)
            and self.recording_id in (None, recording)
            and (
                self.recording_digest is None
                or any(
                    self.recording_digest == hashlib.sha256(value.encode("ascii")).hexdigest()
                    for value in (recording, recording.upper())
                )
            )
        )


def edition_year(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        validate_tag_date(value)
    except ValueError:
        return None
    return value[:4]


def _year(snapshot: TagSnapshot) -> str | None:
    # ID3v2.3 stores day/month and time separately. Only TYER carries the year.
    years: set[str | None] = set()
    for item in snapshot.items:
        if item.field != "date" or item.key in ("ID3:TDAT", "ID3:TIME"):
            continue
        texts = item_texts(item.value)
        if not texts:
            return None
        years.update(edition_year(text) for text in texts)
    return next(iter(years)) if len(years) == 1 else None


def _identifiers(snapshot: TagSnapshot) -> dict[str, str]:
    """A malformed or contradictory identifier cannot be treated as an absent tag."""
    identifiers: dict[str, str] = {}
    for item in snapshot.items:
        if item.field not in {
            "musicbrainz:album_id",
            "musicbrainz:release_group_id",
            "musicbrainz:recording_id",
            "musicbrainz:release_track_id",
        }:
            continue
        key = item.field
        if key == "musicbrainz:recording_id" and item.key.startswith("ID3:UFID:"):
            key = "ufid"
            value = json.loads(item.value)
            data = value.get("data") if isinstance(value, dict) else None
            if not isinstance(data, dict) or data.get("size") != 36:
                raise ValueError
            identifier = data.get("sha256")
        else:
            (text,) = item_texts(item.value)
            identifier = canonical_uuid(text)
        if not isinstance(identifier, str) or identifiers.setdefault(key, identifier) != identifier:
            raise ValueError
    return identifiers


def _number(snapshot: TagSnapshot, field: str) -> tuple[int, int | None]:
    """Require one number. A Vorbis total alone can never stand in for the number."""
    items = [item for item in snapshot.items if item.field == field]
    if snapshot.tag_system == "mp4":
        (pair,) = items
        values = json.loads(pair.value)
        if (
            not isinstance(values, list)
            or len(values) != 2
            or any(type(v) is not int for v in values)
        ):
            raise ValueError
        number, total = values[0], values[1] or None
    else:
        if snapshot.tag_system == "vorbis":
            numbers = [
                item for item in items if item.key.upper().endswith(f":{field.upper()}NUMBER")
            ]
        else:
            numbers = items
        (entry,) = numbers
        (text,) = item_texts(entry.value)
        number, total = parse_position(text)
        if len(items) > 1:
            (other,) = [item for item in items if item != entry]
            (separate,) = item_texts(other.value)
            count, extra = parse_position(separate)
            if count is None or extra is not None or total not in (None, count):
                raise ValueError
            total = count
    if number is None or normalize_position(number, total) != (number, total):
        raise ValueError
    return number, total


def position_from_before_state(state: object) -> OriginalPosition | None:
    """Only a wholly absent disc field may be inferred later from a one-disc edition."""
    if not isinstance(state, dict):
        return None
    try:
        snapshot = snapshot_from_before_state(state)
        if (
            snapshot is None
            or snapshot.tag_system not in {"id3", "vorbis", "mp4"}
            or state["omitted"]
            or state["unreadable"]
            or state["item_count"] != len(snapshot.items)
            or state["snapshot_sha256"] != snapshot.digest()
        ):
            return None
        (entry,) = [item for item in snapshot.items if item.field == "album"]
        (album,) = item_texts(entry.value)
        if not album.strip():
            return None
        disc, disc_total = (
            _number(snapshot, "disc")
            if any(item.field == "disc" for item in snapshot.items)
            else (None, None)
        )
        track, track_total = _number(snapshot, "track")
        year = _year(snapshot)
        ids = _identifiers(snapshot)
    except (ValueError, TypeError, RecursionError):
        return None
    return OriginalPosition(
        album,
        disc,
        track,
        disc_total,
        track_total,
        year=year,
        album_id=ids.get("musicbrainz:album_id"),
        group_id=ids.get("musicbrainz:release_group_id"),
        recording_id=ids.get("musicbrainz:recording_id"),
        recording_digest=ids.get("ufid"),
        track_id=ids.get("musicbrainz:release_track_id"),
    )


def original_position(
    session: Session, candidate_id: str, decision_id: str
) -> OriginalPosition | None:
    """Read the verified backup's tag snapshot from this exact Apply's PREPARED event."""
    applied = newest_apply(session, candidate_id)
    if applied is None or applied[1]:
        return None
    event = FileTransactionEventModel
    rows = session.scalars(
        select(event)
        .where(
            event.operation_id == applied[0],
            event.transaction_kind == "file_apply",
            event.manifest_decision_id == decision_id,
            event.event_type == "PREPARED",
        )
        .limit(2)
    ).all()
    if len(rows) != 1:
        return None
    try:
        payload = json.loads(rows[0].payload_document)
    except (ValueError, TypeError, RecursionError):
        return None
    return (
        position_from_before_state(payload.get(TAG_BEFORE_STATE_KEY))
        if isinstance(payload, dict)
        else None
    )
