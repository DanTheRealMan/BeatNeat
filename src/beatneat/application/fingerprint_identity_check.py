"""The identity check before Deep Research (0.7.94, part B, A8;
``identity_fingerprint_conflict``).

A review found files carrying another act's recording under wrong tags (Tool "Schism",
Blue Oyster Cult "Reaper"): the file's AcoustID top match named another act and another
song, and research spent its MusicBrainz budget on the tags' song. 0.7.90 part B caps a tagger's
embedded identity that the names contradict and 0.7.91 holds machine-renamed file names; neither
compared the AcoustID match with the tags. Before research:

* **conflict**: the stored AcoustID top match (score 0.90 or more) is a MusicBrainz recording of
  another act with another title than the tags (folded): research looks up the fingerprint's
  identity first and the tags' second, and marks the conflict (``hold_for_listen``: an identity
  hold for a listen; ``fingerprint_identity``: evidence only, the fingerprint's identity first);
* **risk** (examples: chart-folder files such as "Gangsta's Paradise", "Angel", "Weak",
  "Runaway"): an AcoustID match links to no MusicBrainz recording, no linked match
  reaches 0.90, and the fingerprint is far from every library copy of the tags' song (a bit
  error of 0.30 or more): likely a sound-alike or another recording;
* **refresh** (example: AcoustID names "Ramblin' Man" at 0.90 while the stored fingerprint
  matches none of the song's library copies): the stored fingerprint may be stale; the run summary
  carries ``FINGERPRINT_REFRESH_NOTE`` and the research completion pass fingerprints the file
  again;
* a file fpcalc cannot read is marked ``unfingerprintable`` in ``_finish``.

``tags`` (before 0.7.94) checks nothing. Read-only apart from the cached MusicBrainz lookup of
the top match.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from beatneat.application.credit_model import names_song
from beatneat.application.deep_research_service import (
    _artist_similarity,
    _local_duration,
    _primary_artist,
)
from beatneat.application.library_copies import ApprovedCopy, approved_copies
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.domain.curation_rules_0796 import length_agrees
from beatneat.providers.http import ProviderHttpError, ProviderResponseError
from beatneat.providers.musicbrainz import MusicBrainzRecording

if TYPE_CHECKING:
    from collections.abc import Callable

    from beatneat.application.deep_research_service import DeepResearchService
    from beatneat.db.repositories import InventoryRecord

# The AcoustID score from which a top match names the audio's recording.
CONFLICT_MINIMUM_SCORE: Final = 0.90
# A fingerprint at least this far (bit error) from every library copy of the song is no copy of it
# and no near-match mix of it either (0.30, ruling bu's upper bound).
RISK_MINIMUM_BIT_ERROR: Final = 0.30
# The library copies of the AcoustID match's song that must all refute the stored fingerprint
# before it is refreshed.
REFRESH_MINIMUM_COPIES: Final = 2


@dataclass(frozen=True, slots=True)
class IdentityConflict:
    """The fingerprint's identity against the tags'."""

    artist: str
    title: str
    score: float
    recording_id: str
    tag_artist: str
    tag_title: str
    # 0.7.96 (ruling cv): the recording's length matches the file's
    # (``curation_rules_0796.LENGTH_MATCH_SECONDS``).
    length_agrees: bool = False


@dataclass(frozen=True, slots=True)
class IdentityCheck:
    """What the check found (any part may be empty)."""

    conflict: IdentityConflict | None = None
    risk: str | None = None
    refresh: str | None = None


def _same_artist(left: str | None, right: str | None) -> bool:
    return (
        _artist_similarity(left, right) >= 0.90
        or _artist_similarity(_primary_artist(left), _primary_artist(right)) >= 0.90
    )


def _compared(copies: tuple[ApprovedCopy, ...], title: str) -> list[ApprovedCopy]:
    return [
        copy for copy in copies if copy.bit_error_rate is not None and names_song(copy.title, title)
    ]


def _top_recording(
    service: DeepResearchService, recording_id: str, cancelled: Callable[[], bool]
) -> MusicBrainzRecording | None:
    """The AcoustID top match's recording: from the MusicBrainz cache when it holds it (the
    Identification run usually opened it), else one lookup research would make anyway."""

    cached_reader = getattr(service._musicbrainz, "cached_recording", None)
    if callable(cached_reader):
        try:
            cached = cached_reader(recording_id)
        except (ProviderResponseError, ValueError):
            cached = None
        if isinstance(cached, MusicBrainzRecording):
            return cached
    try:
        found = service._musicbrainz_call(
            service._musicbrainz.recording, recording_id, is_cancelled=cancelled
        )
    except (ProviderHttpError, ProviderResponseError, KeyError, TypeError, ValueError):
        return None
    return found if isinstance(found, MusicBrainzRecording) else None


def check_fingerprint_identity(
    service: DeepResearchService, inventory: InventoryRecord, cancelled: Callable[[], bool]
) -> IdentityCheck | None:
    """The identity check of the module for the file about to be researched; None when off,
    without a current fingerprint, tags or anything found."""

    if service._policy.identity_fingerprint_conflict == "tags":
        return None
    fingerprint_id = inventory.current_fingerprint_id
    tag_title = " ".join((inventory.title or "").split())
    tag_artist = " ".join((inventory.artist or "").split())
    if fingerprint_id is None or not tag_title or not tag_artist:
        return None
    with service._session_factory() as session:
        work = IdentificationWorkRepository(session)
        leads = work.fingerprint_recording_leads(
            inventory_record_id=inventory.id, fingerprint_id=fingerprint_id, limit=4
        )
        unlinked = work.fingerprint_unlinked_match_score(
            inventory_record_id=inventory.id, fingerprint_id=fingerprint_id
        )
    stored = getattr(inventory, "fingerprint", None)
    window = service._policy.fingerprint_alignment_seconds
    conflict: IdentityConflict | None = None
    refresh: str | None = None
    top = leads[0] if leads else None
    if top is not None and top[1] >= CONFLICT_MINIMUM_SCORE and not cancelled():
        recording = _top_recording(service, top[0], cancelled)
        if recording is not None:
            same_title = names_song(recording.title, tag_title) or names_song(
                tag_title, recording.title
            )
            if not same_title and not _same_artist(recording.artist_credit, tag_artist):
                conflict = IdentityConflict(
                    artist=recording.artist_credit,
                    title=recording.title,
                    score=top[1],
                    recording_id=recording.recording_id,
                    tag_artist=tag_artist,
                    tag_title=tag_title,
                    length_agrees=length_agrees(recording.duration_ms, _local_duration(inventory)),
                )
            elif stored:
                copies = _compared(
                    approved_copies(
                        service._session_factory,
                        inventory_id=inventory.id,
                        title=recording.title,
                        duration_seconds=_local_duration(inventory),
                        fingerprint=stored,
                        include_library=True,
                        alignment_seconds=window,
                        containment=service._policy.short_clip_containment,
                    ),
                    recording.title,
                )
                if len(copies) >= REFRESH_MINIMUM_COPIES and not any(
                    copy.fingerprint_matches for copy in copies
                ):
                    refresh = (
                        f'AcoustID names "{recording.artist_credit} - {recording.title}" '
                        f"({top[1]:.2f}) while the stored fingerprint matches none of the "
                        f"song's {len(copies)} library copies"
                    )
    risk: str | None = None
    if (
        conflict is None
        and unlinked is not None
        and (top is None or top[1] < CONFLICT_MINIMUM_SCORE)
        and stored
    ):
        copies = [
            copy
            for copy in _compared(
                approved_copies(
                    service._session_factory,
                    inventory_id=inventory.id,
                    title=tag_title,
                    duration_seconds=_local_duration(inventory),
                    fingerprint=stored,
                    include_library=True,
                    alignment_seconds=window,
                    containment=service._policy.short_clip_containment,
                ),
                tag_title,
            )
            if _same_artist(copy.artist, tag_artist)
        ]
        if copies and all(
            (copy.bit_error_rate or 0.0) >= RISK_MINIMUM_BIT_ERROR for copy in copies
        ):
            nearest = min(copy.bit_error_rate or 1.0 for copy in copies)
            risk = (
                f"The file's AcoustID match ({unlinked:.2f}) links to no MusicBrainz recording "
                f"and its fingerprint is far from every library copy of {tag_artist} - "
                f"{tag_title} ({len(copies)}; the nearest at a bit error of {nearest:.2f}): "
                "likely a sound-alike or another recording"
            )
    if conflict is None and risk is None and refresh is None:
        return None
    return IdentityCheck(conflict=conflict, risk=risk, refresh=refresh)


__all__ = [
    "CONFLICT_MINIMUM_SCORE",
    "REFRESH_MINIMUM_COPIES",
    "RISK_MINIMUM_BIT_ERROR",
    "IdentityCheck",
    "IdentityConflict",
    "check_fingerprint_identity",
]
