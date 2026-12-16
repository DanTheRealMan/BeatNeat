"""0.7.46: the pure artist-name rules - identity keys, variants and the canonical choice.

The goal: artists listed several times with different spellings (BTO, for example) are unified
accurately and efficiently. Spellings below are shaped like a real library's.
"""

from __future__ import annotations

import pytest

from beatneat.application.metadata_comparison import repair_lookalike_punctuation
from beatneat.domain.artist_names import (
    MusicBrainzArtist,
    PlexArtistItem,
    artist_spelling_key,
    choose_canonical,
    featured_target,
    has_lookalikes,
    identity_id,
    loose_spelling_key,
    majority_spelling,
    parse_identity_id,
    repair_lookalikes,
    split_accompaniment,
    split_featured_credit,
    variant_kinds,
)

DOT = "\u2024"  # ONE DOT LEADER, a filename-safe "."
SLASH = "\u2044"  # FRACTION SLASH, a filename-safe "/"
HYPHEN = "\u2010"
EN_DASH = "\u2013"
RSQUO = "\u2019"
BTO = f"Bachman{EN_DASH}Turner Overdrive"


@pytest.mark.parametrize(
    ("spellings", "key"),
    [
        ((BTO, "Bachman Turner Overdrive", "Bachman-Turner Overdrive"), "bachmanturneroverdrive"),
        ((f"blink{HYPHEN}182", f"Blink{HYPHEN}182", "blink-182", "blink 182"), "blink182"),
        (("Eagles", "The Eagles", "Eagles, The"), "eagles"),
        (("The Beatles", "Beatles", "Beatles, The"), "beatles"),
        ((f"B{DOT}J{DOT} Thomas", "B.J. Thomas", "Bj Thomas", "B J Thomas"), "bjthomas"),
        (
            (
                f"Booker T. & the MG{RSQUO}s",
                "Booker T and The Mg's",
                "Booker T. & the M.G.s",
                f"Booker T{DOT} & The MG{RSQUO}s",
            ),
            "bookertandthemgs",
        ),
        ((f"AC{SLASH}DC", "AC/DC"), "acdc"),
        (("Betty Everett & Jerry Butler", "Betty Everett and Jerry Butler"), None),
    ],
)
def test_spellings_of_one_act_share_one_auto_safe_key(
    spellings: tuple[str, ...], key: str | None
) -> None:
    keys = {artist_spelling_key(value) for value in spellings}
    assert len(keys) == 1
    if key is not None:
        assert keys == {key}


def test_the_key_keeps_every_letter_digit_and_diacritic() -> None:
    assert artist_spelling_key("Dan O'Day") != artist_spelling_key("Alan O'Day")
    assert artist_spelling_key("Brasil '65") != artist_spelling_key("Brasil '66")
    assert artist_spelling_key("Beyonc\u00e9") != artist_spelling_key("Beyonce")
    assert loose_spelling_key("Beyonc\u00e9") == loose_spelling_key("Beyonce")
    assert artist_spelling_key("The The") == "the"
    assert artist_spelling_key("!!!") == "!!!"
    assert artist_spelling_key("") == "" and artist_spelling_key(None) == ""


def test_lookalikes_are_repaired_like_the_0720_writer_and_never_canonical() -> None:
    for value in (f"B{DOT}J{DOT} Thomas", f"AC{SLASH}DC", "Sammy Davis Jr\u2024", "\u2217NSYNC"):
        assert repair_lookalikes(value) == repair_lookalike_punctuation(value)
        assert has_lookalikes(value)
    assert repair_lookalikes("Sly \uff1a Family") == "Sly : Family"
    assert (
        repair_lookalikes("\u4e2d\u6587\uff1a\u6b4c") == "\u4e2d\u6587\uff1a\u6b4c"
    )  # CJK keeps it
    assert not has_lookalikes(BTO) and not has_lookalikes(f"blink{HYPHEN}182")
    assert majority_spelling({f"AC{SLASH}DC": 568, "AC/DC": 425}) == "AC/DC"
    assert majority_spelling({f"B{DOT}J{DOT} Thomas": 16}) == "B.J. Thomas"


