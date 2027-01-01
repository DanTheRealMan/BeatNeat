"""Read the saved release and run only Full Auto's album checks, without making a decision."""

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from beatneat.application.metadata_comparison import (
    metadata_change_proposed,
    metadata_values_differ,
)
from beatneat.application.plex_check import misfile_verdict
from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_identity import candidate_release_entry, release_type
from beatneat.application.release_policy import (
    HITS_COMPILATION_LEAD_MARKER,
    VA_ORIGINAL_MARKER,
    album_dates_in_evidence,
    soundtrack_source_predates_album,
)
from beatneat.automation.service import (
    _full_auto_disputed_album_year,
    _full_auto_release_proof,
    _same_release_year,
    _va_original_tags_equal_release,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import IdentificationRunModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.automatic_album_guards import compilation_album_reasons
from beatneat.domain.why import WhyDocument

MAX_SONGS = 24


@dataclass(frozen=True, slots=True)
class Song:
    title: str
    artist: str
    current: str
    current_credit: str
    album: str = ""
    credit: str = ""
    reason: str = ""
    outcome: str = ""
    flag: bool | None = None
    evidence: WhyDocument | None = None


def read_songs(
    factory: SessionFactory, selection: tuple[tuple[int, Path], ...], settings: UserSettings
) -> tuple[Song, ...]:
    if not 1 <= len(selection) <= MAX_SONGS or len(set(selection)) != len(selection):
        raise ValueError
    with factory() as session:
        return tuple(_song(session, key, path, settings) for key, path in selection)


def _song(session: Session, key: int, path: Path, settings: UserSettings) -> Song:
    record = session.get(InventoryRecordModel, key)
    if record is None or Path(record.path) != path:
        raise ValueError
    title = record.title or record.filename
    artist = record.artist or ""
    current = record.album or ""
    owner = record.album_artist or ""
    unknown = Song(title, artist, current, owner)
    run_id = record.current_identification_run_id
    run = session.get(IdentificationRunModel, run_id) if run_id else None
    if (
        run is None
        or run.status != "completed"
        or run.inventory_record_id != key
        or run.fingerprint_id != record.current_fingerprint_id
        or run.source_size_bytes != record.size_bytes
        or run.source_modified_time_ns != record.modified_time_ns
    ):
        return unknown

    reviews = IdentificationReviewRepository(session)
    queue = reviews.get_queue_item(path)
    candidates = reviews.list_current_candidates(path, limit=256)
    if not candidates:
        return unknown
    # Review can promote a different release from the same recording. Never substitute
    # another candidate when the Review winner isn't in this bounded read.
    top = candidates[0]
    winner = top.id if queue is None else queue.top_candidate_id
    choice = next((c for c in candidates if c.id == winner), None)
    if choice is None or choice.status not in ("proposed", "selected") or not choice.album:
        return unknown
    album = choice.album
    credit = choice.album_artist or ""
    summary = choice.query_summary.casefold()
    original = (
        VA_ORIGINAL_MARKER in summary and HITS_COMPILATION_LEAD_MARKER.casefold() not in summary
    )
    types = release_type(candidate_release_entry(session, choice.id))
    reason = "original" if original else "leading"
    if choice.status == "selected":
        reason = "approved"
    flag = (
        misfile_verdict(
            artist=choice.artist,
            album_artist=credit,
            plex_artist="Various Artists",
            various_original=original,
            similarity=0,
            va_originals_correct=settings.plex_check_va_originals_correct,
            va_tag_authority=settings.plex_various_artists_tag_authority,
        ).misfiled
        if credit
        else None
    )

    changes = metadata_values_differ(current, album)
    blocked = settings.full_auto_hold_compilation_albums and compilation_album_reasons(
        album=album,
        album_artist=(credit or choice.artist) if changes else owner,
        release_types=types,
        proven_original=original,
    )
    if choice.status == "selected":
        outcome = "approval"
    elif blocked:
        outcome = "compilation"
    elif (
        current
        and not metadata_change_proposed(record.title, top.title, title=True)
        and not metadata_change_proposed(record.artist, top.artist, credit=True)
        and not metadata_change_proposed(current, top.album)
        and _same_release_year(record.date, top.original_release_date or top.release_date)
    ):
        outcome = "same"
    elif settings.full_auto_verify_va_originals and any(
        _va_original_tags_equal_release(record, c) for c in (choice, top)
    ):
        outcome = "verify"
    else:
        proof = _full_auto_release_proof(
            choice,
            current_album=current,
            current_album_artist=owner,
            current_date=record.date,
            confident_fields=settings.full_auto_moderate_evidence
            in ("apply_confident_fields", "skip"),
            policy=album_choice_policy(settings),
        )
        dossier = reviews.get_dossier(choice.id)
        dates = album_dates_in_evidence(
            tuple(
                item.summary or ""
                for item in dossier.evidence
                if item.kind in {"release_chronology", "original_album_web_search"}
            )
            if dossier
            else ()
        )
        if soundtrack_source_predates_album(
            source_album=current,
            source_date=record.date,
            album=album,
            album_dates=(choice.original_release_date or choice.release_date, *dates),
        ):
            outcome = "earlier"
        elif proof is None or (
            proof == "album" and changes and not _full_auto_disputed_album_year(choice)
        ):
            outcome = "review"
        else:
            outcome = "change" if changes else "same"
    return Song(
        title,
        artist,
        current,
        owner,
        album,
        credit,
        reason,
        outcome,
        flag,
        reviews.why_document(choice.id),
    )
