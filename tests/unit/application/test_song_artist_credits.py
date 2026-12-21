"""Only a complete ordered MusicBrainz recording credit can supply a list."""

from datetime import UTC, datetime

import pytest

from beatneat.application.identification_service import _recording_payload
from beatneat.providers import musicbrainz as mb

A, B, R = (f"00000000-0000-4000-8000-{n:012}" for n in range(3))
NAMES = ("Lark & Lantern", "The Alders")


def _credit(join: str = " feat. "):
    return [
        {"name": NAMES[0], "joinphrase": join, "artist": {"name": "Lantern", "id": A}},
        {"name": NAMES[1], "artist": {"name": NAMES[1], "id": B}},
    ]


def _saved(raw):
    text, people = mb._artist_credit_details(raw)
    identities = mb._parse_cached_artist_identities(mb._artist_identities_payload(people))
    return _recording_payload(
        mb.MusicBrainzRecording(
            R, "Song", text, 1000, (), datetime.now(UTC), True, artist_identities=identities
        )
    )


def test_joins_survive_musicbrainz_cache_and_saved_recording():
    saved = _saved(_credit(" together with "))
    assert [r["join_phrase"] for r in saved["artist_identities"]] == [" together with ", ""]
    with pytest.raises(mb.ProviderResponseError):
        mb._parse_cached_artist_identities(
            [dict(saved["artist_identities"][0], join_phrase="?" * 101)]
        )


@pytest.mark.parametrize("cached", [True, False])
def test_two_complete_credits_allow_different_main_spelling_and_no_sort(cached):
    from beatneat.application.song_artist_credits import recording_credit

    saved = _saved(_credit())
    if cached:
        for entry in saved["artist_identities"]:
            entry.pop("join_phrase", None)
    credit = recording_credit(saved)
    assert credit.names == NAMES
    assert credit.main_names == ("Lantern", NAMES[1])
    assert credit.ids == (A, B)
    assert credit.display == saved["artist_credit"]


def test_no_subsets_ambiguous_joins_or_made_up_identities():
    from beatneat.application.song_artist_credits import recording_credit

    raw = _credit()
    raw.insert(1, {"name": "Guest", "joinphrase": " and "})
    assert recording_credit(_saved(raw)) is None
    saved = _saved(_credit(" together with "))
    assert recording_credit(saved).names == NAMES
    for entry in saved["artist_identities"]:
        entry.pop("join_phrase")
    assert recording_credit(saved) is None
    for change in (
        {"artist_id": A},
        {"artist_id": None},
        {"canonical_name": None},
        {"credited_name": "Other"},
        {"credited_name": "Various Artists"},
    ):
        saved = _saved(_credit())
        saved["artist_identities"][1].update(change)
        assert recording_credit(saved) is None
    for text in ("Other feat. The Alders", "Lark & Lantern feat. The Alders and Friends"):
        assert recording_credit({**_saved(_credit()), "artist_credit": text}) is None
    raw = _credit()
    raw[1]["name"] = NAMES[0]
    assert recording_credit(_saved(raw)).names == (NAMES[0], NAMES[0])


@pytest.mark.parametrize(
    "join",
    [
        " & ",
        " and ",
        " with ",
        " feat. ",
        " feat ",
        " featuring ",
        " ft. ",
        " ft ",
        ", ",
        " + ",
        " x ",
        " / ",
        " vs. ",
        " vs ",
        " meets ",
        " X ",
        " \N{MULTIPLICATION SIGN} ",
        " und ",
        " et ",
        " y ",
        "/",
        " Feat. ",
        " • ",
    ],
)
def test_legacy_credit_must_match_all_known_names_in_order(join):
    from beatneat.application.song_artist_credits import recording_credit

    saved = _saved(_credit(join))
    for item in saved["artist_identities"]:
        item.pop("join_phrase")
    assert recording_credit(saved).names == NAMES
    for extra in (" plus Stranger ", " featuring Someone else ", " together with "):
        assert recording_credit({**saved, "artist_credit": extra.join(NAMES)}) is None
    assert recording_credit({**saved, "artist_credit": join.join(NAMES[::-1])}) is None


@pytest.mark.parametrize("mark", ["\u200c", "\u200b", "\u00ad", "\x1f", "\x85", "\u2028", "\u2029"])
def test_formatting_marks_in_credits_do_not_block_song_edits(mark):
    from beatneat.application.song_artist_credits import recording_credit
    from beatneat.application.song_artists import resolve_song_artists
    from beatneat.audio.song_artists import StoredSongArtists

    saved = _saved(_credit())
    first = "آوا" + mark + "\u0647\u0627"
    saved["artist_identities"][0]["credited_name"] = first
    display = saved["artist_credit"] = first + " feat. " + NAMES[1]
    credit = recording_credit(saved)
    for name in (display, first):
        plan = resolve_song_artists(
            current=StoredSongArtists("id3v24"),
            artist=name,
            artist_ids=(A, B),
            credit=credit if name == display else None,
            previous_decision=None,
            release_id=R,
            recording_id=R,
            finished=False,
        )
        if mark in ("\x1f", "\x85", "\u2028", "\u2029"):
            assert credit is None
            assert not plan.changes() and plan.reason and plan.status != "needs_research"
        elif name == display:
            assert plan.values == (first, NAMES[1])
