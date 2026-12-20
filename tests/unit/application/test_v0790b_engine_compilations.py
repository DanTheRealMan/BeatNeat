"""0.7.90 (part B): the accuracy engine never ranks a compilation over an artist album or a single.

Example: when research had no proposal of the file's own
recording, the engine moved hits collections and compilations first: Don McLean's "Castles in
the Air" (The Very Best Of, 2001, for the 1981 re-recording), Frank Mills' "Music Box Dancer" (a
1989 anniversary set), Vikki Carr (The Liberty Years), Billy Ocean (Greatest Hits 1989 over Love
Zone) and Lionel Richie (Hits 5, a Various Artists compilation). Under the album-choice rules a
hits, budget, reissue or series compilation is never the song's album while an artist album or
its single is known: such a candidate no longer replaces research's artist album or single, is
not added for a file whose own album it is not, and follows every other release below an engine
leader. Synthetic MusicBrainz data; no provider is contacted.
"""

from __future__ import annotations

from dataclasses import replace

from tests.unit.application.test_v0779_accuracy_engine import (
    _NOW,
    _inventory,
    _marked,
    _proposal,
    _recording,
    _release,
)

from beatneat.application import accuracy_engine as engine
from beatneat.application.release_policy import (
    COLLECTION_NEW_RECORDING_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    ORIGINAL_SINGLE_MARKER,
    OTHER_VERSION_MARKER,
    POSTDATES_SOURCE_MARKER,
    VA_ORIGINAL_MARKER,
)
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import MusicBrainzRecording


def _group(own: MusicBrainzRecording) -> engine.VersionGroup:
    member = engine.PoolMember(own, "fingerprint", 0.97, "both", "studio")
    return engine.VersionGroup(
        members=(member,), own=(member,), file_kind="studio", identity="both"
    )


def _of(recording: MusicBrainzRecording, index: int, **changes: object) -> CandidateProposal:
    release = recording.releases[index]
    proposal = _proposal(
        release.title,
        release.date or "1990",
        recording=recording.recording_id,
        artist=recording.artist_credit,
        title=recording.title,
        release=0.47,
    )
    return replace(proposal, provider_release_id=release.release_id, **changes)  # type: ignore[arg-type]


def _decide(
    inventory: object,
    current: tuple[CandidateProposal, ...],
    resolved: list[CandidateProposal],
    group: engine.VersionGroup,
) -> engine.EngineDecision:
    return engine.decide(
        inventory,  # type: ignore[arg-type]
        current,
        resolved,
        group,
        DEFAULT_ALBUM_CHOICE_POLICY,
        opened={},
        now=_NOW,
        maximum=8,
    )


def test_a_hits_collection_never_replaces_research_s_artist_album() -> None:
    """Billy Ocean: the fingerprint's recording is only on Greatest Hits (1989, Compilation);
    research leads with Love Zone (1986), the artist album the song is the title track of."""

    hits = _recording(
        90,
        "Love Zone",
        "Billy Ocean",
        255.0,
        _release("Greatest Hits", "1989", "Compilation", credit="Billy Ocean"),
    )
    love_zone = _proposal(
        "Love Zone",
        "1986",
        _marked(POSTDATES_SOURCE_MARKER),
        recording="love-zone-album-take",
        artist="Billy Ocean",
        title="Love Zone",
    )
    inventory = _inventory("Billy Ocean", "Love Zone", album="Love Zone", seconds=255.0)
    decision = _decide(inventory, (love_zone,), [_of(hits, 0)], _group(hits))
    assert decision.reason == "unchanged"
    assert decision.proposals[0].album == "Love Zone"
    assert engine.compilation_release(_of(hits, 0), {r.release_id: r for r in hits.releases})


