"""0.9.8: artist names in your own alphabet: the pure rules (synthetic names only)."""

from __future__ import annotations

import pytest

from beatneat.domain import artist_alphabet
from beatneat.domain.artist_alphabet import (
    AliasEntry,
    AlphabetPair,
    AlphabetPairs,
    ArtistAliases,
    NameEvidence,
    build_pairs,
    choose_alias,
    guard_pairs,
    is_readable,
    parse_languages,
    parse_scripts,
    remember_same_artists,
    same_artist_in_another_alphabet,
    scripts_of,
    scripts_text,
)
from beatneat.domain.artist_names import PreferredSpellings, artist_spelling_key

LATIN = frozenset({"latin"})
ID_A = "11111111-1111-4111-8111-111111111111"
ID_B = "22222222-2222-4222-8222-222222222222"


@pytest.fixture(autouse=True)
def _forget() -> None:
    artist_alphabet.forget_same_artists()


def _artist(artist_id: str, name: str, *aliases: AliasEntry) -> ArtistAliases:
    return ArtistAliases(artist_id=artist_id, name=name, aliases=aliases)


def test_letters_name_their_alphabet_and_marks_belong_to_none() -> None:
    assert scripts_of("Тихий Лис") == {"cyrillic"}
    assert scripts_of("Ζέφυρος") == {"greek"}
    assert scripts_of("ゆめ花") == {"kana", "han"}
    assert scripts_of("하늘") == {"hangul"}
    assert scripts_of("\uff33\uff4f\uff4c") == {"latin"}  # fullwidth Latin letters
    assert scripts_of("Café Ünder") == {"latin"}
    assert scripts_of("2814 !!!") == frozenset()
    assert scripts_of("ノー") == {"kana"}  # the long-vowel mark is no letter
    assert is_readable("2814", LATIN)
    assert is_readable("Café", LATIN)
    assert not is_readable("Café Тихий Лис", LATIN)
    assert is_readable("Тихий Лис", frozenset({"latin", "cyrillic"}))


def test_the_settings_read_plain_names_and_language_codes() -> None:
    assert parse_scripts("latin; Cyrillic") == {"latin", "cyrillic"}
    assert scripts_text({"cyrillic", "latin"}) == "Latin, Cyrillic"
    assert parse_languages("EN-gb ja, en_gb") == ("en_GB", "ja")
    assert parse_languages("zh_hans") == ("zh_Hans",)
    with pytest.raises(ValueError, match="Unknown alphabet"):
        parse_scripts("Elvish")
    with pytest.raises(ValueError, match="at least one alphabet"):
        parse_scripts(" , ")
    with pytest.raises(ValueError, match="not a language code"):
        parse_languages("english!")
    with pytest.raises(ValueError, match="at least one language"):
        parse_languages("")


def test_only_a_primary_current_alias_of_the_chosen_language_counts() -> None:
    artist = _artist(
        ID_A,
        "Тихий Лис",
        AliasEntry("Lis Hint", locale="en", primary=True, alias_type="Search hint"),
        AliasEntry("Old Lis", locale="en", primary=True, ended=True),
        AliasEntry("Lis Secondary", locale="en", primary=False),
        AliasEntry("Тихий Лис", locale="ru", primary=True),
        AliasEntry("Tikhiy Lis UK", locale="en_GB", primary=True),
        AliasEntry("Tikhiy Lis", locale="en", primary=True, alias_type="Artist name"),
    )
    chosen = choose_alias(artist, ("en",), LATIN)
    assert chosen is not None and chosen.name == "Tikhiy Lis"
    # An exact locale comes before the language part.
    british = choose_alias(artist, ("en_GB",), LATIN)
    assert british is not None and british.name == "Tikhiy Lis UK"
    # The first language with a primary alias wins; Russian is not in the Latin alphabet.
    assert choose_alias(artist, ("ru", "en"), LATIN).name == "Tikhiy Lis"  # type: ignore[union-attr]
    assert choose_alias(artist, ("de",), LATIN) is None


def test_no_alias_keeps_the_original_and_nothing_is_derived_from_the_sort_name() -> None:
    artist = ArtistAliases(artist_id=ID_A, name="Тихий Лис", sort_name="Tikhiy Lis", aliases=())
    assert choose_alias(artist, ("en",), LATIN) is None
    pairs = build_pairs({ID_A: ["Тихий Лис"]}, {ID_A: artist}, languages=("en",), scripts=LATIN)
    assert pairs.pairs == () and pairs.without_name == {ID_A}


def test_a_name_two_artists_carry_stays_and_a_readable_name_is_never_a_pair() -> None:
    first = _artist(ID_A, "Белая Сова", AliasEntry("Belaya Sova", locale="en", primary=True))
    second = _artist(ID_B, "Белая Сова", AliasEntry("Star", locale="en", primary=True))
    pairs = build_pairs(
        {ID_A: ["Белая Сова", "Belaya Sova"], ID_B: ["Белая Сова"]},
        {ID_A: first, ID_B: second},
        languages=("en",),
        scripts=LATIN,
    )
    assert pairs.pairs == ()
    assert pairs.ambiguous == {"белаясова"}


