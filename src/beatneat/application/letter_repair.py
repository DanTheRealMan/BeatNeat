"""Evidence for one proposed song in Review, from the song's own saved research."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.field_policies import evidence_of, policies_of
from beatneat.application.metadata_comparison import with_plain_punctuation
from beatneat.audio.formats import media_format_for_path
from beatneat.config import UserSettings
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    ProviderResultModel,
)
from beatneat.db.repositories import InventoryRecord
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionRecord
from beatneat.db.reviewer_decision_repository import active_intent_exists, active_reject_exists
from beatneat.domain.field_policies import decide
from beatneat.domain.garbled_letters import (
    LETTER_FIELDS,
    LetterField,
    proven_letters,
    scan_spelling,
)
from beatneat.domain.identification import carries_exact_values
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.release_identity import canonical_uuid
from beatneat.domain.tag_editor import TagChange

NEEDS_RESEARCH = "Choose a current Review proposal with saved MusicBrainz research for this song."
UNSUPPORTED = "Fixing garbled letters is not supported for this file format."
NO_REPAIR = "The saved research proves no change to the letters in the unlocked fields."
RESEARCH_PROVIDERS = frozenset({"acoustid+musicbrainz", "musicbrainz-deep-research"})
LETTER_FORMATS = frozenset({"mp3", "mp2", "mp4", "flac", "ogg", "opus"})


@dataclass(frozen=True, slots=True)
class LetterRepair:
    """The immutable basis of a preview. A fresh plan must still agree when confirmed."""

    candidate_id: str
    run_id: str
    fingerprint_id: int
    result_id: str
    payload_digest: str
    recording_id: str
    release_id: str | None
    keep: tuple[LetterField, ...]
    changes: tuple[TagChange, ...]


def _research(
    session: Session, record: InventoryRecord, candidate: IdentificationCandidateModel
) -> tuple[IdentificationRunModel, ProviderResultModel]:
    if (
        record.review_state != ReviewState.REQUIRED
        or record.recording_check_pending
        or candidate.inventory_record_id != record.id
        or candidate.status != "proposed"
        or candidate.provider not in RESEARCH_PROVIDERS
        or not candidate.identification_run_id
        or not canonical_uuid(candidate.provider_recording_id)
    ):
        raise ValueError(NEEDS_RESEARCH)
    if session.scalar(
        select(
            active_intent_exists(record.id)
            | active_reject_exists(record.id, candidate.provider_release_id)
        )
    ):
        raise ValueError("A reviewer decision protects this song or excludes this release.")
    run = session.get(IdentificationRunModel, candidate.identification_run_id)
    if (
        run is None
        or run.inventory_record_id != record.id
        or run.status != "completed"
        or run.fingerprint_id != record.current_fingerprint_id
        or (run.source_size_bytes, run.source_modified_time_ns)
        != (record.size_bytes, record.modified_time_ns)
        or not IdentificationWorkRepository(session).identification_run_is_current(run.id)
    ):
        raise ValueError(NEEDS_RESEARCH)
    result = session.scalar(
        select(ProviderResultModel).where(
            ProviderResultModel.identification_run_id == run.id,
            ProviderResultModel.provider == "musicbrainz",
            ProviderResultModel.result_kind == "recording",
            ProviderResultModel.external_id == candidate.provider_recording_id,
        )
    )
    if result is None:
        raise ValueError(NEEDS_RESEARCH)
    return run, result


def _spellings(result: ProviderResultModel, release_id: str | None) -> dict[str, object]:
    try:
        facts = json.loads(result.payload)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError(NEEDS_RESEARCH) from exc
    if not isinstance(facts, dict) or facts.get("recording_id") != result.external_id:
        raise ValueError(NEEDS_RESEARCH)
    values = {"title": facts.get("title"), "artist": facts.get("artist_credit")}
    releases = facts.get("releases")
    if canonical_uuid(release_id) and isinstance(releases, list):
        matches = [
            item
            for item in releases
            if isinstance(item, dict) and item.get("release_id") == release_id
        ]
        if len(matches) == 1:
            values.update(
                album=matches[0].get("title"), album_artist=matches[0].get("artist_credit")
            )
    return values


def plan_letter_repair(
    session: Session,
    record: InventoryRecord,
    candidate_id: str,
    settings: UserSettings,
    *,
    keep: tuple[LetterField, ...] = (),
) -> LetterRepair:
    """Use only untouched recording/release facts that the selected proposal also names."""
    media = media_format_for_path(record.path)
    if media is None or media.key not in LETTER_FORMATS:
        raise ValueError(UNSUPPORTED)
    candidate = session.get(IdentificationCandidateModel, candidate_id)
    if candidate is None:
        raise ValueError(NEEDS_RESEARCH)
    run, result = _research(session, record, candidate)
    current: dict[str, str | None] = {name: getattr(record, name) for name in LETTER_FIELDS}
    previous = IdentificationReviewRepository(session).get_latest_decision(record.path)
    changes = proven_changes(current, candidate, result, previous, settings, keep=keep)
    return LetterRepair(
        candidate_id,
        run.id,
        run.fingerprint_id,
        result.id,
        hashlib.sha256(result.payload.encode("utf-8")).hexdigest(),
        result.external_id,
        candidate.provider_release_id,
        keep,
        changes,
    )


def proven_changes(
    current: dict[str, str | None],
    candidate: IdentificationCandidateModel,
    result: ProviderResultModel,
    previous: ReviewDecisionRecord | None,
    settings: UserSettings,
    *,
    keep: tuple[LetterField, ...] = (),
) -> tuple[TagChange, ...]:
    """The same spelling, policy and manual Keep checks for the queue and preview."""
    spellings = _spellings(result, candidate.provider_release_id)
    proposed: dict[str, str | None] = {name: getattr(candidate, name) for name in LETTER_FIELDS}
    # The normal identification proposal leaves album artist empty for most releases.
    # Only the unique release with that proposal's ID can supply it. Never substitute
    # the recording artist, or override an explicit, different proposed credit.
    credit = spellings.get("album_artist")
    if proposed["album_artist"] is None and isinstance(credit, str):
        proposed["album_artist"] = credit
    plain = settings.research_punctuation == "plain"
    policy = decide(
        policies_of(settings),
        current,
        proposed,
        evidence_of(candidate),
        differs=lambda before, after: before != after,
        companions=False,
    )
    locked = set(keep) | policy.kept_fields
    if previous and previous.decision == "approved" and previous.origin == "manual":
        if previous.keep_current_text_fields is None or carries_exact_values(previous.provider):
            raise ValueError(NO_REPAIR)
        locked.update(previous.keep_current_text_fields)
        locked.update(previous.kept_release_values)

    changes: list[TagChange] = []
    for name in LETTER_FIELDS:
        before = current[name]
        expected = spellings.get(name)
        if (
            name in locked
            or not before
            or not isinstance(expected, str)
            or proposed[name] != expected
        ):
            continue
        if name == "album_artist" and (
            not spellings.get("album")
            or spellings["album"] != proposed["album"]
            or (
                current["album"] != proposed["album"]
                and (
                    not plain
                    or current["album"]
                    != with_plain_punctuation(current["album"], proposed["album"])
                )
                and not any(c.field == "album" for c in changes)
            )
        ):
            continue
        source = scan_spelling(before)
        if proven_letters(source, expected):
            after = (
                with_plain_punctuation(before, expected)
                if plain and name in ("album", "title")
                else expected
            )
            if after and after != before:
                changes.append(TagChange(name, (source,), (after,)))
    if not changes:
        raise ValueError(NO_REPAIR)
    return tuple(changes)
