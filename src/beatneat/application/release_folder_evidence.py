"""Read only the recording and the exact release saved with each Review approval.

The candidate's edition column is a country and status. The short edition comment
lives on the release in the recording document. A newer run may disagree, so a
missing entry here cannot fall back to another recording or a later run.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import batched
from typing import Final

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.db.compressed_text import decode
from beatneat.db.undone_applies import undone_candidates
from beatneat.domain.identification import carries_exact_values
from beatneat.domain.release_identity import canonical_uuid
from beatneat.domain.release_names import ReleaseNames, release_names


@dataclass(frozen=True, slots=True)
class ApprovedRelease:
    album: str
    artist: str | None
    labels: ReleaseNames
    decision_id: str = ""

    def matches_album(self, album: str | None) -> bool:
        """A kept or corrected artist credit does not change the approved album."""

        return bool(album) and self.album.casefold() == (album or "").casefold()


# A Rename withdraws a waiting approval. Ask only about applied decisions then.
# Keep the outer join. No result on the newest decision must mean no evidence.
_DECISIONS: Final = text("""
    SELECT d.inventory_record_id, d.proposed_album, c.album_artist,
           d.provider_recording_id, d.provider_release_id, p.payload,
           d.candidate_id, c.status, d.id, d.provider
    FROM review_decisions AS d
    JOIN inventory_records AS i ON i.id = d.inventory_record_id
    JOIN identification_candidates AS c ON c.id = d.candidate_id AND c.inventory_record_id = i.id
    LEFT JOIN provider_results AS p
      ON p.identification_run_id = c.identification_run_id
     AND p.provider = 'musicbrainz' AND p.result_kind = 'recording'
     AND p.external_id = c.provider_recording_id
     AND c.provider_recording_id = d.provider_recording_id
     AND c.provider_release_id = d.provider_release_id
     AND c.provider = d.provider AND c.album = d.proposed_album
    WHERE d.inventory_record_id IN :ids AND d.decision = 'approved'
      AND (c.status = 'applied' OR
           (:waiting AND i.review_state = 'approved' AND c.status = 'selected'
            AND c.identification_run_id = i.current_identification_run_id))
    ORDER BY d.sequence DESC
""").bindparams(bindparam("ids", expanding=True))


def _recorded(
    recording: str | None,
    release: str | None,
    payload: str | bytes | None,
) -> ReleaseNames | None:
    release = canonical_uuid(release)
    recording = canonical_uuid(recording)
    if payload is None or recording is None or release is None:
        return None
    try:
        document = json.loads(decode(payload))
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(document, dict) or canonical_uuid(document.get("recording_id")) != recording:
        return None
    entries = document.get("releases")
    if not isinstance(entries, list):
        return None
    found = [
        entry
        for entry in entries
        if isinstance(entry, dict) and canonical_uuid(entry.get("release_id")) == release
    ]
    return release_names(release, found[0]) if len(found) == 1 else None


_DISPLAYED = text("""
    SELECT c.album, c.album_artist, c.provider_recording_id, c.provider_release_id, p.payload
    FROM identification_candidates AS c
    JOIN inventory_records AS i ON i.id = c.inventory_record_id
      AND i.current_identification_run_id = c.identification_run_id
    JOIN provider_results AS p ON p.identification_run_id = c.identification_run_id
      AND p.provider = 'musicbrainz' AND p.result_kind = 'recording'
      AND p.external_id = c.provider_recording_id
    WHERE c.id = :candidate AND i.id = :record AND c.status = 'proposed'
""")


def displayed_release(session: Session, record: int, candidate: str) -> ApprovedRelease | None:
    """What this proposal alone would contribute if approved. Preview only."""

    rows = session.execute(_DISPLAYED, {"candidate": candidate, "record": record}).all()
    if len(rows) != 1:
        return None
    title, artist, recording, release, payload = rows[0]
    labels = _recorded(recording, release, payload)
    return ApprovedRelease(title, artist, labels) if title and labels else None


def read_approved_releases(
    session: Session,
    ids: Iterable[int],
    readings: dict[int, ApprovedRelease | None],
    *,
    rename: bool,
    exact_values: set[int] | None = None,
) -> None:
    """Read each song once in a naming plan, only when the pattern asks for a release."""

    for group in batched((key for key in ids if key not in readings), 900):
        rows = session.execute(_DECISIONS, {"ids": group, "waiting": not rename}).all()
        reverted = undone_candidates(
            session, [row.candidate_id for row in rows if row.status == "applied"]
        )
        for (
            key,
            title,
            artist,
            recording,
            release,
            payload,
            candidate,
            _,
            decision,
            provider,
        ) in rows:
            if key in readings or candidate in reverted:
                continue
            # Fill can explain an exact-value approval even without a recorded release.
            # This flag grants no authority and cannot revive an older decision.
            if exact_values is not None and carries_exact_values(provider):
                exact_values.add(key)
            labels = _recorded(recording, release, payload)
            readings[key] = (
                ApprovedRelease(title, artist, labels, decision) if title and labels else None
            )
        for key in group:
            readings.setdefault(key, None)
