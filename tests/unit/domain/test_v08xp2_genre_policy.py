"""0.8.21: the shared genre rules (rulings dm, dn and do-dr)."""

from __future__ import annotations

import pytest

from beatneat.domain.genre_policy import (
    GARBLED_ENTRY,
    GenrePolicy,
    canonical_spellings,
    is_junk_genre,
    junk_keys,
    numeric_genre_name,
    placeholder_genre,
    without_junk,
)
from beatneat.domain.genre_restore import (
    SourceValue,
    choose_genre,
    mirror_paths,
    normalised_value,
    ordered_sources,
    parse_mirror_root,
)
from beatneat.domain.genre_vocabulary import (
    GenreMerges,
    holiday_of,
    looks_garbled,
    parse_merge_line,
    validate_merges,
)

GARBLED = "".join(chr(code) for code in (0x192, 0x5C, 0x192, 0x45, 0x192, 0x2039))


def test_junk_genres_match_without_case_or_spacing_and_inside_joined_values() -> None:
    junk = junk_keys(["BadMusic", GARBLED_ENTRY])

    for value in ("BadMusic", "badmusic", " BADMUSIC ", "Badmusic", "Rock/BadMusic", GARBLED):
        assert is_junk_genre(value, junk), value
    for value in ("Rock", "Pop/Rock", "Bad Music Club", None):
        assert not is_junk_genre(value, junk), value
    assert without_junk("Alternative Rock/BadMusic/Grunge", junk) == "Alternative Rock/Grunge"
    assert without_junk("BadMusic", junk) is None
    assert looks_garbled(GARBLED) and not looks_garbled("Rock & Roll") and not looks_garbled("Café")


def test_the_default_junk_list() -> None:
    policy = GenrePolicy()
    for value in (
        "BadMusic",
        "Other",
        "genre",
        "General Unclassifiable",
        "default",
        "Miscellaneous",
        "misc",
        "Unknown",
        "None",
        "Various",
        "rp",
        GARBLED,
    ):
        assert policy.is_junk(value), value
    assert not policy.is_junk("Holiday")


def test_the_most_common_spelling_wins_and_ties_prefer_capitals() -> None:
    spellings = canonical_spellings({"Rock": 3, "rock": 1, "ROCK": 1, "Rock ": 1})
    assert spellings["rock"] == "Rock"
    assert canonical_spellings({"rock": 2, "Rock": 2})["rock"] == "Rock"
    assert canonical_spellings({"ROCK": 1, "Rock": 1})["rock"] == "Rock"
    policy = GenrePolicy(canonical=spellings)
    assert policy.written("ROCK") == "Rock"
    assert GenrePolicy(canonical=spellings, spelling="leave").written("ROCK") == "ROCK"


def test_merges_patterns_exceptions_and_chains() -> None:
    policy = GenrePolicy()
    assert policy.written("Rock Music") == "Rock"
    assert policy.written("General Rap") == "Hip-Hop/Rap"  # General Rap -> Rap -> Hip-Hop/Rap
    assert policy.written("Pop/Rock") == "Pop Rock"
    assert policy.written("World Music") == "World Music"
    assert policy.written("Contemporary Christian Music") == "Contemporary Christian Music"
    assert policy.written("Generalized") == "Generalized"
    assert policy.written("Christmas Music") == "Christmas"
    assert policy.written("Holiday") == "Holiday"
    assert GenreMerges.parse(["Hard Rock/Rock Music=X"]).merged("Hard Rock/Rock Music") == "X"
    for bad in ("Rock", "=Rock", "Ro*ck=*", "* Music=Rock"):
        with pytest.raises(ValueError):
            parse_merge_line(bad)
    with pytest.raises(ValueError, match="twice"):
        validate_merges(["Rap=Hip-Hop/Rap", "rap=Rap"])