def test_preferred_spellings_win_over_names_in_your_alphabet() -> None:
    user = PreferredSpellings.of([("Тихий Лис Band", "Tikhiy Lis Band")])
    merged = user.with_alphabet([("Тихий Лис", "Tikhiy Lis"), ("Тихий Лис Band", "Something Else")])
    assert merged.spelling("Тихий Лис") == "Tikhiy Lis"
    assert merged.spelling("ТИХИЙ ЛИС") == "Tikhiy Lis"  # any spelling of the identity
    assert merged.from_alphabet("Тихий Лис") and merged.from_alphabet("Tikhiy Lis")
    assert merged.spelling("Тихий Лис Band") == "Tikhiy Lis Band"
    assert not merged.from_alphabet("Тихий Лис Band")
    # Your own choice of a spelling (an override) keeps the artist out.
    kept = PreferredSpellings().with_alphabet(
        [("Тихий Лис", "Tikhiy Lis")], overridden=["тихийлис"]
    )
    assert kept.spelling("Тихий Лис") is None
    # "Plex first": an artist Plex decided keeps Plex's spelling.
    plex = PreferredSpellings().with_alphabet([("Тихий Лис", "Tikhiy Lis")], keep=["тихийлис"])
    assert plex.spelling("Тихий Лис") is None


def test_the_order_against_plex_lives_in_one_place(monkeypatch: pytest.MonkeyPatch) -> None:
    assert artist_alphabet.alphabet_before_plex() is True
    monkeypatch.setattr(artist_alphabet, "ALPHABET_BEFORE_PLEX", False)
    assert artist_alphabet.alphabet_before_plex() is False


def test_one_artist_in_two_alphabets_is_the_same_act() -> None:
    assert not same_artist_in_another_alphabet("Tikhiy Lis", "Тихий Лис")
    remember_same_artists([AlphabetPair("Тихий Лис", "Tikhiy Lis", ID_A, "en")])
    before = artist_alphabet._SAME_ARTIST
    assert same_artist_in_another_alphabet("Tikhiy Lis", "Тихий Лис")
    assert same_artist_in_another_alphabet("тихий лис", "TIKHIY LIS")
    assert not same_artist_in_another_alphabet("Tikhiy Lis", "Белая Сова")
    # Replaced in one assignment: a reader holding the old map never sees it half-cleared.
    artist_alphabet.forget_same_artists()
    assert before and not artist_alphabet._SAME_ARTIST
    assert not same_artist_in_another_alphabet("Tikhiy Lis", "Тихий Лис")


def _pairs(*pairs: AlphabetPair) -> AlphabetPairs:
    return AlphabetPairs(
        pairs=pairs, by_key={artist_spelling_key(pair.original): pair for pair in pairs}
    )


FOX_PAIR = AlphabetPair("Тихий Лис", "Tikhiy Lis", ID_A, "en")


@pytest.mark.parametrize(
    ("evidence", "status"),
    [
        # Nothing in the library uses the name in your alphabet yet.
        (NameEvidence(matched={"тихийлис": frozenset({ID_A})}), None),
        # Research ties the original name to another artist too.
        (NameEvidence(matched={"тихийлис": frozenset({ID_A, ID_B})}), "two_artists"),
        # A namesake: research ties the name in your alphabet to another artist.
        (
            NameEvidence(
                matched={"tikhiylis": frozenset({ID_B})}, proof={"tikhiylis": frozenset({ID_B})}
            ),
            "name_taken",
        ),
        # Files already use the name and nothing proves who they are.
        (NameEvidence(proof={"tikhiylis": frozenset()}), "name_taken"),
        # Plex's agent matched the two names to two different artists.
        (
            NameEvidence(
                plex={
                    "tikhiylis": frozenset({"plex://artist/b"}),
                    "тихийлис": frozenset({"plex://artist/a"}),
                }
            ),
            "name_taken",
        ),
        # Files a confirmed conversion wrote (or research under the old name) are this artist.
        (NameEvidence(proof={"tikhiylis": frozenset({ID_A})}), None),
    ],
)
def test_a_pair_stands_only_when_no_other_artist_is_behind_either_name(
    evidence: NameEvidence, status: str | None
) -> None:
    guarded = guard_pairs(_pairs(FOX_PAIR), evidence)
    assert guarded.refused.get("тихийлис") == status
    assert (guarded.pair_for("Тихий Лис") is None) == (status is not None)


def test_two_artists_with_one_name_in_your_alphabet_both_stay() -> None:
    other = AlphabetPair("Тихий Лисс", "Tikhiy Lis", ID_B, "en")
    guarded = guard_pairs(_pairs(FOX_PAIR, other), NameEvidence())
    assert guarded.pairs == ()
    assert set(guarded.refused.values()) == {"name_taken"}


def test_only_the_candidates_artists_names_are_converted() -> None:
    preferred = PreferredSpellings.of([("98 Degrees", "98°")]).with_alphabet(
        [("Тихий Лис", "Tikhiy Lis"), ("Белая Сова", "Belaya Sova")],
        ids={"тихийлис": ID_A, "белаясова": ID_B},
    )
    narrowed = preferred.only_artists({ID_A})
    assert narrowed.spelling("Тихий Лис") == "Tikhiy Lis"
    assert narrowed.spelling("Белая Сова") is None
    assert narrowed.spelling("98 Degrees") == "98°"
    assert preferred.only_artists(()).alphabet == frozenset()


def test_a_merged_artists_answer_keeps_where_it_went() -> None:
    merged = ArtistAliases(ID_A, "Тихий Лис", merged_into=ID_B)
    assert ArtistAliases.from_document(ID_A, merged.document()) == merged
