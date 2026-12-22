"""Disc titles for an approved release. All evidence comes from saved research."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.album_completeness import complete_tracklist
from beatneat.application.metadata_comparison import with_file_spelling
from beatneat.application.mutation_plan import MutationManifest
from beatneat.application.release_fill import ALBUM_CHANGED, DISC_CHANGED, TRACK_CHANGED
from beatneat.application.release_identity import musicbrainz_id
from beatneat.application.release_policy import AlbumTitleSource, original_album_display_title
from beatneat.audio.disc_titles import (
    ape_disc_title_occupied,
    disc_title_occupied,
    native_disc_title,
    supports_disc_title,
)
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.media import inspect_media
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.audio.tag_preservation import capture
from beatneat.config import UserSettings
from beatneat.db.models import (
    IdentificationCandidateModel,
    ProviderCacheEntryModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import InventoryRecord
from beatneat.db.review_repository import ReviewDecisionRecord
from beatneat.domain.album_title import album_title_key
from beatneat.domain.disc_titles import DiscTitlePlan, valid_disc_title
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.http import ProviderHttpError, ProviderResponseError
from beatneat.providers.musicbrainz import (
    MusicBrainzRelease,
    musicbrainz_web_service_base,
    official_edition_page_keys,
)
from beatneat.providers.musicbrainz_tracklists import (
    exact_edition_cache_key,
    release_tracklist_cache_key,
)


def refresh_researched_disc_title(
    gateway: object,
    proposals: tuple[CandidateProposal, ...],
    *,
    is_cancelled: Callable[[], bool] | None,
) -> None:
    """Research may update one saved page for the leading release. Apply never does."""

    refresh = getattr(gateway, "refresh_disc_title_page", None)
    if not proposals or not callable(refresh):
        return
    lead = proposals[0]
    if (
        lead.release_disc_total == 1
        or not lead.provider_recording_id
        or not lead.provider_release_id
        or not lead.release_group_id
    ):
        return
    try:
        refresh(lead.release_group_id, lead.provider_release_id, is_cancelled=is_cancelled)
    except (ProviderHttpError, ProviderResponseError, ValueError):
        # Optional evidence never changes the proposal or fails an otherwise complete search.
        return


def _saved_editions(
    session: Session, release: str, group: str | None, mirror_url: str | None
) -> Iterator[dict[str, Any]]:
    """Read only pages for this group or complete track lists keyed by this release."""

    pages = official_edition_page_keys(group) if group is not None else ()
    keys = {
        key
        for url in (mirror_url, None)
        for cache_key in (release_tracklist_cache_key, exact_edition_cache_key)
        if (key := cache_key(musicbrainz_web_service_base(url), release))
    }
    cache = ProviderCacheEntryModel
    rows = session.execute(
        select(cache.cache_key, cache.payload).where(
            cache.provider == "musicbrainz",
            cache.cache_key.in_([*keys, *pages]),
            or_(cache.expires_at.is_(None), cache.expires_at > datetime.now(UTC)),
        )
    )
    for key, raw in rows:
        if release not in raw:
            continue
        try:
            entry = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(entry, dict):
            continue
        editions = [entry] if key in keys else entry.get("releases")
        if isinstance(editions, list):
            for edition in editions:
                if isinstance(edition, dict) and edition.get("id") == release:
                    yield edition


def _album(value: object) -> str:
    return " ".join(value.split()).casefold() if isinstance(value, str) else ""


def _named_medium(
    raw: dict[str, Any],
    *,
    release: str,
    group: str | None,
    recording: str,
    disc: int,
    track: int,
    disc_total: int | None,
    track_total: int | None,
    album: str,
    title_source: AlbumTitleSource,
    plain_punctuation: bool,
    check_single_disc: bool = False,
) -> DiscTitlePlan:
    # Research may use a fallback edition or a title match for track numbers.
    # Neither can identify a disc for a tag. Require one explicit release position.
    missing = DiscTitlePlan("incomplete")
    mismatch = DiscTitlePlan("mismatch")
    try:
        album_tracks = complete_tracklist(raw, release)
    except (ValueError, OverflowError):
        # Malformed provider numbers cannot identify a title or block an unrelated edit.
        return missing
    if album_tracks is None:
        return missing
    raw_group = raw.get("release-group")
    if group and isinstance(raw_group, dict) and raw_group.get("id") != group:
        return mismatch
    media = raw["media"]
    if len(media) < 2 and not check_single_disc:
        return DiscTitlePlan("single_disc")
    if disc_total is not None and disc_total != len(media):
        return mismatch
    # Manual edits retain the release IDs but can replace both the candidate album
    # and the approved album. Recreate the proposal from the independent saved page.
    group_title = raw_group.get("title") if isinstance(raw_group, dict) else None
    if not isinstance(raw.get("title"), str) or (
        group_title is not None and (not isinstance(group_title, str) or len(group_title) > 500)
    ):
        return missing
    edition = MusicBrainzRelease(
        release_id=release,
        title=album_tracks.title,
        date=album_tracks.date,
        country=None,
        status=None,
        release_group_id=group,
        release_group_title=group_title,
        release_group_first_release_date=None,
        secondary_types=(),
    )
    proposed = original_album_display_title(edition, source=title_source)
    written = with_file_spelling(album, proposed, plain_punctuation=plain_punctuation)
    if _album(written) != _album(album):
        return mismatch
    for key, expected in (("media-count", len(media)), ("track-count", len(album_tracks.tracks))):
        if key in raw and (type(raw[key]) is not int or raw[key] != expected):
            return missing
    named = None
    for index, medium in enumerate(media, start=1):
        position = medium.get("position")
        tracks = medium["tracks"]
        count = medium.get("track-count")
        if (
            type(position) is not int
            or position != index
            or type(count) is not int
            or count != len(tracks)
            or type(medium.get("track-offset", 0)) is not int
            or medium.get("track-offset", 0) != 0
        ):
            return missing
        for number, song in enumerate(tracks, start=1):
            if type(song.get("position")) is not int or song["position"] != number:
                return missing
        if position == disc:
            if track_total is not None and count != track_total:
                return mismatch
            named = medium.get("title")
    if any(musicbrainz_id(t.recording_id) is None for t in album_tracks.tracks):
        return missing
    locations = [
        (song.disc, song.position) for song in album_tracks.tracks if song.recording_id == recording
    ]
    if locations != [(disc, track)]:
        return mismatch
    if not isinstance(named, str) or not valid_disc_title(named):
        return DiscTitlePlan("untitled")
    return DiscTitlePlan("ready", named, release)


def confirmed_position(
    session: Session,
    candidate: IdentificationCandidateModel,
    decision_id: str,
    settings: UserSettings,
    *,
    require_single_disc: bool = False,
) -> bool:
    """Match the song's pre-Apply position to one recording, even on an untitled disc."""
    from beatneat.application.conductor_position import edition_year, original_position

    release = musicbrainz_id(candidate.provider_release_id)
    recording = musicbrainz_id(candidate.provider_recording_id)
    if not release or not recording:
        return False
    # The finished file can confirm that nothing changed after Apply, but its new tags
    # cannot prove that Full Auto chose the right performance in the first place.
    group = musicbrainz_id(candidate.release_group_id)
    source = original_position(session, candidate.id, decision_id)
    if (
        source is None
        or not source.agrees_with(release, group, recording)
        or _album(source.album) != _album(candidate.album)
        or source.track != candidate.release_track_number
        or (
            source.disc_total is not None
            and candidate.release_disc_total not in (None, source.disc_total)
        )
        or (
            source.track_total is not None
            and candidate.release_track_total not in (None, source.track_total)
        )
    ):
        return False
    # A missing disc means disc one only when the complete edition proves there is just one.
    single = require_single_disc or source.disc is None or candidate.release_disc_number is None
    if single:
        if (
            source.disc not in (None, 1)
            or candidate.release_disc_number not in (None, 1)
            or source.disc_total not in (None, 1)
            or candidate.release_disc_total not in (None, 1)
        ):
            return False
    elif source.disc != candidate.release_disc_number:
        return False
    disc = source.disc or 1
    checked = False
    for raw in _saved_editions(session, release, group, settings.musicbrainz_mirror_url):
        plan = _named_medium(
            raw,
            release=release,
            group=group,
            recording=recording,
            disc_total=1 if single else source.disc_total or candidate.release_disc_total,
            track_total=source.track_total or candidate.release_track_total,
            disc=disc,
            track=source.track,
            album=source.album,
            title_source=settings.album_title_source,
            plain_punctuation=settings.research_punctuation == "plain",
            check_single_disc=True,
        )
        if plan.status == "mismatch":
            return False
        if plan.status not in ("ready", "untitled"):
            continue
        complete = True
        if not source.album_id:
            # An original-release date from the group could identify a different performance.
            dates = [date for date in (candidate.release_date, raw.get("date")) if date]
            if not source.year or any(edition_year(date) != source.year for date in dates):
                return False
            complete = bool(dates)
        if source.track_id:
            # A shortened edition page omits track IDs. Require a full page with this
            # slot's ID and reject contradictory evidence from any other saved page.
            item = raw["media"][disc - 1]["tracks"][source.track - 1]
            if "id" not in item:
                continue
            if musicbrainz_id(item.get("id")) != source.track_id:
                return False
        checked |= complete
    return checked