def test_featured_and_guest_credits_name_their_primary_act() -> None:
    cases = {
        "Missy Elliott feat. Da Brat": ("Missy Elliott", "Da Brat", "featuring"),
        f"Missy Elliott Feat{DOT} Da Brat": ("Missy Elliott", "Da Brat", "featuring"),
        "Santana Featuring Chad Kroeger": ("Santana", "Chad Kroeger", "featuring"),
        "Fat Joe ft. R. Kelly": ("Fat Joe", "R. Kelly", "featuring"),
        "Santana (feat. Chad Kroeger)": ("Santana", "Chad Kroeger", "bracketed"),
        "Jeff Beck with the Jan Hammer Group": ("Jeff Beck", "the Jan Hammer Group", "with"),
        "Perry Como with Mitchell Ayres and His Orchestra": (
            "Perry Como",
            "Mitchell Ayres and His Orchestra",
            "with",
        ),
    }
    for value, (primary, guest, form) in cases.items():
        credit = split_featured_credit(value)
        assert credit is not None, value
        assert (credit.primary, credit.guest, credit.form) == (primary, guest, form)
    for joint in ("Hall & Oates", "Betty Everett & Jerry Butler", "Featherstone", "Withers"):
        assert split_featured_credit(joint) is None
    credit = split_featured_credit("Missy Elliott feat. Da Brat")
    assert credit is not None
    assert featured_target(
        credit, "Missy Elliott", field_name="album_artist", policy="include_featured"
    ) == ("Missy Elliott")
    assert featured_target(credit, "Missy Elliott", field_name="artist", policy="primary_only") == (
        "Missy Elliott"
    )
    assert (
        featured_target(
            credit,
            "Missy Elliott",
            field_name="artist",
            policy="include_featured",
            join_style="featuring",
        )
        == "Missy Elliott featuring Da Brat"
    )


def test_accompaniment_credits_are_split_only_for_review() -> None:
    assert split_accompaniment("Bob Wills & His Texas Playboys") == (
        "Bob Wills",
        "His Texas Playboys",
    )
    assert split_accompaniment("Roy Acuff and His Smoky Mountain Boys") == (
        "Roy Acuff",
        "His Smoky Mountain Boys",
    )
    assert split_accompaniment("Benny Goodman and His Orchestra") is not None
    assert split_accompaniment("Simon & Garfunkel") is None
    # Not a style variant: the key keeps the band.
    assert artist_spelling_key("Bob Wills & His Texas Playboys") != artist_spelling_key("Bob Wills")


def test_variant_kinds_name_what_differs() -> None:
    assert variant_kinds(f"B{DOT}J{DOT} Thomas", "B.J. Thomas") == ("lookalike",)
    assert variant_kinds("Bachman-Turner Overdrive", BTO) == ("typography",)
    assert variant_kinds("Bachman Turner Overdrive", BTO) == ("punctuation",)
    assert variant_kinds("The Eagles", "Eagles") == ("article",)
    assert variant_kinds("Beatles, The", "The Beatles") == ("article",)
    assert variant_kinds(f"Blink{HYPHEN}182", f"blink{HYPHEN}182") == ("case",)
    assert variant_kinds("Sly and the Family Stone", "Sly & the Family Stone") == ("conjunction",)
    assert variant_kinds("Eagles", "Eagles") == ()
    with pytest.raises(ValueError, match="not one auto-safe"):
        variant_kinds("BTO", BTO)


def _matched(key: str, title: str, guid: str) -> PlexArtistItem:
    return PlexArtistItem(rating_key=key, title=title, guid=guid)


def test_canonical_order_override_then_plex_then_musicbrainz_then_majority() -> None:
    spellings = {f"Blink{HYPHEN}182": 311, f"blink{HYPHEN}182": 124, "blink-182": 6}
    plex = [_matched("97943", f"blink{HYPHEN}182", "plex://artist/blink")]
    musicbrainz = [MusicBrainzArtist(mbid="0743b15a", name=f"blink{HYPHEN}182", files=3)]

    override = choose_canonical(
        key="blink182",
        spellings=spellings,
        plex_items=plex,
        musicbrainz=musicbrainz,
        override=f"Blink{HYPHEN}182",
    )
    assert (override.canonical, override.source, override.status) == (
        f"Blink{HYPHEN}182",
        "user_override",
        "ok",
    )
    plex_first = choose_canonical(
        key="blink182", spellings=spellings, plex_items=plex, musicbrainz=musicbrainz
    )
    assert (plex_first.canonical, plex_first.source) == (f"blink{HYPHEN}182", "plex")
    assert plex_first.plex_guid == "plex://artist/blink"
    assert plex_first.alternatives["majority"] == f"Blink{HYPHEN}182"
    musicbrainz_only = choose_canonical(
        key="blink182", spellings=spellings, musicbrainz=musicbrainz
    )
    assert (musicbrainz_only.canonical, musicbrainz_only.source) == (
        f"blink{HYPHEN}182",
        "musicbrainz",
    )
    majority = choose_canonical(key="blink182", spellings=spellings)
    assert (majority.canonical, majority.source) == (f"Blink{HYPHEN}182", "majority")


