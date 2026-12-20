"""0.7.94 part B: rules (bz)-(cf) (fifth set, review group
39), each the default of a setting.

Synthetic MusicBrainz data shaped like real library examples: Full Blown Rose's "Demos 2004" and a
demo album its debut LP re-recorded (bz), a composer's score cue on a song soundtrack (ca), a BBC
session take on a film soundtrack (cb), a remix single and the act's remix album (cc), Baz
Luhrmann's radio edit of "Everybody's Free (To Wear Sunscreen)" (cd), Jet's "Hey Kids" on the US
edition of Shine On (ce) and Moby's "Whispering Wind" on the bonus disc of a special edition (cf).
No provider is contacted.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from tests.unit.application.test_v0784_curation_rules import (
    _Catalog,
    _recording,
    _release,
    _research,
)
from tests.unit.application.test_v0791_curation_rules import _research_full

from beatneat.application.fifth_set_rulings import foreign_only_edition
from beatneat.application.release_policy import (
    BBC_SESSIONS_ALBUM_MARKER,
    BBC_SOUNDTRACK_KEPT_MARKER,
    BONUS_DISC_B_SIDE_EDITION_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    DEMO_ALBUM_COUNTS_MARKER,
    DEMO_ALBUM_REPLACED_MARKER,
    FOREIGN_EDITION_ALBUM_MARKER,
    RADIO_EDIT_COLLECTION_MARKER,
    REMIX_ALBUM_LATER_ALBUM_MARKER,
    REMIX_ALBUM_UNCONFIRMED_MARKER,
    SCORE_CUE_VA_SOUNDTRACK_MARKER,
    AlbumChoicePolicy,
)
from beatneat.domain.curation_rules_0794 import (
    film_key,
    is_b_sides_title,
    is_bbc_title,
    is_demo_release,
    is_demo_title,
    names_radio_edit,
    replaces_songs,
    same_film,
    within_one_year,
)
from beatneat.providers.musicbrainz import MusicBrainzEdition, MusicBrainzEditionTrack


def _policy(**changes: Any) -> AlbumChoicePolicy:
    return replace(DEFAULT_ALBUM_CHOICE_POLICY, **changes)


def _edition(
    release_id: str,
    date: str,
    country: str,
    titles: tuple[str, ...],
    *,
    recordings: dict[str, str] | None = None,
    discs: tuple[tuple[str, ...], ...] | None = None,
) -> MusicBrainzEdition:
    """An edition whose tracks are ``titles`` (one disc) or ``discs``; ``recordings`` maps a
    title to its recording id (others get a made-up id)."""

    tracks: list[MusicBrainzEditionTrack] = []
    for disc, disc_titles in enumerate(discs or (titles,), start=1):
        for position, title in enumerate(disc_titles, start=1):
            tracks.append(
                MusicBrainzEditionTrack(
                    disc,
                    len(disc_titles),
                    position,
                    title,
                    (recordings or {}).get(title, f"rec-{release_id}-{disc}-{position}"),
                )
            )
    return MusicBrainzEdition(release_id, date, country, len(discs or (titles,)), tuple(tracks))


# ---- pure helpers --------------------------------------------------------------------------------


def test_the_pure_helpers() -> None:
    assert is_demo_title("Demos 2004") and is_demo_title("The Demo Tape")
    assert not is_demo_title("Demolition Man")
    assert is_demo_release(_release("Origin", "2000", "Demo", credit="Band"))
    assert is_demo_release(_release("Demos 2004", "2004", credit="Full Blown Rose"))
    assert not is_demo_release(_release("Fallen", "2003", credit="Band"))
    assert replaces_songs(("A (Demo)", "B", "C", "D"), ("A", "B", "C", "X", "Y"))
    assert not replaces_songs(("A", "B", "C", "D"), ("A", "X", "Y", "Z"))
    assert not replaces_songs((), ("A",))
    assert is_bbc_title("BBC Sessions") and is_bbc_title("Live at the BBC")
    assert is_bbc_title("The Peel Sessions") and not is_bbc_title("Abbey Road")
    assert names_radio_edit("Everybody's Free (To Wear Sunscreen) (Radio Edit)")
    assert names_radio_edit("Song - single version") and not names_radio_edit("Song")
    assert is_b_sides_title("Play: The B Sides") and is_b_sides_title("Rarities")
    assert not is_b_sides_title("Play")
    assert film_key("Top Gun: Original Motion Picture Soundtrack") == "top gun"
    assert same_film("Top Gun (Original Score)", "Top Gun: Original Motion Picture Soundtrack")
    assert not same_film("Top Gun", "Grease")
    assert within_one_year("1995-03-01", "1995-11-01") is True
    assert within_one_year("1995-03-01", "1996-04-01") is False
    assert within_one_year("1995", "1996") is True and within_one_year("1995", "1997") is False
    assert within_one_year("1995-03", "1996-03") is True
    assert within_one_year(None, "1996") is None


# ---- ruling ca: a score cue on a song soundtrack -------------------------------------------------


def _score_cue() -> _Catalog:
    return _Catalog(
        _recording(
            10,
            "Main Title",
            "Composer X",
            _release(
                "Film Songs (Original Motion Picture Soundtrack)", "1990-06-01", "Soundtrack",
                credit="Various Artists", group="group-film-songs",
            ),
            _release(
                "Film (Original Score)", "1991-02-01", "Soundtrack", credit="Composer X",
                group="group-film-score",
            ),
        )
    )  # fmt: skip


def test_ruling_ca_a_score_cue_keeps_the_various_artists_song_soundtrack() -> None:
    candidates = _research(
        _score_cue(), title="Main Title", artist="Composer X", album="Film (Original Score)",
        album_artist="Composer X",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album.startswith("Film Songs")
    assert lead.album_artist == "Various Artists"
    assert SCORE_CUE_VA_SOUNDTRACK_MARKER in lead.query_summary


def test_ruling_ca_score_album_keeps_the_0793_answer() -> None:
    candidates = _research(
        _score_cue(), title="Main Title", artist="Composer X", album="Film (Original Score)",
        album_artist="Composer X", policy=_policy(score_cue_soundtrack="score_album"),
    )  # fmt: skip

    assert all(SCORE_CUE_VA_SOUNDTRACK_MARKER not in item.query_summary for item in candidates)
    assert candidates[0].album.startswith("Film (Original Score)")


# ---- ruling cb: an archival BBC recording --------------------------------------------------------


def _bbc(bbc_date: str) -> _Catalog:
    return _Catalog(
        _recording(
            20,
            "Session Song",
            "The Band",
            _release(
                "Movie (Music from the Motion Picture)", "1995-03-01", "Soundtrack",
                credit="Various Artists", group="group-movie",
            ),
            _release("BBC Sessions", bbc_date, "Live", credit="The Band", group="group-bbc"),
        )
    )  # fmt: skip


def test_ruling_cb_a_bbc_album_within_a_year_leads() -> None:
    candidates = _research(
        _bbc("1995-11-01"), title="Session Song", artist="The Band", album="Movie",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "BBC Sessions"
    assert BBC_SESSIONS_ALBUM_MARKER in lead.query_summary


def test_ruling_cb_a_later_bbc_album_leaves_the_soundtrack() -> None:
    candidates = _research(
        _bbc("1998-05-01"), title="Session Song", artist="The Band", album="Movie",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album.startswith("Movie")
    assert BBC_SOUNDTRACK_KEPT_MARKER in lead.query_summary


@pytest.mark.parametrize(
    ("choice", "bbc_date", "album"),
    [
        ("bbc_album", "1998-05-01", "BBC Sessions"),
        ("soundtrack", "1995-11-01", "Movie"),
    ],
)
def test_ruling_cb_the_other_choices(choice: str, bbc_date: str, album: str) -> None:
    candidates = _research(
        _bbc(bbc_date), title="Session Song", artist="The Band", album="Movie",
        policy=_policy(bbc_session_soundtrack=choice),
    )  # fmt: skip

    assert candidates[0].album.startswith(album)
    if choice == "soundtrack":
        assert all(
            BBC_SESSIONS_ALBUM_MARKER not in item.query_summary
            and BBC_SOUNDTRACK_KEPT_MARKER not in item.query_summary
            for item in candidates
        )


# ---- ruling bz: an act's own demo album ----------------------------------------------------------


def _full_blown_rose() -> _Catalog:
    return _Catalog(
        _recording(
            30, "Song A", "Full Blown Rose",
            _release("Demos 2004", "2004-05-01", credit="Full Blown Rose", group="group-demos"),
        )
    )  # fmt: skip


def test_ruling_bz_a_demo_album_nothing_replaced_counts() -> None:
    candidates = _research(
        _full_blown_rose(), title="Song A", artist="Full Blown Rose", album="Demos 2004",
        album_artist="Full Blown Rose",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Demos 2004"
    assert DEMO_ALBUM_COUNTS_MARKER in lead.query_summary


def _replaced(debut_titles: tuple[str, ...]) -> _Catalog:
    demo = _release("Demos 1999", "1999-03-01", "Demo", credit="The Band", group="group-demo")
    debut = _release("Debut", "2000-09-01", credit="The Band", group="group-debut")
    return _Catalog(
        _recording(31, "Song A", "The Band", demo),
        _recording(32, "Song A", "The Band", debut),
        editions={
            "group-demo": (
                _edition(demo.release_id, "1999-03-01", "US", ("Song A", "Song B", "Song C",
                         "Song D"), recordings={"Song A": "11111111-0000-4000-8784-000000000031"}),
            ),
            "group-debut": (
                _edition(debut.release_id, "2000-09-01", "US", debut_titles,
                         recordings={"Song A": "11111111-0000-4000-8784-000000000032"}),
            ),
        },
    )  # fmt: skip


def test_ruling_bz_a_later_album_with_the_same_songs_replaces_the_demo() -> None:
    candidates = _research(
        _replaced(("Song A", "Song B", "Song C", "Song X", "Song Y")), title="Song A",
        artist="The Band", album="Demos 1999", album_artist="The Band",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Debut"
    assert DEMO_ALBUM_REPLACED_MARKER in lead.query_summary


def test_ruling_bz_a_later_album_with_other_songs_leaves_the_demo() -> None:
    candidates = _research(
        _replaced(("Song A", "Song X", "Song Y", "Song Z")), title="Song A", artist="The Band",
        album="Demos 1999", album_artist="The Band",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Demos 1999"
    assert DEMO_ALBUM_COUNTS_MARKER in lead.query_summary


@pytest.mark.parametrize(("choice", "album"), [("not_album", "Debut"), ("always_album", None)])
def test_ruling_bz_the_other_choices(choice: str, album: str | None) -> None:
    default = _research(
        _replaced(("Song A", "Song X", "Song Y", "Song Z")), title="Song A", artist="The Band",
        album="Demos 1999", album_artist="The Band",
    )  # fmt: skip
    candidates = _research(
        _replaced(("Song A", "Song X", "Song Y", "Song Z")), title="Song A", artist="The Band",
        album="Demos 1999", album_artist="The Band", policy=_policy(demo_album=choice),
    )  # fmt: skip

    if album is None:  # always_album: research's own order, unmarked
        assert candidates[0].album == default[0].album == "Demos 1999"
        assert all(
            DEMO_ALBUM_COUNTS_MARKER not in item.query_summary
            and DEMO_ALBUM_REPLACED_MARKER not in item.query_summary
            for item in candidates
        )
    else:
        assert candidates[0].album == album
        assert DEMO_ALBUM_REPLACED_MARKER in candidates[0].query_summary


# ---- ruling cc: a remix album as the later album -------------------------------------------------

_REMIX = "11111111-0000-4000-8784-000000000040"


def _remix() -> _Catalog:
    """The remix recording is titled as the song with the mix in its disambiguation, as
    MusicBrainz often lists it (the file is tagged and named as the song)."""

    return _Catalog(
        _recording(
            40, "Song", "The Act",
            _release(
                "Song", "1996-04-01", primary="Single", credit="The Act", group="group-single"
            ),
            _release("Remixed", "1997-02-01", "Remix", credit="The Act", group="group-remixed"),
            disambiguation="Hot Rod remix",
        )
    )  # fmt: skip


def test_ruling_cc_the_remix_album_is_the_later_album_held_without_a_copy() -> None:
    candidates = _research(
        _remix(), title="Song", artist="The Act", album="Song",
        album_artist="The Act",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Remixed"
    assert REMIX_ALBUM_LATER_ALBUM_MARKER in lead.query_summary
    assert REMIX_ALBUM_UNCONFIRMED_MARKER in lead.query_summary


def _remix_copy(fingerprint: str) -> dict[str, Any]:
    return {
        "artist": "The Act",
        "title": "Song",
        "album": "Remixed",
        "album_artist": "The Act",
        "date": "1997-02-01",
        "recording_id": _REMIX,
        "release_group_id": "group-remixed",
        "fingerprint": fingerprint,
    }


def test_ruling_cc_a_matching_copy_on_the_remix_album_confirms_it() -> None:
    from tests.unit.application.test_v0792_curation_rules import _prints

    file_print, _near = _prints(41, 0.03)
    candidates, summary = _research_full(
        _remix(), title="Song", artist="The Act", album="Song",
        album_artist="The Act", fingerprint=file_print,
        copies=(_remix_copy(_prints(41, 0.03)[1]),),
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Remixed"
    assert REMIX_ALBUM_LATER_ALBUM_MARKER in lead.query_summary
    assert REMIX_ALBUM_UNCONFIRMED_MARKER not in lead.query_summary
    assert "fingerprint confirms the mix" in summary


def test_ruling_cc_a_copy_of_another_mix_keeps_the_single() -> None:
    """Example: MusicBrainz merged the Hot Rod Herman remix with the remix album's
    mix, whose Library copies fingerprint 0.26 apart."""

    from tests.unit.application.test_v0792_curation_rules import _prints

    file_print, other_mix = _prints(42, 0.26)
    candidates, summary = _research_full(
        _remix(), title="Song", artist="The Act", album="Song",
        album_artist="The Act", fingerprint=file_print, copies=(_remix_copy(other_mix),),
    )  # fmt: skip

    assert candidates[0].album == "Song"
    assert all(REMIX_ALBUM_LATER_ALBUM_MARKER not in item.query_summary for item in candidates)
    assert "another mix, so the single stays" in summary


def test_ruling_cc_single_keeps_the_single() -> None:
    candidates = _research(
        _remix(), title="Song", artist="The Act", album="Song",
        album_artist="The Act", policy=_policy(remix_album="single"),
    )  # fmt: skip

    assert candidates[0].album == "Song"
    assert all(REMIX_ALBUM_LATER_ALBUM_MARKER not in item.query_summary for item in candidates)


# ---- ruling cd: a radio edit of a collection's later track ---------------------------------------


def _sunscreen() -> _Catalog:
    return _Catalog(
        _recording(
            50, "Everybody's Free (To Wear Sunscreen)", "Baz Luhrmann",
            _release(
                "Everybody's Free (To Wear Sunscreen)", "1999-02-15", primary="Single",
                credit="Baz Luhrmann", group="group-sunscreen-single",
            ),
            disambiguation="radio edit",
            duration_ms=240_000,
        ),
        _recording(
            51, "Everybody's Free (To Wear Sunscreen)", "Baz Luhrmann",
            _release(
                "Something for Everybody", "1999-03-01", "Compilation", credit="Baz Luhrmann",
                group="group-something", group_date="1998-06-01",
            ),
            duration_ms=430_000,
        ),
    )  # fmt: skip


def test_ruling_cd_the_radio_edit_takes_the_collection_dated_as_the_original() -> None:
    # 0.7.95 (ruling cm): this collection carries the album take, not the radio edit, so ruling cd
    # takes it only under collection_any_take (tests/unit/application/test_v0795_curation_rules.py).
    candidates = _research(
        _sunscreen(), title="Everybody's Free (To Wear Sunscreen) (Radio Edit)",
        artist="Baz Luhrmann", album="Everybody's Free (To Wear Sunscreen)",
        album_artist="Baz Luhrmann", policy=_policy(radio_edit_recording="collection_any_take"),
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Something for Everybody"
    assert RADIO_EDIT_COLLECTION_MARKER in lead.query_summary
    assert lead.original_release_date == "1998-06-01"


def test_ruling_cd_the_edition_date_under_ruling_ba_edition_date() -> None:
    candidates = _research(
        _sunscreen(), title="Everybody's Free (To Wear Sunscreen) (Radio Edit)",
        artist="Baz Luhrmann", album="Everybody's Free (To Wear Sunscreen)",
        album_artist="Baz Luhrmann",
        policy=_policy(
            later_main_edition_date="edition_date", radio_edit_recording="collection_any_take"
        ),
    )  # fmt: skip

    assert candidates[0].album == "Something for Everybody"
    assert candidates[0].original_release_date == "1999-03-01"


def test_ruling_cd_single_keeps_the_single() -> None:
    candidates = _research(
        _sunscreen(), title="Everybody's Free (To Wear Sunscreen) (Radio Edit)",
        artist="Baz Luhrmann", album="Everybody's Free (To Wear Sunscreen)",
        album_artist="Baz Luhrmann", policy=_policy(radio_edit_collection="single"),
    )  # fmt: skip

    assert all(RADIO_EDIT_COLLECTION_MARKER not in item.query_summary for item in candidates)
    assert candidates[0].album != "Something for Everybody"


# ---- ruling ce: a song only on a foreign edition -------------------------------------------------

_HEY_KIDS = "11111111-0000-4000-8784-000000000060"


def _hey_kids() -> _Catalog:
    soundtrack = _release(
        "Movie Songs (Original Motion Picture Soundtrack)",
        "2006-08-01",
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
    album_titles = tuple(f"Track {number}" for number in range(1, 11))
    return _Catalog(
        _recording(60, "Hey Kids", "Jet", soundtrack, us_edition),
        editions={
            "group-shine-on": (
                _edition("au-edition", "2006-09-30", "AU", album_titles),
                _edition("uk-edition", "2006-09-30", "AU", album_titles),
                _edition(us_edition.release_id, "2006-10-03", "US", (*album_titles, "Hey Kids"),
                         recordings={"Hey Kids": _HEY_KIDS}),
            ),
        },
    )  # fmt: skip


def test_ruling_ce_the_foreign_edition_is_the_songs_album() -> None:
    candidates = _research(
        _hey_kids(), title="Hey Kids", artist="Jet", album="Movie Songs",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Shine On"
    assert FOREIGN_EDITION_ALBUM_MARKER in lead.query_summary
    assert BONUS_EDITION_TRACK_MARKER not in lead.query_summary
    assert lead.original_release_date == "2006-10-03"
    assert (lead.release_track_number, lead.release_track_total) == (11, 11)


def test_ruling_ce_keep_va_original_keeps_the_soundtrack() -> None:
    candidates = _research(
        _hey_kids(), title="Hey Kids", artist="Jet", album="Movie Songs",
        policy=_policy(foreign_edition_album="keep_va_original"),
    )  # fmt: skip

    assert candidates[0].album.startswith("Movie Songs")
    assert all(FOREIGN_EDITION_ALBUM_MARKER not in item.query_summary for item in candidates)


def test_ruling_ce_an_original_country_edition_carrying_it_is_no_foreign_edition() -> None:
    titles = ("A", "B", "C", "D", "E")
    editions = (
        _edition("first", "2006-09-30", "AU", titles),
        _edition("later-au", "2007-05-01", "AU", (*titles, "Hey Kids"),
                 recordings={"Hey Kids": _HEY_KIDS}),
        _edition("us", "2006-10-03", "US", (*titles, "Hey Kids"),
                 recordings={"Hey Kids": _HEY_KIDS}),
    )  # fmt: skip
    assert foreign_only_edition(editions, _HEY_KIDS, "Hey Kids") is None
    found = foreign_only_edition(editions[::2], _HEY_KIDS, "Hey Kids")
    assert found is not None and found[0].release_id == "us" and found[1].position == 6


# ---- ruling cf: a B-side first on a special edition's bonus disc --------------------------------

_WHISPERING = "11111111-0000-4000-8784-000000000070"


def _whispering_wind() -> _Catalog:
    """Play (1999); its special edition (2001, two discs, the B-sides on disc 2) is more than a
    year later, so research leads with the B-sides album (2002) the special edition preceded."""

    special = _release(
        "Play",
        "2001-10-01",
        credit="Moby",
        group="group-play",
        group_date="1999-05-17",
    )
    b_sides = _release("Play: The B Sides", "2002-02-01", credit="Moby", group="group-b-sides")
    play = tuple(f"Play {number}" for number in range(1, 19))
    b_side_titles = ("Whispering Wind", "Flower", "Memory Gospel", "Spirit")
    return _Catalog(
        _recording(70, "Whispering Wind", "Moby", special, b_sides),
        editions={
            "group-play": (
                _edition("play-original", "1999-05-17", "GB", play),
                _edition(special.release_id, "2001-10-01", "GB", (), discs=(play, b_side_titles),
                         recordings={"Whispering Wind": _WHISPERING}),
            ),
            "group-b-sides": (
                _edition(b_sides.release_id, "2002-02-01", "GB", b_side_titles,
                         recordings={"Whispering Wind": _WHISPERING}),
            ),
        },
    )  # fmt: skip


def test_ruling_cf_the_special_editions_bonus_disc_leads() -> None:
    candidates = _research(
        _whispering_wind(), title="Whispering Wind", artist="Moby", album="Play: The B Sides",
        album_artist="Moby",
    )  # fmt: skip

    lead = candidates[0]
    assert lead.album == "Play"
    assert BONUS_DISC_B_SIDE_EDITION_MARKER in lead.query_summary
    assert (lead.release_disc_number, lead.release_disc_total) == (2, 2)
    assert lead.release_track_number == 1
    assert lead.original_release_date == "2001-10-01"


def test_ruling_cf_b_sides_collection_keeps_the_collection() -> None:
    default = _research(
        _whispering_wind(), title="Whispering Wind", artist="Moby", album="Play: The B Sides",
        album_artist="Moby", policy=_policy(bonus_disc_b_side="b_sides_collection"),
    )  # fmt: skip

    assert all(BONUS_DISC_B_SIDE_EDITION_MARKER not in item.query_summary for item in default)
    assert default[0].album == "Play: The B Sides"


# ---- resolver 38 ---------------------------------------------------------------------------------


def _saved_run(album: str, summary: str = "Deep Research.", **changes: Any) -> Any:
    from types import SimpleNamespace

    values: dict[str, Any] = {
        "provider": "musicbrainz-deep-research",
        "album": album,
        "title": "Song",
        "artist": "Act",
        "rank": 1,
        "album_artist": None,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_resolver_38_is_the_newest_and_chains_to_37() -> None:
    from beatneat.application.deep_research_service import (
        DEEP_RESEARCH_RESOLVER_VERSION,
        settled_deep_research_resolver_versions,
    )

    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    plain = [_saved_run("Album")]
    assert settled_deep_research_resolver_versions(240.0, 239.2, plain)[:6] == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
        "37-owner-rulings-0792",
    )
    demo = [_saved_run("Demos 2004")]
    assert settled_deep_research_resolver_versions(240.0, 239.2, demo) == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
    )
    # A2: approved twins of the file are read only when asked, and then decide.
    assert settled_deep_research_resolver_versions(
        240.0, 239.2, plain, twin_copies=lambda: True
    ) == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
    )


def test_resolver_38_repeats_only_runs_the_rules_can_change() -> None:
    from types import SimpleNamespace

    from beatneat.application.deep_research_service import curation_rules_0794_may_change
    from beatneat.application.release_policy import (
        ARTIST_SOUNDTRACK_MARKER,
        BONUS_ONLY_ARTIST_ALBUM_MARKER,
        ORIGINAL_EDITION_POSITION_MARKER,
        ORIGINAL_SINGLE_MARKER,
        VA_ORIGINAL_MARKER,
    )

    def changes(run: list[Any], record: Any = None) -> bool:
        return curation_rules_0794_may_change(run, record)

    assert changes([_saved_run("Demos 2004")])  # bz
    assert changes([_saved_run("Play: The B Sides")])  # cf
    assert not changes([_saved_run("The B Sides", album_artist="Various Artists")])
    assert changes([_saved_run("Film (Original Score)", f"x; {ARTIST_SOUNDTRACK_MARKER}.")])  # ca
    assert changes([_saved_run("Movie", f"x; {BONUS_ONLY_ARTIST_ALBUM_MARKER}.")])  # ce
    assert changes(  # cb
        [
            _saved_run("Movie", f"x; {VA_ORIGINAL_MARKER}.", album_artist="Various Artists"),
            _saved_run("BBC Sessions", rank=2),
        ]
    )
    assert changes(  # cc
        [_saved_run("Song", f"x; {ORIGINAL_SINGLE_MARKER}."), _saved_run("Remixed", rank=2)]
    )
    record = SimpleNamespace(title="Song (Radio Edit)", path=None)
    assert changes([_saved_run("Song", f"x; {ORIGINAL_SINGLE_MARKER}.")], record)  # cd
    assert changes([_saved_run("Album", f"x; {ORIGINAL_EDITION_POSITION_MARKER}.")])  # A7
    assert not changes([_saved_run("Album")])
    assert not changes([_saved_run("Demos 2004", provider="acoustid+musicbrainz")])
    assert not changes([])
