"""A fingerprint-confirmed edit takes its parent album (0.8.x unreleased; F5 of part F).

Example: 18 untagged video rips went through ``library.process``. Several were video edits
of album tracks, a few seconds longer or shorter than the album recording (the video's intro or
outro, a single's shorter version). AcoustID (0.91-0.998) and two catalogs agreed on the song
and its album, but research held every one: the album's reference length differed from the
file ("original-album reference duration differs: exact version unverified"), so Review got
them and a reviewer had to approve their values by hand (Aztec Camera "Oblivious" on High Land,
Hard Rain; Train "Drive By" on California 37; Soul Asylum "Black Gold" on Grave Dancers Union).

The rules: radio and single edits take the song's parent (original) album and its
date, once the song is proven on it; a single later released on an album takes that album.
Under ``album_choice_fingerprint_edit`` = ``parent_album`` (default) research now accepts such a
proposal and leads with it when all of these hold:

* **AcoustID names the edit**: a fingerprint match of at least :data:`MIN_EDIT_FINGERPRINT_SCORE`
  whose recording research opened, whose title and artist agree with the file's own identity
  (its name or tags) and whose length agrees with the file (the file is that recording);
* **the proposal is that song on an album of the act**: its recording is the edit (the album known
  from the catalogs) or a recording of the same song by the same act on a MusicBrainz Album
  release without a secondary type (no compilation, live or soundtrack);
* **two catalogs agree** on the album (:data:`MIN_AGREEING_CATALOGS`): MusicBrainz (its release
  of the song on the album) and the independent catalogs (Apple Music, Deezer, Wikidata, Discogs)
  whose answer names the album for the act;
* **the edit explains the length**: the album's reference length differs from the file's by no
  more than an edit does (:func:`edit_explains_length`: the file at least half the album
  track's length, or at most two minutes and 60 % longer: a video's intro and outro).

The accepted proposal loses the length and era holds (it keeps every other marker), takes the
fingerprint's score as its recording confidence, and gains :data:`FINGERPRINT_EDIT_MARKER`, the
edit-identity marker Full Auto already reads under ``album_choice_edit_album`` and an evidence
item that names the AcoustID score, the catalogs and both lengths. ``review`` keeps the hold.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.identification_service import _duration_materially_conflicts
from beatneat.application.release_policy import (
    EDIT_ERA_UNPROVEN_MARKER,
    EDIT_IDENTITY_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    FINGERPRINT_LEAD_SOURCE,
)
from beatneat.domain.album_title import album_title_key
from beatneat.domain.identification import CandidateProposal, EvidenceItem

if TYPE_CHECKING:
    from beatneat.db.repositories import InventoryRecord
    from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease
    from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

# The AcoustID score from which a match names the file's own recording (such video edits
# typically match at 0.91-0.998).
MIN_EDIT_FINGERPRINT_SCORE: Final = 0.90
# MusicBrainz and the independent catalogs that must name the album.
MIN_AGREEING_CATALOGS: Final = 2
# An edit's length: at least this share of the album track's, or longer by at most these.
EDIT_SHORTEST_SHARE: Final = 0.5
EDIT_LONGEST_EXTRA_SECONDS: Final = 120.0
EDIT_LONGEST_EXTRA_SHARE: Final = 0.6
# Same act and same song (the research comparisons' scale).
_SAME_ACT: Final = 0.85
# The marker an accepted proposal carries (it names the fingerprint lead, so Full Auto counts
# the proposal as one the file's fingerprint confirms).
FINGERPRINT_EDIT_MARKER: Final = (
    f"fingerprint-confirmed edit on its parent album v1 ({FINGERPRINT_LEAD_SOURCE})"
)
# The holds an accepted proposal no longer carries: the length and era questions the edit
# answers, and "the fingerprint names another recording" (it names the edit of this song).
DURATION_HOLD_MARKER: Final = "original-album reference duration differs: exact version unverified"
_LIFTED_MARKERS: Final = (
    DURATION_HOLD_MARKER,
    EDIT_ERA_UNPROVEN_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
)


def edit_explains_length(local_seconds: float, reference_seconds: float) -> bool:
    """Whether an edit explains the file's length against the album track's (see the module)."""

    if local_seconds <= 0 or reference_seconds <= 0:
        return False
    if local_seconds <= reference_seconds:
        return local_seconds >= EDIT_SHORTEST_SHARE * reference_seconds
    extra = local_seconds - reference_seconds
    return extra <= EDIT_LONGEST_EXTRA_SECONDS and extra <= EDIT_LONGEST_EXTRA_SHARE * (
        reference_seconds
    )


def with_fingerprint_edit_parent_album(
    *,
    inventory: InventoryRecord,
    proposals: tuple[CandidateProposal, ...],
    recordings: Sequence[MusicBrainzRecording],
    album_matches: Sequence[WikidataOriginalAlbumMatch],
    leads: Sequence[tuple[str, float]],
    enabled: bool = True,
) -> tuple[tuple[CandidateProposal, ...], str | None]:
    """The proposals with an accepted parent-album proposal first, and the run's note (None:
    nothing changed). ``leads`` are the file's AcoustID matches (recording, score), best first."""

    from beatneat.application import deep_research_service as research

    if not enabled or not proposals or not leads:
        return proposals, None
    local = research._local_duration(inventory)
    if local is None:
        return proposals, None
    by_id = {recording.recording_id: recording for recording in recordings}
    edit: MusicBrainzRecording | None = None
    edit_score = 0.0
    for recording_id, score in sorted(leads, key=lambda item: -item[1]):
        if score < MIN_EDIT_FINGERPRINT_SCORE:
            break
        candidate = by_id.get(recording_id)
        if candidate is None or not research._research_identity_agrees(
            inventory, title=candidate.title, artist=candidate.artist_credit
        ):
            continue
        if candidate.duration_ms and _duration_materially_conflicts(local, candidate.duration_ms):
            continue
        edit, edit_score = candidate, score
        break
    if edit is None:
        return proposals, None
    song = research._compact_title(research._without_variant(edit.title))
    for index, proposal in enumerate(proposals):
        accepted = _accepted(
            research,
            proposal,
            edit=edit,
            song=song,
            local=local,
            by_id=by_id,
            album_matches=album_matches,
        )
        if accepted is None:
            continue
        catalogs, reference = accepted
        summary = proposal.query_summary
        for marker in _LIFTED_MARKERS:
            summary = research._without_marker(summary, marker)
        if EDIT_IDENTITY_MARKER not in summary:
            summary = research._with_marker(summary, EDIT_IDENTITY_MARKER)
        summary = research._with_marker(summary, FINGERPRINT_EDIT_MARKER)
        length = (
            "the album's track length is unknown"
            if reference is None
            else f"the album track runs {reference:.0f} s and the file {local:.0f} s, a "
            "difference the edit explains"
        )
        evidence = EvidenceItem(
            source="AcoustID",
            kind="fingerprint_edit_parent_album",
            supports=True,
            weight=round(edit_score, 3),
            summary=(
                f"AcoustID matched the file at {edit_score:.2f} to {edit.artist_credit} - "
                f'"{edit.title}", an edit of the song; {" and ".join(catalogs)} name '
                f'"{proposal.album}" as its album, so the edit takes its parent album (radio and '
                f"single edit rulings); {length}."
            ),
            source_url=f"https://musicbrainz.org/recording/{edit.recording_id}",
            retrieved_at=proposal.retrieved_at,
        )
        current = proposal.recording_confidence_score or proposal.confidence_score
        promoted = replace(
            proposal,
            query_summary=summary,
            recording_confidence_score=max(current, round(edit_score, 4)),
            evidence=(*proposal.evidence, evidence),
        )
        rest = (*proposals[:index], *proposals[index + 1 :])
        note = (
            f"The fingerprint names an edit of the song. The Fingerprint-confirmed edit "
            f'setting accepted its parent album "{proposal.album}" ({", ".join(catalogs)}).'
        )
        return research._promoted_first(promoted, rest), note
    return proposals, None