def test_plex_wins_over_a_musicbrainz_restyle_and_the_setting_reverses_them() -> None:
    plex = [_matched("27500", f"Booker T{DOT} & The MG{RSQUO}s", "plex://artist/booker")]
    musicbrainz = [MusicBrainzArtist(mbid="377015fb", name=f"Booker T. & the MG{RSQUO}s")]
    spellings = {f"Booker T. & The MG{RSQUO}s": 44, f"Booker T. & the MG{RSQUO}s": 36}

    plex_first = choose_canonical(
        key="bookertandthemgs", spellings=spellings, plex_items=plex, musicbrainz=musicbrainz
    )
    # Plex's title with its look-alike written as the real character; MusicBrainz is shown.
    assert (plex_first.canonical, plex_first.source, plex_first.status) == (
        f"Booker T. & The MG{RSQUO}s",
        "plex",
        "ok",
    )
    assert plex_first.alternatives["musicbrainz"] == f"Booker T. & the MG{RSQUO}s"
    reversed_order = choose_canonical(
        key="bookertandthemgs",
        spellings=spellings,
        plex_items=plex,
        musicbrainz=musicbrainz,
        preference="musicbrainz",
    )
    assert (reversed_order.canonical, reversed_order.source) == (
        f"Booker T. & the MG{RSQUO}s",
        "musicbrainz",
    )


def test_needs_decision_and_keep_separate() -> None:
    competing = choose_canonical(
        key="miracles",
        spellings={"The Miracles": 40, "Miracles": 3},
        plex_items=[
            _matched("191039", "The Miracles", "plex://artist/a"),
            _matched("55067", "Miracles", "plex://artist/b"),
        ],
    )
    assert (competing.status, competing.reasons, competing.canonical) == (
        "needs_decision",
        ("several_plex_artists",),
        None,
    )
    assert competing.alternatives["plex:55067"] == "Miracles"
    resolved = choose_canonical(
        key="miracles",
        spellings={"The Miracles": 40},
        plex_items=[
            _matched("191039", "The Miracles", "plex://artist/a"),
            _matched("55067", "Miracles", "plex://artist/b"),
        ],
        override="The Miracles",
    )
    assert (resolved.status, resolved.source) == ("ok", "user_override")
    renamed = choose_canonical(
        key="kanyewest",
        spellings={"Kanye West": 30},
        musicbrainz=[MusicBrainzArtist(mbid="164f0d73", name="Ye")],
    )
    assert (renamed.status, renamed.reasons) == ("needs_decision", ("musicbrainz_name_differs",))
    with_plex = choose_canonical(
        key="kanyewest",
        spellings={"Kanye West": 30},
        plex_items=[_matched("1", "Kanye West", "plex://artist/kanye")],
        musicbrainz=[MusicBrainzArtist(mbid="164f0d73", name="Ye")],
    )
    assert (with_plex.status, with_plex.canonical) == ("ok", "Kanye West")
    distinct = choose_canonical(
        key="spinners",
        spellings={"The Spinners": 113, "Spinners": 14},
        musicbrainz=[
            MusicBrainzArtist(mbid="us", name="The Spinners", files=3),
            MusicBrainzArtist(mbid="uk", name="The Spinners", files=2),
        ],
    )
    assert (distinct.status, distinct.reasons) == (
        "keep_separate",
        ("distinct_musicbrainz_artists",),
    )


def test_identity_ids_round_trip_and_reject_garbage() -> None:
    assert parse_identity_id(identity_id("bachmanturneroverdrive")) == "bachmanturneroverdrive"
    for bad in ("bachman", "x:abc", "k:", "k:two words", "k:" + "a" * 600):
        with pytest.raises(ValueError, match="Invalid artist identity id"):
            parse_identity_id(bad)