@pytest.mark.parametrize(
    ("value", "category", "target", "values"),
    [
        ("BadMusic", "junk", None, ()),
        ("Alternative Rock/BadMusic/Grunge", "junk", None, ("Alternative Rock", "Grunge")),
        (None, "missing", None, ()),
        ("", "missing", None, ()),
        ("Sound Effects", "content_label", "Sound Effects", ("Sound Effects",)),
        ("Religious/Nature", "content_label", "Religious/Nature", ("Religious/Nature",)),
        ("Rock", "keep", "Rock", ("Rock",)),
        ("Hip Hop", "merge", "Hip-Hop/Rap", ("Hip-Hop/Rap",)),
        ("Hip-Hop/Rap", "keep", "Hip-Hop/Rap", ("Hip-Hop/Rap",)),
        ("Live Performance", "descriptor", None, ("Live Performance",)),
        ("Hard Rock/Rock Music", "list", None, ("Hard Rock", "Rock")),
        ("Rock; Rock Music", "list", "Rock", ("Rock",)),
        ("Christmas: Pop", "holiday", None, ("Christmas", "Pop")),
        ("Holiday", "keep", "Holiday", ("Holiday",)),
    ],
)
def test_classify_under_multiple(
    value: str | None, category: str, target: str | None, values: tuple[str, ...]
) -> None:
    found = GenrePolicy().classify(value)
    assert (found.category, found.target, found.values) == (category, target, values)


def test_classify_holiday_from_the_album_and_single_genre_targets() -> None:
    several = GenrePolicy().classify("Holiday", album="A Fresh Aire Christmas")
    assert several.category == "holiday" and several.needs_several
    assert several.values == ("Holiday", "Christmas")
    single = GenrePolicy(values="single")
    assert single.classify("Holiday", album="That Christmas Feeling").target == "Christmas"
    assert single.classify("Holiday", title="Monster Mash").target == "Halloween"
    assert single.classify("Christmas: Pop").target == "Christmas"
    assert not single.classify("Hard Rock/Rock Music").needs_several
    assert GenrePolicy().classify("Hard Rock/Rock Music").needs_several
    assert holiday_of("Christmas Spooktacular", "Monster Mash") is None  # two holidays: unclear
    assert GenrePolicy(canonical={"rock": "Rock"}).classify("rock").category == "spelling"


def test_numeric_genres_and_placeholders() -> None:
    assert numeric_genre_name("(17)") == "Rock"
    assert numeric_genre_name("17") == "Rock"
    assert numeric_genre_name("(17)Rock & Roll") == "Rock & Roll"
    assert numeric_genre_name("(RX)") == "Remix"
    assert numeric_genre_name("Rock") is None
    assert placeholder_genre("Unknown") == "none" and placeholder_genre("Other") == "other"
    assert placeholder_genre("Jazz") is None


def test_a_source_value_is_normalised_and_the_first_usable_source_wins() -> None:
    policy = GenrePolicy(canonical={"rock": "Rock"})
    assert normalised_value("(17)", policy) == "Rock"
    assert normalised_value("BadMusic", policy) is None
    assert normalised_value("rock", policy) == "Rock"
    # A list names several genres; the chooser picks (never simply the first listed).
    assert normalised_value("Pop/Rock Music; Jazz", policy, lambda parts: parts[-1]) == "Jazz"
    choice = choose_genre(
        [
            SourceValue("musicbrainz", None, {}),
            SourceValue("backups", "BadMusic", {"kind": "journal"}),
            SourceValue("mirrors", "Country Music", {"kind": "mirror"}),
        ],
        policy,
    )
    assert (choice.value, choice.source) == ("Country", "mirrors")
    assert [item["source"] for item in choice.considered] == ["musicbrainz", "backups", "mirrors"]
    nothing = choose_genre([SourceValue("mirrors", "Unknown", {})], policy)
    assert nothing.value is None and nothing.source == "none"