def _accepted(
    research: Any,
    proposal: CandidateProposal,
    *,
    edit: MusicBrainzRecording,
    song: str,
    local: float,
    by_id: dict[str, MusicBrainzRecording],
    album_matches: Sequence[WikidataOriginalAlbumMatch],
) -> tuple[list[str], float | None] | None:
    """(the agreeing catalogs, the album track's length) when ``proposal`` is the edit's parent
    album under the module's conditions, else None."""

    if proposal.provider != "musicbrainz-deep-research" or not proposal.album:
        return None
    if DURATION_HOLD_MARKER not in proposal.query_summary and not any(
        marker in proposal.query_summary for marker in _LIFTED_MARKERS
    ):
        # Nothing held it for its length: research's own answer stands.
        return None
    recording = by_id.get(proposal.provider_recording_id or "")
    if recording is None:
        return None
    if research._compact_title(research._without_variant(recording.title)) != song:
        return None
    if research._artist_similarity(recording.artist_credit, edit.artist_credit) < _SAME_ACT:
        return None
    key = album_title_key(proposal.album)
    catalogs: list[str] = []
    references: list[float] = []
    if proposal.provider_release_id is not None:
        release = next(
            (
                item
                for item in recording.releases
                if item.release_id == proposal.provider_release_id
            ),
            None,
        )
        if release is None or not _act_album(release):
            return None
        catalogs.append("MusicBrainz")
        if recording.recording_id != edit.recording_id and recording.duration_ms:
            references.append(recording.duration_ms / 1000)
    elif recording.recording_id != edit.recording_id:
        return None
    for match in album_matches:
        if album_title_key(match.album) != key:
            continue
        if research._artist_similarity(match.artist, recording.artist_credit) < _SAME_ACT:
            continue
        name = match.provider_name or match.provider_key
        if match.musicbrainz_classification_verified and "MusicBrainz" not in catalogs:
            catalogs.append("MusicBrainz")
        if name and name not in catalogs:
            catalogs.append(name)
        if match.duration_ms:
            references.append(match.duration_ms / 1000)
    if len(catalogs) < MIN_AGREEING_CATALOGS:
        return None
    if references and not any(edit_explains_length(local, value) for value in references):
        return None
    reference = min(references, key=lambda value: abs(value - local)) if references else None
    return catalogs, reference


def _act_album(release: MusicBrainzRelease) -> bool:
    """A MusicBrainz Album release without a secondary type (no compilation, live, soundtrack)."""

    return (release.primary_type or "").casefold() == "album" and not release.secondary_types


__all__ = [
    "FINGERPRINT_EDIT_MARKER",
    "MIN_AGREEING_CATALOGS",
    "MIN_EDIT_FINGERPRINT_SCORE",
    "edit_explains_length",
    "with_fingerprint_edit_parent_album",
]
