"""0.9.8: artist names in your own alphabet in the artist-name model and the shared rules.

One rule converts a whole artist at once (every spelling of the identity), keeps your own choice
and the band's preferred spellings first, stands before or after Plex's spelling in one place,
keeps two artists apart, and lets Full Auto convert only a value it writes anyway. Synthetic names
only.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence

import pytest

from beatneat.application.artist_alphabet import (
    AlphabetChoice,
    AlphabetNames,
    add_restores,
    alphabet_credit,
    describe_alphabet,
    for_candidate,
    full_auto_alphabet,
    library_names_to_look_up,
    name_evidence,
    names_from,
    restore_plans,
    written_artist,
)
from beatneat.application.artist_names import (
    ArtistNameModel,
    LibraryRow,
    LibrarySpellings,
    ResearchEvidence,
    build_model,
)
from beatneat.config import UserSettings
from beatneat.db.artist_alphabet import ConvertedName
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain import artist_alphabet
from beatneat.domain.artist_alphabet import AliasEntry, ArtistAliases
from beatneat.domain.artist_names import PlexArtistItem, PreferredSpellings

FOX = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
GUEST = "33333333-3333-4333-8333-333333333333"
CHOICE = AlphabetChoice.of(UserSettings(artist_names_alphabet=True))
ARTISTS = {
    FOX: ArtistAliases(
        FOX, "Тихий Лис", aliases=(AliasEntry("Tikhiy Lis", locale="en", primary=True),)
    ),
    GUEST: ArtistAliases(
        GUEST, "Белая Сова", aliases=(AliasEntry("Belaya Sova", locale="en", primary=True),)
    ),
}


def _library(rows: Sequence[tuple[str | None, str | None, int]]) -> LibrarySpellings:
    library_rows: list[LibraryRow] = []
    counts: dict[str, Counter[str]] = {"artist": Counter(), "album_artist": Counter()}
    by_value: dict[tuple[str, str], list[int]] = defaultdict(list)
    for artist, album_artist, files in rows:
        for _copy in range(files):
            index = len(library_rows)
            library_rows.append(
                LibraryRow(index + 1, f"M:/Music/{index:05d}.mp3", artist, album_artist, None)
            )
            for field_name, value in (("artist", artist), ("album_artist", album_artist)):
                if value:
                    counts[field_name][value] += 1
                    by_value[(field_name, value)].append(index)
    return LibrarySpellings(
        rows=library_rows,
        counts=counts,  # type: ignore[arg-type]
        rows_by_value=dict(by_value),  # type: ignore[arg-type]
    )


def _preferred(**kwargs: object) -> PreferredSpellings:
    names = names_from(CHOICE, ARTISTS, {})
    return names.preferred(PreferredSpellings(), **kwargs)  # type: ignore[arg-type]


def test_every_spelling_of_the_artist_converts_in_one_unification() -> None:
    library = _library(
        [
            ("Тихий Лис", "Тихий Лис", 5),
            ("ТИХИЙ ЛИС", "ТИХИЙ ЛИС", 2),
            ("Latin Band", "Latin Band", 3),
        ]
    )
    model = build_model(library=library, preferred=_preferred())

    identity = model.identities["tikhiylis"]
    assert identity.decision.canonical == "Tikhiy Lis"
    assert identity.decision.source == "alphabet"
    assert identity.decision.alternatives["original"] == "Тихий Лис"
    plans = {(variant.field, variant.value): variant for variant in identity.variants}
    assert {key: (plan.target, plan.variant_class) for key, plan in plans.items()} == {
        ("artist", "Тихий Лис"): ("Tikhiy Lis", "auto"),
        ("album_artist", "Тихий Лис"): ("Tikhiy Lis", "auto"),
        ("artist", "ТИХИЙ ЛИС"): ("Tikhiy Lis", "auto"),
        ("album_artist", "ТИХИЙ ЛИС"): ("Tikhiy Lis", "auto"),
    }
    assert {plan.kinds for plan in plans.values()} == {("alphabet",)}
    assert identity.document()["canonical_source"] == "alphabet"
    assert "latinband" in model.identities and not model.identities["latinband"].variants


def test_after_the_conversion_nothing_is_proposed_back() -> None:
    library = _library([("Tikhiy Lis", "Tikhiy Lis", 7)])
    model = build_model(library=library, preferred=_preferred())
    identity = model.identities["tikhiylis"]
    assert identity.decision.canonical == "Tikhiy Lis"
    assert identity.variants == []
    assert identity.tag_values_to_change(["auto", "featured", "review"]) == 0


def test_a_featured_credit_converts_its_primary_act() -> None:
    library = _library([("Тихий Лис feat. Latin Guest", "Тихий Лис", 2)])
    model = build_model(library=library, preferred=_preferred())
    plans = {variant.value: variant.target for variant in model.identities["tikhiylis"].variants}
    assert plans["Тихий Лис"] == "Tikhiy Lis"
    assert plans["Тихий Лис feat. Latin Guest"] == "Tikhiy Lis"  # album artist and Primary only


def test_your_own_choice_and_the_bands_list_come_first() -> None:
    library = _library([("Тихий Лис", "Тихий Лис", 3)])
    overridden = build_model(library=library, preferred=_preferred(overrides=["тихийлис"]))
    assert overridden.identities["тихийлис"].decision.source != "alphabet"
    assert not overridden.identities["тихийлис"].variants
    names = names_from(CHOICE, ARTISTS, {})
    listed = names.preferred(PreferredSpellings.of([("Тихий Лис", "Quiet Fox Collective")]))
    model = build_model(library=library, preferred=listed)
    decision = model.identities["quietfoxcollective"].decision
    assert decision.canonical == "Quiet Fox Collective" and decision.source == "user_override"


@pytest.mark.parametrize("before_plex", [True, False])
def test_the_order_against_plex_is_one_switch(
    monkeypatch: pytest.MonkeyPatch, before_plex: bool
) -> None:
    monkeypatch.setattr(artist_alphabet, "ALPHABET_BEFORE_PLEX", before_plex)
    library = _library([("Тихий Лис", "Тихий Лис", 4)])
    plex = [PlexArtistItem("70", "Тихий Лис", "plex://artist/fox")]
    model = build_model(library=library, plex_items=plex, preferred=_preferred())
    if before_plex:
        decision = model.identities["tikhiylis"].decision
        assert (decision.canonical, decision.source) == ("Tikhiy Lis", "alphabet")
    else:
        decision = model.identities["тихийлис"].decision
        assert (decision.canonical, decision.source) == ("Тихий Лис", "plex")
        assert not model.identities["тихийлис"].variants


def test_two_artists_the_alias_would_join_stay_apart() -> None:
    library = _library([("Тихий Лис", "Тихий Лис", 3), ("Tikhiy Lis", "Tikhiy Lis", 3)])
    research = ResearchEvidence(
        by_value={"Тихий Лис": Counter({FOX: 3}), "Tikhiy Lis": Counter({OTHER: 3})},
        names={FOX: "Тихий Лис", OTHER: "Tikhiy Lis"},
    )
    model = build_model(library=library, research=research, preferred=_preferred())
    identity = model.identities["tikhiylis"]
    assert identity.decision.status == "keep_separate"
    assert all(variant.target is None for variant in identity.variants)


def test_turned_off_nothing_converts() -> None:
    library = _library([("Тихий Лис", "Тихий Лис", 3)])
    model = build_model(library=library, preferred=PreferredSpellings())
    assert model.identities["тихийлис"].decision.source != "alphabet"
    assert not model.identities["тихийлис"].variants


def test_an_approval_converts_the_credit_part_by_part() -> None:
    preferred = _preferred()
    assert alphabet_credit("Тихий Лис", preferred) == "Tikhiy Lis"
    assert (
        alphabet_credit("Тихий Лис feat. Белая Сова", preferred) == "Tikhiy Lis feat. Belaya Sova"
    )
    assert (
        alphabet_credit("Тихий Лис (with Latin Guest)", preferred)
        == "Tikhiy Lis (with Latin Guest)"
    )
    assert (
        alphabet_credit("Latin Band feat. Белая Сова", preferred) == "Latin Band feat. Belaya Sova"
    )
    # A joint credit is one act of its own and has no name in your alphabet.
    assert alphabet_credit("Тихий Лис & Белая Сова", preferred) == "Тихий Лис & Белая Сова"
    assert alphabet_credit("Unknown Звук", preferred) == "Unknown Звук"
    assert alphabet_credit("Тихий Лис", PreferredSpellings()) == "Тихий Лис"


def test_full_auto_converts_only_a_value_it_writes_anyway() -> None:
    # Outside Full Auto (a reviewer's approval) the name converts.
    assert written_artist("Тихий Лис", "Тихий Лис", "Tikhiy Lis") == "Tikhiy Lis"
    with full_auto_alphabet():
        # The file already has this artist: nothing is written for the alphabet alone.
        assert written_artist("Тихий Лис", "Тихий Лис", "Tikhiy Lis") == "Тихий Лис"
        # A converted file keeps its name: Full Auto never writes the old one back.
        assert written_artist("Tikhiy Lis", "Тихий Лис", "Tikhiy Lis") == "Tikhiy Lis"
        # The value changes anyway (another spelling, or no artist): it is written converted.
        assert written_artist("Тихий Лис feat. X", "Тихий Лис", "Tikhiy Lis") == "Tikhiy Lis"
        assert written_artist(None, "Тихий Лис", "Tikhiy Lis") == "Tikhiy Lis"
    assert written_artist("Тихий Лис", "Тихий Лис", "Tikhiy Lis") == "Tikhiy Lis"


def test_the_names_to_look_up_need_proof_of_one_artist() -> None:
    found = library_names_to_look_up(
        ["Тихий Лис", "Тихий Лис feat. Latin Guest", "Latin Band", "Белая Сова", "Тень", "A; Б"],
        {"Тихий Лис": Counter({FOX: 4}), "Тень": Counter({FOX: 3, OTHER: 1})},
        lambda name: GUEST if name == "Белая Сова" else None,
        CHOICE,
    )
    # Research proves Тихий Лис; the alias graph proves Белая Сова; research naming two artists
    # proves nothing, even with more files for one; a multi-valued tag and a name in your
    # alphabet are skipped.
    assert found == {"Тихий Лис": FOX, "Белая Сова": GUEST}


NAMESAKE = _library([("Тихий Лис", "Тихий Лис", 5), ("Tikhiy Lis", "Tikhiy Lis", 3)])


def _research(
    library: LibrarySpellings,
    matched: dict[str, str] | None = None,
    other: dict[str, str] | None = None,
) -> ResearchEvidence:
    """Research of every file of a spelling: ``matched`` names it so, ``other`` another way."""

    research = ResearchEvidence()
    for spellings, target in ((matched or {}, research.by_value), (other or {}, research.other)):
        for value, artist_id in spellings.items():
            for index in library.rows_by_value.get(("artist", value), []):
                row = library.rows[index]
                research.row_ids[row.record_id] = artist_id
                target.setdefault(value, Counter())[artist_id] += 1
    return research


def _guarded(
    library: LibrarySpellings,
    research: ResearchEvidence,
    plex: tuple[PlexArtistItem, ...] = (),
    converted: dict[str, ConvertedName] | None = None,
) -> tuple[AlphabetNames, ArtistNameModel]:
    evidence = name_evidence(library, research, converted=converted, plex_items=plex)
    names = names_from(CHOICE, ARTISTS, {}, evidence)
    model = build_model(
        library=library,
        research=research,
        plex_items=plex,
        preferred=names.preferred(PreferredSpellings()),
    )
    describe_alphabet(model, names, {}, evidence)
    return names, model


PLEX_TWO = (
    PlexArtistItem("70", "Тихий Лис", "plex://artist/fox"),
    PlexArtistItem("71", "Tikhiy Lis", "plex://artist/other"),
)


@pytest.mark.parametrize(
    ("matched", "other", "plex"),
    [
        # The namesake is another MusicBrainz artist (fewer files).
        ({"Тихий Лис": FOX, "Tikhiy Lis": OTHER}, None, ()),
        # Nothing proves who the namesake's files are.
        ({"Тихий Лис": FOX}, None, ()),
        # Plex's agent matched the two names to two different artists.
        ({"Тихий Лис": FOX}, None, PLEX_TWO),
        # Research proves the namesake is another artist, under another spelling.
        ({"Тихий Лис": FOX}, {"Tikhiy Lis": OTHER}, ()),
    ],
)
def test_a_name_another_artist_uses_is_never_merged_in(
    matched: dict[str, str], other: dict[str, str] | None, plex: tuple[PlexArtistItem, ...]
) -> None:
    names, model = _guarded(NAMESAKE, _research(NAMESAKE, matched, other), plex)
    assert names.pairs.refused == {"тихийлис": "name_taken"}
    assert not model.identities["тихийлис"].variants
    assert model.identities["тихийлис"].decision.source != "alphabet"
    assert all(variant.target is None for variant in model.identities["tikhiylis"].variants)
    # The page names the files that keep the name as it is.
    account = model.identities["тихийлис"].alphabet
    assert account is not None and account["status"] == "name_taken"
    if not plex:
        assert account["blocking"]["files"] == 3
        assert len(account["blocking"]["paths"]) == 3


def test_research_under_the_old_name_proves_converted_files() -> None:
    # Files written "Tikhiy Lis" that research still calls "Тихий Лис" (FOX).
    research = _research(NAMESAKE, {"Тихий Лис": FOX}, {"Tikhiy Lis": FOX})
    names, model = _guarded(NAMESAKE, research)
    assert names.pairs.refused == {}
    plans = {variant.value: variant.target for variant in model.identities["tikhiylis"].variants}
    assert plans == {"Тихий Лис": "Tikhiy Lis"}


def test_another_artist_proven_after_a_conversion_stops_it() -> None:
    # Converted files (recorded) and a namesake research proves is another artist.
    library = _library([("Тихий Лис", "Тихий Лис", 2), ("Tikhiy Lis", "Tikhiy Lis", 5)])
    converted_paths = frozenset(
        normalize_path(library.rows[index].path)
        for index in library.rows_by_value[("artist", "Tikhiy Lis")][:2]
    )
    research = ResearchEvidence()
    for index in library.rows_by_value[("artist", "Tikhiy Lis")][2:]:
        research.row_ids[library.rows[index].record_id] = OTHER
        research.other.setdefault("Tikhiy Lis", Counter())[OTHER] += 1
    converted = {"tikhiylis": ConvertedName(FOX, "Тихий Лис", converted_paths)}
    names, _model = _guarded(library, research, converted=converted)
    assert names.pairs.refused == {"тихийлис": "name_taken"}
    # Without the namesake, the recorded files alone prove the name.
    clean = _library([("Тихий Лис", "Тихий Лис", 2), ("Tikhiy Lis", "Tikhiy Lis", 2)])
    paths = frozenset(
        normalize_path(clean.rows[index].path)
        for index in clean.rows_by_value[("artist", "Tikhiy Lis")]
    )
    names, _model = _guarded(
        clean, ResearchEvidence(), converted={"tikhiylis": ConvertedName(FOX, "Тихий Лис", paths)}
    )
    assert names.pairs.refused == {}


def test_turned_off_a_converted_file_research_names_another_artist_stays() -> None:
    library = _library([("Tikhiy Lis", "Tikhiy Lis", 3)])
    rows = [library.rows[index] for index in library.rows_by_value[("artist", "Tikhiy Lis")]]
    converted = {
        "tikhiylis": ConvertedName(
            FOX, "Тихий Лис", frozenset(), frozenset(row.record_id for row in rows)
        )
    }
    research = ResearchEvidence(row_ids={rows[0].record_id: OTHER, rows[1].record_id: FOX})
    plans = restore_plans(library, converted, research)
    assert set(plans) == {rows[1].record_id, rows[2].record_id}
    # Matched by record: the path of a record with IDs is never used.
    paths = frozenset(normalize_path(row.path) for row in rows)
    elsewhere = ConvertedName(FOX, "Тихий Лис", paths, frozenset({999}))
    assert restore_plans(library, {"tikhiylis": elsewhere}) == {}


def test_turned_off_only_the_converted_files_are_offered_back() -> None:
    # Two files a conversion wrote; three namesake files; one Latin file research ties to FOX.
    library = _library([("Tikhiy Lis", "Tikhiy Lis", 6), ("Latin Band", "Latin Band", 2)])
    rows = library.rows_by_value[("artist", "Tikhiy Lis")]
    converted = {
        "tikhiylis": ConvertedName(
            FOX,
            "Тихий Лис",
            frozenset(normalize_path(library.rows[index].path) for index in rows[:2]),
        )
    }
    research = ResearchEvidence(row_ids={library.rows[rows[5]].record_id: FOX})
    model = build_model(library=library, research=research, preferred=PreferredSpellings())
    plans = restore_plans(library, converted)
    add_restores(model, plans)
    assert set(plans) == {library.rows[index].record_id for index in rows[:2]}
    identity = model.identities["тихийлис"]
    assert (identity.decision.canonical, identity.decision.source) == ("Тихий Лис", "musicbrainz")
    assert {(plan.field, plan.value, plan.target, plan.files) for plan in identity.variants} == {
        ("artist", "Tikhiy Lis", "Тихий Лис", 2),
        ("album_artist", "Tikhiy Lis", "Тихий Лис", 2),
    }
    assert identity.distinct_changes["executable"] == 2
    assert identity.alphabet is not None and identity.alphabet["status"] == "restore"
    # Nothing is offered for any other file of the name.
    assert model.identities["tikhiylis"].variants == []
    assert ("artist", "Tikhiy Lis") not in model.targets


def test_an_artist_merged_at_musicbrainz_still_counts_for_its_candidates() -> None:
    merged = {FOX: ArtistAliases(FOX, "Тихий Лис", aliases=ARTISTS[FOX].aliases, merged_into=OTHER)}
    names = names_from(CHOICE, merged, {})
    preferred = names.preferred(PreferredSpellings())
    assert names.merges == {FOX: OTHER}
    assert for_candidate(preferred, {OTHER}, names.merges).spelling("Тихий Лис") == "Tikhiy Lis"
    assert for_candidate(preferred, {GUEST}, names.merges).spelling("Тихий Лис") is None
    assert for_candidate(preferred, None).spelling("Тихий Лис") is None