def test_mirror_roots_map_a_library_path() -> None:
    root = parse_mirror_root("M:\\Music=D:\\Backup\\Music\\")
    assert root.text == "M:\\Music=D:\\Backup\\Music"
    found = mirror_paths("M:\\Music\\Artist\\Song.mp3", [root])
    assert found == [(root, "D:\\Backup\\Music\\Artist\\Song.mp3")]
    assert mirror_paths("C:\\Other\\Song.mp3", [root]) == []
    for bad in ("M:\\Music", "Music=D:\\Backup", "M:\\Music=M:\\Music"):
        with pytest.raises(ValueError):
            parse_mirror_root(bad)
    assert ordered_sources(["mirrors", "musicbrainz", "mirrors"]) == ("mirrors", "musicbrainz")


def test_a_carry_never_replaces_a_real_genre_with_a_junk_one() -> None:
    policy = GenrePolicy()
    assert policy.carried("BadMusic", "Rock") == "Rock"
    assert policy.carried(None, "Rock") == "Rock"
    assert policy.carried("Pop", "Rock") == "Pop"
    assert policy.carried("BadMusic", "BadMusic") is None
    assert policy.shown("BadMusic") is None and policy.shown("Rock") == "Rock"


# -- 0.8.23: decade genres -----------------------------------------------------------

_DECADES = ("80's", "70'S", "1970's", "80s", "70's", "70S")


@pytest.mark.parametrize("value", _DECADES)
def test_a_decade_is_a_descriptor_and_never_loses_its_digits(value: str) -> None:
    library = {"80's": 17, "70'S": 10, "1970's": 9, "80s": 2, "70's": 2, "70S": 1}
    policy = GenrePolicy(canonical=canonical_spellings(library))

    assert numeric_genre_name(value) is None
    found = policy.classify(value)
    assert found.category == "descriptor" and found.target is None
    (kept,) = found.values
    digits = "".join(character for character in value if character.isdigit())
    assert "".join(character for character in kept if character.isdigit()) == digits
    written = policy.written(value)
    assert written is not None and digits in written
    assert normalised_value(value, policy) == written


def test_decade_spellings_group_and_the_most_common_wins() -> None:
    spellings = canonical_spellings({"80's": 17, "80s": 2, "70's": 2, "70s": 2, "1970'S": 1})
    assert spellings["80s"] == "80's"
    assert spellings["70s"] == "70s"  # a tie goes to the plain spelling
    assert spellings["1970s"] == "1970'S"
    policy = GenrePolicy(canonical=spellings)
    assert policy.written("80s") == "80's" and policy.written("'70s") == "70s"
    assert policy.classify("80s").values == ("80's",)
    single = GenrePolicy(values="single", canonical=spellings)
    assert single.classify("'50s").category == "descriptor"
    assert single.classify("2020s").category == "descriptor"
    assert GenrePolicy().classify("1940s").category == "keep"  # outside 1950s-2020s
    assert GenrePolicy().classify("30s").category == "keep"


def test_only_real_id3_codes_become_names() -> None:
    policy = GenrePolicy()
    assert policy.classify("(17)").target == "Rock"
    assert policy.classify("17").target == "Rock"
    assert policy.classify("(17)").note == "an ID3 genre code"
    assert numeric_genre_name("(17)Rock") == "Rock"
    for value in ("2Pac Mix", "80's", "1970's", "17 Again", "Top 40", "50 Cent"):
        assert numeric_genre_name(value) is None, value
    assert policy.classify("2Pac Mix").category == "keep"
    assert policy.written("2Pac Mix") == "2Pac Mix"


def test_a_restored_decade_keeps_its_digits() -> None:
    policy = GenrePolicy(canonical=canonical_spellings({"80's": 17}))
    choice = choose_genre([SourceValue("mirrors", "80's", {"kind": "mirror"})], policy)
    assert (choice.value, choice.source) == ("80's", "mirrors")


def test_a_rule_that_would_change_letters_is_refused() -> None:
    class Mangling(GenrePolicy):
        def parts(self, value: str | None) -> tuple[str, ...]:
            return ("abilly",) if value else ()

    found = Mangling().classify("Rockabilly")
    assert found.category == "refused" and found.target is None
    assert found.values == ("Rockabilly",) and "letters or digits" in found.note
    # A spelling map that would change letters is ignored by every write path.
    assert GenrePolicy(canonical={"rock": "Rok"}).written("rock") == "rock"
