"""0.7.94 part B, A7: an artist album's album artist is the release's own credit (Queen
for Hot Space, "Under Pressure" by Queen & David Bowie), a duet album keeps its joint credit, a
split single follows ruling bw; no track number when the original editions number the song
differently (``track_position_ambiguous``). Synthetic MusicBrainz data; no provider contacted."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from tests.temporary_inventory import temporary_inventory
from tests.unit.application.test_v0784_curation_rules import (
    _Catalog,
    _recording,
    _release,
    _research,
)
from tests.unit.application.test_v0791_curation_rules import _research_full
from tests.unit.application.test_v0794b_curation_rules import _edition

from beatneat.application.deep_research_service import _original_positions_disagree
from beatneat.application.release_album_credit import (
    credit_names,
    is_joint_credit,
    payload_release_credit_album_artist,
    release_credit_album_artist,
)
from beatneat.application.release_identity import candidate_release_album_credit
from beatneat.application.release_policy import (
    DEFAULT_ALBUM_CHOICE_POLICY,
    JOINT_ALBUM_CREDIT_MARKER,
    RELEASE_CREDIT_ALBUM_ARTIST_MARKER,
    TRACK_POSITION_AMBIGUOUS_MARKER,
)
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain.identification import CandidateProposal

# ---- the pure rule ------------------------------------------------------------------------------


def test_credit_names_and_joint_credits() -> None:
    assert credit_names("Queen & David Bowie") == ("Queen", "David Bowie")
    assert credit_names("Diana Ross and Lionel Richie") == ("Diana Ross", "Lionel Richie")
    assert credit_names("A, B & C") == ("A", "B", "C")
    assert is_joint_credit("Queen & David Bowie")
    assert not is_joint_credit("Queen")
    # Known credited names win over splitting a band name.
    assert not is_joint_credit("Bob Marley & The Wailers", ("Bob Marley & The Wailers",))


def _rule(release_credit: str, recording_credit: str, **changes: Any) -> str | None:
    values: dict[str, Any] = {
        "release_credit": release_credit,
        "primary_type": "Album",
        "secondary_types": (),
        "recording_credit": recording_credit,
    }
    values.update(changes)
    return release_credit_album_artist(**values)


def test_the_release_credit_of_an_artist_album() -> None:
    assert _rule("Queen", "Queen & David Bowie") == "Queen"
    assert _rule("Lionel Richie", "Diana Ross & Lionel Richie") == "Lionel Richie"
    # A duet album credited to both keeps the joint credit (no change).
    assert _rule("Diana Ross & Lionel Richie", "Diana Ross & Lionel Richie") is None
    # Not an artist album: soundtrack, compilation, single, Various Artists, a split credit.
    assert _rule("Queen", "Queen & David Bowie", secondary_types=("Soundtrack",)) is None
    assert _rule("Queen", "Queen & David Bowie", secondary_types=("Compilation",)) is None
    assert _rule("Queen", "Queen & David Bowie", primary_type="Single") is None
    assert _rule("Various Artists", "Queen & David Bowie") is None
    assert _rule("Queen / David Bowie", "Queen & David Bowie") is None
    # A release credit naming an act the track does not.
    assert _rule("Freddie Mercury", "Queen & David Bowie") is None
    # A solo track: nothing to do.
    assert _rule("Queen", "Queen") is None
    # The track's credited names decide over splitting the credit.
    assert (
        _rule("Queen", "Queen & David Bowie", recording_names=("Queen", "David Bowie")) == "Queen"
    )


def test_the_rule_from_a_stored_payload() -> None:
    payload = {
        "artist_credit": "Queen & David Bowie",
        "artist_identities": [{"credited_name": "Queen"}, {"credited_name": "David Bowie"}],
    }
    entry = {"artist_credit": "Queen", "primary_type": "Album", "secondary_types": []}
    assert payload_release_credit_album_artist(payload, entry) == "Queen"
    # A payload stored before 0.7.92 has no release credit.
    assert payload_release_credit_album_artist(payload, {"primary_type": "Album"}) is None
    assert payload_release_credit_album_artist(None, entry) is None


# ---- research ------------------------------------------------------------------------------------


def _hot_space() -> _Catalog:
    return _Catalog(
        _recording(
            80, "Under Pressure", "Queen & David Bowie",
            _release(
                "Hot Space", "1982-05-21", credit="Queen", group="group-hot-space",
                names=("Queen",),
            ),
            names=("Queen", "David Bowie"),
        )
    )  # fmt: skip


def test_research_proposes_the_release_credit_as_album_artist() -> None:
    candidates = _research(
        _hot_space(), title="Under Pressure", artist="Queen & David Bowie", album="Hot Space",
        album_artist="Queen & David Bowie",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Hot Space"
    assert lead.artist == "Queen & David Bowie"
    assert lead.album_artist == "Queen"
    assert RELEASE_CREDIT_ALBUM_ARTIST_MARKER in lead.query_summary


def test_track_credit_keeps_the_0793_album_artist() -> None:
    candidates = _research(
        _hot_space(), title="Under Pressure", artist="Queen & David Bowie", album="Hot Space",
        album_artist="Queen & David Bowie",
        policy=replace(DEFAULT_ALBUM_CHOICE_POLICY, joint_track_credit="track_credit"),
    )  # fmt: skip

    assert candidates[0].album_artist is None
    assert RELEASE_CREDIT_ALBUM_ARTIST_MARKER not in candidates[0].query_summary


def test_a_duet_album_keeps_its_joint_credit() -> None:
    catalog = _Catalog(
        _recording(
            81, "Endless Love", "Diana Ross & Lionel Richie",
            _release(
                "Endless Love", "1981-06-01", credit="Diana Ross & Lionel Richie",
                group="group-endless-love", names=("Diana Ross", "Lionel Richie"),
            ),
            names=("Diana Ross", "Lionel Richie"),
        )
    )  # fmt: skip
    candidates = _research(
        catalog, title="Endless Love", artist="Diana Ross & Lionel Richie", album="Endless Love",
        album_artist=None,
    )  # fmt: skip

    # 0.7.95 (ruling cj): the joint album's album artist is written as the whole joint credit;
    # under track_act (0.7.94) research leaves it to the write, as before.
    assert candidates[0].album_artist == "Diana Ross & Lionel Richie"
    assert RELEASE_CREDIT_ALBUM_ARTIST_MARKER not in candidates[0].query_summary
    assert JOINT_ALBUM_CREDIT_MARKER in candidates[0].query_summary
    before = _research(
        catalog, title="Endless Love", artist="Diana Ross & Lionel Richie", album="Endless Love",
        album_artist=None, policy=replace(DEFAULT_ALBUM_CHOICE_POLICY, joint_album="track_act"),
    )  # fmt: skip
    assert before[0].album_artist is None


def test_a_write_reads_the_release_credit_from_the_stored_payload() -> None:
    with temporary_inventory() as inventory:
        candidates, _summary = _research_full(
            _hot_space(), title="Under Pressure", artist="Queen & David Bowie", album="Hot Space",
            album_artist="Queen & David Bowie", inventory=inventory,
        )  # fmt: skip
        with inventory[1]() as session:
            assert candidate_release_album_credit(session, candidates[0].id) == "Queen"


def _fake_service(credit: str | None, settings: UserSettings) -> Any:
    return SimpleNamespace(
        _settings=lambda: settings,
        _various_artists_release=lambda candidate_id, current: False,
        _release_album_credit=lambda candidate_id: credit,
        # 0.7.95 (ruling cj): no joint album here (the release credits Queen alone).
        _joint_album_credit=lambda candidate_id: None,
        _known_spellings=lambda: None,
        _converged_artist_spelling=lambda value, current: value,
    )


def test_the_written_album_artist_follows_the_release_credit() -> None:
    settings = UserSettings()
    decide = AutomationService._decision_album_artist
    album_artist, _locked = decide(
        _fake_service("Queen", settings),
        current_artist="Queen & David Bowie",
        current_album_artist="Queen & David Bowie",
        decision_album="Hot Space",
        researched=None,
        artist="Queen & David Bowie",
        candidate_id="candidate-1",
        finish=False,
    )
    assert album_artist == "Queen"
    # track_credit: the joint credit, as before 0.7.94.
    old, _locked = decide(
        _fake_service("Queen", UserSettings(album_artist_joint_track_credit="track_credit")),
        current_artist="Queen & David Bowie",
        current_album_artist="Queen & David Bowie",
        decision_album="Hot Space",
        researched=None,
        artist="Queen & David Bowie",
        candidate_id="candidate-1",
        finish=False,
    )
    assert old == "Queen & David Bowie"
    # A release credit that is not one of the track's acts changes nothing.
    other, _locked = decide(
        _fake_service("Freddie Mercury", settings),
        current_artist="Queen & David Bowie",
        current_album_artist="Queen & David Bowie",
        decision_album="Hot Space",
        researched=None,
        artist="Queen & David Bowie",
        candidate_id="candidate-1",
        finish=False,
    )
    assert other == "Queen & David Bowie"


# ---- ambiguous track positions -------------------------------------------------------------------


def _proposal(recording: str = "rec-song", release_date: str = "2011-01-01") -> CandidateProposal:
    """A proposal dated as the 2001 original but on a later edition (the original-edition case)."""

    from datetime import UTC, datetime

    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording,
        provider_release_id="release-reissue",
        title="Song",
        artist="Act",
        album="Glitter",
        release_group_id="group-glitter",
        release_date=release_date,
        original_release_date="2001-09-11",
        edition=None,
        source_url=None,
        confidence_score=0.9,
        rank=1,
        query_summary="Deep Research. Human review remains required.",
        retrieved_at=datetime(2026, 11, 1, tzinfo=UTC),
    )


_PROGRAMME = ("A", "B", "C", "D", "Song", "E", "F", "G")


def test_original_editions_numbering_the_song_differently_disagree() -> None:
    cd = _edition("release-cd", "2001-09-11", "US", _PROGRAMME, recordings={"Song": "rec-song"})
    japan = _edition(
        "release-jp", "2001-09-11", "JP", ("A", "Bonus", *_PROGRAMME[1:]),
        recordings={"Song": "rec-song"},
    )  # fmt: skip
    double_lp = _edition(
        "release-lp", "2001-10-01", "US", (), discs=(_PROGRAMME[:4], _PROGRAMME[4:]),
        recordings={"Song": "rec-song"},
    )  # fmt: skip
    reissue = _edition(
        "release-reissue", "2011-01-01", "US", ("X", *_PROGRAMME), recordings={"Song": "rec-song"}
    )

    assert _original_positions_disagree((cd, japan, reissue), _proposal())
    # A double LP of the same programme agrees (track 1 of disc 2 = place 5).
    assert not _original_positions_disagree((cd, double_lp, reissue), _proposal())
    # The reissue's own numbering does not count.
    assert not _original_positions_disagree((cd, reissue), _proposal())
    # A proposal on an original edition itself keeps its position (only the original-edition
    # case of 0.7.91 is decided).
    assert not _original_positions_disagree((cd, japan), _proposal(release_date="2001-09-11"))


def test_research_writes_no_track_number_for_an_ambiguous_position() -> None:
    reissue = _release(
        "Glitter", "2011-01-01", credit="Act", group="group-glitter", group_date="2001-09-11"
    )
    recording_id = "11111111-0000-4000-8784-000000000090"
    catalog = _Catalog(
        _recording(90, "Song", "Act", reissue),
        editions={
            "group-glitter": (
                _edition("release-cd", "2001-09-11", "US", _PROGRAMME,
                         recordings={"Song": recording_id}),
                _edition("release-jp", "2001-09-11", "JP", ("A", "Bonus", *_PROGRAMME[1:]),
                         recordings={"Song": recording_id}),
                _edition(reissue.release_id, "2011-01-01", "US", ("X", *_PROGRAMME),
                         recordings={"Song": recording_id}),
            )
        },
    )  # fmt: skip
    # The recording is linked only to the reissue; a wide late-edition window keeps ruling a from
    # setting the album aside (as the 0.7.91 position tests do).
    wide = replace(DEFAULT_ALBUM_CHOICE_POLICY, late_edition_years=40)
    candidates = _research(
        catalog, title="Song", artist="Act", album="Glitter", album_artist="Act", policy=wide
    )
    lead = candidates[0]
    assert lead.release_track_number is None
    assert TRACK_POSITION_AMBIGUOUS_MARKER in lead.query_summary

    first = _research(
        catalog, title="Song", artist="Act", album="Glitter", album_artist="Act",
        policy=replace(wide, track_position_ambiguous="first_edition"),
    )  # fmt: skip
    assert first[0].release_track_number == 5
    assert TRACK_POSITION_AMBIGUOUS_MARKER not in first[0].query_summary
