"""Corroborate the source edition without changing the original-album proposal."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime
from math import isfinite
from typing import Protocol

from beatneat.audio.cd_edition_toc import VerifiedDiscToc
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.duplicate_copies import title_key
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.domain.release_identity import MusicBrainzIdentifiers
from beatneat.providers.discogs_release import (
    DISCOGS_RELEASE_LOOKUP_ERRORS,
    DiscogsReleaseFacts,
)
from beatneat.providers.http import ProviderHttpError, ProviderResponseError
from beatneat.providers.musicbrainz_tracklists import ReleaseTracklist

EXACT_SOURCE_EDITION = "exact_source_edition"
DISCOGS_SOURCE_NAME = "Discogs exact edition"
_MINIMUM_FINGERPRINT_SCORE = 0.90
_MAXIMUM_DURATION_DIFFERENCE = 2.0
_KEYS = {
    "album_id": "MusicBrainz release ID",
    "disc_id": "MusicBrainz disc ID",
    "barcode": "barcode",
    "catalog_number": "catalogue number",
}


class ExactEditionGateway(Protocol):
    def exact_editions(
        self, kind: str, value: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[ReleaseTracklist, ...]: ...


class ExactDiscogsGateway(Protocol):
    def release(
        self,
        release_id: int,
        *,
        require_source_edition_tracklist: bool,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> DiscogsReleaseFacts | None: ...


def with_exact_edition_evidence(
    proposals: tuple[CandidateProposal, ...],
    *,
    gateway: ExactEditionGateway,
    identifiers: MusicBrainzIdentifiers,
    fingerprint_recordings: Mapping[str, float],
    decoded_duration_seconds: float | None,
    now: datetime,
    is_cancelled: Callable[[], bool] | None = None,
    disc_toc: VerifiedDiscToc | None = None,
    discogs_gateway: ExactDiscogsGateway | None = None,
    discogs_release_id: int | None = None,
) -> tuple[CandidateProposal, ...]:
    """Attach one edition per corroborated recording, withholding ambiguous positions."""

    if (
        decoded_duration_seconds is None
        or not isfinite(decoded_duration_seconds)
        or decoded_duration_seconds <= 0
    ):
        return proposals
    recordings = {
        proposal.provider_recording_id
        for proposal in proposals
        if proposal.provider_recording_id is not None
        and _MINIMUM_FINGERPRINT_SCORE
        <= fingerprint_recordings.get(proposal.provider_recording_id, 0.0)
        <= 1.0
    }
    if not recordings:
        return proposals

    matches: dict[str, dict[tuple[str, int, int], list[str]]] = {}
    titles: dict[str, str] = {}
    for kind, label in _KEYS.items():
        values = identifiers.value(kind)
        proof = disc_toc if kind == "disc_id" else None
        if proof is not None:
            if (values and values != (proof.disc_id,)) or (
                abs(proof.track_seconds - decoded_duration_seconds) > _MAXIMUM_DURATION_DIFFERENCE
            ):
                continue
            values = (proof.disc_id,)
            label = f"{' and '.join(proof.sources)} disc ID"
        if len(values) != 1:
            continue
        if is_cancelled is not None and is_cancelled():
            return proposals
        value = values[0]
        try:
            editions = gateway.exact_editions(kind, value, is_cancelled=is_cancelled)
        except (ProviderHttpError, ProviderResponseError):
            # A provider outage could hide a conflicting edition for another embedded key.
            return proposals
        for edition in editions:
            titles.setdefault(edition.release_id, edition.title)
            for track in edition.tracks:
                if (
                    track.recording_id is None
                    or track.recording_id not in recordings
                    or not 1 <= track.disc <= 9999
                    or not 1 <= track.position <= 9999
                    or track.length_seconds is None
                    or not isfinite(track.length_seconds)
                    or track.length_seconds <= 0
                    or abs(decoded_duration_seconds - track.length_seconds)
                    > _MAXIMUM_DURATION_DIFFERENCE
                    or (
                        proof is not None
                        and (
                            track.position != proof.position
                            or abs(proof.track_seconds - track.length_seconds)
                            > _MAXIMUM_DURATION_DIFFERENCE
                        )
                    )
                ):
                    continue
                key = (edition.release_id, track.disc, track.position)
                keys = matches.setdefault(track.recording_id, {}).setdefault(key, [])
                if (description := f"{label} {value}") not in keys:
                    keys.append(description)

    if is_cancelled is not None and is_cancelled():
        return proposals
    evidence: dict[str, EvidenceItem] = {}
    for recording_id, editions_by_position in matches.items():
        if len(editions_by_position) != 1:
            continue
        (release_id, disc, position), keys = next(iter(editions_by_position.items()))
        keys_text = ", ".join(keys)
        evidence[recording_id] = EvidenceItem(
            source="MusicBrainz exact edition",
            kind=EXACT_SOURCE_EDITION,
            supports=True,
            weight=0.0,
            summary=(
                f"{keys_text} matches {titles[release_id]}, disc {disc}, track {position}. "
                "The recording and length agree with the audio fingerprint."
            ),
            source_url=f"https://musicbrainz.org/release/{release_id}",
            retrieved_at=now,
        )
    discogs = _discogs_edition(discogs_gateway, discogs_release_id, is_cancelled=is_cancelled)
    if is_cancelled is not None and is_cancelled():
        return proposals
    updated: list[CandidateProposal] = []
    for proposal in proposals:
        recording = proposal.provider_recording_id
        items: list[EvidenceItem] = []
        if recording is not None and recording in recordings:
            if item := evidence.get(recording):
                items.append(item)
            if discogs is not None and (
                discogs_item := _discogs_evidence(proposal, discogs, decoded_duration_seconds)
            ):
                items.append(discogs_item)
        updated.append(
            replace(proposal, evidence=(*proposal.evidence, *items)) if items else proposal
        )
    return tuple(updated)


def _discogs_edition(
    gateway: ExactDiscogsGateway | None,
    release_id: int | None,
    *,
    is_cancelled: Callable[[], bool] | None,
) -> DiscogsReleaseFacts | None:
    if gateway is None or release_id is None:
        return None
    try:
        release = gateway.release(
            release_id, require_source_edition_tracklist=True, is_cancelled=is_cancelled
        )
    except DISCOGS_RELEASE_LOOKUP_ERRORS:
        return None
    if (
        release is None
        or release.release_id != release_id
        or not release.source_edition_tracklist_verified
    ):
        return None
    return release


def discogs_release_track_position(
    title: str, artist: str, duration: float, release: DiscogsReleaseFacts
) -> str | None:
    """Identify a single track on an exact release by title, artist and duration."""
    song = title_key(title)
    artist_key = artist_spelling_key(artist)
    if not song or not artist_key or len(release.artists) != 1 or not 0 < duration < float("inf"):
        return None
    if artist_spelling_key(release.artists[0]) != artist_key:
        return None
    matches = [track for track in release.tracklist if title_key(track.title) == song]
    if len(matches) != 1:
        return None
    (track,) = matches
    if (
        not track.position
        or track.duration_ms is None
        or abs(duration - track.duration_ms / 1000) > _MAXIMUM_DURATION_DIFFERENCE
    ):
        return None
    return track.position


def _discogs_evidence(
    proposal: CandidateProposal, release: DiscogsReleaseFacts, duration: float
) -> EvidenceItem | None:
    position = discogs_release_track_position(proposal.title, proposal.artist, duration, release)
    if position is None:
        return None
    return EvidenceItem(
        source=DISCOGS_SOURCE_NAME,
        kind=EXACT_SOURCE_EDITION,
        supports=True,
        weight=0.0,
        summary=(
            f"Discogs release ID {release.release_id} matches {release.title}, track "
            f"{position}. Its title, artist and length agree with the identified recording."
        ),
        source_url=release.source_url,
        retrieved_at=release.retrieved_at,
    )