def test_a_ruling_chosen_collection_and_a_series_volume_stay_below_too() -> None:
    """Don McLean's 1981 re-recording first on The Very Best Of (ruling k marked it), Lionel
    Richie's Hits 5 (a Various Artists compilation research marked a VA original)."""

    best_of = _recording(
        91,
        "Castles in the Air",
        "Don McLean",
        231.0,
        _release("The Very Best Of", "2001", credit="Don McLean"),
    )
    candidate = _of(best_of, 0, query_summary=_marked(COLLECTION_NEW_RECORDING_MARKER))
    tapestry = _proposal(
        "Tapestry",
        "1970",
        _marked(OTHER_VERSION_MARKER),
        recording="tapestry-take",
        artist="Don McLean",
        title="Castles in the Air",
    )
    inventory = _inventory("Don McLean", "Castles in the Air", album="Believers", seconds=231.0)
    assert _decide(inventory, (tapestry,), [candidate], _group(best_of)).reason == "unchanged"

    hits_five = _recording(
        92,
        "Dancing on the Ceiling",
        "Lionel Richie",
        271.0,
        _release("Hits 5", "1986-11", "Compilation", credit="Various Artists"),
    )
    va_candidate = _of(hits_five, 0, query_summary=_marked(VA_ORIGINAL_MARKER))
    album = _proposal(
        "Dancing on the Ceiling",
        "1986-08",
        _marked(OTHER_VERSION_MARKER),
        recording="album-take",
        artist="Lionel Richie",
        title="Dancing on the Ceiling",
    )
    inventory = _inventory("Lionel Richie", "Dancing on the Ceiling", album="Hits 5", seconds=271.0)
    assert _decide(inventory, (album,), [va_candidate], _group(hits_five)).reason == "unchanged"


def test_a_compilation_never_replaces_research_s_single_either() -> None:
    set_ = _recording(
        93,
        "Music Box Dancer",
        "Frank Mills",
        198.0,
        _release("Music Box Dancer: 10th Anniversary", "1989", "Compilation", credit="Frank Mills"),
    )
    single = _proposal(
        "Music Box Dancer",
        "1978",
        _marked(f"{ORIGINAL_SINGLE_MARKER}; {POSTDATES_SOURCE_MARKER}"),
        recording="single-take",
        artist="Frank Mills",
        title="Music Box Dancer",
    )
    inventory = _inventory("Frank Mills", "Music Box Dancer", album="Unknown", seconds=198.0)
    assert _decide(inventory, (single,), [_of(set_, 0)], _group(set_)).reason == "unchanged"


def test_a_compilation_is_added_only_for_a_file_on_that_compilation() -> None:
    liberty = _recording(
        94,
        "It Must Be Him",
        "Vikki Carr",
        180.0,
        _release("The Liberty Years", "1997", "Compilation", credit="Vikki Carr"),
    )
    elsewhere = _inventory("Vikki Carr", "It Must Be Him", album="It Must Be Him", seconds=180.0)
    assert _decide(elsewhere, (), [_of(liberty, 0)], _group(liberty)).reason == "unchanged"
    on_it = replace(elsewhere, album="The Liberty Years", date="1997")
    assert _decide(on_it, (), [_of(liberty, 0)], _group(liberty)).reason == "added"


def test_below_an_engine_leader_compilations_follow_the_other_releases() -> None:
    own = _recording(
        95,
        "Smile",
        "The Gufs",
        264.0,
        _release("Smile", "1993", primary="Single", credit="The Gufs"),
    )
    leader = _of(own, 0, query_summary=_marked(ORIGINAL_SINGLE_MARKER))
    flagged = _proposal("Collected", "2017", _marked(POSTDATES_SOURCE_MARKER), recording="late")
    hits = _proposal("Greatest Hits", "2001", recording="hits-take")
    later = _proposal("The Martinis", "1998", recording="martinis-take")
    inventory = _inventory("The Gufs", "Smile", album="Smile", seconds=264.0)
    decision = _decide(inventory, (flagged, hits, later), [leader], _group(own))
    assert decision.reason == "routed"
    assert [item.album for item in decision.proposals] == [
        "Smile",
        "Collected",
        "The Martinis",
        "Greatest Hits",
    ]


def test_what_counts_as_a_compilation() -> None:
    soundtrack = _recording(
        96,
        "Smile",
        "The Gufs",
        264.0,
        _release("Empire Records", "1995", "Soundtrack", credit="Various Artists"),
        _release("Now 5", "1995", credit="Various Artists"),
        _release("Smile", "1993", credit="The Gufs"),
    )
    releases = {release.release_id: release for release in soundtrack.releases}
    assert not engine.compilation_release(_of(soundtrack, 0), releases)
    assert engine.compilation_release(_of(soundtrack, 1), releases)
    assert not engine.compilation_release(_of(soundtrack, 2), releases)
    assert engine.compilation_release(_proposal("The Very Best of Don McLean", "2001"))
    assert engine.compilation_release(_proposal("Hits 5", "1986"))
    assert not engine.compilation_release(_proposal("Hitsville", "1986"))
