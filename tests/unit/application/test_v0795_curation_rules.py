"""0.7.95: rules (ch), (cm) and (cj) in research.

Synthetic MusicBrainz data shaped like real library examples: Jet's "Hey Kids", whose ruled US
edition of Shine On carries the 2006 re-recording while the file is the 2003 original (ch); a radio
edit whose act's collection carries only the album take (cm) beside Baz Luhrmann's "Sunscreen",
whose collection carries the same edit; a joint album credited to two acts (cj). No provider is
contacted.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from tests.unit.application.test_v0784_curation_rules import (
    _Catalog,
    _recording,
    _release,
    _research,
)
from tests.unit.application.test_v0794b_curation_rules import _edition

from beatneat.application.release_policy import (
    DEFAULT_ALBUM_CHOICE_POLICY,
    EDITION_OTHER_RECORDING_MARKER,
    FOREIGN_EDITION_ALBUM_MARKER,
    JOINT_ALBUM_CREDIT_MARKER,
    RADIO_EDIT_COLLECTION_MARKER,
    AlbumChoicePolicy,
)
from beatneat.application.rule_conflicts import RULE_CONFLICT_MARKER


def _policy(**changes: Any) -> AlbumChoicePolicy:
    return replace(DEFAULT_ALBUM_CHOICE_POLICY, **changes)


# ---- ruling ch: the ruled edition carries another recording --------------------------------------

_ORIGINAL = "11111111-0000-4000-8784-000000000061"
_REREC = "11111111-0000-4000-8784-000000000060"


def _hey_kids(*, rerecording_ms: int = 200_000, edition_recording: str = _REREC) -> _Catalog:
    soundtrack = _release(
        "Movie Songs (Original Motion Picture Soundtrack)",
        "2004-02-01",
        "Soundtrack",
        credit="Various Artists",
        group="group-movie-songs",
    )
    us_edition = _release(
        "Shine On",
        "2006-10-03",
        credit="Jet",
        group="group-shine-on",
        group_date="2006-09-30",
    )
    titles = tuple(f"Track {number}" for number in range(1, 11))
    return _Catalog(
        # The file (240 s) is the 2003 original, first released on the soundtrack here.
        _recording(61, "Hey Kids", "Jet", soundtrack, duration_ms=240_000),
        # The 2006 re-recording, only on Shine On's US edition.
        _recording(60, "Hey Kids", "Jet", us_edition, duration_ms=rerecording_ms),
        editions={
            "group-shine-on": (
                _edition("au-edition", "2006-09-30", "AU", titles),
                _edition(us_edition.release_id, "2006-10-03", "US", (*titles, "Hey Kids"),
                         recordings={"Hey Kids": edition_recording}),
            ),
        },
    )  # fmt: skip


def test_ruling_ch_an_edition_with_another_recording_yields_to_the_files_own_first_release() -> (
    None
):
    candidates = _research(_hey_kids(), title="Hey Kids", artist="Jet", album="Movie Songs")

    lead = candidates[0]
    assert lead.album.startswith("Movie Songs")
    assert FOREIGN_EDITION_ALBUM_MARKER not in lead.query_summary
    assert EDITION_OTHER_RECORDING_MARKER in lead.query_summary
    assert RULE_CONFLICT_MARKER in lead.query_summary


def test_ruling_ch_ruled_edition_keeps_the_0794_answer() -> None:
    candidates = _research(
        _hey_kids(), title="Hey Kids", artist="Jet", album="Movie Songs",
        policy=_policy(edition_recording="ruled_edition"),
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Shine On"
    assert FOREIGN_EDITION_ALBUM_MARKER in lead.query_summary
    assert EDITION_OTHER_RECORDING_MARKER not in lead.query_summary


def test_ruling_ch_the_same_recording_on_the_edition_takes_the_edition() -> None:
    candidates = _research(
        _hey_kids(edition_recording=_ORIGINAL), title="Hey Kids", artist="Jet",
        album="Movie Songs",
    )  # fmt: skip

    assert candidates[0].album == "Shine On"
    assert EDITION_OTHER_RECORDING_MARKER not in candidates[0].query_summary


def test_ruling_ch_a_length_that_cannot_tell_the_takes_apart_takes_the_edition() -> None:
    # Both takes 240 s: nothing proves the edition carries another recording.
    candidates = _research(
        _hey_kids(rerecording_ms=241_000), title="Hey Kids", artist="Jet", album="Movie Songs",
    )  # fmt: skip

    assert candidates[0].album == "Shine On"


def test_ruling_ch_without_rule_conflict_evidence_no_mark() -> None:
    candidates = _research(
        _hey_kids(), title="Hey Kids", artist="Jet", album="Movie Songs",
        policy=_policy(rule_conflict_evidence="off"),
    )  # fmt: skip

    assert EDITION_OTHER_RECORDING_MARKER in candidates[0].query_summary
    assert RULE_CONFLICT_MARKER not in candidates[0].query_summary


# ---- ruling cm: a radio edit is a recording of its own ----------------------------------------


def _radio_edit(*, collection_ms: int) -> _Catalog:
    return _Catalog(
        _recording(
            80, "Summer Song", "Example Act",
            _release(
                "Summer Song", "1999-02-15", primary="Single", credit="Example Act",
                group="group-summer-single",
            ),
            disambiguation="radio edit",
            duration_ms=240_000,
        ),
        _recording(
            81, "Summer Song", "Example Act",
            _release(
                "The Best of Example Act", "1999-03-01", "Compilation", credit="Example Act",
                group="group-best-of", group_date="1998-06-01",
            ),
            duration_ms=collection_ms,
        ),
    )  # fmt: skip


def _research_edit(catalog: _Catalog, **policy: Any) -> list[Any]:
    return _research(
        catalog, title="Summer Song (Radio Edit)", artist="Example Act", album="Summer Song",
        album_artist="Example Act", policy=_policy(**policy),
    )  # fmt: skip


def test_ruling_cm_a_collection_with_the_album_take_leaves_the_single() -> None:
    candidates = _research_edit(_radio_edit(collection_ms=430_000))

    lead = candidates[0]
    assert lead.album == "Summer Song"
    assert RADIO_EDIT_COLLECTION_MARKER not in lead.query_summary
    assert RULE_CONFLICT_MARKER in lead.query_summary


def test_ruling_cm_a_collection_with_the_same_edit_takes_it() -> None:
    # The collection's later edition carries the radio edit's own recording.
    catalog = _Catalog(
        _recording(
            82, "Summer Song", "Example Act",
            _release(
                "Summer Song", "1999-02-15", primary="Single", credit="Example Act",
                group="group-summer-single",
            ),
            _release(
                "The Best of Example Act", "1999-03-01", "Compilation", credit="Example Act",
                group="group-best-of", group_date="1998-06-01",
            ),
            disambiguation="radio edit",
            duration_ms=240_000,
        ),
    )  # fmt: skip
    candidates = _research_edit(catalog)

    # The collection leads (research's own hits-collection rule takes it before ruling cd runs);
    # ruling cm finds no other recording, so no conflict is recorded.
    assert candidates[0].album == "The Best of Example Act"
    assert RULE_CONFLICT_MARKER not in candidates[0].query_summary


def test_ruling_cm_collection_any_take_keeps_the_0794_answer() -> None:
    candidates = _research_edit(
        _radio_edit(collection_ms=430_000), radio_edit_recording="collection_any_take"
    )

    assert candidates[0].album == "The Best of Example Act"
    assert RADIO_EDIT_COLLECTION_MARKER in candidates[0].query_summary


# ---- ruling cj: a joint album's album artist is the whole joint credit --------------------------


def _joint_album() -> _Catalog:
    credit = "Ella Fitzgerald & Louis Armstrong"
    return _Catalog(
        _recording(
            90, "Dream a Little Dream of Me", credit,
            _release(
                "Ella and Louis Again", "1957-01-01", credit=credit,
                names=("Ella Fitzgerald", "Louis Armstrong"), group="group-ella-louis-again",
            ),
            names=("Ella Fitzgerald", "Louis Armstrong"),
        ),
    )  # fmt: skip


def test_ruling_cj_a_joint_album_takes_the_whole_joint_credit() -> None:
    candidates = _research(
        _joint_album(), title="Dream a Little Dream of Me", artist="Ella Fitzgerald",
        album="Ella and Louis Again", album_artist="Ella Fitzgerald",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Ella and Louis Again"
    assert lead.album_artist == "Ella Fitzgerald & Louis Armstrong"
    assert JOINT_ALBUM_CREDIT_MARKER in lead.query_summary


def test_ruling_cj_track_act_keeps_the_0794_answer() -> None:
    candidates = _research(
        _joint_album(), title="Dream a Little Dream of Me", artist="Ella Fitzgerald",
        album="Ella and Louis Again", album_artist="Ella Fitzgerald",
        policy=_policy(joint_album="track_act"),
    )  # fmt: skip

    assert JOINT_ALBUM_CREDIT_MARKER not in candidates[0].query_summary


# ---- ruling ci: approved chart-folder files whose audio matches no copy --------------------------


def _chart_file(policy: AlbumChoicePolicy) -> tuple[list[Any], str]:
    """An approved chart-folder file ("Billboard Hot 100 1995") tagged as Coolio's "Gangsta's
    Paradise" whose AcoustID match links no MusicBrainz recording and whose audio is far from both
    library copies of the song: 0.7.94's A8 check is ruling ci's hold (no new setting)."""

    from tests.unit.application.test_v0791_curation_rules import _research_full
    from tests.unit.application.test_v0792_curation_rules import _prints

    file_print, far_one = _prints(120, 0.40)
    _same, far_two = _prints(120, 0.45)
    catalog = _Catalog(
        _recording(
            120, "Gangsta's Paradise", "Coolio",
            _release("Gangsta's Paradise", "1995-11-07", credit="Coolio", group="group-gp-ci"),
        )
    )  # fmt: skip
    copies = tuple(
        {
            "artist": "Coolio",
            "title": "Gangsta's Paradise",
            "album": "Gangsta's Paradise",
            "album_artist": "Coolio",
            "date": "1995-11-07",
            "recording_id": f"copy-recording-ci-{index}",
            "release_group_id": f"copy-group-ci-{index}",
            "fingerprint": print_,
        }
        for index, print_ in enumerate((far_one, far_two))
    )
    return _research_full(
        catalog, title="Gangsta's Paradise", artist="Coolio", album="Billboard Hot 100 1995",
        folder="Billboard Hot 100 1995", album_artist="Various Artists", fingerprint=file_print,
        leads=((0.85, ()),), copies=copies, policy=policy,
    )  # fmt: skip


def test_ruling_ci_is_held_by_the_identity_check() -> None:
    from beatneat.application.release_policy import IDENTITY_RISK_FINGERPRINT_MARKER

    candidates, summary = _chart_file(DEFAULT_ALBUM_CHOICE_POLICY)
    assert candidates
    assert all(IDENTITY_RISK_FINGERPRINT_MARKER in item.query_summary for item in candidates)
    assert "likely a sound-alike" in summary

    tags, _summary = _chart_file(_policy(identity_fingerprint_conflict="tags"))
    assert all(IDENTITY_RISK_FINGERPRINT_MARKER not in item.query_summary for item in tags)


def test_ruling_cj_the_joint_album_helpers() -> None:
    from beatneat.application.release_album_credit import (
        joint_album_artist,
        payload_joint_album_artist,
    )

    names = ("Ella Fitzgerald", "Louis Armstrong")
    credit = "Ella Fitzgerald & Louis Armstrong"

    def joint(**changes: Any) -> str | None:
        values: dict[str, Any] = {
            "release_credit": credit,
            "primary_type": "Album",
            "secondary_types": (),
            "release_names": names,
            "recording_credit": "Ella Fitzgerald",
        }
        values.update(changes)
        return joint_album_artist(**values)

    assert joint() == credit
    assert joint(recording_credit=credit) == credit
    assert joint(release_names=("Diana Ross & The Supremes",)) is None  # one artist
    assert joint(secondary_types=("Soundtrack",)) is None
    assert joint(secondary_types=("Compilation",)) is None
    assert joint(primary_type="Single") is None
    assert joint(release_credit="Various Artists") is None
    assert joint(release_credit="Victor Young / Bing Crosby") is None  # a split single (bw)
    assert joint(recording_credit="Frank Sinatra") is None  # the track is by another act
    entry = {
        "artist_credit": credit,
        "artist_credit_names": list(names),
        "primary_type": "Album",
        "secondary_types": [],
    }
    payload = {
        "artist_credit": "Ella Fitzgerald",
        "artist_identities": [{"credited_name": "Ella Fitzgerald"}],
    }
    assert payload_joint_album_artist(payload, entry) == credit
    # A payload saved before 0.7.95 has no release artist names: a release credited exactly as
    # the joint recording credits the recording's artists; otherwise nothing is known.
    assert payload_joint_album_artist(payload, {"artist_credit": credit}) is None
    joint_recording = {
        "artist_credit": credit,
        "artist_identities": [{"credited_name": name} for name in names],
    }
    older_entry = {"artist_credit": credit, "primary_type": "Album", "secondary_types": []}
    assert payload_joint_album_artist(joint_recording, older_entry) == credit
    one_artist = {"artist_credit": credit, "artist_identities": [{"credited_name": credit}]}
    assert payload_joint_album_artist(one_artist, older_entry) is None