def _disc_slot(source: Path) -> DiscTitlePlan | str | None:
    """Return an occupied slot's single native value, a refusal or an empty slot."""
    if not supports_disc_title(source):
        return DiscTitlePlan("unsupported")
    try:
        if source.suffix.casefold() in {".mp3", ".mp2"}:
            if ape_disc_title_occupied(source):
                return DiscTitlePlan("protected")
            with source.open("rb") as stream:
                header = stream.read(4)
            if header.startswith(b"ID3") and header not in {b"ID3\x03", b"ID3\x04"}:
                return DiscTitlePlan("unsupported")
        snapshot = capture(source)
        if disc_title_occupied(snapshot):
            return native_disc_title(snapshot) or DiscTitlePlan("protected")
    except (OSError, ValueError, ID3WriteError):
        return DiscTitlePlan("unsupported")
    return None


def plan_disc_title(
    session: Session,
    decision: ReviewDecisionRecord | ReviewDecisionModel,
    source: Path,
    *,
    disc: int | None,
    track: int | None,
    album: str | None,
    mirror_url: str | None = None,
    title_source: AlbumTitleSource = "release_title",
    plain_punctuation: bool = True,
) -> DiscTitlePlan:
    """Return the exact addition or a visible reason to leave the title alone."""

    slot = _disc_slot(source)
    if slot is not None:
        if isinstance(slot, DiscTitlePlan) and slot.status == "unsupported":
            return slot
        return DiscTitlePlan("present")
    return _release_title(
        session,
        decision,
        disc=disc,
        track=track,
        album=album,
        mirror_url=mirror_url,
        title_source=title_source,
        plain_punctuation=plain_punctuation,
    )


