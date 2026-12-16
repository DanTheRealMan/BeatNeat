"""An embedded key is source-edition evidence only when the audio independently agrees."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from beatneat.application.exact_edition import with_exact_edition_evidence
from beatneat.audio.cd_edition_toc import VerifiedDiscToc, disc_id
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.release_identity import MusicBrainzIdentifiers
from beatneat.providers.discogs_release import DiscogsReleaseFacts, DiscogsTrack
from beatneat.providers.musicbrainz_tracklists import ReleaseTrack, ReleaseTracklist

NOW = datetime(2026, 11, 23, tzinfo=UTC)
RECORDING = "11111111-1111-4111-8111-111111111111"
RELEASE = "22222222-2222-4222-8222-222222222222"
OTHER_RELEASE = "33333333-3333-4333-8333-333333333333"
BARCODE = "012345678905"
PROPOSAL = CandidateProposal(
    provider="MusicBrainz Deep Research",
    provider_recording_id=RECORDING,
    provider_release_id=OTHER_RELEASE,
    title="Lantern Song",
    artist="The Sample Quartet",
    album="First Album",
    release_group_id=None,
    release_date=None,
    original_release_date=None,
    edition=None,
    source_url=None,
    confidence_score=0.85,
    rank=1,
    query_summary="Original album rules.",
    retrieved_at=NOW,
)
EDITION = ReleaseTracklist(
    RELEASE,
    "Winter Sessions",
    "The Sample Quartet",
    None,
    None,
    (ReleaseTrack(2, 3, "Lantern Song", "The Sample Quartet", 123.0, RECORDING),),
)


class Editions:
    def __init__(self, *releases: ReleaseTracklist) -> None:
        self.releases = releases
        self.calls: list[tuple[str, str]] = []

    def exact_editions(self, kind, value, *, is_cancelled=None):
        self.calls.append((kind, value))
        return self.releases


def _evidence(gateway, *, identifiers=None, leads=None, duration=123.5, **kwargs):
    return with_exact_edition_evidence(
        (PROPOSAL,),
        gateway=gateway,
        identifiers=identifiers or MusicBrainzIdentifiers(barcode=(BARCODE,)),
        fingerprint_recordings={RECORDING: 0.98} if leads is None else leads,
        decoded_duration_seconds=duration,
        now=NOW,
        **kwargs,
    )


def test_exact_key_keeps_original_album_and_records_review_evidence():
    gateway = Editions(EDITION)
    (proposal,) = _evidence(gateway)
    (evidence,) = proposal.evidence
    assert replace(proposal, evidence=()) == PROPOSAL
    assert evidence.kind == "exact_source_edition"
    assert evidence.weight == 0.0
    assert BARCODE in evidence.summary
    assert "disc 2, track 3" in evidence.summary
    assert evidence.source_url == f"https://musicbrainz.org/release/{RELEASE}"
    assert gateway.calls == [("barcode", BARCODE)]


@pytest.mark.parametrize(
    ("leads", "duration"), [({}, 123.5), ({RECORDING: 0.89}, 123.5), ({RECORDING: 0.98}, None)]
)
def test_no_independent_audio_proof_skips_requests(leads, duration):
    gateway = Editions(EDITION)
    assert _evidence(gateway, leads=leads, duration=duration) == (PROPOSAL,)
    assert not gateway.calls


def test_wrong_duration_and_ambiguous_editions_do_not_add_evidence():
    assert _evidence(Editions(EDITION), duration=127.0) == (PROPOSAL,)
    ambiguous = replace(EDITION, release_id=OTHER_RELEASE)
    assert _evidence(Editions(EDITION, ambiguous)) == (PROPOSAL,)
    other_track = replace(EDITION.tracks[0], position=4)
    repeated = replace(EDITION, tracks=(*EDITION.tracks, other_track))
    assert _evidence(Editions(repeated)) == (PROPOSAL,)


def test_multiple_embedded_values_for_a_key_are_not_searched():
    gateway = Editions(EDITION)
    assert _evidence(
        gateway, identifiers=MusicBrainzIdentifiers(barcode=(BARCODE, "555555555555"))
    ) == (PROPOSAL,)
    assert not gateway.calls


def test_toc_disc_id_requires_the_returned_recording_at_the_exact_toc_position():
    disc = disc_id((0, 11_250, 22_500), 31_725)
    toc = VerifiedDiscToc(disc, 3, 123.0, ("CUE sheet",), ())
    arguments = {"identifiers": MusicBrainzIdentifiers(), "disc_toc": toc}
    gateway = Editions(EDITION)

    (proposal,) = _evidence(gateway, **arguments)
    assert gateway.calls == [("disc_id", disc)]
    (evidence,) = proposal.evidence
    assert evidence.weight == 0.0
    assert f"CUE sheet disc ID {disc}" in evidence.summary
    assert replace(proposal, evidence=()) == PROPOSAL

    misplaced = replace(EDITION, tracks=(replace(EDITION.tracks[0], position=2),))
    assert _evidence(Editions(misplaced), **arguments) == (PROPOSAL,)


def test_conflicting_embedded_and_local_disc_keys_do_not_trigger_either_disc_lookup():
    disc = disc_id((0, 11_250, 22_500), 31_725)
    different_disc = disc_id((0, 11_250, 22_500), 31_725 + 1)
    gateway = Editions(EDITION)
    assert _evidence(
        gateway,
        identifiers=MusicBrainzIdentifiers(disc_id=(different_disc,)),
        disc_toc=VerifiedDiscToc(disc, 3, 123.0, ("rip log",), ()),
    ) == (PROPOSAL,)
    assert not gateway.calls


_DISCOGS_TRACK = DiscogsTrack("A2", "Lantern Song", 123_000)
_DISCOGS_EDITION = DiscogsReleaseFacts(
    release_id=12345,
    master_id=None,
    title="Winter Sessions",
    artists=("The Sample Quartet",),
    year=2012,
    released=None,
    country=None,
    formats=(),
    labels=(),
    tracklist=(_DISCOGS_TRACK,),
    image_url=None,
    thumbnail_url=None,
    retrieved_at=NOW,
    from_cache=False,
    source_edition_tracklist_verified=True,
)


class Discogs:
    def __init__(self, facts: DiscogsReleaseFacts) -> None:
        self.facts = facts
        self.calls: list[int] = []

    def release(self, release_id, *, require_source_edition_tracklist, is_cancelled=None):
        assert require_source_edition_tracklist
        self.calls.append(release_id)
        return self.facts


def test_exact_discogs_link_compares_one_track_without_changing_the_proposal():
    discogs = Discogs(_DISCOGS_EDITION)
    (proposal,) = _evidence(Editions(EDITION), discogs_gateway=discogs, discogs_release_id=12345)
    assert discogs.calls == [12345]
    assert replace(proposal, evidence=()) == PROPOSAL
    assert len(proposal.evidence) == 2
    _, evidence = proposal.evidence
    assert evidence.kind == "exact_source_edition"
    assert evidence.source == "Discogs exact edition"
    assert evidence.source_url == "https://www.discogs.com/release/12345"
    assert evidence.weight == 0.0
    assert "Winter Sessions, track A2" in evidence.summary


@pytest.mark.parametrize(
    "facts",
    [
        replace(_DISCOGS_EDITION, release_id=54321),
        replace(_DISCOGS_EDITION, artists=("Another Artist",)),
        replace(_DISCOGS_EDITION, source_edition_tracklist_verified=False),
        replace(_DISCOGS_EDITION, tracklist=(replace(_DISCOGS_TRACK, duration_ms=130_000),)),
        replace(_DISCOGS_EDITION, tracklist=(replace(_DISCOGS_TRACK, duration_ms=None),)),
        replace(
            _DISCOGS_EDITION,
            tracklist=(_DISCOGS_TRACK, replace(_DISCOGS_TRACK, position="A3", duration_ms=None)),
        ),
    ],
)
def test_discogs_withholds_incomparable_or_ambiguous_positions(facts):
    gateway = Discogs(facts)
    assert _evidence(
        Editions(),
        identifiers=MusicBrainzIdentifiers(),
        discogs_gateway=gateway,
        discogs_release_id=12345,
    ) == (PROPOSAL,)


def test_discogs_withholds_remote_request_without_strong_fingerprint():
    gateway = Discogs(_DISCOGS_EDITION)
    assert _evidence(
        Editions(),
        leads={RECORDING: 0.89},
        discogs_gateway=gateway,
        discogs_release_id=12345,
    ) == (PROPOSAL,)
    assert not gateway.calls