def _release_title(
    session: Session,
    decision: ReviewDecisionRecord | ReviewDecisionModel,
    *,
    disc: int | None,
    track: int | None,
    album: str | None,
    mirror_url: str | None,
    title_source: AlbumTitleSource,
    plain_punctuation: bool,
) -> DiscTitlePlan:
    release = musicbrainz_id(decision.provider_release_id)
    recording = musicbrainz_id(decision.provider_recording_id)
    if decision.decision != "approved" or release is None or recording is None:
        return DiscTitlePlan("needs_research")
    candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
    if candidate is None:
        return DiscTitlePlan("needs_research")
    if (
        candidate.inventory_record_id != decision.inventory_record_id
        or musicbrainz_id(candidate.provider_release_id) != release
        or musicbrainz_id(candidate.provider_recording_id) != recording
        or album is None
        or not _album(album)
        or _album(decision.proposed_album) != _album(album)
        or type(disc) is not int
        or type(track) is not int
        or (disc, track) != (candidate.release_disc_number, candidate.release_track_number)
    ):
        return DiscTitlePlan("mismatch")
    group = musicbrainz_id(candidate.release_group_id)
    plans = {
        _named_medium(
            raw,
            release=release,
            group=group,
            recording=recording,
            disc_total=candidate.release_disc_total,
            track_total=candidate.release_track_total,
            disc=disc,
            track=track,
            album=album,
            title_source=title_source,
            plain_punctuation=plain_punctuation,
        )
        for raw in _saved_editions(session, release, group, mirror_url)
    }
    if len(plans) > 1:
        plans.discard(DiscTitlePlan("incomplete"))
    if len(plans) > 1:
        return DiscTitlePlan("mismatch")
    return next(iter(plans), DiscTitlePlan("needs_research"))


def apply_disc_title_plan(
    session_factory: sessionmaker[Session],
    settings: UserSettings,
    decision: ReviewDecisionRecord,
    source: Path,
    *,
    disc: int | None,
    track: int | None,
    album: str | None,
    album_locked: bool,
) -> DiscTitlePlan | None:
    if not settings.fill_missing_disc_titles:
        return None
    slot = _disc_slot(source)
    previous = None
    if isinstance(slot, str):
        media = inspect_media(source)
        if media.status == "error":
            return DiscTitlePlan("protected")
        before = media.metadata
        same_album = album_title_key(before.album) == album_title_key(album)
        if before.disc_number == disc:
            if same_album or album_locked:
                return DiscTitlePlan("present")
            ids = read_musicbrainz_identifiers(source)
            if ids is None:
                return DiscTitlePlan("protected")
            if ids.album_id == (decision.provider_release_id,):
                return DiscTitlePlan("present")
        previous = slot
    elif slot is not None and slot.status == "protected":
        return slot
    with session_factory() as session:
        candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
        if (
            candidate is None
            or not decision.provider_release_id
            or not decision.provider_recording_id
            or candidate.release_disc_total == 1
        ):
            return DiscTitlePlan("needs_research", previous=previous) if previous else None
        # An ordinary release with no hint of multiple discs needs no question.
        multiple = (candidate.release_disc_total or 0) > 1 or (
            candidate.release_disc_number or 0
        ) > 1
        if album_locked:
            return DiscTitlePlan("mismatch", previous=previous) if multiple or previous else None
        if isinstance(slot, DiscTitlePlan):
            return slot if multiple else None
        plan = _release_title(
            session,
            decision,
            disc=disc,
            track=track,
            album=album,
            mirror_url=settings.musicbrainz_mirror_url,
            title_source=settings.album_title_source,
            plain_punctuation=settings.research_punctuation == "plain",
        )
        if previous:
            return replace(plan, previous=previous)
        if plan.status == "single_disc":
            return None
        if not multiple and plan.status not in {"ready", "untitled"}:
            return None
        return plan


def finished_disc_title(
    session: Session,
    settings: UserSettings,
    record: InventoryRecord,
    decision: ReviewDecisionModel,
    *,
    include_details: bool = False,
) -> tuple[str | None, str]:
    """The caller has selected the last applied approval for the matching album."""

    if record.id != decision.inventory_record_id:
        return None, "needs research first"
    if not supports_disc_title(record.path):
        return None, "not supported"
    # The APEv2 guard deliberately treats an unreadable tag as possibly occupied.
    # Establish readability before translating that protection into a reason for Fill.
    observed = inspect_media(record.path)
    if observed.status == "error":
        return None, "The file can't be read now."
    plan = plan_disc_title(
        session,
        decision,
        record.path,
        disc=record.disc_number,
        track=record.track_number,
        album=record.album,
        mirror_url=settings.musicbrainz_mirror_url,
        title_source=settings.album_title_source,
        plain_punctuation=settings.research_punctuation == "plain",
    )
    if plan.title is None:
        if include_details and plan.status == "mismatch":
            candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
            if _album(record.album) != _album(decision.proposed_album):
                return None, ALBUM_CHANGED
            if (
                candidate
                and candidate.release_disc_number is not None
                and record.disc_number != candidate.release_disc_number
            ):
                return None, DISC_CHANGED
            if (
                candidate
                and candidate.release_track_number is not None
                and record.track_number != candidate.release_track_number
            ):
                return None, TRACK_CHANGED
        if include_details and plan.status in {"incomplete", "untitled"}:
            return None, plan.skip_reason(record.disc_number)
        return None, {
            "unsupported": "not supported",
            "present": "already filled",
            "needs_research": "needs research first",
            "incomplete": "needs research first",
            "mismatch": "needs research first",
        }.get(plan.status, plan.reason)
    metadata = observed.metadata
    if include_details:
        if _album(metadata.album) != _album(record.album):
            return None, ALBUM_CHANGED
        if metadata.disc_number != record.disc_number:
            return None, DISC_CHANGED
        if metadata.track_number != record.track_number:
            return None, TRACK_CHANGED
    ids = read_musicbrainz_identifiers(record.path)
    if (
        _album(metadata.album) != _album(record.album)
        or metadata.disc_number != record.disc_number
        or metadata.track_number != record.track_number
        or ids is None
        or (ids.album_id and ids.album_id != (plan.release_id,))
        or (ids.recording_id and ids.recording_id != (decision.provider_recording_id,))
    ):
        return None, "needs research first"
    return plan.title, ""


def disc_title_previews(manifests: Iterable[MutationManifest]) -> dict[str, Any]:
    """Report each exact value or skip. The manifest alone binds the planned write."""
    rows = []
    for manifest in manifests:
        values = manifest.managed_values
        plan = values.disc_title
        if plan is None:
            continue
        rows.append(
            {
                "path": str(manifest.source.path),
                "disc_number": values.disc_number,
                "status": "cleared" if plan.previous and not plan.title else plan.status,
                "source": f"Approved MusicBrainz release {plan.release_id}"
                if plan.release_id
                else None,
                "reason": plan.skip_reason(values.disc_number),
                **({"before": plan.previous} if plan.changes else {}),
                "after": plan.title,
            }
        )
    return {"disc_titles": rows} if rows else {}
